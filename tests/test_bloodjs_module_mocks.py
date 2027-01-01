"""Module mocks whose exports are only known at run time: automocks, computed factories and host modules."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bloodjs_project_command import ProjectCase as Base  # noqa: E402

JEST = {"scripts": {"test": "jest"}, "devDependencies": {"jest": "^29.7.0"}, "jest": {}}
VITEST = {"scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "^3.0.0"}}
IMPORTS = 'import { expect, test, vi } from "vitest";'
SERVICE = """
globalThis.loads = (globalThis.loads ?? 0) + 1;
export const list = [1, 2];
export const nested = { deep: { run: () => "real" }, count: 3 };
export function send(value) { return "sent " + value; }
export class Client {
  static create() { return new Client(); }
  open() { return "open"; }
}
export class Special extends Client { close() { return "closed"; } }
export default send;
"""
CHECKS = """
  expect(send("a")).toBe(undefined);
  expect(send).toHaveBeenCalledWith("a");
  expect(service).toBe(send);
  expect(list).toEqual([]);
  expect(nested.count).toBe(3);
  expect(nested.deep.run()).toBe(undefined);
  const client = new Special();
  expect(client).toBeInstanceOf(Special);
  expect(client.open()).toBe(undefined);
  expect(client.close()).toBe(undefined);
  expect(Client.create()).toBe(undefined);
  send.mockReturnValue(7);
  expect(caller()).toBe(7);
"""


class Automocks(Base):
    def test_jest_mocks_a_module_without_a_factory(self):
        self.check({
            "package.json": JEST, "babel.config.js": "module.exports = {};", "service.mjs": SERVICE,
            "caller.mjs": 'import { send } from "./service.mjs"; export const caller = () => send("b");',
            "node_modules/client/package.json": {"name": "client", "main": "index.js"},
            "node_modules/client/index.js": "function client() { return 1; } client.get = () => 2; client.defaults = { retries: 4 }; module.exports = client; module.exports.default = client;",
            "a.test.mjs": f"""
                import client from "client";
                import service, {{ send, list, nested, Client, Special }} from "./service.mjs";
                import {{ caller }} from "./caller.mjs";
                jest.mock("./service.mjs");
                jest.mock("client");
                test("module", () => {{ {CHECKS} }});
                test("package", async () => {{
                  client.get.mockResolvedValue({{ data: 5 }});
                  expect(await client.get("/x")).toEqual({{ data: 5 }});
                  expect(client()).toBe(undefined);
                  expect(client.defaults.retries).toBe(4);
                }});
            """,
        }, [("a.test.mjs", "", "module"), ("a.test.mjs", "", "package")])

    def test_vitest_mocks_a_module_without_a_factory(self):
        self.check({
            "package.json": VITEST, "service.js": SERVICE,
            "caller.js": 'import { send } from "./service.js"; export const caller = () => send("b");',
            "manual.js": "export const kind = () => 'real';",
            "__mocks__/manual.js": "export const kind = () => 'manual';",
            "a.test.js": f"""{IMPORTS}
                import service, {{ send, list, nested, Client, Special }} from "./service.js";
                import {{ kind }} from "./manual.js";
                import {{ caller }} from "./caller.js";
                vi.mock("./service.js");
                vi.mock(import("./manual.js"));
                test("module", async () => {{
                  {CHECKS}
                  const actual = await vi.importActual("./service.js");
                  expect(actual.send(1)).toBe("sent 1");
                  expect(loads).toBe(1);
                  expect(kind()).toBe("manual");
                }});
            """,
        }, [("a.test.js", "", "module")])


class Factories(Base):
    def test_jest_uses_what_the_factory_returns(self):
        self.check({
            "package.json": JEST,
            "find.js": "module.exports = () => 'real';",
            "used.js": "const find = require('./find'); module.exports = () => find();",
            "old.js": "exports.name = 'old';", "next.js": "exports.name = 'next'; exports.id = 1;",
            "plain.js": "exports.a = 1; exports.b = 2;",
            "a.test.js": """
                const find = require("./find");
                const used = require("./used");
                const old = require("./old");
                const plain = require("./plain");
                jest.mock("./find", () => jest.fn(() => "mocked"));
                jest.mock("./old", () => require("./next"));
                jest.mock("./plain", () => { const real = jest.requireActual("./plain"); const all = { ...real }; all["b"] = 3; return all; });
                test("function", () => {
                  expect(find()).toBe("mocked");
                  expect(used()).toBe("mocked");
                  expect(find).toHaveBeenCalledTimes(2);
                });
                test("another module", () => { expect(old).toBe(require("./next")); expect(old.id).toBe(1); });
                test("computed object", () => { expect(plain).toEqual({ a: 1, b: 3 }); });
            """,
            "b.test.mjs": """
                import plain, { a } from "./plain.js";
                import * as space from "./plain.js";
                import value, { other } from "./find.js";
                jest.mock("./plain.js", () => ({ a: 5 }));
                jest.mock("./find.js", () => ({ __esModule: true, default: 1, other: 2 }));
                test("interop", () => {
                  expect(plain).toEqual({ a: 5 });
                  expect(a).toBe(5);
                  expect(space.default).toBe(plain);
                  expect([value, other]).toEqual([1, 2]);
                });
            """,
        }, [("a.test.js", "", "function"), ("a.test.js", "", "another module"), ("a.test.js", "", "computed object"), ("b.test.mjs", "", "interop")])

    def test_vitest_uses_a_computed_object(self):
        self.check({
            "package.json": VITEST,
            "a.js": "export const one = () => 1; export const two = () => 2;",
            "b.js": "export const b = 1;", "helper.js": "export const twice = x => x * 2;", "barrel.js": "export * from './a.js';",
            "a.test.js": f"""{IMPORTS}
                import * as space from "./a.js";
                import {{ one, two }} from "./barrel.js";
                import {{ b }} from "./b.js";
                import {{ twice }} from "./helper.js";
                vi.mock("./a.js", async (importOriginal) => {{
                  const all = await importOriginal();
                  const copy = {{ ...all }};
                  copy["one"] = vi.fn(() => twice(all.one() + 10));
                  return copy;
                }});
                vi.mock("./b.js", async () => {{ const real = await vi.importActual("./b.js"); return Object.assign({{}}, real, {{ b: real.b + 1 }}); }});
                test("case", async () => {{
                  expect([one(), two(), b]).toEqual([22, 2, 2]);
                  expect(space.one).toBe(one);
                  expect(Object.keys(space)).toEqual(["one", "two"]);
                  expect((await import("./a.js")).one).toBe(one);
                }});
            """,
        }, [("a.test.js", "", "case")])

    def test_forms_without_a_factory_function_fail(self):
        for call, message in (("vi.mock('./a.js', 5)", "vi.mock requires a factory function"),
                              ("vi.mock('./' + 'a.js', () => ({}))", "requires a literal module"),
                              ("vi.mock('./a.js', () => 5)", "must return an exports object"),
                              ("vi.mock('./a.js', () => Object.assign({}, {}))", "The mock does not export 'a'")):
            with self.subTest(call=call):
                self.check({"package.json": VITEST, "a.js": "export const a = 1;",
                            "a.test.js": f'{IMPORTS} import {{ a }} from "./a.js"; {call}; expect(a).toBe(1);'}, [], 1, [message])


class Replacements(Base):
    def test_with_implementation_restores_the_mock(self):
        self.check({"package.json": VITEST, "a.test.js": IMPORTS + """
            test("case", async () => {
              const spy = vi.fn(() => 1);
              spy.mockReturnValueOnce(5);
              expect(spy.withImplementation(() => 2, () => { expect(spy()).toBe(2); })).toBe(spy);
              const pending = spy.withImplementation(() => 3, async () => { await null; expect(spy()).toBe(3); });
              expect(pending).toBeInstanceOf(Promise);
              expect(await pending).toBe(spy);
              expect(() => spy.withImplementation(() => 4, () => { throw new Error("inside"); })).toThrow("inside");
              expect([spy(), spy()]).toEqual([5, 1]);
              const controller = new AbortController();
              controller.dispose = () => "done";
              controller.dispose = vi.fn(controller.dispose);
              expect(controller.dispose()).toBe("done");
            });
        """}, [("a.test.js", "", "case")])


class HostModules(Base):
    def test_jest_mocks_host_modules_for_every_file(self):
        self.check({
            "package.json": JEST,
            "read.js": "const path = require('path'); const fs = require('fs'); module.exports = () => [path.resolve('a'), path.join('a', 'b'), fs.readFileSync('missing')];",
            "a.test.js": """
                const path = require("path");
                const read = require("./read");
                jest.mock("path", () => { const real = require.requireActual("path"); jest.spyOn(real, "resolve"); return real; });
                jest.mock("fs", () => ({ readFileSync: jest.fn(() => "text") }));
                test("case", () => {
                  path.resolve.mockImplementation(() => "/mocked");
                  expect(read()).toEqual(["/mocked", "a/b", "text"]);
                });
            """,
        }, [("a.test.js", "", "case")])

    def test_vitest_mocks_host_modules_for_project_files(self):
        self.check({
            "package.json": VITEST,
            "cpus.js": "import { availableParallelism } from 'node:os'; import * as os from 'os'; export const cpus = () => [availableParallelism(), os.availableParallelism()];",
            "a.test.js": f"""{IMPORTS}
                import {{ availableParallelism }} from "node:os";
                import {{ basename, extname }} from "node:path";
                import {{ cpus }} from "./cpus.js";
                vi.mock(import("node:os"), () => ({{ availableParallelism: vi.fn() }}));
                vi.mock("node:path", async (importOriginal) => ({{ ...(await importOriginal()), extname: () => ".x" }}));
                test("case", async () => {{
                  availableParallelism.mockReturnValue(3);
                  expect(cpus()).toEqual([3, 3]);
                  expect([basename("/a/b.c"), extname("b.c")]).toEqual(["b.c", ".x"]);
                  expect((await vi.importActual("node:path")).extname("b.c")).toBe(".c");
                }});
            """,
        }, [("a.test.js", "", "case")])

    def test_dynamic_imports_reach_the_mock(self):
        self.check({
            "package.json": VITEST,
            "names.js": "export const first = 1; export const second = 2;",
            "a.test.js": f"""{IMPORTS}
                vi.mock("path", async () => ({{ ...(await vi.importActual("node:path")), join: () => "joined" }}));
                vi.mock("./names.js", async original => Object.fromEntries(Object.keys(await original()).map(key => [key, key])));
                const path = await import("path");
                const {{ first }} = await import("./names.js");
                test("awaited", async () => {{
                  expect([path.join(), path.basename("/a/b"), first]).toEqual(["joined", "b", "first"]);
                  expect((await import("node:path")).join()).toBe("joined");
                }});
                test("reset", async () => {{
                  vi.resetModules();
                  expect([(await import("path")).join(), (await import("./names.js")).second]).toEqual(["joined", "second"]);
                }});
            """,
            "b.test.js": f"""{IMPORTS}
                const {{ first }} = await import("./names.js");
                test("later", async () => expect(first + (await import("./more.js")).third).toBe(4));
            """,
            "more.js": "export const third = 3;",
        }, [("a.test.js", "", "awaited"), ("a.test.js", "", "reset"), ("b.test.js", "", "later")])


if __name__ == "__main__":
    unittest.main()
