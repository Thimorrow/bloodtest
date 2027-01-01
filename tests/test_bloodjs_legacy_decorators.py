"""The older TypeScript decorators, which experimentalDecorators selects. A
local Bun checks the same expectations."""

import json
import unittest

if __package__:
    from .test_bloodjs_bun_host_apis import Runner
    from .test_bloodjs_project_command import ProjectCase
else:
    from test_bloodjs_bun_host_apis import Runner
    from test_bloodjs_project_command import ProjectCase

LOG = """
const log: any[] = [];
const text = (v: any): any => Array.isArray(v) ? v.map(text) : typeof v === "function" ? v.name : String(v);
"""


def options(**flags):
    return {"tsconfig.json": "// project\n" + json.dumps({"compilerOptions": flags})[:-1] + ", /* last */ }"}


class LegacyDecorators(Runner):
    def test_order_arguments_and_results(self):
        self.check(LOG + """
            const d = (name: string) => { log.push("eval " + name); return (...a: any[]): any => {
                log.push([name, typeof a[0], String(a[1]), a.length, typeof a[2] === "object" ? "value" in a[2] : a[2]].join()); }; };
            const swap = (_: any, key: string, desc: PropertyDescriptor) => ({ ...desc, value() { return key + " " + desc.value.call(this); } });
            const replace = (C: any): any => class New extends C { extra = 1; };
            @d("outer") @replace class A {
                static own() { return A; }
                @d("static") static s = 1;
                @d("field") f = 2;
                @d("typed") typed?: string;
                constructor(@d("ctor") public x: number) {}
                @d("first") @d("second") m(a: number, @d("param") b: number) { return a; }
                @swap n() { return "n"; }
                @d("get") get g() { return 1; }
            }
            test("runs", () => {
                const a: any = new A(3);
                expect([a.extra, a.x, a.f, a.n(), Object.keys(a), A.name, A.own() === A]).toEqual([1, 3, 2, "n n", ["x", "f", "extra"], "New", false]);
                expect(log).toEqual([
                    "eval field", "field,object,f,3,", "eval typed", "typed,object,typed,3,",
                    "eval first", "eval second", "eval param", "param,object,m,3,1", "second,object,m,3,true", "first,object,m,3,true",
                    "eval get", "get,object,g,3,false", "eval static", "static,function,s,3,",
                    "eval outer", "eval ctor", "ctor,function,undefined,3,0", "outer,function,undefined,1,",
                ]);
            });
        """, options(experimentalDecorators=True))

    def test_metadata_describes_the_declared_types(self):
        self.check("""import { C, Dep, Kind, type Shape } from "./dep";""" + LOG + """
            (Reflect as any).metadata = (key: string, value: any) => (_: any, name: any) => { log.push([String(name), key.slice(7), text(value)]); };
            const d: any = () => {};
            @C class A<T> {
                constructor(a: Dep, b: Shape, c?: string, ...rest: number[]) {}
                @d m(a: string | null, b: number | string, c: () => void, d: Date[], e: T, f: 1 | 2, g: { a: 1 }, h: bigint): Promise<void> { return null!; }
                @d async n(a, b = 1) {}
                @d f: boolean = true;
                @d set s(v: symbol) {}
            }
            class B { constructor(a: Dep) {} plain(a: string) {} }
            test("types", () => {
                expect(log).toEqual([
                    ["m", "returntype", "Promise"], ["m", "paramtypes", ["String", "Object", "Function", "Array", "Object", "Number", "Object", "BigInt"]], ["m", "type", "Function"],
                    ["n", "returntype", "Promise"], ["n", "paramtypes", ["Object", "Object"]], ["n", "type", "Function"],
                    ["f", "type", "Boolean"], ["s", "type", "Symbol"], ["s", "paramtypes", ["Symbol"]],
                    ["undefined", "paramtypes", ["Dep", "Object", "String", "Object"]],
                ]);
            });
        """, {**options(experimentalDecorators=True, emitDecoratorMetadata=True),
              "dep.ts": "export const C = (c: any) => {}; export class Dep {} export enum Kind { A } export interface Shape { a: 1 }"})

    def test_without_the_option_nothing_is_guessed(self):
        source = "const d: any = () => {};\n@d class A {}\ntest('a', () => {});"
        for files in ({}, options(experimentalDecorators=False)):
            with self.subTest(files=files):
                self.check(source, files, passed=0, bun=False, error="Unsupported character '@'")
        self.check("const d: any = () => {}; const A = class { @d m() {} }; test('a', () => {});", options(experimentalDecorators=True),
                   passed=0, bun=False, error="Unsupported decorator in a class expression")


class Vitest(ProjectCase):
    def test_a_field_without_a_value_follows_the_project(self):
        source = """
            const seen: any[] = [], note: any = (_: any, key: string) => { seen.push(key); };
            class A { @note typed?: string; @note value = 1; m(@note a: string) {} }
            test("ok", () => { expect([Object.keys(new A()), seen]).toEqual([KEYS, ["typed", "value", "m"]]); });
        """
        for define, keys in ((True, ["typed", "value"]), (False, ["value"])):
            with self.subTest(define=define):
                self.check({
                    "package.json": {"scripts": {"test": "vitest run"}, "type": "module"},
                    "node_modules/vitest/package.json": {"name": "vitest", "version": "3.2.4"},
                    "vitest.config.ts": "export default { test: { globals: true } };",
                    "tsconfig.json": {"compilerOptions": {"experimentalDecorators": True, "useDefineForClassFields": define}},
                    "a.test.ts": source.replace("KEYS", json.dumps(keys)),
                }, [("a.test.ts", "", "ok")])


if __name__ == "__main__":
    unittest.main()
