"""Computed imports of CommonJS files, require.resolve paths and open deferreds."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "package.json": '{"name":"app","devDependencies":{"jest":"29"},"jest":{}}',
    "node_modules/ident/package.json": '{"name":"ident","main":"index.js"}',
    "node_modules/ident/index.js": "function identity(v) { return v; }\nmodule.exports = identity;",
    "nested/node_modules/deep/index.js": "exports.deep = 1;",
    "src/plain.js": "globalThis.runs = (globalThis.runs || 0) + 1; var let_ = 010; exports.a = let_;",
}


class JestDynamicCommonJS(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for name, text in FILES.items():
            self.write(name, text)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run_tests(self, source, passed, failed=0):
        self.write("src/a.test.js", source)
        proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json"], cwd=self.root,
                              env={"PATH": "", "HOME": str(self.root)}, text=True,
                              capture_output=True, timeout=30, check=False)
        report = json.loads(proc.stdout.splitlines()[-1])
        self.assertEqual((report["passed"], report["failed"], proc.returncode), (passed, failed, int(failed > 0)), proc)
        return report

    def test_computed_import_of_unlinked_commonjs(self):
        self.run_tests("""
            test("package", async () => {
                const path = require.resolve("ident", {paths: [process.cwd()]});
                const loaded = await import(path);
                expect(loaded.default(3)).toBe(3);
                expect(loaded.default).toBe(require(path));
            });
            test("sloppy file runs once", async () => {
                const path = require.resolve("./plain");
                expect((await import(path)).a).toBe(8);
                expect(require(path)).toBe((await import(path)).default);
                expect(globalThis.runs).toBe(1);
            });
        """, 2)

    def test_literal_import_from_a_test_that_requires(self):
        self.write("src/esm.mjs", "export const b = 9;")
        self.write("src/mocked.js", "exports.real = true;")
        self.run_tests("""
            const plain = require("./plain");
            jest.mock("./mocked", () => ({real: false}));
            const load = () => import("./plain.js");
            test("commonjs", async () => {
                expect((await import("./plain.js")).default).toBe(plain);
                expect((await load()).a).toBe(8);
                expect((await import("ident")).default(3)).toBe(3);
                expect(globalThis.runs).toBe(1);
            });
            test("es module", async () => { expect((await import("./esm.mjs")).b).toBe(9); });
            test("mock", async () => { expect((await import("./mocked")).real).toBe(false); });
            test("missing", async () => { await expect(import("./absent.js")).rejects.toThrow("Cannot find module"); });
        """, 4)

    def test_scripts_import_commonjs_by_path(self):
        self.write("main.mjs", 'const m = await import(process.cwd() + "/src/plain.js"); console.log(m.a, m.default.a);')
        proc = subprocess.run([ROOT / "bloodjs", "main.mjs"], cwd=self.root, env={"PATH": ""},
                              text=True, capture_output=True, timeout=30, check=False)
        self.assertEqual((proc.returncode, proc.stdout), (0, "8 8\n"), proc)

    def test_resolve_paths(self):
        self.run_tests("""
            const path = require("path"), root = process.cwd();
            test("searches the given folders in order", () => {
                expect(require.resolve("./package.json", {paths: [root]})).toBe(root + "/package.json");
                expect(require.resolve("deep", {paths: [root, path.join(root, "nested")]}))
                    .toBe(root + "/nested/node_modules/deep/index.js");
                expect(require.resolve("./plain", {paths: ["."]})).toBe(__dirname + "/plain.js");
            });
            test("does not fall back to the caller", () => {
                expect(() => require.resolve("./plain", {paths: [root]})).toThrow("Cannot find module './plain'");
                expect(() => require.resolve("deep")).toThrow("Cannot find module 'deep'");
            });
        """, 2)

    def test_flow_types_in_marked_scripts(self):
        types = "type Path = string;\ntype Options = { file?: string, map: { [string]: string } };\n"
        code = types + "exports.read = function read(path: Path, options?: Options = {}): ?string { return options.file || path; };"
        self.write("src/typed.js", "/* @flow */\n" + code)
        self.write("src/line.js", "// @flow strict\nexport const twice = (n: ?number): ?number => n * 2;")
        self.run_tests("""
            import {twice} from "./line";
            const {read} = require("./typed");
            test("types", () => { expect(read("a")).toBe("a"); expect(read("a", {file: "b"})).toBe("b"); expect(twice(2)).toBe(4); });
        """, 1)
        self.write("src/typed.js", code)
        self.run_tests('test("unmarked", () => { require("./typed"); });', 0, 1)

    def test_mock_source_text(self):
        self.run_tests("""
            const text = params => "function (" + params + ") {\\n        return fn.apply(this, arguments);\\n      }";
            test("source", () => {
                expect(String(jest.fn())).toBe(text(""));
                expect(jest.fn((a, b) => a + b).toString()).toBe(text("_a, _b"));
                const mock = jest.fn(), other = () => {};
                other.toString = mock.toString.bind(mock);
                expect(String(other)).toBe(text(""));
            });
        """, 1)

    def test_only_a_promise_without_a_kept_resolver_is_forgotten(self):
        report = self.run_tests("""
            test("kept", () => { let done; const p = new Promise(r => { done = r; }); expect(p).toBeDefined(); });
            test("short", () => { let done; const p = new Promise(r => (done = r)); expect(p).toBeDefined(); });
            test("field", () => { const d = {}; d.promise = new Promise((a, b) => { d.reject = b; }); });
            test("forgotten", () => { new Promise(() => {}); });
            test("unused", () => { let x; new Promise(resolve => { x = 1; }); });
        """, 3, 2)
        for error in report["errors"]:
            self.assertIn("Unsettled promise", error)


if __name__ == "__main__":
    unittest.main()
