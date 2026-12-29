"""Wave 7 quick wins: process EventEmitter, writable globals, WeakMap/WeakSet prototypes, script `this`, and unused TS type imports."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")


class Wave7QuickWins(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def run_js(self, tool, path, status=0):
        proc = subprocess.run(
            [tool, str(path)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def test_process_is_event_emitter(self):
        script = self.write("proc.mjs", """
            import EventEmitter from "node:events";
            const log = [];
            const fn = (a, b) => log.push(`on:${a}:${b}`);
            process.on("custom", fn);
            process.once("custom", (a) => log.push(`once:${a}`));
            log.push("isEE:" + (process instanceof EventEmitter));
            log.push("count1:" + process.listenerCount("custom"));
            log.push("listeners:" + process.listeners("custom").length);
            log.push("raw:" + process.rawListeners("custom").length);
            process.emit("custom", 1, 2);
            process.emit("custom", 3, 4);
            log.push("count2:" + process.listenerCount("custom"));
            process.removeAllListeners("custom");
            log.push("count3:" + process.listenerCount("custom"));
            console.log(JSON.stringify(log));
        """)
        out = json.loads(self.run_js(BLOODJS, script))
        self.assertEqual(out, [
            "isEE:true",
            "count1:2",
            "listeners:2",
            "raw:2",
            "on:1:2",
            "once:1",
            "on:3:4",
            "count2:1",
            "count3:0",
        ])
        if NODE:
            self.assertEqual(json.loads(self.run_js(NODE, script)), out)

    def test_writable_builtin_globals_and_mock_date_prototype(self):
        script = self.write("date_mock.js", """
            const RealDate = Date;
            function MockDate() {
                return new RealDate(1700000000000);
            }
            MockDate.prototype = RealDate.prototype;
            Date = MockDate;
            const d = new Date();
            const isMock = d instanceof MockDate;
            const isReal = d instanceof RealDate;
            const sameGlobal = globalThis.Date === MockDate;
            Date = RealDate;
            console.log(JSON.stringify([d.getTime(), isMock, isReal, sameGlobal, Date === RealDate]));
        """)
        out = json.loads(self.run_js(BLOODJS, script))
        self.assertEqual(out, [1700000000000, True, True, True, True])
        if NODE:
            self.assertEqual(json.loads(self.run_js(NODE, script)), out)

    def test_weakmap_and_weakset_prototype_methods(self):
        script = self.write("weak_proto.mjs", """
            const wm = new WeakMap();
            const ws = new WeakSet();
            const k1 = {};
            const k2 = {};
            WeakMap.prototype.set.call(wm, k1, 42);
            WeakSet.prototype.add.call(ws, k1);
            const res = {
                wmHas: WeakMap.prototype.has.call(wm, k1),
                wmHasMissing: WeakMap.prototype.has.call(wm, k2),
                wmGet: WeakMap.prototype.get.call(wm, k1),
                wmDel: WeakMap.prototype.delete.call(wm, k1),
                wmAfterDel: WeakMap.prototype.has.call(wm, k1),
                wsHas: WeakSet.prototype.has.call(ws, k1),
                wsDel: WeakSet.prototype.delete.call(ws, k1),
                wsAfterDel: WeakSet.prototype.has.call(ws, k1),
                names: [WeakMap.prototype.has.name, WeakMap.prototype.has.length, WeakSet.prototype.add.name, WeakSet.prototype.add.length],
            };
            console.log(JSON.stringify(res));
        """)
        out = json.loads(self.run_js(BLOODJS, script))
        self.assertEqual(out, {
            "wmHas": True,
            "wmHasMissing": False,
            "wmGet": 42,
            "wmDel": True,
            "wmAfterDel": False,
            "wsHas": True,
            "wsDel": True,
            "wsAfterDel": False,
            "names": ["has", 1, "add", 1],
        })
        if NODE:
            self.assertEqual(json.loads(self.run_js(NODE, script)), out)

    def test_top_level_script_this_and_global_getter(self):
        for prefix in ("", '"use strict";\n'):
            with self.subTest(strict=bool(prefix)):
                script = self.write("top_this.js", prefix + """
                    var count = 0;
                    Object.defineProperties(this, {
                        x: { value: 1 },
                        y: { get() { count++; return 2; } },
                    });
                    this.z = 3;
                    var prev = this.z++;
                    console.log(JSON.stringify([this === globalThis, typeof x, typeof y, count, prev, this.z]));
                """)
                out = json.loads(self.run_js(BLOODJS, script))
                self.assertEqual(out, [True, "number", "number", 1, 3, 4])

    def test_function_prototype_instanceof_and_unused_ts_type_import(self):
        script = self.write("fp.js", """
            Function.prototype.prototype = true;
            console.log(JSON.stringify([0 instanceof Function.prototype, "a" instanceof Function.prototype]));
        """)
        self.assertEqual(json.loads(self.run_js(BLOODJS, script)), [False, False])

        self.write("types.ts", "export type UnusedType = { id: number }; export const live = 7;")
        self.write("barrel.ts", 'export * from "./types";')
        case = self.write("unused.test.ts", """
            import { test, expect, vi } from "vitest";
            import { UnusedType, live } from "./barrel";
            vi.setConfig({ testTimeout: 2000 });
            test("unused type import elided", () => {
                expect(live).toBe(7);
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_sparse_array_chain_jest_genmock_and_tobe_message(self):
        case = self.write("dayjs_compat.test.js", """
            test("sparse join, genMockFunction, toBe message, console.warn", () => {
                expect(new Array(4).join("0")).toBe("000", "three zeroes");
                expect([1, 2]).toEqual([1, 2], "equal list");
                const fn = jest.genMockFunction();
                fn("a");
                expect(fn).toHaveBeenCalledWith("a");
                console.warn("notice");
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--framework=jest", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_class_protocol_iterator_proxy_string_and_to_match_object(self):
        case = self.write("immer_compat.test.js", """
            import { test, expect } from "vitest";
            class Box {
                constructor(items) { this.items = items; }
                [Symbol.iterator]() {
                    let i = 0;
                    const items = this.items;
                    return {
                        next() {
                            return i < items.length ? { value: items[i++], done: false } : { value: undefined, done: true };
                        },
                    };
                }
            }
            test("class protocol iterator, String(Proxy/Map/Set), and Proxy toMatchObject", () => {
                expect([...new Box([10, 20, 30])]).toEqual([10, 20, 30]);
                const p = new Proxy({ a: 1, b: 2, toString() { return "proxied"; } }, {});
                expect(String(p)).toBe("proxied");
                expect(String(new Map())).toBe("[object Map]");
                expect(String(new Set())).toBe("[object Set]");
                expect(p).toMatchObject({ a: 1 });
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_proxy_join_to_equal_symbol_member_object_proto_desc_and_readonly_errors(self):
        case = self.write("immer_extra.test.js", """
            import { test, expect } from "vitest";
            test("proxy join/toEqual, Symbol property read, Object.prototype desc, constructor(1), readonly errors", () => {
                const p = new Proxy({ a: 1, toString() { return "P"; } }, {});
                expect([p, p].join("-")).toBe("P-P");
                expect([1, 2].toLocaleString()).toBe("1,2");
                expect(p).toEqual({ a: 1, toString: p.toString });
                const s = Symbol("s");
                const k = Symbol("k");
                expect(s[k]).toBe(undefined);
                expect(Object.getOwnPropertyDescriptor(Object.prototype, "constructor").value).toBe(Object);
                expect(new Array().constructor(1).length).toBe(1);
                expect(new Object().constructor(1).valueOf()).toBe(1);
                const frozen = Object.freeze({ value: 1 });
                expect(() => { frozen.value = 2; }).toThrow("Cannot assign to read only property 'value'");
                const getterOnly = { get y() { return 1; } };
                expect(() => { getterOnly.y = 2; }).toThrow("Cannot set property y");
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_events_get_event_listeners(self):
        script = self.write("events_get.mjs", """
            import EventEmitter, { getEventListeners } from "node:events";
            const ee = new EventEmitter();
            const f1 = () => {};
            const f2 = () => {};
            ee.on("a", f1);
            ee.once("a", f2);
            const ac = new AbortController();
            const f3 = () => {};
            ac.signal.addEventListener("abort", f3);
            const res = {
                eeCount: getEventListeners(ee, "a").length,
                eeSame: getEventListeners(ee, "a")[0] === f1 && getEventListeners(ee, "a")[1] === f2,
                eeEmpty: getEventListeners(ee, "none").length,
                sigCount: getEventListeners(ac.signal, "abort").length,
                sigSame: getEventListeners(ac.signal, "abort")[0] === f3,
            };
            ac.signal.removeEventListener("abort", f3);
            res.sigAfter = getEventListeners(ac.signal, "abort").length;
            console.log(JSON.stringify(res));
        """)
        out = json.loads(self.run_js(BLOODJS, script))
        self.assertEqual(out, {
            "eeCount": 2,
            "eeSame": True,
            "eeEmpty": 0,
            "sigCount": 1,
            "sigSame": True,
            "sigAfter": 0,
        })
        if NODE:
            self.assertEqual(json.loads(self.run_js(NODE, script)), out)

    def test_iterator_own_properties_optional_return_and_ava_aggregate_error(self):
        script = self.write("iter_override.mjs", """
            async function* gen() { yield 1; yield 2; }
            const g = gen();
            const origReturn = g.return;
            let closed = false;
            g.return = (v) => { closed = true; return origReturn.call(g, v); };
            const first = await g.next();
            const ret = await g.return("done");
            const arrIter = [10, 20][Symbol.iterator]();
            const optRet = arrIter.return?.();
            const nextFn = arrIter.next;
            const item = nextFn.call(arrIter);
            console.log(JSON.stringify([first.value, closed, ret, optRet === undefined, item.value]));
        """)
        out = json.loads(self.run_js(BLOODJS, script))
        self.assertEqual(out, [1, True, {"value": "done", "done": True}, True, 10])
        if NODE:
            self.assertEqual(json.loads(self.run_js(NODE, script)), out)

        case = self.write("ava_agg.test.js", """
            import test from "ava";
            test("AVA instanceOf AggregateError and t.timeout", t => {
                t.timeout(1000);
                t.throws(() => { throw new AggregateError([new Error("a")], "boom"); }, { instanceOf: AggregateError });
                t.deepEqual(Object.assign(Object.create(null), { a: 1 }), { a: 1 });
                class MyMap extends Map {}
                const entries = [];
                for (const [k, v] of new MyMap([["x", 1], ["y", 2]])) entries.push([k, v]);
                t.deepEqual(entries, [["x", 1], ["y", 2]]);
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_cjs_test_mode_exports_and_nested_proxy_equality(self):
        self.write("prop_expr.cjs", """
            module.exports = {
                setter: function(x) { return x + 1; },
                getter: function(x) { return x * 2; },
            };
        """)
        self.write("fn_pkg.cjs", """
            function lib(x) { return x; }
            lib.set = function(a, b) { return a + b; };
            module.exports = lib;
        """)
        case = self.write("cjs_test_mode.test.js", """
            import { test, expect } from "vitest";
            import { getter } from "./prop_expr.cjs";
            import * as lib from "./fn_pkg.cjs";
            test("test-mode CJS named/namespace imports and nested Proxy toEqual", () => {
                expect(getter(21)).toBe(42);
                expect(lib.set(10, 5)).toBe(15);
                const inner = new Proxy({ a: 1 }, {});
                expect([inner]).toEqual([{ a: 1 }]);
                expect(Object.isFrozen(new Uint8Array(4))).toBe(false);
                expect(Object.isExtensible(new Uint8Array(4))).toBe(true);
                expect(Number.isNaN(Date.parse({}))).toBe(true);
                expect(() => { const x = undefined; x.polluted = 1; }).toThrow(TypeError);
                expect(Object.prototype.toString.polluted).toBe(undefined);
                expect(Object.prototype.toString).not.toHaveProperty("polluted");
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_global_vitest_helpers_empty_each_and_symbol_observable(self):
        case = self.write("global_helpers.test.ts", """
            describe.runIf(true)("runs", () => {
                test.skipIf(false)("expectTypeOf global, empty each, Symbol.observable", () => {
                    expectTypeOf(1).toBeNumber();
                    assertType<number>(1);
                    expect((Symbol as any).observable).toBeUndefined();
                });
                test.skipIf(true)("skipped", () => {
                    throw new Error("should not run");
                });
                test.each([])("empty %s", () => {
                    throw new Error("should not run");
                });
            });
            describe.skipIf(true)("skipped group", () => {
                test("never", () => { throw new Error("should not run"); });
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_compression_streams_text_encoder_object_and_streaming_clone(self):
        case = self.write("web_streams_extra.test.js", """
            import { test, expect } from "vitest";
            test("TextEncoder coerces objects, streaming Request/Response clone, CompressionStream round-trip", async () => {
                const boxed = new String("hello hono");
                const encoded = new TextEncoder().encode(boxed);
                expect(new TextDecoder().decode(encoded)).toBe("hello hono");

                const mkStream = () => new ReadableStream({
                    start(c) {
                        c.enqueue(new TextEncoder().encode("part1-"));
                        c.enqueue(new TextEncoder().encode("part2"));
                        c.close();
                    },
                });
                const res = new Response(mkStream());
                const res2 = res.clone();
                expect(await res.text()).toBe("part1-part2");
                expect(await res2.text()).toBe("part1-part2");

                const req = new Request("data:,x", { method: "POST", body: mkStream() });
                const req2 = req.clone();
                expect(await req.text()).toBe("part1-part2");
                expect(await req2.text()).toBe("part1-part2");

                for (const fmt of ["gzip", "deflate", "deflate-raw"]) {
                    const compressed = new Response(mkStream().pipeThrough(new CompressionStream(fmt)));
                    const bytes = new Uint8Array(await compressed.arrayBuffer());
                    expect(bytes.byteLength).toBeGreaterThan(0);
                    const roundtrip = new Response(new Response(bytes).body.pipeThrough(new DecompressionStream(fmt)));
                    expect(await roundtrip.text()).toBe("part1-part2");
                }
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_tagged_template_each_globals_regex_line_sep_and_message_event(self):
        case = self.write("hono_extra.test.ts", """
            test.each`
                a    | b    | sum
                ${1} | ${2} | ${3}
                ${4} | ${5} | ${9}
            `("table $a + $b = $sum", ({ a, b, sum }) => {
                expect(a + b).toBe(sum);
            });
            test("RegExp line separators and MessageEvent", () => {
                const re = new RegExp("a\\u2028b\\u2029c");
                expect(re.test("a\\u2028b\\u2029c")).toBe(true);
                expect(re.source).toBe("a\\\\u2028b\\\\u2029c");
                const ev = new MessageEvent("message", { data: "hello", origin: "https://example.test", lastEventId: "42" });
                expect(ev instanceof Event).toBe(true);
                expect(ev.type).toBe("message");
                expect(ev.data).toBe("hello");
                expect(ev.origin).toBe("https://example.test");
                expect(ev.lastEventId).toBe("42");
                expect(ev.ports).toEqual([]);
                expect((255n).toString(16)).toBe("ff");
                expect((-255n).toString(2)).toBe("-11111111");
                expect((123456789012345678901234567890n).toString(36)).toBe("byw97um9s91dlz68tsi");
                expect([127n, 0n, 0n, 1n].join(".")).toBe("127.0.0.1");
                expect(() => (1n).toString(37)).toThrow(RangeError);
                let caught = "";
                try { throw { msg: "ok" }; } catch ({ msg }) { caught = msg; }
                expect(caught).toBe("ok");
                expect(typeof WeakRef.prototype.deref).toBe("function");
                expect(new EvalError("e") instanceof EvalError).toBe(true);
                expect(new URIError("u") instanceof URIError).toBe(true);
                expect(typeof Object.getPrototypeOf([][Symbol.iterator]()).next).toBe("function");
                expect([].__proto__).toBe(Array.prototype);
                const mapSize = Object.getOwnPropertyDescriptor(Map.prototype, "size").get;
                expect(mapSize.call(new Map([["a", 1], ["b", 2]]))).toBe(2);
                const setSize = Object.getOwnPropertyDescriptor(Set.prototype, "size").get;
                expect(setSize.call(new Set([1, 2, 3]))).toBe(3);
            });
        """)
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", str(case)],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (3, 0), report)


if __name__ == "__main__":
    unittest.main()
