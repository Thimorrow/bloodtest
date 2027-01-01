"""Imports that a real test runner resolves only while the modules run."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAR = """
var _inner = require("./inner.js");
Object.keys(_inner).forEach(function (key) {
  if (key === "default" || key === "__esModule") return;
  Object.defineProperty(exports, key, { enumerable: true, get: function () { return _inner[key]; } });
});
"""


class ModuleInterop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, files):
        for name, source in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")

    def run_case(self, script, source, *flags, name="case.test.ts", passed=1, error=None):
        manifest = {"name": "app", "version": "3.2.1", "scripts": {"test": script}}
        self.write({"package.json": json.dumps(manifest), name: source})
        env = {"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"}
        for tool, args in (("bloodjs", ["--test", "--json", *flags]), ("bloodtest", ["--blood", "--json", *flags])):
            if flags and tool == "bloodtest":
                continue
            proc = subprocess.run([ROOT / tool, *args, *([] if flags else [name])], cwd=self.root, env=env,
                                  capture_output=True, text=True, timeout=20)
            data = json.loads(proc.stdout)
            data = data.get("summary", data)
            with self.subTest(tool=tool, script=script):
                self.assertEqual((data["engine"], data["passed"], data["failed"]),
                                 ("bloodjs", passed, int(error is not None)), data)
                self.assertEqual(proc.returncode, int(error is not None))
                if error:
                    self.assertIn(error, data["errors"][0])

    def package(self):
        self.write({
            "node_modules/dyn/package.json": '{"name":"dyn","main":"index.js"}',
            # No export name appears in a form that static detection knows.
            "node_modules/dyn/index.js": """
                const api = {};
                for (const name of ["render", "screen"]) api[name] = () => name;
                module.exports = api;
            """,
            "node_modules/star/package.json": '{"name":"star","main":"index.js"}',
            "node_modules/star/index.js": STAR,
            "node_modules/star/inner.js": "exports.format = () => 'inner'; exports.default = 1;",
        })

    def test_parallel_imports_keep_separate_state_and_source_spans(self):
        # Different entry sizes rebase the same dependency to different node indices.
        files = [f"{i}.test.ts" for i in range(8)]
        shared = ("// shared dependency\n" * 1000 +
                  "let n = 0; export function next(): number { return ++n; }\n")
        self.write({"shared.ts": shared})
        self.write({name: "import { test, expect } from 'vitest';\n"
                          "import { next } from './shared';\n" +
                          "void (() => 0);\n" * i + """
                          test("fresh", () => {
                            expect(next()).toBe(1);
                            expect(next.toString()).toContain("++n");
                          });
                      """ for i, name in enumerate(files)})
        for broken in (False, True):
            if broken:
                self.write({"shared.ts": shared + "const x = ;"})
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", *files], cwd=self.root,
                                  capture_output=True, text=True, timeout=20)
            data = json.loads(proc.stdout)
            self.assertEqual((proc.returncode, data["passed"], data["failed"]),
                             (1, 0, len(files)) if broken else (0, len(files), 0), data)
            if broken:
                self.assertEqual(len(data["errors"]), len(files))
                for error in data["errors"]:
                    self.assertIn("shared.ts:1002: SyntaxError: Expected identifier or expression, got ';'", error)

    def test_names_of_a_computed_commonjs_export(self):
        self.package()
        self.write({
            "vitest.config.ts": "export default { test: { globals: true } }",
            "barrel.ts": 'export * from "dyn"; export const own = 1;',
            "outer.ts": 'export * from "./barrel";',
        })
        source = """
            import { render, screen as named } from "dyn";
            import { format } from "star";
            import { render as again, own } from "./outer";
            test("names", () => {
                expect([render(), named(), format(), again === render, own]).toEqual(["render", "screen", "inner", true, 1]);
            });
        """
        self.run_case("jest", source)
        self.run_case("bun test", 'import { test, expect } from "bun:test";' + source)
        self.run_case("vitest run", source, "--config", "vitest.config.ts")

    def test_absent_names_follow_the_runner(self):
        self.package()
        source = """
            import { absent, render } from "dyn";
            test("absent", () => { expect(absent).toBeUndefined(); expect(render()).toBe("render"); });
        """
        self.run_case("jest", source)
        self.run_case("bun test", 'import { test, expect } from "bun:test";' + source, passed=0,
                      error="Export named 'absent' not found")
        # An ES module still fails to link, and two sources stay ambiguous.
        self.write({"esm.mjs": "export const a = 1;", "two.ts": 'export * from "dyn"; export * from "star";'})
        self.run_case("jest", 'import { b } from "./esm.mjs"; test("x", () => { b; });', passed=0,
                      error="does not export 'b'")
        self.run_case("jest", 'import { other } from "./two"; test("x", () => { other; });', passed=0,
                      error="does not export 'other'")

    def test_named_json_imports(self):
        self.write({"data.json": '{"items":[1,2],"nested":{"ok":true}}'})
        source = """
            import { version } from "./package.json";
            import data, { items } from "./data.json";
            test("json", () => {
                expect(version).toBe("3.2.1");
                expect(items).toBe(data.items);
            });
        """
        self.run_case("bun test", 'import { test, expect } from "bun:test";' + source)
        self.run_case("jest", source)

    def test_typescript_import_aliases(self):
        self.write({
            "types.ts": "export namespace Shapes { export interface Box { w: number } export const unit = 2; }",
            "aliases.ts": """
                import { Shapes } from "./types";
                import Box = Shapes.Box;
                import unit = Shapes.unit;
                import type Again = Shapes.Box;
                export import scale = Shapes.unit;
                export const area = (box: Box, other?: Again) => box.w * unit;
            """,
            "erased.ts": "export type T = { id: number }; export const kept = 1;",
            "forward.ts": 'import { T, kept } from "./erased"; export { T, kept };',
        })
        source = """
            import { area, scale } from "./aliases";
            import { kept } from "./forward";
            import fs = require("node:fs");
            class Holder {
                value = 5;
                read() { return (this as typeof this & { value: number }).value; }
            }
            test("aliases", () => {
                expect([area({ w: 4 }), scale, kept, typeof fs.readFileSync, new Holder().read()])
                    .toEqual([8, 2, 1, "function", 5]);
            });
        """
        self.run_case("jest", source)

    def test_import_meta_env_inside_a_package(self):
        self.write({
            "node_modules/probe/package.json": '{"name":"probe","type":"module","main":"index.js"}',
            "node_modules/probe/index.js": 'export const mode = import.meta.env?.MODE ?? "none"; export const url = import.meta.url;',
            "node_modules/probe/late.mjs": 'export const mode = import.meta.env?.MODE ?? "none";',
        })
        source = """
            import { mode, url } from "probe";
            import { resolve } from "node:path";
            test("env", () => { expect(mode).toBe("none"); expect(url.endsWith("/probe/index.js")).toBe(true); });
            test("late", async () => { const file = resolve("node_modules/probe/late.mjs"); expect((await import(file)).mode).toBe("none"); });
        """
        self.run_case("vitest run", 'import { test, expect } from "vitest";' + source, passed=2)
        # Project code outside Vite keeps the visible limit.
        self.run_case("jest", 'test("own", () => { import.meta.env; });', passed=0, error="Unsupported import.meta.env")

    def test_unknown_properties_of_standard_functions(self):
        # Vue reads marker keys from every value, polyfills check for their own.
        self.run_case("jest", """
            test("absent", () => {
                expect([Object, Object.assign, Array.from, JSON.stringify].map(fn => (fn as any).__v_raw))
                    .toEqual([undefined, undefined, undefined, undefined]);
                expect([typeof Object.assign.call, Object.keys.name, typeof (Object as any).absent]).toEqual(["function", "keys", "undefined"]);
                expect(() => (Object as any).absent()).toThrow(TypeError);
            });
            test("inherited by the global object", () => {
                expect([typeof isPrototypeOf, typeof absent, hasOwnProperty.call({ a: 1 }, "a")]).toEqual(["function", "undefined", true]);
                { const hasOwnProperty = 1; expect(hasOwnProperty).toBe(1); }
            });
        """, passed=2)
        self.run_case("jest", 'test("own", () => { expect((Map as any).absent).toBeUndefined(); });')


if __name__ == "__main__":
    unittest.main()
