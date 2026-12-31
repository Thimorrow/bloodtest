"""Vitest configurations that only running them can resolve. JavaScriptCore does it. No Node is used."""

import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class Project(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood-runtime-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.home = Path(tmp.name).resolve() / "home"
        self.root.mkdir()
        self.home.mkdir()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def env(self, **extra):
        return {"PATH": str(self.home), "HOME": str(self.home), "XDG_CACHE_HOME": str(self.home), **extra}

    def run_cli(self, *args, **extra):
        proc = subprocess.run(
            [BIN, "--framework", "vitest", "--json", *args], cwd=self.root, env=self.env(**extra),
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertTrue(proc.stdout, proc)
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "blood", report)
        self.assertEqual(proc.returncode, int(report["failed"] > 0), proc)
        report["stderr"] = proc.stderr
        return report

    def check(self, *args, passed=0, failed=0, skipped=0, **extra):
        report = self.run_cli(*args, **extra)
        counts = (report["passed"], report["failed"], report["skipped"])
        self.assertEqual(counts, (passed, failed, skipped), report)
        return report

    def major(self, version):
        self.write("node_modules/vitest/package.json", json.dumps({"version": f"{version}.0.0"}))

    def doctor(self):
        proc = subprocess.run([BIN, "doctor", "--json"], cwd=self.root, env=self.env(), capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(proc.returncode, 0, proc)
        return json.loads(proc.stdout)["predicted"]

    def values(self, *expected, names="A,B"):
        """A test that compares variables of its environment."""
        self.write("a.test.ts", f"""
            import {{ expect, test }} from "vitest";
            test("env", () => expect({json.dumps(names.split(","))}.map((key) => process.env[key])).toEqual({json.dumps(expected)}
              .map((value) => value ?? undefined)));
        """)


class RuntimeConfig(Project):
    def test_computed_project_configuration(self):
        self.write("package.json", '{"type": "module", "version": "1.2.3"}')
        self.write("scripts/timeout.ts", 'import { availableParallelism } from "node:os"; export const slow = (ms: number): number => ms * Math.max(1, Math.min(2, availableParallelism()));')
        self.write("scripts/files.mjs", """
            import { readdirSync } from "node:fs";
            export const skipped = new Set(["tests/unit/slow.test.ts"]);
            export const unitFiles = (root) => readdirSync(root + "tests/unit").map((name) => "tests/unit/" + name).sort();
        """)
        self.write("src/alpha.ts", 'export const alpha = "A";')
        self.write("setup.ts", "(globalThis as any).ready = true;")
        for name, title in (("unit/a", "unit"), ("integration/b", "integration")):
            self.write(f"tests/{name}.test.ts", f"""
                import {{ expect, test }} from "vitest";
                import {{ alpha }} from "@acme/alpha";
                test("{title}", () => expect([alpha, process.env.VERSION, (globalThis as any).ready]).toEqual(["A", "1.2.3", true]));
            """)
        self.write("tests/unit/slow.test.ts", 'throw Error("must not be selected")')
        self.write("vitest.config.ts", """
            import { existsSync, readFileSync } from "node:fs";
            import { defineConfig } from "vitest/config";
            import { BaseSequencer } from "vitest/node";
            import { skipped, unitFiles } from "./scripts/files.mjs";
            import { slow } from "./scripts/timeout.ts";
            const suite = process.env.SUITE ?? "all";
            const root = new URL(".", import.meta.url).pathname;
            const pkg = JSON.parse(readFileSync(new URL("package.json", import.meta.url), "utf8"));
            class Reporter { onFinished() {} }
            class Sequencer extends BaseSequencer { async sort(files: unknown[]) { return [...files].reverse(); } }
            const include: string[] = [];
            for (const file of unitFiles(root)) if (!skipped.has(file)) include.push(file);
            export default defineConfig({
              resolve: { alias: ["alpha"].map((name) => ({ find: new RegExp(`^@acme/${name}$`), replacement: `${root}src/${name}.ts` })) },
              test: {
                ...(existsSync(root + "setup.ts") ? { setupFiles: ["./setup.ts"] } : {}),
                testTimeout: slow(5000), env: { VERSION: pkg.version },
                reporters: ["default", new Reporter()], sequence: { sequencer: Sequencer },
                ...(suite === "unit" ? { include } : { projects: [
                  { extends: true, test: { name: "unit", include } },
                  { extends: true, test: { name: "integration", include: ["tests/integration/**/*.test.ts"] } },
                ] }),
              },
            });
        """)
        report = self.check(passed=2)
        for name in ("test.reporters", "test.sequence.sequencer"):
            self.assertIn(name, report["stderr"])
        self.check(passed=1, SUITE="unit")
        self.write("src/alpha.ts", 'export const alpha = "broken";')
        self.assertIn("[unit]", " ".join(self.check(failed=2)["errors"]))

    def test_machine_facts_and_guarded_scripts(self):
        self.write("script.mjs", """
            export const value = 1;
            if (import.meta.main) throw Error("must only run as a script");
        """)
        self.write("setup.ts", 'import { value } from "./script.mjs"; export default ({ provide }) => provide("value", value);')
        self.write("vitest.config.ts", """
            import { loadavg } from "node:os";
            const busy = loadavg().every((load) => load >= 0);
            export default { test: { globalSetup: "./setup.ts", ...(busy ? { env: { BUSY: "yes" } } : {}) } };
        """)
        self.write("a.test.ts", """
            import { expect, inject, test } from "vitest";
            import { value } from "./script.mjs";
            test("values", () => expect([process.env.BUSY, inject("value"), value, import.meta.main]).toEqual(["yes", 1, 1, false]));
        """)
        self.check(passed=1)

    def test_forms_of_an_export(self):
        self.values("test", "2")
        self.write("extra.mjs", 'export const env = (mode) => ({ A: mode, B: "2" });')
        self.write("data.json", '{"b": "2"}')
        for source in (
            'export default Promise.resolve({ test: { env: { A: "test", B: "2" } } });',
            'export default async ({ mode, command }) => { const { env } = await import("./extra.mjs"); return { test: { env: command === "serve" ? env(mode) : {} } }; };',
            'const { default: data } = await import("./data.json"); const A = await Promise.resolve("test"); export default { test: { env: { A, B: data.b } } };',
            'const c = { test: { env: {} } }; c.test.env.A = "test"; for (const n of [2]) c.test.env.B = String(n); export default c;',
        ):
            with self.subTest(source):
                self.write("vitest.config.mts", source)
                self.check(passed=1)
        (self.root / "vitest.config.mts").unlink()
        self.write("vitest.config.cjs", 'const c = { test: { env: { A: "test" } } }; c.test.env.B = require("./data.json").b; module.exports = c;')
        self.check(passed=1)

    def test_merged_configurations(self):
        self.write("vite.config.ts", """
            import { defineConfig } from "vite";
            const exclude = []; exclude.push("old/**");
            export default defineConfig(({ mode }) => ({ resolve: { alias: { "@": import.meta.dirname + "/src" } }, test: { exclude, env: { A: mode } } }));
        """)
        self.write("vitest.config.ts", """
            import { configDefaults, defineConfig, mergeConfig } from "vitest/config";
            import base from "./vite.config";
            export default defineConfig((env) => mergeConfig(base(env), { test: { exclude: [...configDefaults.exclude, "skip/**"], env: { B: [1, 2].join("") } } }));
        """)
        for name in ("old", "skip", "node_modules/x"):
            self.write(f"{name}/x.test.ts", 'throw Error("excluded")')
        self.write("src/m.ts", "export const m = 1;")
        self.write("a.test.ts", 'import { m } from "@/m"; import { expect, test } from "vitest"; test("m", () => expect([m, process.env.A, process.env.B]).toEqual([1, "test", "12"]));')
        self.check(passed=1)

    def test_process_environment(self):
        self.values("set", "default")
        self.write("vitest.config.ts", 'process.env.A = "set"; process.env.B ??= "default"; export default {};')
        self.check(passed=1)
        # An installed package runs as well, and can read the project's files.
        self.write("node_modules/dotenv/index.js", """
            const fs = require("fs");
            for (const line of fs.readFileSync(".env", "utf8").trim().split("\\n")) { const [k, v] = line.split("="); process.env[k] ??= v; }
        """)
        self.write(".env", "A=set\nB=default\n")
        self.write("vitest.config.ts", 'import "dotenv"; export default {};')
        self.check(passed=1)

    def test_whole_environments_leave_out_the_host(self):
        self.write("a.test.ts", 'import { test } from "vitest"; test("a", () => console.log(["A", "B", "SECRET", "CHOSEN"].map((key) => process.env[key]).join()));')
        self.write(".env", "A=file\nB=${A}!\n")
        for source, expected in (
            ('import { loadEnv } from "vite"; export default ({ mode }) => ({ test: { env: loadEnv(mode, process.cwd(), "") } });', "file,file!,,"),
            ('import { loadEnv } from "vite"; Object.assign(process.env, loadEnv("test", process.cwd(), "")); export default {};', "file,file!,,"),
            ('export default { test: { env: { ...process.env, A: "own", CHOSEN: process.env.CHOSEN } } };', "own,,,chosen"),
        ):
            with self.subTest(source):
                self.write("vitest.config.ts", source)
                report = self.check(passed=1, SECRET="hidden", CHOSEN="chosen")
                self.assertTrue(report["logs"][0].endswith(" > " + expected), report)
        self.assertIn("test.env as a whole", report["stderr"])

    def test_workspaces(self):
        self.write("vitest.config.ts", 'const projects = []; projects.push("packages/*", async ({ mode }) => ({ test: { name: "inline", include: ["own/*.ts"], env: { A: mode } } })); export default { test: { projects } };')
        self.write("packages/a/vitest.config.ts", 'const names = ["x"]; names.push("y"); export default { test: { env: { A: names.join("") } } };')
        self.write("packages/b/package.json", '{"name": "b"}')
        for path, value in (("packages/a/a.test.ts", '"xy"'), ("packages/b/b.test.ts", "undefined"), ("own/c.ts", '"test"')):
            self.write(path, f'import {{ expect, test }} from "vitest"; test("a", () => expect(process.env.A).toBe({value}));')
        self.check(passed=3)

    def test_plugins_keep_their_rules(self):
        self.write("i.icon.ts", "export default 1;")
        self.write("a.test.ts", 'import { expect, test } from "vitest"; import icon from "./i.icon"; test("icon", () => expect(icon).toBe("stub"));')
        plugin = 'transform(code, id) { if (id.endsWith(".icon.ts")) return { code: "export default \'stub\'", map: null }; }'
        self.write("vitest.config.ts", 'import react from "@vitejs/plugin-react"; const plugins = [react({ include: /x$/ }), false]; plugins.push([{ name: "icon", %s }]); export default { plugins };' % plugin)
        self.check(passed=1)
        # A hook that needs its surroundings must never see a wrong value.
        self.write("vitest.config.ts", 'const plugins = [], word = "stub"; plugins.push({ name: "icon", transform(code, id) { return id.endsWith(".icon.ts") ? "export default " + JSON.stringify(word) : null; } }); export default { plugins };')
        self.assertIn("`word`", self.check(failed=1)["errors"][0])
        self.write("node_modules/other/index.js", "module.exports = () => ({ name: 'other', buildStart() {} });")
        for source, message in (
            ('import other from "other"; export default { plugins: [other()] };', "other.buildStart"),
            ('import react from "@vitejs/plugin-react"; export default { plugins: [react({ babel: { plugins: ["x"] } })] };', "options of the plugin"),
        ):
            self.write("vitest.config.ts", source)
            self.assertIn(message, self.check(failed=1)["errors"][0])

    def test_failures_name_the_reason(self):
        self.write("a.test.ts", 'console.log("test ran")')
        for source, message in (
            ('if (!process.env.TOKEN) throw new Error("TOKEN is required"); export default {};', "Error: TOKEN is required"),
            ('import v8 from "node:nothing"; v8.start(); export default {};', "node:nothing.start is unsupported"),
            ('import { createServer } from "vite"; await createServer(); export default {};', "vite.createServer is unsupported"),
            ("const c = {}; c.test = { css: true }; export default c;", "test.css is unsupported"),
            ("await new Promise(() => {}); export default {};", "did not settle"),
            ("const c = {}; c.x = 1; export const test = c;", "no default export"),
        ):
            with self.subTest(source):
                self.write("vitest.config.ts", source)
                report = self.check(failed=1)
                self.assertEqual((report["files"], report["logs"]), (0, []), report)
                self.assertIn(message, report["errors"][0])

    def test_output_stays_readable(self):
        self.values("1", None)
        self.write("vitest.config.ts", 'console.log("from the configuration"); export default { test: { env: { A: "1" } } };')
        report = self.check(passed=1)
        self.assertIn("from the configuration", report["stderr"])

    def test_doctor_agrees_with_the_run(self):
        self.write("package.json", '{"scripts": {"test": "vitest run"}}')
        self.values("1", None)
        self.write("vitest.config.ts", 'const test = { globals: true }; test.env = { A: "1" }; export default { test };')
        self.check(passed=1)
        predicted = self.doctor()
        self.assertEqual(predicted["native"][0]["status"], "supported", predicted)
        self.assertLessEqual({"test.globals", "test.env"}, {o.get("option") for o in predicted["supported_options"]})
        self.write("vitest.config.ts", 'const test = { globals: true }; test.css = true; export default { test };')
        self.check(failed=1)
        predicted = self.doctor()
        self.assertEqual(predicted["native"][0]["status"], "incompatible", predicted)
        self.assertIn("test.css", {o.get("option") for o in predicted["incompatible"]})

    def test_sessions_run_it_once_per_edit(self):
        self.values("1", None)
        self.write("value.json", '{"a": "1"}')
        self.write("vitest.config.ts", 'import { readFileSync } from "node:fs"; console.log("evaluated"); const { a } = JSON.parse(readFileSync("value.json", "utf8")); export default { test: { env: { A: a } } };')
        proc = subprocess.Popen([BIN, "--framework", "vitest", "--json", "--stdin"], cwd=self.root, env=self.env(),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(proc.kill)

        def batch():
            proc.stdin.write("\n")
            proc.stdin.flush()
            report = json.loads(proc.stdout.readline())
            return report["passed"], report["failed"]

        self.assertEqual([batch(), batch()], [(1, 0)] * 2)
        time.sleep(0.05)
        self.write("value.json", '{"a": "22"}')
        self.assertEqual(batch(), (0, 1))
        self.write("value.json", '{"a": "1"}')
        self.assertEqual(batch(), (1, 0))
        # A failure lasts until the next edit as well.
        self.write("value.json", "{")
        self.assertEqual([batch(), batch()], [(0, 1)] * 2)
        self.write("value.json", '{"a": "1"}')
        self.assertEqual(batch(), (1, 0))
        _, stderr = proc.communicate(timeout=20)
        self.assertEqual(stderr.count("evaluated"), 5, stderr)


class Options(Project):
    def test_retry(self):
        self.write("a.test.ts", """
            import { afterEach, beforeEach, expect, test, vi } from "vitest";
            const log: string[] = []; const spy = vi.fn(); let runs = 0;
            beforeEach(() => { log.push("before"); return () => { log.push("cleanup"); }; });
            afterEach(() => { log.push("after"); });
            test("flaky", ({ onTestFailed }) => { onTestFailed(() => { log.push("failed"); }); spy(); expect(spy).toHaveBeenCalledTimes(1); expect(++runs).toBe(2); });
            test("order", () => expect(log).toEqual(["before", "after", "cleanup", "failed", "before", "after", "cleanup", "before"]));
        """)
        for retry in ("1", "{ count: 1, delay: 5 }"):
            self.write("vitest.config.ts", f"export default {{ test: {{ retry: {retry} }} }}")
            self.check(passed=2)
        self.write("vitest.config.ts", "export default {}")
        self.assertIn("expected 1 toBe 2", self.check(failed=2)["errors"][0])
        # Every attempt can use up its retries. The snapshot is the same each time.
        self.write("a.test.ts", 'import { expect, test } from "vitest"; let runs = 0; test("snap", () => { expect(1).toMatchSnapshot(); expect(++runs).toBe(3); }); test("bad", () => { throw Error("always"); });')
        self.write("__snapshots__/a.test.ts.snap", "// Vitest Snapshot v1, https://vitest.dev/guide/snapshot.html\n\nexports[`snap 1`] = `1`;\n")
        self.write("vitest.config.ts", "export default { test: { retry: 2 } }")
        report = self.check(passed=1, failed=1)
        self.assertEqual(len(report["errors"]), 1, report)

    def test_mocks_are_cleared_by_default_since_vitest_5(self):
        self.write("a.test.ts", """
            import { expect, test, vi } from "vitest";
            const spy = vi.fn(() => 7);
            test("first", () => { spy(); expect(spy).toHaveBeenCalledTimes(1); });
            test("second", () => { expect(spy).toHaveBeenCalledTimes(0); expect(spy()).toBe(7); });
        """)
        self.write("vitest.config.ts", "export default {}")
        self.major(4)
        self.check(passed=1, failed=1)
        self.major(5)
        self.check(passed=2)
        self.write("vitest.config.ts", "export default { test: { clearMocks: false } }")
        self.check(passed=1, failed=1)

    def test_no_test_files(self):
        self.write("vitest.config.ts", "export default { test: { passWithNoTests: true } }")
        report = self.check()
        self.assertEqual(report["files"], 0)
        self.assertEqual(self.run_cli("src")["failed"], 1)
        self.write("vitest.config.ts", "export default { test: { passWithNoTests: false } }")
        self.check(failed=1)

    def test_order_and_node_flags(self):
        self.write("a.test.ts", 'import { test } from "vitest"; test("a", () => {});')
        self.write("vitest.config.ts", 'export default { test: { sequence: { shuffle: { files: true } }, execArgv: ["--max-old-space-size=4096"] } }')
        report = self.check(passed=1)
        for name in ("test.sequence.shuffle", "test.execArgv"):
            self.assertIn(name, report["stderr"])


if __name__ == "__main__":
    unittest.main()
