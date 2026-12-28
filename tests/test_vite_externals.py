"""Module identity, unresolved imports and namespaces as Vitest 5.1 handles them."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject

COUNTER = "globalThis.LOADS = (globalThis.LOADS ?? 0) + 1;"


class ExternalModules(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {}")

    def package(self, name, files, **manifest):
        fields = "".join(f', "{key}": {value}' for key, value in manifest.items())
        self.write(f"node_modules/{name}/package.json", f'{{"name": "{name}"{fields}}}')
        for file, source in files.items():
            self.write(f"node_modules/{name}/{file}", source)

    def both(self, script, passed=1, failed=0):
        self.write("case.test.ts", 'import {expect, test, vi} from "vitest";\n' + script)
        self.cli(passed=passed, failed=failed)
        return self.cli(stdin=True, passed=passed, failed=failed)

    def registry(self):
        """Refuses a second registration, like prom-client."""
        self.package("registry", {"index.js": COUNTER.replace("LOADS", "registry") + """
          const names = new Set();
          exports.register = (name) => {
            if (names.has(name)) throw Error("already registered: " + name);
            names.add(name);
          };
          exports.names = names;
        """}, main='"index.js"')

    def test_reset_modules_keeps_packages_that_node_loads(self):
        self.registry()
        self.package("through-cjs", {"index.js": 'exports.names = require("registry").names;'}, main='"index.js"')
        self.package("through-esm", {"index.js": 'import registry from "registry"; export const {names} = registry;'},
                     type='"module"', main='"index.js"')
        self.write("metrics.ts", """
          import {names} from "registry";
          import * as cjs from "through-cjs";
          import {names as esm} from "through-esm";
          export const same = names === cjs.names && names === esm;
          export const own = {};
          export {names};
        """)
        script = """
          test("one registry", async () => {
            const first = await import("./metrics");
            first.names.add("kept");
            vi.resetModules();
            const second = await import("./metrics");
            expect(second.own).not.toBe(first.own);
            expect(second.same).toBe(true);
            expect(second.names).toBe(first.names);
            expect((await import("registry")).names).toBe(first.names);
            expect((await vi.importActual("registry")).names.has("kept")).toBe(true);
            expect(globalThis.registry).toBe(1);
          });
        """
        self.both(script)
        self.both(script.replace("toBe(1)", "toBe(2)"), 0, 1)

    def test_reset_modules_reloads_packages_that_vitest_transforms(self):
        # ES syntax without "type": "module" and TypeScript cannot run in Node.
        self.package("raw", {"index.js": COUNTER.replace("LOADS", "raw") + "export const id = {};"}, main='"index.js"')
        self.package("typed", {"index.ts": COUNTER.replace("LOADS", "typed") + "export const id: object = {};"}, main='"index.ts"')
        self.registry()
        script = """
          test("fresh", async () => {
            for (const load of [() => import("raw"), () => import("typed")]) {
              const {id} = await load();
              vi.resetModules();
              expect((await load()).id === id).toBe(false);
            }
            expect([globalThis.raw, globalThis.typed]).toEqual([2, 2]);
            await import("registry");
            vi.resetModules();
            await import("registry");
            expect(globalThis.registry).toBe(REGISTRY);
          });
        """
        self.both(script.replace("REGISTRY", "1"))
        self.write("vite.config.ts", 'export default {test: {server: {deps: {inline: ["registry"]}}}}')
        self.both(script.replace("REGISTRY", "2"))
        self.both(script.replace("REGISTRY", "1"), 0, 1)

    def test_a_dual_package_has_one_instance_per_format(self):
        self.package("dual", {"i.mjs": "export const id = {kind: 'import'};", "r.cjs": "exports.id = {kind: 'require'};"},
                     exports='{"import": "./i.mjs", "require": "./r.cjs"}')
        self.package("user", {"index.js": 'exports.id = require("dual").id;'}, main='"index.js"')
        self.both("""
          import {createRequire} from "node:module";
          import {id} from "dual";
          import {id as nested} from "user";
          test("dual", async () => {
            expect([id.kind, nested.kind]).toEqual(["import", "require"]);
            expect(createRequire(import.meta.url)("dual").id).toBe(nested);
            vi.resetModules();
            expect((await import("dual")).id).toBe(id);
            expect((await import("user")).id).toBe(nested);
          });
        """)

    def test_a_failed_external_import_stays_failed(self):
        self.package("broken", {"index.js": COUNTER + "throw Error('load ' + LOADS);"}, main='"index.js"')
        self.both("""
          test("cached error", async () => {
            await expect(import("broken")).rejects.toThrow("load 1");
            vi.resetModules();
            await expect(import("broken")).rejects.toThrow("load 1");
          });
        """)

    def test_a_mock_survives_the_reset_and_unmocks_the_kept_original(self):
        self.registry()
        self.write("user.ts", 'import {names} from "registry"; export {names};')
        self.both("""
          import {names} from "registry";
          test("doMock", async () => {
            vi.resetModules();
            vi.doMock("registry", () => ({names: "mock"}));
            expect((await import("./user")).names).toBe("mock");
            vi.doUnmock("registry");
            vi.resetModules();
            expect((await import("./user")).names).toBe(names);
          });
        """)

    def test_main_wins_over_module_without_exports(self):
        self.package("fields", {"main.js": "exports.kind = 'main';", "module.js": "export const kind = 'module';"},
                     main='"main.js"', module='"module.js"')
        self.both('import {kind} from "fields"; test("main", () => expect(kind).toBe("main"));')

    def test_an_unresolved_import_fails_only_when_it_is_evaluated(self):
        self.write("optional.ts", 'import {value} from "not-installed"; globalThis.ran = true; export {value};')
        self.write("syntax.ts", "export const = 5;")
        self.write("nested.ts", 'export * from "./optional";')
        self.write("feature.ts", """
          export const plain = 1;
          export const loaders = [() => import("./optional"), () => import("./nested"), () => import("./syntax")];
        """)
        script = """
          import {loaders, plain} from "./feature";
          test("unused", () => expect(plain).toBe(1));
          test("used", async () => {
            await expect(loaders[0]()).rejects.toMatchObject({
              code: "ERR_MODULE_NOT_FOUND", message: expect.stringContaining("Cannot resolve not-installed from"),
            });
            await expect(loaders[1]()).rejects.toThrow("optional.ts");
            const syntax = await loaders[2]().catch((error) => error);
            expect([syntax.message.includes("Expected identifier"), syntax.code]).toEqual([true, undefined]);
            expect(globalThis.ran).toBe(undefined);
          });
        """
        self.both(script, 2)
        self.both(script + 'test("escapes", () => loaders[0]());', 2, 1)
        for name, text in (("nested", "Cannot resolve not-installed from"), ("syntax", "Expected identifier")):
            with self.subTest(static=name):
                report = self.both(f'import "./{name}"; test("never", () => {{}});', 0, 1)
                self.assertIn(text, report["errors"][0])

    def test_watch_repairs_a_missing_import(self):
        self.write("optional.ts", 'export {value} from "./later";')
        self.write("case.test.ts", """
          import {expect, test} from "vitest";
          test("later", async () => expect((await import("./optional")).value).toBe(3));
        """)
        report = self.session()
        self.assertIn("Cannot resolve ./later from", report(0, 1)["errors"][0])
        self.write("later.ts", "export const value = 3;")
        report()
        self.write("later.ts", "export const value = 4;")
        report(0, 1)
        self.write("case.test.ts", """
          import {expect, test} from "vitest";
          import {value} from "./optional";
          test("static", () => expect(value).toBe(3));
        """)
        (self.root / "later.ts").unlink()
        self.assertIn("Cannot resolve ./later from", report(0, 1)["errors"][0])
        self.write("later.ts", "export const value = 3;")
        report()

    def test_spies_on_a_namespace_reach_every_importer(self):
        self.write("clock.ts", "export const now = () => 1; export default () => 'default';")
        self.write("user.ts", """
          import {now} from "./clock"; import * as clock from "./clock";
          export const read = () => [now(), clock.now()];
          export * from "./clock";
        """)
        self.package("outside", {"index.js": "export const now = () => 1;"}, type='"module"', main='"index.js"')
        script = """
          import * as clock from "./clock";
          import * as outside from "outside";
          import {read} from "./user";
          import * as user from "./user";
          test("static", () => {
            const spy = vi.spyOn(clock, "now").mockReturnValue(2);
            expect(read()).toEqual([2, 2]);
            expect(spy).toHaveBeenCalledTimes(2);
            spy.mockRestore();
            expect(read()).toEqual([1, 1]);
          });
          test("dynamic", async () => {
            const module = await import("./clock");
            expect(module).toBe(clock);
            using spy = vi.spyOn(module, "now").mockReturnValue(3);
            expect(read()).toEqual([3, 3]);
          });
          test("other exports", () => {
            using _default = vi.spyOn(clock, "default").mockReturnValue("spy");
            expect(clock.default()).toBe("spy");
            using _again = vi.spyOn(user, "now").mockReturnValue(4);
            expect([user.now(), clock.now()]).toEqual([4, 1]);
          });
          test("Node keeps its namespaces read-only", () => {
            expect(() => vi.spyOn(outside, "now")).toThrow(TypeError);
            expect(outside.now()).toBe(1);
          });
        """
        self.both(script, 4)
        self.both(script.replace("toEqual([2, 2])", "toEqual([1, 1])"), 3, 1)

    def test_a_forgotten_mock_export_throws(self):
        self.write("dep.ts", "export const used = 1; export const other = 2; export default 3;")
        self.write("user.ts", 'import fallback, {other, used} from "./dep"; export const read = {used: () => used, other: () => other, fallback: () => fallback};')
        script = """
          import {read} from "./user";
          vi.mock("./dep", () => ({used: "mock", nothing: undefined}));
          test("export", async () => {
            expect(read.used()).toBe("mock");
            expect(read.other).toThrow('No "other" export is defined on the "./dep" mock');
            expect(read.fallback).toThrow('No "default" export is defined on the "./dep" mock');
            expect((await import("./dep")).nothing).toBe(undefined);
          });
        """
        self.both(script)
        self.both(script + 'test("unnoticed before", () => expect(read.other()).toBe(undefined));', 1, 1)

    def test_import_meta(self):
        self.package("pkg", {"index.js": "", "sub.js": ""}, main='"index.js"')
        self.both("""
          test("resolve", () => {
            const {url, resolve} = import.meta;
            expect(resolve("./missing.ts")).toBe(new URL("./missing.ts", url).href);
            expect(resolve("pkg")).toBe(new URL("./node_modules/pkg/index.js", url).href);
            expect(resolve("fs")).toBe("node:fs");
            expect(() => resolve("absent")).toThrow(expect.objectContaining({code: "ERR_MODULE_NOT_FOUND"}));
            expect(import.meta.hot).toBe(undefined);
            expect([import.meta.main, import.meta.env.MODE]).toEqual([false, "test"]);
            expect(import.meta.filename).toBe(import.meta.dirname + "/case.test.ts");
          });
        """)

    def test_create_require_loads_project_files(self):
        self.write("package.json", '{"name": "own", "version": "1.2.3"}')
        self.write("src/tool.cjs", "module.exports = {main: require.main === module, file: __filename, id: module.id};")
        self.write("data.json", '{"n": 1}')
        self.package("lib", {"index.js": "exports.state = {};"}, main='"index.js"')
        self.both("""
          import {createRequire} from "node:module";
          import * as lib from "lib";
          import data from "./data.json" with {type: "json"};
          const require = createRequire(import.meta.url);
          test("literal", () => {
            expect(require("./package.json").version).toBe("1.2.3");
            expect(require("lib").state).toBe(lib.state);
            const tool = require("./src/tool.cjs");
            expect(tool).toEqual({main: false, file: import.meta.dirname + "/src/tool.cjs", id: tool.file});
            expect(createRequire(import.meta.dirname + "/src/any.js")("./tool.cjs")).toBe(tool);
          });
          test("computed", () => {
            const name = ["./package", "json"].join(".");
            expect(require(name).name).toBe("own");
            expect(require.resolve(name)).toBe(import.meta.dirname + "/package.json");
            expect(require(["l", "ib"].join("")).state).toBe(lib.state);
          });
          test("missing", () => {
            for (const load of [require, require.resolve])
              expect(() => load("absent")).toThrow(expect.objectContaining({
                code: "MODULE_NOT_FOUND", message: expect.stringContaining("Cannot find module 'absent'"),
              }));
          });
          test("attributes", async () => {
            expect(data.n).toBe(1);
            expect((await import("./data.json", {with: {type: "json"}})).default).toEqual({n: 1});
          });
        """, 4)


if __name__ == "__main__":
    unittest.main()
