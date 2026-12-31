"""jest.resetModules(), isolateModules() and mocks that a running test sets."""

import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]

# An ES module, a CommonJS module, JSON and an installed package, each with
# state that a new instance starts again.
FILES = {
    "package.json": '{"scripts": {"test": "jest"}}',
    "esm.js": 'import { tag } from "./leaf.js"; let n = 0; export const next = () => ++n; export { tag }; export default "esm";',
    "leaf.js": 'export const tag = "leaf";',
    "cjs.js": 'let n = 0; exports.next = () => ++n; exports.leaf = () => require("./leaf.js").tag; exports.pkg = require("pkg");',
    "data.json": '{"n": 1}',
    "node_modules/pkg/package.json": '{"main": "index.js"}',
    "node_modules/pkg/index.js": 'const dep = require("dep"); let n = 0; module.exports = { next: () => ++n, dep: () => dep.name };',
    "node_modules/dep/package.json": '{"main": "index.js"}',
    "node_modules/dep/index.js": 'exports.name = "dep";',
}


class JestRegistry(unittest.TestCase):
    def run_test(self, body, passed, failed=0, **files):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory).resolve()
            for name, text in {**FILES, **files, "a.test.js": body}.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "--framework", "jest", "a.test.js"], cwd=root,
                                  capture_output=True, text=True, timeout=60)
        data = json.loads((proc.stdout.splitlines() or ["{}"])[-1])
        self.assertEqual((data.get("passed"), data.get("failed"), proc.returncode), (passed, failed, int(failed > 0)), proc.stdout + proc.stderr)
        return data

    def test_reset_gives_new_instances(self):
        self.run_test("""
            import { next as bound } from "./esm.js";
            import pkg from "pkg";
            global.counted = jest.fn();
            test("instances", async () => {
                expect([bound(), pkg.next()]).toEqual([1, 1]);
                const before = [require("./esm.js"), require("./cjs.js"), require("./data.json"), require("pkg")];
                expect(before[3]).toBe(pkg);
                before.slice(0, 2).forEach(m => m.next());
                before[2].n = 5;
                const fs = require("fs");
                counted(1);
                expect(jest.resetModules()).toBe(jest);
                expect(counted).not.toHaveBeenCalled();
                const after = [require("./esm.js"), require("./cjs.js"), require("./data.json"), require("pkg")];
                after.forEach((m, i) => expect(m).not.toBe(before[i]));
                expect([after[0].next(), after[1].next(), after[2].n, after[3].next()]).toEqual([1, 1, 1, 1]);
                expect(require("./cjs.js").pkg).toBe(after[3]);
                expect(require("fs")).toBe(fs);
                expect([bound(), before[1].next()]).toEqual([3, 2]);
                expect((await import("./esm.js")).next()).toBe(2);
                jest.resetModules();
                expect((await import("./esm.js")).next()).toBe(1);
            });
            test("later tests share the registry", () => expect(require("./esm.js").next()).toBe(2));
        """, 2)

    def test_reset_keeps_factories_and_runs_them_again(self):
        self.run_test("""
            import { tag } from "./leaf.js";
            let mockRuns = 0;
            jest.mock("./leaf.js", () => ({ tag: "mock", id: {} }));
            jest.mock("dep", () => ({ name: "mock " + ++mockRuns }));
            jest.mock("os", () => ({ id: {} }));
            test("mocks", () => {
                const first = [require("./leaf.js"), require("dep"), require("os")];
                expect([tag, first[1].name, require("pkg").dep()]).toEqual(["mock", "mock 1", "mock 1"]);
                jest.resetModules();
                expect(require("pkg").dep()).toBe("mock 2");
                expect(require("dep").name).toBe("mock 2");
                expect(require("./esm.js").tag).toBe("mock");
                expect(require("./leaf.js").id).not.toBe(first[0].id);
                expect(require("os").id).not.toBe(first[2].id);
                expect(jest.requireActual("./leaf.js").tag).toBe("leaf");
            });
        """, 1)

    def test_isolated_modules(self):
        self.run_test("""
            test("sync", () => {
                const outer = require("./cjs.js");
                outer.next();
                let inner, late;
                expect(jest.isolateModules(() => {
                    inner = require("./cjs.js");
                    expect(require("./cjs.js")).toBe(inner);
                    late = () => require("./cjs.js");
                    expect(require("./esm.js").next()).toBe(1);
                    expect(() => jest.isolateModules(() => {})).toThrow("cannot be nested");
                })).toBe(jest);
                expect(inner).not.toBe(outer);
                expect([inner.next(), require("./cjs.js"), late()]).toEqual([1, outer, outer]);
                expect(require("./esm.js").next()).toBe(1);
                expect(() => jest.isolateModules(() => { throw new Error("inside"); })).toThrow("inside");
                expect(require("./cjs.js")).toBe(outer);
                jest.isolateModules(() => { jest.resetModules(); inner = require("./cjs.js"); });
                expect(require("./cjs.js")).toBe(inner);
            });
            test("async", async () => {
                const outer = require("./cjs.js");
                let inner;
                const run = jest.isolateModulesAsync(async () => {
                    inner = require("./cjs.js");
                    await new Promise(done => setTimeout(done, 2));
                    expect(require("./cjs.js")).toBe(inner);
                    expect((await import("./esm.js")).next()).toBe(1);
                    return 1;
                });
                expect(require("./cjs.js")).toBe(inner);
                await expect(jest.isolateModulesAsync(async () => {})).rejects.toThrow("cannot be nested");
                expect(await run).toBe(undefined);
                expect(inner).not.toBe(outer);
                expect(require("./cjs.js")).toBe(outer);
                await expect(jest.isolateModulesAsync(async () => { throw new Error("late"); })).rejects.toThrow("late");
                expect(require("./cjs.js")).toBe(outer);
            });
        """, 2)

    def test_mocks_set_while_running(self):
        self.run_test("""
            import { tag } from "./leaf.js";
            test("doMock", async () => {
                const cjs = require("./cjs.js");
                let runs = 0;
                expect(jest.doMock("./leaf.js", () => ({ __esModule: true, tag: "mock " + ++runs, default: 4 }))).toBe(jest);
                jest.doMock("dep", () => { runs += 10; return { name: "none" }; });
                jest.doMock("path", () => ({ sep: "mock" }));
                expect(runs).toBe(0);
                expect([tag, cjs.leaf(), require("./leaf.js").tag]).toEqual(["leaf", "mock 1", "mock 1"]);
                expect(require("./leaf.js")).toBe(require("./leaf.js"));
                expect(require("./esm.js").tag).toBe("mock 1");
                expect((await import("./leaf.js")).default).toBe(4);
                expect(cjs.pkg.dep()).toBe("dep");
                expect(require("path").sep).toBe("mock");
                expect(jest.requireActual("./leaf.js").tag).toBe("leaf");
                jest.resetModules();
                expect(require("./leaf.js").tag).toBe("mock 2");
                expect(require("pkg").dep()).toBe("none");
                expect(jest.dontMock("dep")).toBe(jest);
            });
        """, 1)

    def test_computed_names_find_the_mock(self):
        self.run_test("""
            import { createRequire } from "module";
            test("computed", () => {
                const load = createRequire(__filename);
                const names = ["./cjs.js", "dep", "path"];
                const original = names.map(name => require(name));
                jest.doMock("./cjs.js", () => ({ mock: 1 }));
                jest.doMock("dep", () => ({ mock: 2 }));
                jest.doMock("path", () => ({ mock: 3 }));
                expect(names.map(name => require(name).mock)).toEqual([1, 2, 3]);
                expect(names.map(name => load(name).mock)).toEqual([1, 2, 3]);
                expect(require.resolve(names[2])).toBe("path");
                expect([original[0].next(), original[1].name, typeof original[2].join]).toEqual([1, "dep", "function"]);
            });
        """, 1)

    def test_dont_mock_returns_the_original(self):
        self.run_test("""
            test("dontMock", () => {
                jest.doMock("./leaf.js", () => ({ tag: "mock" }));
                jest.doMock("dep", () => ({ name: "mock" }));
                jest.isolateModules(() => {
                    jest.doMock("./data.json", () => ({ n: 9 }));
                    expect(require("./leaf.js").tag).toBe("mock");
                });
                expect([require("./data.json").n, require("./leaf.js").tag, require("pkg").dep()]).toEqual([9, "mock", "mock"]);
                jest.dontMock("./leaf.js");
                jest.unmock("./data.json");
                jest.dontMock("dep");
                jest.dontMock("pkg");
                expect([require("./data.json").n, require("./leaf.js").tag, require("pkg").dep()]).toEqual([1, "leaf", "mock"]);
                jest.resetModules();
                expect(require("pkg").dep()).toBe("dep");
            });
        """, 1)

    def test_unmock_is_hoisted(self):
        self.run_test("""
            import dep from "dep";
            import { tag } from "./leaf.js";
            jest.mock("./leaf.js", () => ({ tag: "mock" }));
            jest.unmock("./leaf.js");
            jest.unmock("dep");
            test("original", () => expect([dep.name, tag, require("pkg").dep()]).toEqual(["dep", "leaf", "dep"]));
        """, 1, **{"__mocks__/dep.js": 'module.exports = { name: "file" };'})

    def test_unlinked_mocks_fail(self):
        data = self.run_test("""
            jest.mock("./leaf.js", () => ({ tag: "mock" }));
            test("computed name", () => { const name = "./cjs.js"; jest.doMock(name, () => ({})); });
            test("missing", () => { jest.doMock("absent", () => ({}), { virtual: true }); });
            test("no factory", () => { jest.doMock("./cjs.js"); });
            test("hoisted mock", () => { jest.dontMock("./leaf.js"); });
            test("file mock", () => { jest.doMock("dep", () => ({})); });
        """, 0, 5, **{"__mocks__/dep.js": 'module.exports = { name: "file" };'})
        for error in data["errors"]:
            self.assertRegex(error, "requires (the literal name|a factory)")


if __name__ == "__main__":
    unittest.main()
