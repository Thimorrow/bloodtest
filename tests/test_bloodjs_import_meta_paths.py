"""Defining-module metadata in standalone evaluation, tests and JS bundles."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TEST_CLI = (("bloodjs", "--test"), ("bloodtest", "--blood"))


class ImportMetaPaths(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood meta # ?% ü ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, tool, *args, status=0):
        binary = NODE if tool == "node" else ROOT / tool
        result = subprocess.run(
            [binary, *args], cwd=self.root, text=True, capture_output=True, timeout=15,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(result.returncode, status, result)
        return result

    def report(self, *args, failed=0, passed=1):
        for tool, mode in TEST_CLI:
            with self.subTest(tool=tool, args=args, failed=failed):
                result = self.cli(tool, mode, "--json", *args, status=int(failed > 0))
                report = json.loads(result.stdout)
                self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", passed, failed, 0], report)
                if failed:
                    self.assertIn("wrong fixture", report["errors"][0])

    def test_hashbang_and_mutable_module_metadata(self):
        self.write("entry.mjs", """#!/usr/bin/env node
            const m = import.meta;
            console.log(Object.getPrototypeOf(m) === null);
            import.meta.extra = 17;
            console.log(m.extra, delete import.meta.extra, "extra" in m);
            const parent = {};
            Object.setPrototypeOf(m, parent);
            console.log(Object.getPrototypeOf(import.meta) === parent);
            try { new import.meta(); } catch (e) { console.log(e.name); }
        """)
        for tool in (("bloodjs", "node") if NODE else ("bloodjs",)):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool, "entry.mjs").stdout,
                                 "true\n17 true false\ntrue\nTypeError\n")
        for source in (" #!node\n", "\n#!node\n", r"import.m\u0065ta;",
                       "for (import.meta of []) {}", "for (import.meta in {}) {}",
                       "[import.meta] = [];", "({...import.meta} = {});"):
            with self.subTest(source=source):
                self.write("invalid.mjs", source)
                for tool in (("bloodjs", "node") if NODE else ("bloodjs",)):
                    result = self.cli(tool, "--check", "invalid.mjs", status=1)
                    self.assertIn("SyntaxError", result.stderr)

    def graph(self):
        helper = self.write("lib #?% ü/actual.mjs", """
            export const ownURL = import.meta.url;
            export function get() {
                return [import.meta.main, import.meta.filename, import.meta.dirname, import.meta.url];
            }
        """)
        entry = self.write("src/entry.mjs", """
            import {fileURLToPath as decode} from "node:url";
            import {get, ownURL} from "./dep.mjs";
            const URL = "local URL", dirname = "local dirname", fileURLToPath = "local path";
            const $bp1 = "keep", Object = "local object";
            function report() {
                return [import.meta.main, import.meta.filename, import.meta.dirname,
                        import.meta.url, get(), ownURL, decode(import.meta.url),
                        URL, dirname, fileURLToPath, $bp1, Object];
            }
            console.log(JSON.stringify(report()));
        """)
        (entry.parent / "dep.mjs").symlink_to(Path("..") / helper.parent.name / helper.name)
        (self.root / "start.mjs").symlink_to(entry)
        self.write("wrapper.mjs", 'import "./start.mjs";')
        return entry, helper

    def test_defining_file_symlinks_and_main(self):
        entry, helper = self.graph()
        for source in ("start.mjs", "wrapper.mjs"):
            reference = self.cli("node", source).stdout
            values = json.loads(reference)
            self.assertEqual(values[:3], [source == "start.mjs", str(entry), str(entry.parent)])
            self.assertEqual(values[4][:3], [False, str(helper), str(helper.parent)])
            self.assertEqual(values[4][3], values[5])
            self.assertEqual(values[1], values[6])
            self.assertIn("%23%3F%25", values[5])
            for tool in ("bloodjs", "bloodrun"):
                self.assertEqual(self.cli(tool, source).stdout, reference)

    def test_bundle_rebases_after_move_and_inherits_runtime_main(self):
        entry, helper = self.graph()
        direct = self.cli("node", "start.mjs").stdout
        imported = self.cli("node", "wrapper.mjs").stdout
        bundle = self.root / "out" / "app.mjs"
        bundle.parent.mkdir()
        self.cli("bloodpack", "start.mjs", "-o", bundle)
        output = bundle.read_text()
        self.assertNotIn(str(self.root), output)
        self.assertNotIn(self.root.name.split()[-1], output)
        self.assertNotIn("*import.meta", output)
        self.write("out/wrapper.mjs", 'import "./app.mjs";')
        for tool in ("node", "bloodjs"):
            self.assertEqual(self.cli(tool, bundle).stdout, direct)
            self.assertEqual(self.cli(tool, "out/wrapper.mjs").stdout, imported)
        moved = self.root / "moved"
        moved.mkdir()
        for directory in (bundle.parent, entry.parent, helper.parent):
            directory.rename(moved / directory.name)
        expected = self.cli("node", "moved/src/entry.mjs").stdout
        # The bundle should recover the new paths without reading the originals.
        shutil.rmtree(moved / entry.parent.name)
        shutil.rmtree(moved / helper.parent.name)
        for tool in ("node", "bloodjs"):
            self.assertEqual(self.cli(tool, "moved/out/app.mjs").stdout, expected)

    def test_original_url_only_bundle_and_writable_metadata(self):
        self.write("lib/helper.mjs", """
            export const own = import.meta.url;
            export function read() { return import.meta.url; }
        """)
        self.write("url.mjs", """
            import {own, read} from "./lib/helper.mjs";
            const before = import.meta.url;
            import.meta.url = "overridden";
            console.log(JSON.stringify([before, import.meta.url, own, read()]));
        """)
        expected = self.cli("node", "url.mjs").stdout
        self.assertEqual(self.cli("bloodjs", "url.mjs").stdout, expected)
        self.cli("bloodpack", "url.mjs", "-o", "url-bundle.mjs")
        output = (self.root / "url-bundle.mjs").read_text()
        self.assertNotIn("node:", output)
        for tool in ("node", "bloodjs"):
            self.assertEqual(self.cli(tool, "url-bundle.mjs").stdout, expected)

    def test_eval_aliases_and_computed_reads(self):
        code = """
            const meta = import.meta;
            const {dirname, filename, main, url} = import.meta;
            console.log(JSON.stringify([meta === import.meta, dirname, filename, main, url,
                                        import.meta["filename"], typeof __dirname, typeof __filename]));
        """
        expected = self.cli("node", "--input-type=module", "-e", code).stdout
        self.assertEqual(json.loads(expected)[1:4], [str(self.root), str(self.root / "[eval1]"), True])
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, "-e", code).stdout, expected)
        self.assertEqual(self.cli("bloodjs", "-p", "import.meta.main").stdout, "true\n")

    def test_node_test_entry_and_fixture_failure_repair(self):
        self.write("src/lib/read.mjs", """
            import {readFileSync} from "node:fs";
            import {join} from "node:path";
            export const isMain = import.meta.main;
            export function read() {
                return readFileSync(join(import.meta.dirname, "record #%.txt"), "utf8");
            }
        """)
        self.write("src/check.test.mjs", """
            import test from "node:test";
            import assert from "node:assert/strict";
            import {fileURLToPath} from "node:url";
            import {dirname} from "node:path";
            import {read, isMain} from "./lib/read.mjs";
            test("defining module", () => {
                assert.equal(import.meta.main, true);
                assert.equal(isMain, false);
                assert.equal(import.meta.filename, fileURLToPath(import.meta.url));
                assert.equal(import.meta.dirname, dirname(import.meta.filename));
                assert.equal(typeof __filename, "undefined");
                assert.equal(typeof __dirname, "undefined");
                assert.equal(read(), "ready", "wrong fixture");
            });
        """)
        for text in ("ready", "broken", "ready"):
            self.write("src/lib/record #%.txt", text)
            failed = int(text == "broken")
            node = self.cli("node", "--test", "src/check.test.mjs", status=failed)
            if failed:
                self.assertIn("wrong fixture", node.stdout + node.stderr)
            self.report("src/check.test.mjs", passed=1 - failed, failed=failed)

    def test_vitest_setup_hoisted_env_and_glob(self):
        self.write("vitest.config.ts", """
            export default { test: { setupFiles: ["./setup.ts"], include: ["src/*.test.ts"],
                                    env: {VITE_MARK: "configured"} } }
        """)
        self.write("setup.ts", """
            export const setupMain = import.meta.main;
            export const setupPath = import.meta.filename;
        """)
        self.write("src/parts/leaf.ts", """
            export const main = import.meta.main;
            export const location = () => import.meta.dirname;
        """)
        self.write("src/app.test.ts", """
            import {test, expect, vi} from "vitest";
            import {join, dirname} from "node:path";
            import {setupMain, setupPath} from "../setup";
            const early = vi.hoisted(() => import.meta);
            const parts = import.meta.glob("./parts/*.ts", {eager:true});
            test("metadata", () => {
                expect(early).toBe(import.meta);
                expect(early.main).toBe(true);
                expect(import.meta.env.VITE_MARK).toBe("configured");
                expect(import.meta.filename).toBe(join(import.meta.dirname, "app.test.ts"));
                expect(setupMain).toBe(false);
                expect(setupPath).toBe(join(dirname(import.meta.dirname), "setup.ts"));
                expect(parts["./parts/leaf.ts"].main).toBe(false);
                expect(parts["./parts/leaf.ts"].location()).toBe(join(import.meta.dirname, "parts"));
            });
        """)
        # Only bloodjs exposes standalone Vitest config loading.
        result = self.cli("bloodjs", "--test", "--json", "--config", "vitest.config.ts")
        data = json.loads(result.stdout)
        self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, 1, 0, 0], data)

    def test_setup_importing_entry_before_other_modules(self):
        # The selected entry is already cached and is not the final module.
        self.write("vitest.config.ts", """
            export default { test: { setupFiles: ["./setup.ts"], include: ["app.test.ts"] } }
        """)
        self.write("app.test.ts", """
            import {test, expect} from "vitest";
            test("entry", () => expect(import.meta.main).toBe(true));
        """)
        self.write("setup.ts", """
            import "./app.test";
            import {test, expect} from "vitest";
            test("setup", () => expect(import.meta.main).toBe(false));
        """)
        result = self.cli("bloodjs", "--test", "--json", "--config", "vitest.config.ts")
        data = json.loads(result.stdout)
        self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, 2, 0, 0], data)

    def test_main_only_stdout_bundle(self):
        self.write("dep.mjs", "export const entry = import.meta.main;")
        self.write("flag.mjs", """
            import {entry} from "./dep.mjs";
            console.log(import.meta.main, entry);
        """)
        code = self.cli("bloodpack", "flag.mjs").stdout
        self.assertNotIn("node:", code)
        self.assertNotIn(str(self.root), code)
        self.write("flag-bundle.mjs", code)
        self.write("import-bundle.mjs", 'import "./flag-bundle.mjs";')
        for tool in ("node", "bloodjs"):
            self.assertEqual(self.cli(tool, "flag-bundle.mjs").stdout, "true false\n")
            self.assertEqual(self.cli(tool, "import-bundle.mjs").stdout, "false false\n")

    def compare_resolver(self, source, name="src/resolve.mjs"):
        self.write(name, source)
        expected = self.cli("node", name).stdout
        self.assertTrue(expected)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool, name).stdout, expected)
        return expected

    def test_resolver_defining_base_aliases_and_file_urls(self):
        target = self.write("assets/real #?% ü.bin", "")
        target.write_bytes(b"\xffnot JavaScript")
        module = self.write("lib/helper.mjs", """
            export const original = import.meta.resolve;
            import.meta.url = "file:///elsewhere/decoy.mjs";
            import.meta.filename = "/decoy.mjs";
            export const late = import.meta["resolve"];
            export const link = import.meta.resolve("./link.bin?mode=1#ok");
            import.meta.resolve = () => "changed";
            export const changed = import.meta.resolve("./link.bin");
        """)
        (module.parent / "link.bin").symlink_to(target)
        self.write("src/missing.ts", 'throw new Error("no extension guessing");')
        output = self.compare_resolver("""
            import {original, late, link, changed} from "../lib/helper.mjs";
            const {resolve} = import.meta;
            const other = {url: "file:///wrong.mjs", resolve: original};
            console.log(typeof resolve, resolve.name, resolve.length, resolve === import.meta.resolve,
                        original === late, original === resolve, changed);
            console.log(link, other.resolve("./link.bin?mode=1#ok"));
            console.log(original.call(other, "./missing.js"), resolve.call(null, "./missing.js"));
            console.log(late("./missing.js"), resolve("./missing.js", "file:///wrong.mjs"));
            for (const spec of [".", "..", "./", "./missing.js", "../assets", "../assets/",
                    "./x/../a b ü?mode=hello world#frag ment", "./x%23%3F%25", "./%41?#",
                    "./x%20y?x=%2F", "/no-such-fixture.mjs", "file:///absent%20file.mjs",
                    "https://example.invalid/foo/../ä?q=1", "data:text/plain,abc",
                    new URL("./target.mjs", import.meta.url)]) {
                console.log(resolve(spec));
            }
        """)
        self.assertIn("function resolve 1 true true false changed", output)
        self.assertIn("real%20%23%3F%25%20%C3%BC.bin?mode=1#ok", output)

    def test_builtin_resolution_and_eval(self):
        code = """
            const meta = import.meta;
            const r = meta.resolve;
            meta.url = "overridden";
            console.log(JSON.stringify(Object.keys(meta)), r("./missing.mjs"));
            for (const spec of ["node:test", "node:unknown", "node:fs/promises", "fs",
                    "fs/promises", "assert", "stream/web", "module", "util/types", "worker_threads"]) {
                console.log(r(spec));
            }
        """
        expected = self.cli("node", "--input-type=module", "-e", code).stdout
        self.assertIn("node:stream/web", expected)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, "-e", code).stdout, expected)

    def test_package_maps_missing_paths_and_errors(self):
        self.write("package.json", json.dumps({
            "name": "local-app", "exports": {"./self": "./src/unloaded.js"},
            "imports": {"#internal": "./src/unloaded.js", "#dep": "@unit/lib/n/one"},
        }))
        self.write("src/unloaded.js", 'throw new Error("unexpected execution");')
        pkg = "node_modules/@unit/lib"
        self.write(f"{pkg}/package.json", json.dumps({"exports": {
            ".": {"require": "./bad.js", "import": "./entry.mjs"},
            "./n/*": "./data/*.js", "./private": None, "./invalid": "../outside.mjs",
        }}))
        self.write(f"{pkg}/data/one.js", "this is not valid JS")
        self.write(f"{pkg}/entry.mjs", 'throw new Error("unexpected execution");')
        self.write(f"{pkg}/private", "not exported")
        self.write("node_modules/legacy/package.json", '{"main":"lib/main"}')
        self.write("node_modules/legacy/lib/main.js", "not loaded")
        self.write("node_modules/indexed/index.js", "not loaded")
        self.write("node_modules/bad-config/package.json", "{")
        output = self.compare_resolver("""
            const resolve = import.meta.resolve;
            for (const spec of ["local-app/self", "#internal", "#dep", "@unit/lib",
                    "@unit/lib/n/one", "@unit/lib/n/missing", "legacy", "legacy/lib/main",
                    "legacy/lib/main.js", "indexed", "bad-config", "@unit/lib/invalid",
                    "@unit/lib/private", "@unit/lib/not-exported", "#unknown", "@missing/absent",
                    "./a%2fb", "./a%5Cb", "./bad%zz", "file://elsewhere/file", "@bad", ".invalid"]) {
                try { console.log(spec, resolve(spec)); }
                catch (e) { console.log(spec, e.name, e.code); }
            }
        """)
        self.assertIn("ERR_PACKAGE_PATH_NOT_EXPORTED", output)
        self.assertIn("ERR_INVALID_PACKAGE_TARGET", output)
        self.assertIn("ERR_MODULE_NOT_FOUND", output)

    def test_resolver_node_test_failure_and_repair(self):
        self.write("src/deps/helper.mjs", """
            export const lookup = import.meta.resolve;
            import.meta.url = "file:///wrong.mjs";
        """)
        self.write("src/deps/node_modules/example/ok.mjs", 'throw new Error("must not run");')
        self.write("src/deps/node_modules/example/wrong.mjs", 'throw new Error("must not run");')
        self.write("src/resolve.test.mjs", """
            import test from "node:test";
            import assert from "node:assert/strict";
            import {lookup} from "./deps/helper.mjs";
            test("defining package", () => {
                const expected = new URL("./deps/node_modules/example/ok.mjs", import.meta.url);
                assert.equal(lookup("example"), expected.href, "wrong fixture");
                assert.equal(lookup("path"), "node:path");
            });
        """)
        for target in ("ok", "wrong", "ok"):
            self.write("src/deps/node_modules/example/package.json",
                       json.dumps({"exports": f"./{target}.mjs"}))
            failed = int(target == "wrong")
            node = self.cli("node", "--test", "src/resolve.test.mjs", status=failed)
            if failed:
                self.assertIn("wrong fixture", node.stdout + node.stderr)
            self.report("src/resolve.test.mjs", passed=1 - failed, failed=failed)

    def test_resolver_rejects_unsupported_and_outside_targets(self):
        self.write("node_modules/escape/package.json", '{"exports":"./link.mjs"}')
        outside = self.write("outside.mjs", 'throw new Error("must not run");')
        (self.root / "node_modules/escape/link.mjs").symlink_to(outside)
        for expr, reason in [('("escape")', "Target outside package"),
                             ('("x".repeat(4097))', "specifier limit exceeded"),
                             ("({})", "Unsupported import.meta.resolve argument")]:
            self.write("unsafe.mjs", "try { import.meta.resolve" + expr + "; } catch (e) {}")
            self.assertIn(reason, self.cli("bloodjs", "unsafe.mjs", status=1).stderr)

    def test_unsupported_usage_is_not_emitted_as_an_identifier(self):
        self.write("computed.mjs", 'console.log(import.meta["filename"]);')
        self.cli("bloodpack", "computed.mjs", "-o", "computed-bundle.mjs")
        self.assertEqual(self.cli("node", "computed-bundle.mjs").stdout, self.cli("node", "computed.mjs").stdout)
        for expression in ['import.meta.resolve("./x")', 'import.meta["resolve"]("./x")']:
            self.write("unsupported.mjs", f"console.log({expression});")
            self.assertIn("import.meta.resolve", self.cli("bloodpack", "unsupported.mjs", status=1).stderr)
        self.write("entry.mjs", "console.log(import.meta.main);")
        result = self.cli("bloodpack", "entry.mjs", "--emit", "blood", status=1)
        self.assertIn("import.meta requires JavaScript output", result.stderr)


if __name__ == "__main__":
    unittest.main()
