"""Regressions found by running real Vitest projects with the native engine."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_runtime
else:
    import test_runtime


class VitestProjects(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run_bt(self, *args, status=0):
        proc = subprocess.run(
            [test_runtime.BIN, "--framework", "vitest", "--json", *args],
            cwd=self.root, capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        return json.loads(proc.stdout)

    def check_passes(self, count):
        report = self.run_bt()
        self.assertEqual((report["passed"], report["failed"]), (count, 0), report)

    def test_repeated_for_await_starts_without_the_previous_error(self):
        # esbuild keeps the loop state in var declarations. The extra import
        # selects lowered async functions, the mock the module loader.
        body = """
            import { AsyncLocalStorage } from "node:async_hooks";
            import { expect, test, vi } from "vitest";
            void AsyncLocalStorage;
            function source(state) {
              const attempt = ++state.calls;
              return {
                [Symbol.asyncIterator]() { return this; },
                async next() {
                  if (attempt === 1) throw Error("first");
                  return this.done ? { done: true } : (this.done = true, { done: false, value: attempt });
                },
                async return() { state.closed.push(attempt); return {}; },
              };
            }
            test("function", async () => {
              const state = { calls: 0, closed: [] }, seen = [];
              for (let i = 0; i < 3; i++) {
                try { for await (const n of source(state)) seen.push(n); }
                catch (error) { seen.push(error.message); }
              }
              expect(seen).toEqual(["first", 2, 3]);
              expect(state.closed).toEqual([]);
            });
            test("generator", async () => {
              const state = { calls: 0, closed: [] }, seen = [];
              async function* retry() {
                for (;;) {
                  try { for await (const n of source(state)) yield n; return; }
                  catch (error) { yield error.message; }
                }
              }
              for await (const n of retry()) seen.push(n);
              expect(seen).toEqual(["first", 2]);
            });
            test("closed once", async () => {
              const state = { calls: 1, closed: [] };
              for (let i = 0; i < 2; i++) {
                try { for await (const n of i ? null : source(state)) break; }
                catch (error) { expect(error).toBeInstanceOf(TypeError); }
              }
              expect(state.closed).toEqual([2]);
            });
            test("an error still leaves the loop", async () => {
              await expect((async () => {
                for await (const n of source({ calls: 0 }));
              })()).rejects.toThrow("first");
              await expect((async () => {
                for await (const n of source({ calls: 1, closed: [] })) throw undefined;
              })()).rejects.toBeUndefined();
            });
        """
        self.write("bundle.test.ts", body)
        self.check_passes(4)
        self.write("dep.ts", "export const n = 1;")
        self.write("bundle.test.ts", 'vi.mock("./dep", () => ({ n: 2 }));' + body)
        self.check_passes(4)

    def test_mock_replaces_a_module_that_is_not_installed(self):
        self.write("user.ts", 'import { a } from "@absent/pkg"; import { b } from "./gone"; export const sum = a() + b;')
        self.write("one.test.ts", """
            import { expect, test, vi } from "vitest";
            import { sum } from "./user";
            const two = () => ({ b: 2 });
            vi.mock("@absent/pkg", () => ({ a: () => 1 }));
            vi.mock("./gone", two);
            vi.mock("@absent/unused", () => ({}));
            test("static", () => expect(sum).toBe(3));
            test("dynamic", async () => expect((await import("@absent/pkg")).a()).toBe(1));
        """.replace("const two = () => ({ b: 2 });", "").replace('"./gone", two', '"./gone", () => ({ b: 2 })'))
        self.check_passes(2)
        self.write("user.ts", 'import { a } from "@absent/other"; export const sum = a();')
        self.assertIn("Cannot resolve @absent/other", self.run_bt(status=1)["errors"][0])

    def test_mock_does_not_reach_packages_loaded_by_node(self):
        self.write("node_modules/dep/package.json", '{"main": "i.js"}')
        self.write("node_modules/dep/i.js", 'module.exports = { name: "real" };')
        self.write("node_modules/esm/package.json", '{"type": "module", "main": "i.js"}')
        self.write("node_modules/esm/i.js", 'import dep from "dep"; export const { name } = dep;')
        self.write("node_modules/cjs/package.json", '{"main": "i.js"}')
        self.write("node_modules/cjs/i.js", 'exports.name = require("dep").name;')
        # Node cannot import this file, so Vitest inlines and mocks it.
        self.write("node_modules/untyped/package.json", '{"main": "i.js"}')
        self.write("node_modules/untyped/i.js", 'import { name } from "dep"; export { name };')
        self.write("one.test.ts", """
            import { expect, test, vi } from "vitest";
            import { name } from "dep";
            import * as esm from "esm";
            import * as cjs from "cjs";
            import * as untyped from "untyped";
            vi.mock("dep", () => ({ name: "fake" }));
            test("names", () => {
              expect([name, esm.name, cjs.name, untyped.name]).toEqual(["fake", "real", "real", "fake"]);
            });
        """)
        self.check_passes(1)
        self.write("vitest.config.ts", 'export default { test: { server: { deps: { inline: ["cjs"] } } } };')
        report = self.run_bt(status=1)
        self.assertIn('["fake","real","fake","fake"]', report["errors"][0])

    def test_only_skipped_tests_succeed_without_a_filter(self):
        self.write("one.test.ts", 'import { test } from "vitest"; test.skip("later", () => {}); test.todo("idea");')
        report = self.run_bt()
        self.assertEqual((report["passed"], report["failed"], report["skipped"]), (0, 0, 2), report)
        self.assertIn("No runnable tests matched", self.run_bt("-t", "missing", status=1)["errors"])
        self.write("two.test.ts", "export {};")
        self.assertGreater(self.run_bt(status=1)["failed"], 0)


if __name__ == "__main__":
    unittest.main()
