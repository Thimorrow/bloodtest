"""Hono, Yup, Valibot and snapshot parity in the standalone BloodJS engine.

Run after make bloodjs. Every source runs in the interpreter alone, so a
fallback to JavaScriptCore can never turn a missing feature into a pass.
"""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
HEAD = 'import { assertType, describe, expect, expectTypeOf, test, vi } from "vitest";\n'
VITEST = "// Vitest Snapshot v1, https://vitest.dev/guide/snapshot.html\n\n"
JEST = "// Jest Snapshot v1, https://jestjs.io/docs/snapshot-testing\n\n"
OLD_JEST = "// Jest Snapshot v1, https://goo.gl/fbAQLP\n\n"


class Wave8(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def write(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_files(self, *args):
        proc = subprocess.run(
            [BLOODJS, "--test", "--json", *args], cwd=self.dir,
            capture_output=True, text=True, timeout=60, check=False,
        )
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "bloodjs")
        self.assertEqual(proc.returncode, int(bool(report["failed"])), proc)
        return report

    def counts(self, report):
        return report["passed"], report["failed"], report["skipped"]

    def check(self, source, passed, head=HEAD, name="case.test.ts"):
        self.write(name, head + source)
        report = self.run_files(name)
        self.assertEqual(self.counts(report), (passed, 0, 0), report["errors"])

    def fails(self, cases, head=HEAD):
        """Run each body in its own test. All must fail with its message."""
        self.write("fail.test.ts", head + "".join(
            f"test('case {i}', async () => {{ {body} }});\n" for i, (body, _) in enumerate(cases)
        ))
        report = self.run_files("fail.test.ts")
        self.assertEqual(self.counts(report), (0, len(cases), 0), report)
        for (body, message), error in zip(cases, report["errors"]):
            with self.subTest(body=body):
                self.assertIn(message, error)


class Hono(Wave8):
    def test_instance_of(self):
        self.check("""
            test("alias", () => {
                const res = new Response("a");
                expect(res).instanceOf(Response);
                expect(res).not.instanceOf(Request);
                expect(new Date(0)).instanceOf(Date);
                expect("text").not.instanceOf(File);
            });
        """, 1)
        self.fails([
            ("expect(new Response('a')).instanceOf(Request)", "toBeInstanceOf"),
            ("expect(new Response('a')).not.instanceOf(Response)", "not.toBeInstanceOf"),
        ])

    def test_own_properties_on_web_objects(self):
        self.check("""
            test("defineProperty shadows an accessor without touching the slots", async () => {
                const res = new Response("body", { status: 201, headers: { a: "1" } });
                expect(Object.defineProperty(res, "status", { value: 500 })).toBe(res);
                expect(res.status).toBe(500);
                expect(() => { (res as any).status = 1; }).toThrow(TypeError);
                const copy = res.clone();
                expect(copy.status).toBe(201);
                expect(Object.getOwnPropertyDescriptor(copy, "status")).toBeUndefined();
                expect(copy.headers.get("a")).toBe("1");
                expect(await res.text()).toBe("body");
            });
            test("headers can be replaced by a guarded proxy", () => {
                const res = new Response(null, { headers: { a: "1" } });
                Object.defineProperty(res, "headers", { value: new Proxy(res.headers, {
                    get(target, key) {
                        if (key === "set") throw new TypeError("immutable");
                        return Reflect.get(target, key).bind(target);
                    },
                }), writable: false });
                expect(() => res.headers.set("a", "2")).toThrow("immutable");
                expect(res.headers.get("a")).toBe("1");
            });
            test("a proxied header list can seed new headers", () => {
                const source = new Headers({ a: "1", b: "2" });
                const bound = new Proxy(source, { get: (target, key) => {
                    const value = Reflect.get(target, key);
                    return typeof value === "function" ? value.bind(target) : value;
                } });
                expect([...new Headers(bound)]).toEqual([["a", "1"], ["b", "2"]]);
                expect(new Response(null, { headers: bound }).headers.get("b")).toBe("2");
                expect(new Headers(new Proxy({ c: "3" }, {})).get("c")).toBe("3");
            });
            test("descriptors", () => {
                for (const target of [new Response(), new Request("http://a/"), new Headers()] as any[]) {
                    expect(Object.keys(target)).toEqual([]);
                    let read = 0;
                    Object.defineProperties(target, {
                        plain: { value: 1, enumerable: true, writable: true, configurable: true },
                        lazy: { get() { read++; return this === target; }, configurable: true },
                    });
                    expect(target.plain).toBe(1);
                    expect(target.lazy).toBe(true);
                    expect(read).toBe(1);
                    expect(Object.getOwnPropertyDescriptor(target, "plain")).toEqual(
                        { value: 1, enumerable: true, writable: true, configurable: true });
                    expect(Object.getOwnPropertyDescriptor(target, "status")).toBeUndefined();
                    expect(Object.keys(Object.getOwnPropertyDescriptors(target))).toEqual(["plain", "lazy"]);
                    expect(Object.keys(target)).toEqual(["plain"]);
                    expect(Object.hasOwn(target, "lazy") && "plain" in target).toBe(true);
                    expect({ ...target }).toEqual({ plain: 1 });
                    target.extra = "x";
                    expect(target.extra).toBe("x");
                    expect(delete target.plain && Reflect.deleteProperty(target, "extra")).toBe(true);
                    expect(target.plain).toBeUndefined();
                    expect("extra" in target).toBe(false);
                    const symbol = Symbol("s");
                    expect(Reflect.defineProperty(target, symbol, { value: 2 })).toBe(true);
                    expect(target[symbol]).toBe(2);
                    expect(Reflect.defineProperty(target, symbol, { value: 3 })).toBe(false);
                    expect(() => Object.defineProperty(target, symbol, { value: 3 })).toThrow(TypeError);
                }
            });
            test("copies do not share properties", () => {
                const headers: any = new Headers({ a: "1" });
                headers.tag = 1;
                const copy: any = new Headers(headers);
                expect([copy.get("a"), copy.tag]).toEqual(["1", undefined]);
                const req: any = new Request("http://a/x");
                Object.defineProperty(req, "url", { value: "http://b/%FF" });
                expect(req.url).toBe("http://b/%FF");
                expect(new Request(req).url).toBe("http://a/x");
            });
            let kept: any;
            test("properties survive the test that adds them", () => {
                kept = new Response();
                kept.list = [{ n: 1 }];
            });
            test("and stay readable afterwards", () => expect(kept.list).toEqual([{ n: 1 }]));
        """, 7)
        self.fails([
            ("const r = new Response(); (r as any).status = 1", "read-only"),
            ("const r = new Request('http://a/'); (r as any).url = 'x'", "read-only"),
            ("const r = Object.freeze(new Response()); (r as any).x = 1", "not extensible"),
        ])

    TYPES = """
        test("types", () => {
            const fn = (a: number, b: string) => a;
            expectTypeOf(1).toEqualTypeOf<number>();
            expectTypeOf({ a: 1 }).toMatchTypeOf<{ a: number }>();
            expectTypeOf({ a: 1 }).toMatchObjectType<{ a: number }>();
            expectTypeOf(1).toExtend<number>();
            expectTypeOf("a").toBeString();
            expectTypeOf(1).toBeNumber();
            expectTypeOf(true).toBeBoolean();
            expectTypeOf({}).toBeObject();
            expectTypeOf([]).toBeArray();
            expectTypeOf(fn).toBeFunction();
            expectTypeOf(undefined as void).toBeVoid();
            expectTypeOf(null).toBeNull();
            expectTypeOf(undefined).toBeUndefined();
            expectTypeOf<any>().toBeAny();
            expectTypeOf<unknown>().toBeUnknown();
            expectTypeOf<never>().toBeNever();
            expectTypeOf<number | null>().toBeNullable();
            expectTypeOf(Symbol("a")).toBeSymbol();
            expectTypeOf(fn).parameter(0).toBeNumber();
            expectTypeOf(fn).parameters.toEqualTypeOf<[number, string]>();
            expectTypeOf(fn).returns.toBeNumber();
            expectTypeOf(fn).toBeCallableWith(1, "a");
            expectTypeOf([1]).items.toBeNumber();
            expectTypeOf(Promise.resolve(1)).resolves.toBeNumber();
            expectTypeOf(1).not.toBeString();
            expectTypeOf({ a: { b: 1 } }).toHaveProperty("a").toHaveProperty("b").toBeNumber();
            assertType<number>(1);
        });
    """

    def test_type_assertions(self):
        self.check(self.TYPES, 1)
        self.write("vitest.config.ts", "import { defineConfig } from 'vitest/config';\n"
                   "export default defineConfig({ test: { globals: true, include: ['g.test.ts'] } });\n")
        self.write("g.test.ts", self.TYPES)
        report = self.run_files("--config", "vitest.config.ts")
        self.assertEqual(self.counts(report), (1, 0, 0), report["errors"])

    def test_async_describe(self):
        for name, head, args in [
            ("vitest", 'import { describe, expect, test } from "vitest";\n', []),
            ("bun", 'import { describe, expect, test } from "bun:test";\n', []),
            ("bun preset", "", ["--framework", "bun"]),
            ("mocha", 'import { describe, it as test } from "mocha";\nimport assert from "node:assert";\n'
                      "const expect = a => ({ toEqual: b => assert.deepEqual(a, b) });\n", []),
        ]:
            with self.subTest(framework=name):
                self.write("suite.test.ts", head + """
                    const log: string[] = [];
                    describe("outer", async () => {
                        log.push("start");
                        test("before", () => {});
                        await Promise.resolve();
                        test("after", () => expect(log).toEqual(["start", "sibling"]));
                    });
                    describe("sibling", () => {
                        log.push("sibling");
                        test("runs", () => {});
                    });
                """)
                report = self.run_files(*args, "suite.test.ts")
                self.assertEqual(self.counts(report), (3, 0, 0), report["errors"])
                self.write("suite.test.ts", head + """
                    test("ok", () => {});
                    describe("broken", async () => { await null; throw Error("collect"); });
                """)
                report = self.run_files(*args, "suite.test.ts")
                self.assertGreater(report["failed"], 0)
                self.assertIn("collect", "\n".join(report["errors"]))

    def test_web_method_metadata(self):
        expected = {
            "Response": "text:0 json:0 arrayBuffer:0 bytes:0 formData:0 clone:0",
            "Request": "text:0 json:0 arrayBuffer:0 bytes:0 formData:0 clone:0",
            "Headers": "append:2 set:2 get:1 has:1 delete:1 forEach:1 getSetCookie:0 keys:0 values:0 entries:0",
            "FormData": "append:2 set:2 get:1 getAll:1 has:1 delete:1 forEach:1 entries:0",
            "URLSearchParams": "append:2 set:2 get:1 getAll:1 has:1 delete:1 forEach:1 sort:0 toString:0",
            "URL": "toString:0 toJSON:0",
            "EventTarget": "addEventListener:2 removeEventListener:2 dispatchEvent:1",
        }
        self.check(f"const expected = {json.dumps(expected)};" + """
            test("names and lengths", () => {
                for (const [owner, methods] of Object.entries(expected)) {
                    const proto = (globalThis as any)[owner].prototype;
                    expect(methods.split(" ").map(m => m.split(":")[0]).map(m => proto[m].name + ":" + proto[m].length).join(" ")).toBe(methods);
                }
                expect(new Response("a").text.name).toBe("text");
            });
            test("detached methods keep their brand check", async () => {
                expect(await Response.prototype.text.call(new Response("a"))).toBe("a");
                await expect(Response.prototype.text.call({} as any)).rejects.toThrow(TypeError);
                expect(URL.prototype.toString.call(new URL("http://a"))).toBe("http://a/");
                expect(() => URL.prototype.toString.call({})).toThrow(TypeError);
            });
        """, 2)


class Yup(Wave8):
    def test_destructuring_assignment(self):
        self.check("""
            test("single statement body", () => {
                let value: any = 0, schema: any, message: any = "old";
                const config: any = [1, 2];
                if (Array.isArray(config)) [value, schema, message = ''] = config;
                expect([value, schema, message]).toEqual([1, 2, ""]);
                for (const row of [[3], [4, 5]] as any[]) [value, schema = "d"] = row;
                expect([value, schema]).toEqual([4, 5]);
                if (!value) [value = 9] = []; else [value = 8] = [];
                expect(value).toBe(8);
            });
            test("objects", () => {
                let a: any, b: any, rest: any;
                ({ a, b = 1 } = { a: 3 } as any);
                expect([a, b]).toEqual([3, 1]);
                ({ x: a = 4, ["y" + 1]: b = 5, ...rest } = { y1: undefined, z: 6 } as any);
                expect([a, b, rest]).toEqual([4, 5, { z: 6 }]);
                ({ x: [a, b = 2] = [9] } = {} as any);
                expect([a, b]).toEqual([9, 2]);
            });
            test("nested patterns, rest and members", () => {
                let a: any, b: any, tail: any;
                const o: any = {};
                [{ a = 4 }, [b = 5] = [], ...tail] = [{}, undefined, 7, 8] as any;
                expect([a, b, tail]).toEqual([4, 5, [7, 8]]);
                [o.x = 1, o["y"] = 2, , ...[a, b = 3]] = [undefined, 6, 7, 8] as any;
                expect([o, a, b]).toEqual([{ x: 1, y: 6 }, 8, 3]);
                [{ deep: { n: a = 1 } = {} }] = [{}] as any;
                expect(a).toBe(1);
                [a = b, b = a] = [];
                expect([a, b]).toEqual([3, 3]);
            });
            test("values, laziness and names", async () => {
                let a: any, b: any, calls = 0;
                const source = [1];
                expect([a, b = 2] = source).toBe(source);
                [a = calls++, b = null] = [0, null] as any;
                expect([a, b, calls]).toEqual([0, null, 0]);
                [a = () => {}] = [];
                expect(a.name).toBe("a");
                [a, b = 7] = await Promise.resolve([6]);
                expect([a, b]).toEqual([6, 7]);
                [a, b = 1] = new Set(["x"]);
                expect([a, b]).toEqual(["x", 1]);
                expect(() => { [a = 1] = undefined as any; }).toThrow(TypeError);
            });
            test("iterators close after a partial read", () => {
                let a: any, closed = 0;
                const it = { [Symbol.iterator]: () => ({ next: () => ({ value: undefined, done: false }), return() { closed++; return {}; } }) };
                [a = 1] = it as any;
                expect([a, closed]).toEqual([1, 1]);
                expect(() => { [a = (() => { throw Error("default"); })()] = it as any; }).toThrow("default");
                expect(closed).toBe(2);
            });
            test("array literals stay literals", () => {
                const a = 1;
                expect([[a], { a }, ...[2]]).toEqual([[1], { a: 1 }, 2]);
                expect([[1, 2][1] === 2, [a] == null]).toEqual([true, false]);
            });
        """, 6)

    def test_invalid_targets_are_still_rejected(self):
        for code in ["[a = 1, 2] = [];", "[...a, b = 1] = [];", "[f() = 1] = [];", "[[a + 1]] = [[1]];",
                     "({ a: [1] } = {});", "[(a = 1), b = 2] = [];"]:
            with self.subTest(code=code):
                self.write("bad.test.ts", HEAD + f"let a, b; const f = () => 1; test('x', () => {{ {code} }});")
                report = self.run_files("bad.test.ts")
                self.assertEqual(self.counts(report), (0, 1, 0), report)

    def test_emitted_patterns(self):
        self.write("in.ts", "let a, b, r;\nif (true) [a, { x: b = 2 } = {}, , ...r] = [1, , 3, 4];\n"
                   "({ y: [a = 5] } = { y: [] });\nconsole.log(JSON.stringify([a, b, r]));\n")
        out = self.dir / "out.mjs"
        subprocess.run([ROOT / "bloodpack", "in.ts", "-o", out], cwd=self.dir, check=True,
                       capture_output=True, timeout=60)
        runs = [subprocess.run([BLOODJS, path], cwd=self.dir, capture_output=True, text=True,
                               timeout=60, check=True).stdout for path in ("in.ts", "out.mjs")]
        self.assertEqual(runs, ["[5,2,[4]]\n"] * 2)

    def test_default_exports_merge_with_types(self):
        self.write("schema.ts", """
            export default interface Schema<T> extends Base<T> { method(): T; }
            interface Base<T> { base?: T }
            export default class Schema<T> { value = 1 as T; }
            export default interface Schema<T> { other: T }
        """)
        self.write("abstract.ts", "export default abstract class Shape { abstract area(): number; kind = 's'; }\n"
                   "export default interface Shape { x?: number }\n")
        self.write("create.ts", """
            export default function create(a: string): string;
            export default function create(a: number): number;
            export default function create(a: any) { return a; }
        """)
        self.write("types.ts", "export default interface Only { a: number }\nexport const value = 2;\n")
        self.write("names.ts", "class A { n = 3 }\ninterface B {}\nexport type { B as default } from './types';\n"
                   "export { A as default };\n")
        self.check("""
            import Schema from "./schema";
            import Shape from "./abstract";
            import create from "./create";
            import type Only from "./types";
            import { value } from "./types";
            import A from "./names";
            test("runtime defaults", () => {
                const only: Only = { a: value };
                expect([new Schema().value, new (class extends Shape { area() { return 1; } })().kind, create("x"), only.a, new A().n])
                    .toEqual([1, "s", "x", 2, 3]);
            });
        """, 1)

    def test_genuine_duplicate_defaults_fail(self):
        for code in [
            "export default class A {}\nexport default class B {}",
            "export default interface A {}\nexport default 1;\nexport default 2;",
            "export default function f(a: string): void;\nexport default function f(a: any) {}\nexport default 1;",
            "const a = 1;\nexport default interface A {}\nexport { a as default };\nexport default a;",
        ]:
            with self.subTest(code=code):
                self.write("dup.ts", code)
                self.write("dup.test.ts", HEAD + "import x from './dup'; test('x', () => { x; });")
                report = self.run_files("dup.test.ts")
                self.assertEqual(self.counts(report), (0, 1, 0), report)
                self.assertIn("Duplicate export 'default'", report["errors"][0])
        self.write("dup.ts", "export default function f(a: string): void;\nexport default function g() {}")
        self.assertIn("Expected implementation for 'f'", self.run_files("dup.test.ts")["errors"][0])

    def test_to_be_one_of(self):
        self.check("""
            test("matches", () => {
                expect(1).toBeOneOf([1, 2]);
                expect({ a: 1 }).toBeOneOf([0, { a: 1 }]);
                expect("c").not.toBeOneOf(["a", "b"]);
                expect(2).toBeOneOf(new Set([2]));
            });
            test("expect.any accepts a class", () => {
                class Base {}
                class Derived extends Base {}
                expect({ a: new Derived() }).toEqual({ a: expect.any(Base) });
                expect([new Base(), {}, null]).not.toEqual([expect.any(Derived), expect.anything(), null]);
                expect({ a: new Base() }).toMatchInlineSnapshot({ a: expect.any(Base) }, `
                  {
                    "a": Any<Base>,
                  }
                `);
            });
            test("asymmetric", () => {
                expect({ a: 1, b: ["x"] }).toEqual({ a: expect.toBeOneOf([1, 2]), b: [expect.not.toBeOneOf(["y"])] });
                expect({ a: 3 }).not.toEqual({ a: expect.toBeOneOf([1, 2]) });
            });
        """, 3)
        self.fails([
            ("expect(3).toBeOneOf([1, 2])", "toBeOneOf"),
            ("expect(1).not.toBeOneOf([1, 2])", "not.toBeOneOf"),
            ("expect(1).toBeOneOf(1 as any)", "array or Set"),
        ])

    def test_class_has_instance(self):
        self.check("""
            class Plain { [Symbol.toStringTag] = "Error"; }
            class Failure extends Error {
                static [Symbol.hasInstance](value: any) {
                    return Plain[Symbol.hasInstance](value) || super[Symbol.hasInstance](value);
                }
            }
            test("a static method decides", () => {
                expect(new Plain()).toBeInstanceOf(Failure);
                expect(new Failure() instanceof Failure).toBe(true);
                expect(new Error()).not.toBeInstanceOf(Failure);
                expect({} instanceof Failure).toBe(false);
            });
        """, 1)

    def test_mock_constructors(self):
        self.check("""
            test("function implementation", () => {
                const F: any = vi.fn(function (this: any, x: number) { this.x = x; });
                const a = new F(3), b = new F(4);
                expect([a.x, b.x]).toEqual([3, 4]);
                expect(a instanceof F).toBe(true);
                expect(a).toBeInstanceOf(F);
                expect({}).not.toBeInstanceOf(F);
                expect(F).toHaveBeenCalledTimes(2);
                expect(F).toHaveBeenLastCalledWith(4);
                expect(F.mock.instances).toEqual([a, b]);
                expect(F.mock.instances[1]).toBe(b);
                expect(F.mock.contexts[0]).toBe(a);
                expect(F.mock.results[0].value).toBe(a);
                F.mockClear();
                expect(F.mock.instances).toEqual([]);
            });
            test("class implementation", () => {
                class Real { constructor(public n: number) {} twice() { return this.n * 2; } }
                const Mocked: any = vi.fn(Real as any);
                const item = new Mocked(4);
                expect(item.twice()).toBe(8);
                expect(item instanceof Real && item instanceof Mocked).toBe(true);
                expect(Mocked).toHaveBeenCalledWith(4);
            });
            test("no implementation returns this", () => {
                const F: any = vi.fn();
                F.prototype.hello = function () { return "hi"; };
                const item = new F(1);
                expect(typeof item).toBe("object");
                expect(item.hello()).toBe("hi");
                expect(item.constructor).toBe(F);
                expect(item instanceof F).toBe(true);
                expect(new (vi.fn())()).toEqual({});
            });
            test("returned objects and once queues", () => {
                const made = { made: true };
                const F: any = vi.fn(function () { return made; }).mockImplementationOnce(function (this: any) { this.first = 1; });
                expect(new F().first).toBe(1);
                expect(new F()).toBe(made);
                expect(F.mock.instances[1]).toBe(made);
                const G: any = vi.fn().mockImplementation(class { m() { return 5; } } as any);
                expect(new G().m()).toBe(5);
            });
            test("throws are recorded", () => {
                const F: any = vi.fn(function () { throw Error("ctor"); });
                expect(() => new F()).toThrow("ctor");
                expect(F.mock.results[0].type).toBe("throw");
                const arrow: any = vi.fn(() => ({}));
                expect(() => new arrow()).toThrow(TypeError);
                expect(arrow).toHaveBeenCalledTimes(1);
            });
            test("a library symbol is absent from a mock", () => {
                expect((vi.fn() as any)[Symbol("composed")]).toBeUndefined();
            });
            let Shared: any;
            test("a shared mock keeps its prototype", () => { Shared = vi.fn(); new Shared(); });
            test("across tests", () => expect(new Shared() instanceof Shared).toBe(true));
        """, 8)
        self.fails([
            ("const f: any = vi.fn(); f(); new f(); f.mock.instances", "'instances'"),
            ("new (vi.fn().mock as any)()", "not a constructor"),
        ])


class Valibot(Wave8):
    def test_url_subclasses(self):
        self.check("""
            class CustomURL extends URL {
                extra = 1;
                get first() { return this.pathname.split("/")[1]; }
                static make(path: string) { return new this(path, "https://a.b"); }
            }
            test("instances behave as URLs", () => {
                const url = new CustomURL("https://u:p@a.b:81/c/d?x=1#h");
                expect([url.href, url.host, url.first, url.extra]).toEqual(["https://u:p@a.b:81/c/d?x=1#h", "a.b:81", "c", 1]);
                expect(url instanceof CustomURL && url instanceof URL).toBe(true);
                expect(url).toBeInstanceOf(URL);
                expect(url.constructor).toBe(CustomURL);
                expect([String(url), `${url}`, url.toString(), JSON.stringify({ url })])
                    .toEqual([url.href, url.href, url.href, JSON.stringify({ url: url.href })]);
                url.searchParams.set("x", "2");
                url.pathname = "/e";
                expect(url.href).toBe("https://u:p@a.b:81/e?x=2#h");
                expect(Object.keys(url)).toEqual(["extra"]);
                expect(new URL("/z", url).href).toBe("https://u:p@a.b:81/z");
                expect(() => { (url as any).origin = "x"; }).toThrow(TypeError);
            });
            test("statics, equality and errors", () => {
                expect(CustomURL.make("/p").href).toBe("https://a.b/p");
                expect(CustomURL.canParse("nope")).toBe(false);
                expect(new CustomURL("http://a")).toEqual(new CustomURL("http://a"));
                expect(new CustomURL("http://a")).not.toEqual(new CustomURL("http://b"));
                expect(() => new CustomURL("nope")).toThrow(TypeError);
            });
            test("derived constructors and overrides", () => {
                const spy = vi.fn();
                class Logged extends CustomURL {
                    constructor(input: string) { spy(input); super(input); }
                    get href() { return "<" + super.href + ">"; }
                    toString() { return "custom"; }
                }
                const url = new Logged("http://a/b");
                expect([url.href, `${url}`, url.pathname]).toEqual(["<http://a/b>", "custom", "/b"]);
                expect(spy).toHaveBeenCalledWith("http://a/b");
            });
            test("URLSearchParams", () => {
                class Query extends URLSearchParams { count() { return [...this].length; } }
                const query = new Query("a=1&b=2");
                expect([query.count(), query.get("b"), query instanceof URLSearchParams]).toEqual([2, "2", true]);
                expect(query).toBeInstanceOf(URLSearchParams);
            });
        """, 4)

    def test_date_coercion(self):
        self.check("""
            const time = (x: any) => new Date(x).getTime();
            test("objects convert once", () => {
                const log: string[] = [];
                expect(time({ valueOf() { log.push("v"); return 5; }, toString() { log.push("s"); return "x"; } })).toBe(5);
                expect(log).toEqual(["v"]);
                expect(time({ toString: () => "2020-01-01T00:00:00Z" })).toBe(1577836800000);
                expect(time({ [Symbol.toPrimitive]: (hint: string) => hint === "default" ? 7 : 0 })).toBe(7);
                expect(time({ valueOf: () => true })).toBe(1);
                expect(time({ valueOf: () => null })).toBe(0);
                expect(time(new Date(9))).toBe(9);
                expect(time(new (class extends Date {})(8))).toBe(8);
                expect(new Date({ valueOf: () => 2020 } as any, 0, 2).getUTCFullYear()).toBe(2020);
            });
            test("other values are invalid dates", () => {
                class A2 {}
                for (const value of [{}, [], () => {}, () => 12, function f1() { return 2020; }, A2, new A2(), Date, new Map(),
                    { valueOf: () => undefined }, { valueOf: () => NaN }, { [Symbol.toStringTag]: "T2020" }]) {
                    const date = new Date(value as any);
                    expect(date).toBeInstanceOf(Date);
                    expect(date.getTime()).toBeNaN();
                }
            });
            test("conversion errors propagate", () => {
                expect(() => time({ valueOf() { throw Error("convert"); } })).toThrow("convert");
                expect(() => time({ valueOf: () => 1n })).toThrow(TypeError);
                expect(() => time({ valueOf: () => ({}), toString: () => ({}) })).toThrow(TypeError);
            });
        """, 3)

    def test_url_global_can_be_replaced(self):
        self.check("""
            const original = globalThis.URL;
            test("assignment", () => {
                (globalThis as any).URL = undefined;
                expect(typeof URL).toBe("undefined");
                expect(() => new URL("http://a")).toThrow(TypeError);
                globalThis.URL = original;
                expect(new URL("http://a").href).toBe("http://a/");
            });
            test("delete and descriptor", () => {
                const saved = Object.getOwnPropertyDescriptor(globalThis, "URL")!;
                expect(saved).toEqual({ value: original, writable: true, enumerable: false, configurable: true });
                expect(Reflect.deleteProperty(globalThis, "URL")).toBe(true);
                expect([typeof URL, "URL" in globalThis, globalThis.URL]).toEqual(["undefined", false, undefined]);
                expect(() => URL).toThrow(ReferenceError);
                Object.defineProperty(globalThis, "URL", saved);
                expect(URL).toBe(original);
                expect(delete (globalThis as any).URL).toBe(true);
                expect(typeof URL).toBe("undefined");
                globalThis.URL = original;
                expect(new URL("http://b").host).toBe("b");
            });
            test("a partial redefinition keeps the attributes", () => {
                Object.defineProperty(globalThis, "URL", { value: 1 });
                expect(URL).toBe(1);
                Object.defineProperty(globalThis, "URL", { value: original });
                expect(URL).toBe(original);
            });
            test("stubGlobal", () => {
                const seen = vi.fn();
                class MockURL extends globalThis.URL { constructor(input: string) { seen(input); super(input); } }
                Object.defineProperty(MockURL, "canParse", { value: undefined });
                vi.stubGlobal("URL", MockURL);
                expect(typeof URL.canParse).toBe("undefined");
                expect(new URL("http://a/b").pathname).toBe("/b");
                expect(seen).toHaveBeenCalledTimes(1);
                vi.stubGlobal("URL", undefined);
                expect(typeof URL).toBe("undefined");
                vi.unstubAllGlobals();
                expect(URL).toBe(original);
                expect(globalThis.URL).toBe(original);
                vi.stubGlobal("Headers", 1);
                delete (globalThis as any).Headers;
                expect(typeof Headers).toBe("undefined");
                vi.unstubAllGlobals();
                expect(new Headers({ a: "1" }).get("a")).toBe("1");
            });
            test("Object.prototype pollution can be undone", () => {
                Object.defineProperty(Object.prototype, "polluted", { value: 1, configurable: true });
                expect((Object.prototype as any).polluted).toBe(1);
                expect(Reflect.deleteProperty(Object.prototype, "polluted")).toBe(true);
                expect((Object.prototype as any).polluted).toBeUndefined();
            });
            test("fixed globals", () => {
                expect(Reflect.deleteProperty(globalThis, "undefined")).toBe(false);
                expect(() => { delete (globalThis as any).NaN; }).toThrow(TypeError);
            });
        """, 6)


class Snapshots(Wave8):
    def test_thrown_inline_snapshots(self):
        self.check("""
            class Custom extends Error { name = "Custom"; }
            const raise = (error: any) => () => { throw error; };
            test("vitest prints the error", async () => {
                expect(raise(new Error("boom"))).toThrowErrorMatchingInlineSnapshot(`[Error: boom]`);
                expect(raise(new TypeError('Role "a"'))).toThrowErrorMatchingInlineSnapshot(`[TypeError: Role "a"]`);
                expect(raise(new Custom("c"))).toThrowErrorMatchingInlineSnapshot(`[Custom: c]`);
                expect(raise(new Error("one\\ntwo"))).toThrowErrorMatchingInlineSnapshot(`
                  [Error: one
                  two]
                `);
                expect(raise("text")).toThrowErrorMatchingInlineSnapshot(`"text"`);
                expect(raise(new Error("boom"))).not.toThrowErrorMatchingInlineSnapshot(`[Error: bang]`);
                await expect(Promise.reject(new Error("late"))).rejects.toThrowErrorMatchingInlineSnapshot(`[Error: late]`);
            });
        """, 1)
        throwing = "expect(() => { throw Error('a') })"
        self.fails([
            (throwing + ".toThrowErrorMatchingInlineSnapshot(`[Error: b]`)", "Inline snapshot mismatch"),
            (throwing + ".toThrowErrorMatchingInlineSnapshot(`[TypeError: a]`)", "Received: [Error: a]"),
            (throwing + ".toThrowErrorMatchingInlineSnapshot(`\"a\"`)", "Inline snapshot mismatch"),
            (throwing + ".not.toThrowErrorMatchingInlineSnapshot(`[Error: a]`)", "unexpectedly matched"),
            (throwing + ".toThrowErrorMatchingInlineSnapshot()", "existing inline snapshot"),
            ("expect(() => {}).toThrowErrorMatchingInlineSnapshot(`[Error: a]`)", "Expected function to throw"),
            ("expect(() => {}).not.toThrowErrorMatchingInlineSnapshot(`[Error: a]`)", "Expected function to throw"),
            ("expect(1).toThrowErrorMatchingInlineSnapshot(`1`)", "expects a function"),
        ])
        # Jest prints only the message.
        self.check("""
            test("jest", () => {
                expect(() => { throw new TypeError("boom"); }).toThrowErrorMatchingInlineSnapshot(`"boom"`);
            });
        """, 1, head="", name="plain.test.js")

    def test_inline_values(self):
        self.check("""
            class Point { constructor(public y = 1, public x = 2) {} }
            const cycle: any = { name: "c" }; cycle.self = cycle;
            test("values", () => {
                expect("line").toMatchInlineSnapshot(`"line"`);
                expect([1, -0, 3n, null, undefined, true, , "a\\nb"]).toMatchInlineSnapshot(`
                  [
                    1,
                    -0,
                    3n,
                    null,
                    undefined,
                    true,
                    ,
                    "a
                  b",
                  ]
                `);
                expect({ b: new Date(0), a: [/a+/g, () => {}, Symbol("s")], "c-d": {}, e: [] }).toMatchInlineSnapshot(`
                  {
                    "a": [
                      /a\\\\+/g,
                      [Function],
                      Symbol(s),
                    ],
                    "b": 1970-01-01T00:00:00.000Z,
                    "c-d": {},
                    "e": [],
                  }
                `);
                expect([new Point(), new Map([["k", new Set([1])]]), new Uint8Array([7]), new Error("m")]).toMatchInlineSnapshot(`
                  [
                    Point {
                      "x": 2,
                      "y": 1,
                    },
                    Map {
                      "k" => Set {
                        1,
                      },
                    },
                    Uint8Array [
                      7,
                    ],
                    [Error: m],
                  ]
                `);
                expect(cycle).toMatchInlineSnapshot(`
                  {
                    "name": "c",
                    "self": [Circular],
                  }
                `);
                expect({ toJSON: () => ({ json: 1 }) }).toMatchInlineSnapshot(`
                  {
                    "json": 1,
                  }
                `);
                expect({ id: 5, tag: "a" }).toMatchInlineSnapshot({ id: expect.any(Number) }, `
                  {
                    "id": Any<Number>,
                    "tag": "a",
                  }
                `);
            });
        """, 1)
        self.fails([
            ("expect({ a: 1 }).toMatchInlineSnapshot(`{}`)", "Inline snapshot mismatch"),
            ("expect(1).not.toMatchInlineSnapshot(`2`)", "cannot be used with not"),
            ("expect(1).toMatchInlineSnapshot()", "existing inline snapshot"),
            ("expect(vi.fn()).toMatchInlineSnapshot(`[MockFunction]`)", "Unsupported snapshot value"),
            ("expect({ id: 'x' }).toMatchInlineSnapshot({ id: expect.any(Number) }, `{}`)", "properties do not match"),
        ])

    SOURCE = r"""
        describe("group", () => {
            test("row `a` > b", async () => {
                expect({ id: 5, tags: ["x"] }).toMatchSnapshot({ id: expect.any(Number) });
                expect("a\nb").toMatchSnapshot("hint");
                expect(1).toMatchInlineSnapshot(`1`);
                expect(() => { throw new TypeError("bad"); }).toThrowErrorMatchingSnapshot();
                await expect(Promise.resolve([2])).resolves.toMatchSnapshot();
            });
        });
        test("escapes", () => expect("`${x}\\").toMatchSnapshot());
    """
    VITEST_DATA = r"""exports[`escapes 1`] = `"\`\${x}\\"`;

exports[`group > row \`a\` > b 1`] = `
{
  "id": Any<Number>,
  "tags": [
    "x",
  ],
}
`;

exports[`group > row \`a\` > b 3`] = `[TypeError: bad]`;

exports[`group > row \`a\` > b 4`] = `
[
  2,
]
`;

exports[`group > row \`a\` > b > hint 1`] = `
"a
b"
`;
"""
    JEST_DATA = (VITEST_DATA.replace("group > row", "group row").replace("b > hint", "b: hint")
                 .replace("[TypeError: bad]", '"bad"'))

    def snapshot(self, source, data=None, head=HEAD):
        self.write("case.test.ts", head + source)
        return self.dir / "__snapshots__" / "case.test.ts.snap" if data is None else \
            self.write("__snapshots__/case.test.ts.snap", data)

    def test_files_match_without_being_written(self):
        legacy = self.JEST_DATA.replace("`\n{", "`\nObject {").replace("[\n", "Array [\n")
        for name, data in [("vitest", VITEST + self.VITEST_DATA), ("jest", JEST + self.JEST_DATA),
                           ("old jest", OLD_JEST + legacy),
                           ("crlf", (VITEST + self.VITEST_DATA).replace("\n", "\r\n"))]:
            with self.subTest(format=name):
                path = self.dir / "__snapshots__" / "case.test.ts.snap"
                path.parent.mkdir(exist_ok=True)
                self.write("case.test.ts", HEAD + self.SOURCE)
                path.write_bytes(data.encode())
                report = self.run_files("case.test.ts")
                self.assertEqual(self.counts(report), (2, 0, 0), report["errors"])
                changed = data.replace('"x"', '"y"').encode()
                path.write_bytes(changed)
                report = self.run_files("case.test.ts")
                self.assertEqual(self.counts(report), (1, 1, 0), report)
                self.assertIn("Snapshot mismatch", report["errors"][0])
                self.assertEqual(path.read_bytes(), changed)

    def test_missing_and_invalid_files(self):
        source = "test('a', () => { expect(1).toMatchSnapshot(); });"
        path = self.snapshot(source)
        report = self.run_files("case.test.ts")
        self.assertEqual(self.counts(report), (0, 1, 0), report)
        self.assertIn("Missing snapshot file", report["errors"][0])
        self.assertFalse(path.parent.exists())
        entry = "exports[`a 1`] = `1`;\n"
        for data, message in [
            (VITEST + "exports[`b 1`] = `1`;\n", "Missing snapshot: a 1"),
            (entry, "Invalid snapshot header"),
            (VITEST.replace("v1", "v2") + entry, "Invalid snapshot header"),
            (VITEST + entry + "console.log('run');", "Invalid snapshot data"),
            (VITEST + entry + entry, "Invalid snapshot data"),
            (VITEST + "exports[`a 1`] = `${1}`;\n", "Invalid snapshot data"),
        ]:
            with self.subTest(data=data):
                self.snapshot(source, data)
                report = self.run_files("case.test.ts")
                self.assertEqual(self.counts(report), (0, 1, 0), report)
                self.assertIn(message, report["errors"][0])
                self.assertEqual(path.read_text(), data)

    def test_counters_span_tests_with_one_title(self):
        self.snapshot("""
            test("same", () => { expect(1).toMatchSnapshot(); expect(2).toMatchSnapshot(); });
            test("same", () => { expect(3).toMatchSnapshot(); });
        """, VITEST + "".join(f"exports[`same {i}`] = `{i}`;\n\n" for i in (1, 2, 3)))
        report = self.run_files("case.test.ts")
        self.assertEqual(self.counts(report), (2, 0, 0), report["errors"])

    def test_dynamic_callback_loads_snapshots(self):
        self.snapshot("""
            test("saved", eval("() => expect(1).toMatchSnapshot()"));
            test("fn", new Function("expect", "expect(2).toMatchSnapshot()").bind(null, expect));
        """, VITEST + "exports[`saved 1`] = `1`;\n\nexports[`fn 1`] = `2`;\n")
        report = self.run_files("case.test.ts")
        self.assertEqual(self.counts(report), (2, 0, 0), report["errors"])

    def test_empty_to_be_one_of_and_compression_buffer_copy(self):
        self.write("review_fixes.test.ts", """
            import { test, expect } from "vitest";
            test("empty toBeOneOf rejects values", () => {
                expect({ value: 123 }).not.toEqual({ value: expect.toBeOneOf([]) });
                expect({ value: 123 }).not.toEqual({ value: expect.toBeOneOf(new Set()) });
                expect({ value: 123 }).toEqual({ value: expect.not.toBeOneOf([]) });
                expect({ value: 123 }).toEqual({ value: expect.toBeOneOf([123]) });
            });
            test("CompressionStream copies chunk bytes before write settles", async () => {
                const cs = new CompressionStream("gzip");
                const ds = new DecompressionStream("gzip");
                const readable = cs.readable.pipeThrough(ds);
                const writer = cs.writable.getWriter();
                const chunk = new Uint8Array([104, 101, 108, 108, 111]);
                const reader = readable.getReader();
                const out = [];
                const drain = (async () => {
                    while (true) {
                        const { done, value } = await reader.read();
                        if (done) break;
                        out.push(...value);
                    }
                })();
                await writer.write(chunk);
                chunk.fill(88);
                await writer.close();
                await drain;
                expect(new TextDecoder().decode(new Uint8Array(out))).toBe("hello");
            });
        """)
        report = self.run_files("review_fixes.test.ts")
        self.assertEqual(self.counts(report), (2, 0, 0), report["errors"])


if __name__ == "__main__":
    unittest.main()
