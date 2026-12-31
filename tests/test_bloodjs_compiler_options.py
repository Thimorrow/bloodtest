"""Settings of TypeScript, Babel, Jasmine and old jsdom versions that change what a project runs."""

import unittest

if __package__:
    from .test_bloodjs_project_command import ProjectCase
else:
    from test_bloodjs_project_command import ProjectCase

FIELDS = '''
    class Base { set tracked(value) { throw new Error("setter ran"); } }
    export class Item extends Base {
        tracked: number;
        readonly ["fixed"]: number;
        static count: number;
        initialized = 1;
        [key: string]: any
        constructor() { super(); Object.defineProperty(this, "fixed", { value: 7 }); }
    }
    export const keys = [Object.keys(new Item()), Object.keys(Item)];
    export const writable = () => { (new Item() as any)["fixed"] = 8; };
'''
DROPPED = 'expect(keys).toEqual([["initialized"], []]); expect(writable).toThrow(TypeError);'
KEPT = 'expect(keys).toEqual([["tracked", "fixed", "initialized"], ["count"]]); expect(writable).not.toThrow();'


class CompilerOptions(ProjectCase):
    def fields(self, expected, **files):
        runner = "jest" if "jest" in files["package.json"] else "vitest"
        imports = 'import { test, expect } from "vitest"; ' if runner == "vitest" else ""
        self.check({
            "item.ts": FIELDS,
            "a.test.ts": imports + 'import { keys, writable } from "./item"; test("fields", () => { ' + expected + ' });',
            **files,
        }, [("a.test.ts", "", "fields")])

    def test_fields_with_only_a_type(self):
        jest = {"scripts": {"test": "jest"}, "jest": {"preset": "ts-jest"}}
        babel = {"scripts": {"test": "jest"}, "jest": {}}
        swc = {"scripts": {"test": "jest"}, "jest": {"transform": {"^.+\\.ts$": "@swc/jest"}}}
        vitest = {"scripts": {"test": "vitest run"}}
        old = '{ // comment\n "compilerOptions": { "target": "es2021", }, }'
        for name, expected, files in (
            ("ts-jest es5", DROPPED, {"package.json": jest, "tsconfig.json": {"compilerOptions": {"target": "es5"}}}),
            ("ts-jest es2022", KEPT, {"package.json": jest, "tsconfig.json": {"compilerOptions": {"target": "ES2022"}}}),
            ("ts-jest option", KEPT, {"package.json": jest, "tsconfig.json": {"compilerOptions": {"useDefineForClassFields": True}}}),
            ("babel", DROPPED, {"package.json": babel}),
            ("swc", KEPT, {"package.json": swc}),
            ("vitest inherited", DROPPED, {"package.json": vitest, "tsconfig.json": {"extends": "./base"}, "base.json": old}),
            ("vitest esnext", KEPT, {"package.json": vitest, "tsconfig.json": {"compilerOptions": {"target": "esnext"}}}),
            ("vitest literal config", DROPPED, {"package.json": vitest, "vitest.config.ts": "export default { test: { globals: true } };",
                                                "tsconfig.json": {"compilerOptions": {"target": "es2021"}}}),
            ("vitest without", KEPT, {"package.json": vitest}),
        ):
            with self.subTest(name):
                self.fields(expected, **files)

    def test_a_workspace_extends_the_file_above_it(self):
        self.check({
            "package.json": {"scripts": {"test": "vitest run"}},
            "vitest.config.ts": 'export default { test: { projects: ["packages/*"] } };',
            "tsconfig.json": {"compilerOptions": {"target": "es2021"}},
            "packages/one/vitest.config.ts": 'export default { test: { name: "one" } };',
            "packages/one/package.json": {"name": "one"},
            "packages/one/tsconfig.json": {"extends": "../../tsconfig.json"},
            "packages/one/item.ts": FIELDS,
            "packages/one/a.test.ts": 'import { test, expect } from "vitest"; import { keys, writable } from "./item"; test("fields", () => { ' + DROPPED + ' });',
        }, [("packages/one/a.test.ts", "one", "fields")])

    def test_the_automatic_jsx_runtime(self):
        runtime = 'export const jsx = (type, props) => ({ type, props }); export const jsxs = jsx; export const Fragment = "fragment";'
        for script, config, imports in (
            ("vitest run", {}, 'import { test, expect } from "vitest";'),
            ("jest", {"jest": {"preset": "ts-jest", "testMatch": ["**/*.test.tsx"]}}, ""),
        ):
            with self.subTest(script):
                self.check({
                    "package.json": {"scripts": {"test": script}, **config},
                    "tsconfig.json": {"compilerOptions": {"jsx": "react-jsx", "jsxImportSource": "tiny"}},
                    "node_modules/tiny/package.json": {"name": "tiny", "type": "module", "exports": {"./jsx-runtime": "./runtime.js"}},
                    "node_modules/tiny/runtime.js": runtime,
                    "a.test.tsx": imports + 'test("jsx", () => { expect(<a href="b" />).toEqual({ type: "a", props: { href: "b" } }); });',
                }, [("a.test.tsx", "", "jsx")])

    def test_thenable_check_on_the_runner_object(self):
        self.check({
            "package.json": {"scripts": {"test": "vitest run"}},
            "a.test.ts": 'import { test, expect, vi } from "vitest"; test("then", async () => { expect(vi.then).toBeUndefined(); expect(await vi).toBe(vi); });',
        }, [("a.test.ts", "", "then")])


class JestProjects(ProjectCase):
    def test_global_spy_of_jasmine(self):
        test = '''
            const calls = [], target = { add(a, b) { calls.push([a, b]); return a + b; } }, original = target.add;
            class Child { }
            Child.prototype.run = () => "real";
            test("stub", () => {
                const spy = spyOn(target, "add");
                expect(target.add(1, 2)).toBeUndefined();
                expect(calls).toEqual([]);
                expect(spy).toHaveBeenCalledTimes(1);
                expect(spy).toHaveBeenCalledWith(1, 2);
                expect(spy.calls.count()).toBe(1);
                expect(spy.calls.mostRecent().args).toEqual([1, 2]);
                spy.and.callThrough();
                expect(target.add(1, 2)).toBe(3);
                spy.and.returnValue(9);
                expect(target.add()).toBe(9);
                expect(() => spyOn(target, "add")).toThrow("<spyOn> : add has already been spied upon");
                expect(() => spyOn(target, "nothing")).toThrow("nothing() method does not exist");
                const child = new Child();
                spyOn(child, "run").and.callFake(() => "fake");
                expect(child.run()).toBe("fake");
            });
            test("restored", () => { expect(target.add).toBe(original); });
        '''
        for version, extra, known in (("23.6.0", {}, True), ("30.0.0", {}, False), ("26.0.0", {"testRunner": "jest-circus/runner"}, False)):
            with self.subTest(version):
                files = {
                    "package.json": {"scripts": {"test": "jest"}, "jest": {"testEnvironment": "node", **extra}},
                    "node_modules/jest/package.json": {"name": "jest", "version": version},
                    "a.test.js": test if known else 'test("none", () => { expect(typeof spyOn).toBe("undefined"); });',
                }
                self.check(files, [("a.test.js", "", name) for name in (("stub", "restored") if known else ("none",))])

    def test_the_functions_of_an_old_jsdom(self):
        self.check({
            "package.json": {"scripts": {"test": "jest"}, "jest": {}},
            "node_modules/jest/package.json": {"name": "jest", "version": "19.0.2"},
            "node_modules/jsdom/package.json": {"name": "jsdom", "version": "9.12.0", "main": "api.js"},
            "node_modules/jsdom/api.js": '''
                exports.createVirtualConsole = () => ({ on() { return this; } });
                exports.jsdom = (html, options) => {
                    const window = { Marker: class Marker {}, location: { href: options.url } };
                    window.document = { html, defaultView: window };
                    return window.document;
                };
            ''',
            "a.test.js": 'test("window", () => { expect(typeof Marker).toBe("function"); expect(window).toBe(globalThis); expect(location.href).toBe("about:blank"); });',
        }, [("a.test.js", "", "window")])

    def test_deeply_nested_data_behind_require(self):
        depth = 150
        self.check({
            "package.json": {"scripts": {"test": "jest"}, "jest": {"testEnvironment": "node"}},
            "node_modules/tree/package.json": {"name": "tree", "version": "1.0.0", "main": "index.js"},
            "node_modules/tree/index.js": "module.exports = " + "{ a: " * depth + "1" + " }" * depth + ";",
            "a.test.js": '''
                const count = tree => { let depth = 0; while (typeof tree === "object") { tree = tree.a; depth++; } return depth; };
                test("static", () => { expect(count(require("tree"))).toBe(%d); });
                test("computed", () => { const name = "tree"; expect(count(require(name))).toBe(%d); });
            ''' % (depth, depth),
        }, [("a.test.js", "", "static"), ("a.test.js", "", "computed")])


if __name__ == "__main__":
    unittest.main()
