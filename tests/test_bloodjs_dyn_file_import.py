"""Same-VM dynamic await import(fileUrlOrLocalPath) on disk."""

import json
import os
import subprocess
import unittest
from pathlib import Path

if __package__:
    from . import test_bloodjs_vitest as vitest
else:
    import test_bloodjs_vitest as vitest

NODE = vitest.NODE


class DynamicFileImports(unittest.TestCase):
    setUp = vitest.StandaloneVitest.setUp
    write = vitest.StandaloneVitest.write
    check = vitest.StandaloneVitest.check

    def run_node_parity(self, path, source):
        if not NODE:
            self.skipTest("node not found on PATH")
        node_path = path.replace(".test.ts", ".node.test.mjs")
        self.write(node_path, 'import {test} from "node:test";\n' + source)
        result = subprocess.run(
            [NODE, "--test", "--test-reporter=tap", node_path],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root)},
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
        self.assertIn("# pass 1", result.stdout)

    def test_recursion_across_modules_does_not_copy_them(self):
        pad = "\n".join(f"export const pad{i} = () => [{i}, {i} + 1, {i} * 2, 'x'];" for i in range(400))
        for name in ("left", "right"):
            self.write(f"{name}.mjs", f"""
                export let other;
                export const use = f => {{ other = f; }};
                export const walk = n => n ? 1 + other(n - 1) : 0;
                {pad}
            """)
        self.write("main.mjs", """
            const left = await import("./left.mjs"), right = await import("./right.mjs");
            left.use(right.walk); right.use(left.walk);
            console.log(left.walk(60), right.walk(60));
        """)
        binary = os.environ.get("BLOODJS_BINARY", str(Path(__file__).resolve().parents[1] / "bloodjs"))
        result = subprocess.run([binary, "main.mjs"], cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            text=True, capture_output=True, timeout=15, check=False)
        self.assertEqual((result.stdout, result.returncode), ("60 60\n", 0), result.stderr)

    def test_exported_async_function_mutates_parent_heap_and_parity(self):
        self.write("migrations/helper.mjs", """
            export function formatStmt(schema, prefix, table) {
                return `CREATE TABLE ${schema}.${prefix}${table}`;
            }
        """)
        self.write("migrations/001_atlas_shares.mjs", """
            import { formatStmt } from "./helper.mjs";
            const tag = (strings, ...vals) => strings.reduce((acc, s, i) => acc + s + (vals[i] ?? ""), "");
            export const title = "001_atlas_shares";
            export let runCount = 0;
            export function runWithCallback(cb, value) {
                return cb(value) + 1;
            }
            export function double(x) {
                return x * 2;
            }
            export async function up(db, opts) {
                runCount += 1;
                const stmt1 = formatStmt(opts.schema, opts.tablePrefix, "atlas_shares");
                await db.execute({ sql: stmt1 });
                const stmt2 = tag`ENABLE RLS ON ${opts.schema}.${opts.tablePrefix}atlas_shares`;
                await db.execute({ sql: stmt2 });
            }
        """)
        body = """
            import assert from "node:assert/strict";
            import path from "node:path";
            import { pathToFileURL } from "node:url";

            const rootTag = (strings, ...vals) => strings.reduce((acc, s, i) => acc + s + (vals[i] ?? ""), "");

            test("same-VM async migration up mutates caller heap", async () => {
                const file = path.join(process.cwd(), "migrations", "001_atlas_shares.mjs");
                const moduleUrl = pathToFileURL(file).href;
                const loaded = await import(/* @vite-ignore */ moduleUrl);
                assert.equal(typeof loaded.up, "function");
                assert.equal(loaded.title, "001_atlas_shares");

                const captured = [];
                const db = {
                    execute: (query) => {
                        captured.push(query.sql);
                        return Promise.resolve({ rows: [] });
                    },
                };
                const rootCheck = rootTag`ROOT:${"ok"}`;
                assert.equal(rootCheck, "ROOT:ok");

                await loaded.up(db, { schema: "s1", tablePrefix: "p_" });
                assert.deepEqual(captured, [
                    "CREATE TABLE s1.p_atlas_shares",
                    "ENABLE RLS ON s1.p_atlas_shares",
                ]);
                assert.equal(loaded.runCount, 1);

                // Re-entrant cross-VM callback: parent -> dyn -> parent -> dyn
                assert.equal(loaded.runWithCallback((x) => loaded.double(x), 5), 11);

                // Cache identity across file URL and raw path
                const againUrl = await import(moduleUrl);
                const againPath = await import(file);
                assert.equal(againUrl, loaded);
                assert.equal(againPath, loaded);
                assert.equal(againUrl.runCount, 1);
            });
        """
        self.write("entry.test.mjs", 'import {test} from "vitest";\n' + body)
        self.check(["entry.test.mjs"], (1, 0, 0))
        self.run_node_parity("entry.test.ts", body)

    def test_percent_decoded_file_url_and_nested_dyn_import(self):
        self.write("dir with spaces/static_shared.mjs", """
            export const origin = "static-parent";
        """)
        self.write("dir with spaces/leaf.mjs", """
            export const tag = "leaf-value";
            export async function appendTo(list) {
                list.push(await Promise.resolve(tag));
            }
        """)
        self.write("dir with spaces/mid.mjs", """
            import path from "node:path";
            import { pathToFileURL } from "node:url";
            export async function loadAndRun(list) {
                const url = pathToFileURL(path.join(process.cwd(), "dir with spaces", "leaf.mjs")).href;
                const leaf = await import(url);
                await leaf.appendTo(list);
                const sharedUrl = pathToFileURL(path.join(process.cwd(), "dir with spaces", "static_shared.mjs")).href;
                const shared = await import(sharedUrl);
                return { leaf, shared };
            }
        """)
        body = """
            import assert from "node:assert/strict";
            import path from "node:path";
            import { pathToFileURL } from "node:url";
            import * as staticShared from "./dir with spaces/static_shared.mjs";

            test("percent-decoded space path and nested dynamic import", async () => {
                const midUrl = pathToFileURL(path.join(process.cwd(), "dir with spaces", "mid.mjs")).href;
                assert.ok(midUrl.includes("%20"));
                const mid = await import(midUrl);
                const out = [];
                const { leaf: leaf1, shared } = await mid.loadAndRun(out);
                const leafSpec = "./dir with spaces/leaf.mjs";
                const leaf2 = await import(leafSpec);
                assert.deepEqual(out, ["leaf-value"]);
                assert.equal(leaf1, leaf2);
                assert.equal(shared, staticShared);
                assert.equal(shared.origin, "static-parent");
            });
        """
        self.write("spaces.test.mjs", 'import {test} from "vitest";\n' + body)
        self.check(["spaces.test.mjs"], (1, 0, 0))
        self.run_node_parity("spaces.test.ts", body)

    def test_missing_syntax_and_runtime_errors_reject_catchably(self):
        self.write("broken/syntax.mjs", "export const x = ;")
        self.write("broken/throws.mjs", """
            globalThis.__throwCount = (globalThis.__throwCount ?? 0) + 1;
            throw new Error("boom-init");
        """)
        body = """
            import assert from "node:assert/strict";
            import path from "node:path";
            import { pathToFileURL } from "node:url";

            test("errors return rejected promises", async () => {
                const missingUrl = pathToFileURL(path.join(process.cwd(), "broken", "missing.mjs")).href;
                let missingErr = null;
                try {
                    await import(missingUrl);
                } catch (e) {
                    missingErr = e;
                }
                assert.ok(missingErr instanceof Error);

                const syntaxUrl = pathToFileURL(path.join(process.cwd(), "broken", "syntax.mjs")).href;
                let syntaxErr = null;
                try {
                    await import(syntaxUrl);
                } catch (e) {
                    syntaxErr = e;
                }
                assert.ok(syntaxErr instanceof Error);

                const throwsUrl = pathToFileURL(path.join(process.cwd(), "broken", "throws.mjs")).href;
                let firstErr = null;
                let secondErr = null;
                try { await import(throwsUrl); } catch (e) { firstErr = e; }
                try { await import(throwsUrl); } catch (e) { secondErr = e; }
                assert.ok(firstErr instanceof Error);
                assert.equal(firstErr.message, "boom-init");
                assert.equal(secondErr.message, "boom-init");
                assert.equal(globalThis.__throwCount, 1);
            });
        """
        self.write("errors.test.mjs", 'import {test} from "vitest";\n' + body)
        self.check(["errors.test.mjs"], (1, 0, 0))
        self.run_node_parity("errors.test.ts", body)

    def test_sandbox_rejects_outside_root_and_external_urls(self):
        outside_dir = Path(self.root).parent / f"outside_{os.getpid()}"
        outside_dir.mkdir(exist_ok=True)
        outside_file = outside_dir / "secret.mjs"
        outside_file.write_text('export const secret = "nope";\n', encoding="utf-8")
        symlink_path = Path(self.root) / "escape_link.mjs"
        try:
            symlink_path.symlink_to(outside_file)
            for label, spec in [
                ("etc_passwd", "file:///etc/passwd"),
                ("dotdot", "../../../etc/passwd"),
                ("outside_url", outside_file.as_uri()),
                ("symlink_escape", "./escape_link.mjs"),
                ("https", "https://example.invalid/mod.mjs"),
                ("file_host", "file://other.invalid/mod.mjs"),
            ]:
                with self.subTest(case=label):
                    self.write("sandbox.test.mjs", vitest.HEADER + """
                        const load = s => import(s);
                        test("rejected", async () => {
                            try { await load(%s).catch(() => {}); } catch (e) {}
                        });
                    """ % json.dumps(spec))
                    errors = self.check(["sandbox.test.mjs"], (0, 1, 0))
                    self.assertTrue(
                        "outside project root" in errors[0] or "linked local module" in errors[0],
                        errors[0],
                    )
        finally:
            if symlink_path.is_symlink() or symlink_path.exists():
                symlink_path.unlink()
            if outside_file.exists():
                outside_file.unlink()
            if outside_dir.exists():
                outside_dir.rmdir()

    def test_failure_propagation(self):
        self.write("mig.mjs", """
            export async function up(db) {
                await db.execute("SELECT 1");
            }
        """)
        self.write("fail.test.mjs", vitest.HEADER + """
            import path from "node:path";
            import { pathToFileURL } from "node:url";
            test("mismatch fails", async () => {
                const loaded = await import(pathToFileURL(path.join(process.cwd(), "mig.mjs")).href);
                const got = [];
                await loaded.up({ execute: (q) => { got.push(q); return Promise.resolve(); } });
                expect(got).toEqual(["WRONG"]);
            });
        """)
        errors = self.check(["fail.test.mjs"], (0, 1, 0))
        self.assertIn("WRONG", errors[0])

    def test_bloodtest_cli_pass_and_fail_propagation(self):
        bloodtest = vitest.ROOT / "bloodtest"
        if not bloodtest.exists():
            self.skipTest("bloodtest binary not built")
        self.write("cli_mig.mjs", """
            export async function up(db) {
                await db.execute("CREATE TABLE items (id int)");
            }
        """)
        self.write("cli_pass.test.mjs", vitest.HEADER + """
            import path from "node:path";
            import { pathToFileURL } from "node:url";
            test("bloodtest --blood runs dyn import", async () => {
                const loaded = await import(pathToFileURL(path.join(process.cwd(), "cli_mig.mjs")).href);
                const got = [];
                await loaded.up({ execute: (q) => { got.push(q); return Promise.resolve(); } });
                expect(got).toEqual(["CREATE TABLE items (id int)"]);
            });
        """)
        ok = subprocess.run(
            [str(bloodtest), "--blood", "cli_pass.test.mjs"],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root)},
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + "\n" + ok.stderr)

        self.write("cli_fail.test.mjs", vitest.HEADER + """
            import path from "node:path";
            import { pathToFileURL } from "node:url";
            test("bloodtest --blood propagates failure", async () => {
                const loaded = await import(pathToFileURL(path.join(process.cwd(), "cli_mig.mjs")).href);
                const got = [];
                await loaded.up({ execute: (q) => { got.push(q); return Promise.resolve(); } });
                expect(got).toEqual(["BAD"]);
            });
        """)
        bad = subprocess.run(
            [str(bloodtest), "--blood", "cli_fail.test.mjs"],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root)},
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertNotEqual(bad.returncode, 0, bad.stdout + "\n" + bad.stderr)
        self.assertIn("BAD", bad.stdout + "\n" + bad.stderr)


if __name__ == "__main__":
    unittest.main()
