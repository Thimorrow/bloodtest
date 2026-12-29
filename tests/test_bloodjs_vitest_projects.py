"""Static test.projects, define, coverage and glob settings in BloodJS."""
import json
import os
import subprocess
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BLOODTEST = Path(os.environ.get("BLOODTEST_BIN") or ROOT / "bloodtest")
BLOODJS = Path(os.environ.get("BLOODJS_BIN") or ROOT / "bloodjs")
OK = 'import { test } from "vitest"; test("ok", () => {});'
BAD = 'throw new Error("must not run");'


class BloodjsVitestProjects(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def config(self, body, head=""):
        self.write("vitest.config.ts", f"{head}export default {body}")

    def run_bt(self, *args, status=0, command=None):
        command = command or [str(BLOODTEST), "--blood", "--json", "--test-ids", "--config", "vitest.config.ts"]
        proc = subprocess.run([*command, *args], cwd=self.root, env={**os.environ, "PATH": "", "HOME": str(self.root)},
                              check=False, text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs", data)
        return data

    def rows(self, data):
        return Counter((str(Path(t["file"]).relative_to(self.root)), t.get("project", ""), *t["titles"], t["status"]) for t in data["tests"])

    def files(self, *args):
        return sorted(str(Path(t["file"]).relative_to(self.root)) for t in self.run_bt(*args)["tests"])

    def rejects(self, body, message, head=""):
        self.config(body, head)
        data = self.run_bt(status=1)
        self.assertEqual((data["passed"], data["failed"], data["tests"]), (0, 1, []), data)
        self.assertIn(message, data["errors"][0])

    def test_projects_run_each_file_with_their_own_defines(self):
        config = """{ test: {
            setupFiles: ['./setup.ts'], include: ['test/**/*.ts'], exclude: ['test/help.ts', 'test/**/.hidden.ts'],
            projects: [
              { extends: true, test: { name: 'async' }, define: { 'global.SYNC': false } },
              { extends: true, test: { name: 'sync', exclude: ['test/only.ts'] }, define: { 'global.SYNC': true } },
            ] }, define: { 'global.SYNC': 0, 'globalThis.LABEL': '"text"' } }"""
        self.config(config)
        self.write("setup.ts", "globalThis.fromSetup = global.SYNC;")
        self.write("test/help.ts", BAD)
        self.write("test/a/.hidden.ts", BAD)
        self.write("mode.ts", "export const sync = global.SYNC;")
        self.write("test/a/deep.ts", """
            import { expect, test } from "vitest";
            import { sync } from "../../mode";
            import { global as other } from "./names.mjs";
            test("mode", () => {
              expect([typeof sync, sync, globalThis.fromSetup, global.LABEL, globalThis.LABEL]).toEqual(
                ["boolean", global.SYNC, sync, "text", "text"]);
              expect("SYNC" in globalThis).toBe(true);
              expect(((global) => global.SYNC)({ SYNC: 42 })).toBe(42);
              { const global = { SYNC: 43 }; expect(global.SYNC).toBe(43); }
              expect(other.SYNC).toBe(44);
            });
            test("only sync", () => expect(global.SYNC).toBe(true));
            test("write", () => {
              global.SYNC = 7;
              expect(Object.getOwnPropertyDescriptor(globalThis, "SYNC").value).toBe(7);
            });
        """)
        self.write("test/a/names.mjs", "export const global = { SYNC: 44 };")
        self.write("test/only.ts", OK)
        data = self.run_bt(status=1)
        self.assertEqual(self.rows(data), Counter({
            ("test/a/deep.ts", "async", "mode", "passed"): 1, ("test/a/deep.ts", "async", "write", "passed"): 1,
            ("test/a/deep.ts", "async", "only sync", "failed"): 1, ("test/only.ts", "async", "ok", "passed"): 1,
            ("test/a/deep.ts", "sync", "mode", "passed"): 1, ("test/a/deep.ts", "sync", "write", "passed"): 1,
            ("test/a/deep.ts", "sync", "only sync", "passed"): 1,
        }))
        self.assertEqual((data["files"], len(data["errors"])), (3, 1))
        self.assertTrue(data["errors"][0].startswith("[async] "), data)
        # Paths narrow every project, and never add a file to one.
        self.assertEqual(self.files("test/only.ts"), ["test/only.ts"])
        self.assertGreater(self.run_bt("test/help.ts", status=1)["failed"], 0)

    def test_repeated_runs_follow_the_configuration(self):
        config = """{ test: { projects: [ { test: { name: 'a' }, define: { 'global.N': 1 } },
            { test: { name: 'b' }, define: { 'global.N': 1 } } ] } }"""
        self.config(config)
        self.write("n.test.ts", 'import { expect, test } from "vitest"; test("n", () => expect(global.N).toBe(1));')
        proc = subprocess.Popen([str(BLOODTEST), "--blood", "--json", "--config", "vitest.config.ts", "--stdin"], cwd=self.root,
                                env={"PATH": "", "HOME": str(self.root)}, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        for text, passed in [(config, 2), (config.replace("N': 1 } } ]", "N': 2 } } ]"), 1), (config, 2)]:
            self.config(text)
            proc.stdin.write("\n")
            proc.stdin.flush()
            data = json.loads(proc.stdout.readline())
            self.assertEqual((data["passed"], data["failed"]), (passed, 2 - passed), data)
            self.assertEqual([e[:4] for e in data["errors"]], ["[b] "] * (2 - passed))
        proc.stdin.close()
        self.assertEqual(proc.wait(10), 0)

    def test_negative_numbers(self):
        self.config("""{ define: { 'global.ROOT': -1, 'global.TEXT': '-1' }, test: {
            coverage: { thresholds: { lines: -10 } },
            projects: [
              { extends: true, test: { name: 'number' }, define: { 'global.N': -1.5 } },
              { extends: true, test: { name: 'string' }, define: { 'global.N': '-1.5', 'global.ROOT': '-0' } },
              { extends: true, test: { name: 'other' }, define: { 'global.N': '"-1.5"' } },
            ] } }""")
        self.write("n.test.ts", """
            import { expect, test } from "vitest";
            test("n", () => expect(global.N).toBe(-1.5));
            test("text", () => expect(global.TEXT).toBe(-1));
            test("root", () => expect(global.ROOT).toBe(-1));
        """)
        data = self.run_bt(status=1)
        failed = {(row[1], row[2]) for row in self.rows(data) if row[-1] == "failed"}
        self.assertEqual((data["passed"], failed), (7, {("string", "root"), ("other", "n")}), data)
        for value in ("-", "-'1'", "- -1", "'--1'", "'-'", "-true", "'-1 2'", "'1 -2'"):
            for body in ("{ define: { 'global.N': %s } }", "{ test: { projects: [{ define: { 'global.N': %s } }] } }"):
                with self.subTest(value=value, body=body):
                    self.config(body % value)
                    self.assertEqual(self.run_bt(status=1)["passed"], 0)

    def test_inheritance_without_extends_follows_the_installed_version(self):
        self.config("""{ test: { globals: true, include: ['nothing'], projects: [
            { test: { globals: true, include: ['a.ts'] } }, { test: { name: 'b', include: ['b.ts'] } },
            { extends: true, test: { name: 'c', globals: false, include: ['c.ts'] } },
            { extends: false, test: { name: 'd', include: ['d.ts'] } } ] } }""")
        for name in "abcd":
            self.write(f"{name}.ts", f"test('{name}', () => {{}})")
        for version, passing in [("4.1.0", "a"), ("5.0.0", "ab"), (None, "ab")]:
            with self.subTest(version=version):
                if version:
                    self.write("node_modules/vitest/package.json", json.dumps({"version": version}))
                else:
                    (self.root / "node_modules/vitest/package.json").unlink()
                data = self.run_bt(status=1)
                self.assertEqual(self.rows(data), Counter({(f"{n}.ts", "0" if n == "a" else n, n, "passed"): 1 for n in passing}))
                failing = [n for n in "bcd" if n not in passing]
                self.assertEqual(len(data["errors"]), len(failing), data)
                for name, error in zip(failing, data["errors"]):
                    self.assertTrue(error.startswith(f"[{name}] ") and "Undefined name 'test'" in error, data)

    def test_independent_projects_keep_the_root_env(self):
        self.write("n.test.ts", """
            import { expect, test } from "vitest";
            test("env", () => expect([import.meta.env.VITE_ROOT, import.meta.env.VITE_MODE]).toEqual(["root", "own"]));
        """)
        for version, extends in [("4.1.0", ""), ("4.1.0", "extends: false,"), ("5.0.0", "extends: false,"), ("5.0.0", "extends: true,")]:
            with self.subTest(version=version, extends=extends):
                self.write("node_modules/vitest/package.json", json.dumps({"version": version}))
                self.config("""{ test: { env: { VITE_ROOT: 'root', VITE_MODE: 'root' }, projects: [
                    { %s test: { name: 'own', env: { VITE_MODE: 'own' } } },
                    { %s test: { name: 'control' } } ] } }""" % (extends, extends))
                self.assertEqual(self.rows(self.run_bt(status=1)), Counter({
                    ("n.test.ts", "own", "env", "passed"): 1, ("n.test.ts", "control", "env", "failed"): 1}))

    def test_related_uses_the_graph_of_each_project(self):
        self.config("""{ test: { projects: [
            { test: { name: 'direct', include: ['direct.test.ts', 'other.test.ts'] } },
            { test: { name: 'setup', include: ['setup.test.ts'], setupFiles: ['./setup.ts'] } },
            { test: { name: 'alias', include: ['alias.test.ts'] }, resolve: { alias: { '@lib': '%s' } } },
        ] } }""" % (self.root / "lib"))
        self.write("shared.ts", "export const n = 1;")
        self.write("setup.ts", 'import { n } from "./shared"; globalThis.fromSetup = n;')
        self.write("lib/index.ts", 'export { n } from "../shared";')
        self.write("lib/only.ts", "export const only = 1;")
        self.write("parts/a.ts", "export const a = 1;")
        self.write("direct.test.ts", 'import { expect, test } from "vitest"; import { n } from "./shared"; test("n", () => expect(n).toBe(1));')
        self.write("setup.test.ts", 'import { expect, test } from "vitest"; test("n", () => expect(globalThis.fromSetup).toBe(1));')
        self.write("alias.test.ts", """
            import { expect, test } from "vitest";
            import { n } from "@lib/index";
            import { only } from "@lib/only";
            test("n", () => expect(n).toBe(only));
        """)
        self.write("other.test.ts", """
            import { expect, test } from "vitest";
            const parts = import.meta.glob("./parts/*.ts", { eager: true });
            test("glob", () => expect(typeof parts).toBe("object"));
        """)
        data = self.run_bt("--related", "shared.ts", "--why")
        self.assertEqual({(row[0], row[1]) for row in self.rows(data)},
                         {("direct.test.ts", "direct"), ("setup.test.ts", "setup"), ("alias.test.ts", "alias")}, data)
        self.assertEqual((data["files"], data["unchanged_files"]), (3, 1), data)
        reasons = {r["project"]: (r["kind"], [str(Path(p).relative_to(self.root)) for p in r["chain"]])
                   for r in data["selection_reasons"]}
        self.assertEqual(reasons, {
            "direct": ("import", ["direct.test.ts", "shared.ts"]),
            "setup": ("setup", ["setup.test.ts", "setup.ts", "shared.ts"]),
            "alias": ("import", ["alias.test.ts", "lib/index.ts", "shared.ts"]),
        })
        for path, expected in [("setup.ts", ["setup.test.ts"]), ("lib/only.ts", ["alias.test.ts"]), ("parts/a.ts", ["other.test.ts"])]:
            with self.subTest(path=path):
                self.assertEqual(self.files("--related", path), expected)
        (self.root / "parts/a.ts").unlink()
        self.assertEqual(self.files("--related", "parts/a.ts"), ["other.test.ts"])

    def test_related_uses_the_root_configuration(self):
        self.config("{ test: { setupFiles: ['./setup.ts'] }, resolve: { alias: { '@lib': '%s' } } }" % (self.root / "lib"))
        self.write("setup.ts", "globalThis.ready = true;")
        self.write("lib/n.ts", "export const n = 1;")
        self.write("lib/data.json", "{}")
        self.write("lib/script.cjs", "module.exports = require('./data.json');")
        self.write("a.test.ts", 'import { expect, test } from "vitest"; import { n } from "@lib/n"; test("n", () => expect(n).toBe(1));')
        self.write("b.test.ts", 'import { test } from "vitest"; import data from "./lib/script.cjs"; test("b", () => { data; });')
        for path, expected in [("lib/n.ts", ["a.test.ts"]), ("lib/data.json", ["b.test.ts"]), ("setup.ts", ["a.test.ts", "b.test.ts"])]:
            with self.subTest(path=path):
                self.assertEqual(self.files("--related", path), expected)

    def test_rejects_unsupported_projects_and_defines(self):
        self.write("a.test.ts", BAD)
        for projects, message in [
            ("[]", "test.projects is empty"),
            ("['packages/*']", "Expected '{'"),
            ("[{ extends: './base.ts' }]", "boolean extends"),
            ("[{ test: { name: 'x' } }, { test: { name: 'x' } }]", "Duplicate project name 'x'"),
            ("[{ test: { projects: [{}] } }]", "'projects'"),
            ("[{ test: { environment: 'jsdom' } }]", "node environment"),
            ("[{ plugins: [] }]", "'plugins'"),
            ("[{ test: { include: ['[a-z].ts'] } }]", "glob"),
        ]:
            with self.subTest(projects=projects):
                self.rejects(f"{{ test: {{ projects: {projects} }} }}", message)
        for key, value in [("global.", "1"), ("global.a.b", "1"), ("global.bad-key", "1"), ("globalThis.__proto__", "1"),
                           ("FLAG", "1"), ("process.env.NODE_ENV", "'\"x\"'"), ("global.FLAG", "'window.flag'"), ("global.FLAG", "{}")]:
            with self.subTest(key=key, value=value):
                self.rejects(f"{{ define: {{ '{key}': {value} }} }}", "define")
        self.config("{ test: { projects: [{}] } }")
        data = self.run_bt(status=1, command=[str(BLOODJS), "--test", "--json", "--config", "vitest.config.ts"])
        self.assertIn("requires bloodtest --blood", data["errors"][0])

    def test_coverage_is_only_accepted_while_it_is_off(self):
        self.write("a.test.ts", OK)
        for coverage in ("{ provider: 'v8', reporter: ['text', ['lcov', { file: 'x' }]], thresholds: { lines: 90 } }", "{ enabled: false }"):
            self.config(f"{{ test: {{ coverage: {coverage} }} }}")
            self.assertEqual(self.files(), ["a.test.ts"])
        for coverage, message in [("{ enabled: true }", "coverage.enabled"), ("{ unknown: 1 }", "'unknown'"),
                                  ("{ exclude: call() }", "static configuration data")]:
            with self.subTest(coverage=coverage):
                self.rejects(f"{{ test: {{ coverage: {coverage} }} }}", message)

    def test_hybrid_keeps_newly_readable_projects_on_jsc(self):
        self.write("a.test.js", OK)
        head = "import { configDefaults, defineConfig } from 'vitest/config'\n"
        for body, engine in [("{ test: { exclude: ['**/x/**'] } }", "bloodjs"), ("{ test: { coverage: {} } }", "jsc"),
                             ("{ define: { 'global.N': 1 } }", "jsc"), ("{ test: { include: ['*.test.[jt]s'] } }", "jsc"),
                             ("defineConfig({ test: { exclude: [...configDefaults.exclude] } })", "jsc")]:
            with self.subTest(body=body):
                self.config(body, head if "configDefaults" in body else "")
                proc = subprocess.run([str(BLOODTEST), "--hybrid", "--json", "--config", "vitest.config.ts"], cwd=self.root,
                                      env={"PATH": "", "HOME": str(self.root)}, text=True, capture_output=True, timeout=15)
                data = json.loads(proc.stdout)
                self.assertEqual((data["passed"], data["failed"], list(data)[1]), (1, 0, f"{engine}_files"), data)

    def test_globs(self):
        for name in ("a.js", "b.tsx", "c.jsx", "d.css", "deep/er/e.ts", "skip/f.ts", ".dot/g.ts"):
            self.write(f"pkg/__tests__/{name}", OK if name != "d.css" else "")
        self.write("pkg/other/h.ts", BAD)
        every = [".dot/g.ts", "a.js", "b.tsx", "c.jsx", "deep/er/e.ts", "skip/f.ts"]
        for include, exclude, expected in [
            ("**/__tests__/**/*.[jt]s?(x)", "none", every),
            ("**/__tests__/**/*.[jt]s?(x)", "pkg/__tests__/skip", every[:-1]),
            ("**/__tests__/**/*.[jt]s?(x)", "pkg/**/skip/**", every[:-1]),
            ("pkg/*/*.?(t|j)sx", "**/b.*", ["c.jsx"]),
            ("p*g/**/er/*", "none", ["deep/er/e.ts"]),
            ("**/__tests__/*a*.*s", "none", ["a.js"]),
        ]:
            with self.subTest(include=include, exclude=exclude):
                self.config(f"{{ test: {{ include: ['{include}'], exclude: ['{exclude}'] }} }}")
                self.assertEqual(self.files(), [f"pkg/__tests__/{name}" for name in expected])
        for include in ("[a-z].ts", "[!a].ts", "?.ts", "+(a|b).ts", "?(a.ts", "../*.ts", "/*.ts"):
            with self.subTest(include=include):
                self.rejects(f"{{ test: {{ include: ['{include}'] }} }}", "glob")

    def test_config_defaults_follow_the_installed_version(self):
        for name in ("a.test.ts", "dist/b.test.ts", "own/c.test.ts"):
            self.write(name, OK)
        head = "import { configDefaults, defineConfig } from 'vitest/config'\n"
        body = """defineConfig({ test: { exclude: [...configDefaults.exclude, 'own/**'],
            coverage: { exclude: [...configDefaults.coverage.exclude, 'x'] } } })"""
        for version, extra in [(None, ["dist/b.test.ts"]), ("4.0.1", ["dist/b.test.ts"]), ("3.2.4", [])]:
            with self.subTest(version=version):
                if version:
                    self.write("node_modules/vitest/package.json", json.dumps({"version": version}))
                self.config(body, head)
                self.assertEqual(self.files(), ["a.test.ts", *extra])
                self.config("{}")
                self.assertEqual(self.files(), ["a.test.ts", *extra, "own/c.test.ts"])
        self.rejects("{ test: { exclude: [...configDefaults.exclude] } }", "configDefaults")
        self.rejects("defineConfig({ test: { exclude: [...configDefaults.name] } })", "configDefaults.name", head)


if __name__ == "__main__":
    unittest.main()
