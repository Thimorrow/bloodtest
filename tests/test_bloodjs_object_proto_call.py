"""Differential tests for Object.prototype methods + .call/.apply/.bind,
Object(value) / new Object(value), host module .default / .__esModule reads,
and Blob.prototype methods."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


class ObjectProtoCallTests(unittest.TestCase):
    def cli(self, binary, *args, status=0, cwd=None):
        cmd = [str(binary), *args]
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env={**os.environ, "PATH": ""},
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(
            proc.returncode,
            status,
            f"cmd={cmd}\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        return proc

    def assert_matches_node(self, code):
        self.assertIsNotNone(NODE, "node v24 is required for differential tests")
        node = self.cli(NODE, "-e", code).stdout
        blood = self.cli(BLOODJS, "-e", code).stdout
        self.assertEqual(blood, node, f"BloodJS vs Node mismatch:\n{code}")
        return blood

    def assert_cjs_matches_node(self, code):
        self.assertIsNotNone(NODE, "node v24 is required for differential tests")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "check.cjs"
            path.write_text(code, encoding="utf-8")
            node = self.cli(NODE, str(path), cwd=tmp).stdout
            blood = self.cli(BLOODJS, str(path), cwd=tmp).stdout
            self.assertEqual(blood, node, f"BloodJS vs Node CJS mismatch:\n{code}")
            return blood

    def assert_rejected(self, code, fragment=None):
        proc = self.cli(BLOODJS, "-e", code, status=1)
        self.assertIn("bloodjs:", proc.stderr)
        if fragment:
            self.assertIn(fragment, proc.stderr)

    def test_proxy_parent_preserves_receiver_and_shadowing(self):
        self.assert_matches_node("""
            const events = [];
            const parent = new Proxy({}, {
                get(t, k, r) { events.push("get:" + k); return r; },
                has(t, k) { events.push("has:" + k); return true; },
                set(t, k, v, r) { events.push("set:" + k); return r === child; },
                getPrototypeOf() { throw new Error("observable traversal"); }
            });
            const child = Object.create(Object.create(parent), {own: {value: 7}});
            console.log(child.own, child.missing === child, "missing" in child);
            child.__proto__ = {};
            console.log(Reflect.set(child, "x", 2), Reflect.get(child, "y") === child);
            const other = {};
            console.log(Reflect.setPrototypeOf(other, child), events.join(","));
            try { Object.prototype.isPrototypeOf.call(other, child); }
            catch (e) { console.log(e.message); }
        """)

    def test_reflect_proto_accessor_and_null_chain(self):
        self.assert_matches_node("""
            const parent = [], receiver = {}, child = {};
            console.log(Reflect.set(child, "__proto__", parent, receiver),
                        Reflect.get(child, "__proto__", receiver) === parent);
            Object.setPrototypeOf(child, null);
            child.__proto__ = 42;
            console.log(child.__proto__, Object.getPrototypeOf(child) === null);
            const obj = Object.create({get __proto__() {return this.x}});
            obj.x = 5;
            console.log(obj.__proto__, Reflect.get(obj, "__proto__", {x: 8}));
        """)

    def test_mutable_intrinsic_tags(self):
        self.assert_matches_node("""
            const tag = Symbol.toStringTag, show = x => Object.prototype.toString.call(x);
            for (const v of [Array.prototype, Boolean.prototype, String.prototype,
                             Map.prototype, Symbol.prototype, BigInt.prototype,
                             Promise.prototype, WeakMap.prototype, DataView.prototype]) {
                console.log(show(v), show(Object.create(v)));
            }
            const m = new Map();
            Object.defineProperty(Map.prototype, tag, {get() { return this === m ? "seen" : 0; }});
            console.log(show(m), show(Object.create(m)));
            for (const iter of [[][Symbol.iterator](), ""[Symbol.iterator](),
                                m.keys(), new Set().values()]) {
                const proto = Object.getPrototypeOf(iter);
                console.log(show(iter), show(proto));
                Object.defineProperty(proto, tag, {value: 0, configurable: true});
                console.log(show(iter), delete proto[tag], show(iter));
            }
            const fn = new Proxy(async function () {}, {});
            console.log(show(fn));
            Object.defineProperty(fn.constructor.prototype, tag, {value: undefined});
            console.log(show(fn));
        """)

    def test_tag_get_uses_proxy_receiver_once(self):
        self.assert_matches_node("""
            let reads = 0;
            const proxy = new Proxy({
                get [Symbol.toStringTag]() { return this === proxy ? "proxy" : "target"; }
            }, {
                get get() { ++reads; return undefined; }
            });
            console.log(Object.prototype.toString.call(proxy), reads);
            const array = new Proxy(Array.prototype, {});
            console.log(Array.isArray(array), Object.prototype.toString.call(array));
            const child = Object.create(new Proxy({}, {
                getOwnPropertyDescriptor() { return {configurable: true, enumerable: true}; }
            }));
            console.log(Object.prototype.propertyIsEnumerable.call(Object.getPrototypeOf(child), "x"));
        """)

    def test_typed_array_parent_receiver(self):
        self.assert_matches_node("""
            const values = new Int32Array([3]);
            const obj = Object.create(values);
            console.log(obj[0], Object.hasOwn(obj, 0));
            obj[0] = 9;
            console.log(obj[0], values[0]);
            let conversions = 0;
            console.log(Reflect.set(obj, 10, {valueOf(){ conversions++; return 0; }}, values),
                        conversions, Object.hasOwn(obj, 10));
        """)

    def test_object_prototype_to_string_all_builtin_tags(self):
        self.assert_matches_node("""
            const ts = Object.prototype.toString;
            const argsObj = (function () { return arguments; })(1, 2);
            class Plain {}
            const samples = [
                ["undefined", undefined],
                ["null", null],
                ["bool-true", true],
                ["bool-false", false],
                ["num", 42],
                ["nan", NaN],
                ["str", "abc"],
                ["bigint", 123n],
                ["symbol", Symbol("s")],
                ["plain-obj", {}],
                ["null-proto", Object.create(null)],
                ["instance", new Plain()],
                ["array", [1, 2]],
                ["arguments", argsObj],
                ["fn", function f() {}],
                ["arrow", () => {}],
                ["class", Plain],
                ["builtin-fn", ts],
                ["error", new Error("e")],
                ["type-error", new TypeError("t")],
                ["date", new Date(0)],
                ["regexp", /ab/g],
                ["arraybuffer", new ArrayBuffer(4)],
                ["dataview", new DataView(new ArrayBuffer(4))],
                ["uint8", new Uint8Array([1, 2])],
                ["buffer", Buffer.from("a")],
                ["int8", new Int8Array(1)],
                ["uint8clamped", new Uint8ClampedArray(1)],
                ["int16", new Int16Array(1)],
                ["uint16", new Uint16Array(1)],
                ["int32", new Int32Array(1)],
                ["uint32", new Uint32Array(1)],
                ["float32", new Float32Array(1)],
                ["float64", new Float64Array(1)],
                ["bigint64", new BigInt64Array(1)],
                ["biguint64", new BigUint64Array(1)],
                ["map", new Map()],
                ["weakmap", new WeakMap()],
                ["set", new Set()],
                ["weakset", new WeakSet()],
                ["math", Math],
                ["json", JSON],
                ["reflect", Reflect],
                ["intl", Intl],
                ["headers", new Headers()],
                ["request", new Request("https://example.com/")],
                ["response", new Response("ok")],
                ["url", new URL("https://example.com/")],
                ["params", new URLSearchParams("a=1")],
                ["event", new Event("click")],
                ["eventtarget", new EventTarget()],
                ["abortcontroller", new AbortController()],
                ["abortsignal", new AbortController().signal],
                ["blob", new Blob(["x"])],
                ["file", new File(["x"], "f.txt")],
                ["textencoder", new TextEncoder()],
                ["textdecoder", new TextDecoder()],
                ["readablestream", new ReadableStream({ start() {} })],
                ["writablestream", new WritableStream({})],
                ["transformstream", new TransformStream()],
            ];
            for (const [label, value] of samples) {
                console.log(label, ts.call(value), ({}).toString.call(value));
            }
            console.log("apply", ts.apply([1], []), "bind", ts.bind(new Date(0))());
            console.log("direct", ({}).toString(), new Plain().toString(), argsObj.toString());
            console.log("meta", ts.name, ts.length, ts === ({}).toString);
        """)

    def test_object_prototype_to_string_tag_and_proxy(self):
        self.assert_matches_node("""
            const ts = Object.prototype.toString;
            const custom = { [Symbol.toStringTag]: "Custom" };
            const nullTagged = Object.create(null);
            nullTagged[Symbol.toStringTag] = "NullTag";
            const nonStr = { [Symbol.toStringTag]: 123 };
            const nonStrMap = new Map();
            const getterObj = {};
            Object.defineProperty(getterObj, Symbol.toStringTag, {
                get() { return "FromGetter"; }
            });
            class Tagged {
                constructor(tag) { this.tag = tag; }
            }
            Object.defineProperty(Tagged.prototype, Symbol.toStringTag, {
                get() { return this.tag; }
            });
            class NonStrTagged {}
            Object.defineProperty(NonStrTagged.prototype, Symbol.toStringTag, {
                get() { return null; }
            });
            const throwing = {};
            Object.defineProperty(throwing, Symbol.toStringTag, {
                get() { throw new TypeError("tag boom"); }
            });
            const arr = [1, 2];
            arr[Symbol.toStringTag] = "MyArr";

            console.log(ts.call(custom), custom.toString());
            console.log(ts.call(nullTagged));
            console.log(ts.call(nonStr), ts.call(nonStrMap));
            console.log(ts.call(getterObj), getterObj.toString());
            console.log(ts.call(new Tagged("Widget")), new Tagged("Box").toString());
            console.log(ts.call(new NonStrTagged()));
            console.log(ts.call(arr));

            try { ts.call(throwing); console.log("miss"); }
            catch (e) { console.log("caught", e.name, e.message); }

            console.log("p_obj", ts.call(new Proxy({}, {})));
            console.log("p_arr", ts.call(new Proxy([], {})));
            console.log("p_fn", ts.call(new Proxy(() => {}, {})));
            console.log("p_date", ts.call(new Proxy(new Date(0), {})));
            console.log("p_map", ts.call(new Proxy(new Map(), {})));
            console.log("p_set", ts.call(new Proxy(new Set(), {})));
            console.log("p_tag", ts.call(new Proxy({}, {
                get(t, k) { return k === Symbol.toStringTag ? "Proxied" : undefined; }
            })));
            console.log("p_nonstr", ts.call(new Proxy(new Map(), {
                get(t, k) { return k === Symbol.toStringTag ? 42 : undefined; }
            })));
            try {
                ts.call(new Proxy({}, {
                    get(t, k) { if (k === Symbol.toStringTag) throw new RangeError("trap boom"); }
                }));
                console.log("miss");
            } catch (e) {
                console.log("trap-caught", e.name, e.message);
            }
        """)

    def test_object_prototype_all_methods_call_apply_bind(self):
        self.assert_matches_node("""
            const specs = [
                ["toString", 0],
                ["valueOf", 0],
                ["hasOwnProperty", 1],
                ["isPrototypeOf", 1],
                ["propertyIsEnumerable", 1],
                ["toLocaleString", 0],
            ];
            for (const [name, len] of specs) {
                const fn = Object.prototype[name];
                console.log(name, typeof fn, fn.name, fn.length, fn === ({})[name], len);
                console.log("  has call/apply/bind", typeof fn.call, typeof fn.apply, typeof fn.bind);
            }

            const obj = { a: 1 };
            console.log("valueOf id", Object.prototype.valueOf.call(obj) === obj);
            console.log("valueOf apply", Object.prototype.valueOf.apply(obj, []) === obj);
            console.log("valueOf bind", Object.prototype.valueOf.bind(obj)() === obj);
            for (const bad of [null, undefined]) {
                try { Object.prototype.valueOf.call(bad); console.log("miss"); }
                catch (e) { console.log("valueOf-bad", e.name); }
                try { Object.prototype.toLocaleString.call(bad); console.log("miss"); }
                catch (e) { console.log("toLocaleString-bad", e.name); }
                try { Object.prototype.hasOwnProperty.call(bad, "a"); console.log("miss"); }
                catch (e) { console.log("hasOwnProperty-bad", e.name); }
                try { Object.prototype.propertyIsEnumerable.call(bad, "a"); console.log("miss"); }
                catch (e) { console.log("propertyIsEnumerable-bad", e.name); }
            }

            const nullObj = Object.create(null);
            nullObj.x = 1;
            console.log("hasOwn nullObj", Object.prototype.hasOwnProperty.call(nullObj, "x"), Object.prototype.hasOwnProperty.call(nullObj, "y"));
            console.log("hasOwn bind", Object.prototype.hasOwnProperty.bind(obj)("a"), Object.prototype.hasOwnProperty.apply(obj, ["b"]));
            console.log("hasOwn date", Object.prototype.hasOwnProperty.call(new Date(0), "x"));
            console.log("hasOwn ab", Object.prototype.hasOwnProperty.call(new ArrayBuffer(2), "x"));
            console.log("hasOwn sym", Object.prototype.hasOwnProperty.call(Symbol("k"), "x"));

            const nonEnum = {};
            Object.defineProperty(nonEnum, "hidden", { value: 1, enumerable: false });
            nonEnum.shown = 2;
            console.log(
                "pie",
                Object.prototype.propertyIsEnumerable.call(nonEnum, "shown"),
                Object.prototype.propertyIsEnumerable.apply(nonEnum, ["hidden"]),
                Object.prototype.propertyIsEnumerable.bind(nonEnum)("missing"),
                Object.prototype.propertyIsEnumerable.call([10, 20], 0),
                Object.prototype.propertyIsEnumerable.call([10, 20], 5),
                Object.prototype.propertyIsEnumerable.call([10, 20], "length"),
                Object.prototype.propertyIsEnumerable.call("hi", 1),
                Object.prototype.propertyIsEnumerable.call("hi", 2),
                Object.prototype.propertyIsEnumerable.call(new Date(0), "x"),
            );

            class Base {}
            class Sub extends Base {}
            const inst = new Sub();
            console.log(
                "isProto",
                Object.prototype.isPrototypeOf.call(Base.prototype, inst),
                Object.prototype.isPrototypeOf.apply(Object.prototype, [inst]),
                Object.prototype.isPrototypeOf.bind(Base.prototype)(new Base()),
                Object.prototype.isPrototypeOf.call(Base.prototype, {}),
                Object.prototype.isPrototypeOf.call(null, 42),
                Object.prototype.isPrototypeOf.call(null, undefined),
            );
            try { Object.prototype.isPrototypeOf.call(null, {}); console.log("miss"); }
            catch (e) { console.log("isProto-bad", e.name); }
            try { Object.prototype.isPrototypeOf.call(undefined, {}); console.log("miss"); }
            catch (e) { console.log("isProto-bad2", e.name); }

            console.log(
                "toLocaleString",
                Object.prototype.toLocaleString.call({ toString() { return "custom"; } }),
                Object.prototype.toLocaleString.apply({ toString() { return 42; } }, []),
                Object.prototype.toLocaleString.bind({ toString() { return "bound"; } })(),
                Object.prototype.toLocaleString.call([1, 2]),
                Object.prototype.toLocaleString.call(true),
                Object.prototype.toLocaleString.call(123),
            );
            try { Object.prototype.toLocaleString.call({ toString: 5 }); console.log("miss"); }
            catch (e) { console.log("toLocaleString-nocal", e.name); }
            try { Object.prototype.toLocaleString.call(Object.create(null)); console.log("miss"); }
            catch (e) { console.log("toLocaleString-nullproto", e.name); }
        """)

    def test_object_call_and_new_object(self):
        self.assert_matches_node("""
            console.log("meta", Object.name, Object.length);
            for (const v of [Object(), Object(undefined), Object(null), new Object(), new Object(undefined), new Object(null)]) {
                console.log("empty", typeof v, Object.getPrototypeOf(v) === Object.prototype, Object.keys(v).length);
            }
            const o = { a: 1 };
            const a = [1, 2];
            const f = function () {};
            const d = new Date(0);
            const r = /abc/;
            const m = new Map();
            const s = new Set();
            const u = new Uint8Array([1]);
            const ab = new ArrayBuffer(2);
            const e = new Error("x");
            const p = new Proxy({}, {});
            class C {}
            const items = [o, a, f, C, d, r, m, s, u, ab, e, p];
            for (const item of items) {
                console.log("id", Object(item) === item, new Object(item) === item);
            }
        """)
        self.assert_matches_node("""
            const n = Object(1);
            const s = new Object("x");
            const b = Object(true);
            const sym = Symbol("k");
            const bs = Object(sym);
            console.log(typeof n, n instanceof Number, n.valueOf());
            console.log(typeof s, s instanceof String, s.valueOf(), s.length, s[0]);
            console.log(typeof b, b instanceof Boolean, b.valueOf());
            console.log(typeof bs, bs instanceof Symbol, bs.valueOf() === sym);
        """)

    def test_host_module_default_and_es_module_reads(self):
        self.assert_cjs_matches_node("""
            const mods = [
                ["node:url", require("node:url")],
                ["node:path", require("node:path")],
                ["node:fs", require("node:fs")],
                ["node:fs/promises", require("node:fs/promises")],
                ["node:os", require("node:os")],
                ["node:crypto", require("node:crypto")],
                ["node:net", require("node:net")],
                ["node:tls", require("node:tls")],
                ["node:http", require("node:http")],
                ["node:https", require("node:https")],
                ["node:http2", require("node:http2")],
                ["node:dns", require("node:dns")],
                ["node:dns/promises", require("node:dns/promises")],
                ["node:util", require("node:util")],
                ["node:util/types", require("node:util/types")],
                ["node:stream", require("node:stream")],
                ["node:stream/promises", require("node:stream/promises")],
                ["node:stream/web", require("node:stream/web")],
                ["node:zlib", require("node:zlib")],
                ["node:buffer", require("node:buffer")],
                ["node:events", require("node:events")],
                ["node:querystring", require("node:querystring")],
                ["node:assert", require("node:assert")],
                ["node:string_decoder", require("node:string_decoder")],
                ["node:module", require("node:module")],
            ];
            for (const [spec, mod] of mods) {
                console.log(spec, mod.default, mod.__esModule);
            }
        """)
        # ESM namespace import still preserves its default export, and module namespaces have tag Module.
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "mod.mjs"
            mod.write_text("export const x = 1; export default 2;", encoding="utf-8")
            path = Path(tmp) / "esm.mjs"
            path.write_text(
                'import * as url from "node:url";\n'
                'import * as mod from "./mod.mjs";\n'
                'console.log(typeof url.default, typeof url.default.URL, Object.prototype.toString.call(mod));\n',
                encoding="utf-8",
            )
            blood = self.cli(BLOODJS, str(path), cwd=tmp).stdout
            self.assertEqual(blood, "object function [object Module]\n")
        # Genuinely unsupported host module calls and unknown properties remain explicitly rejected.
        self.assert_rejected('import dns from "node:dns"; dns.resolve("example.invalid", () => {});', "Unsupported")
        self.assert_rejected('import dns from "node:dns"; dns.nonexistent;', "Unsupported builtin property 'nonexistent' on node.dns")

    def test_blob_prototype_methods_and_brand_checks(self):
        self.assert_matches_node("""
            console.log("proto", typeof Blob.prototype, Blob.prototype.constructor === Blob);
            console.log("tag", Object.prototype.toString.call(Blob.prototype));
            const b = new Blob(["hi"]);
            for (const m of ["arrayBuffer", "text", "bytes", "slice", "stream"]) {
                const fn = Blob.prototype[m];
                console.log(m, typeof fn, fn.name, fn.length, typeof fn.call, typeof fn.apply, typeof fn.bind);
            }
            console.log("same", Blob.prototype.text === b.text, Blob.prototype.slice === b.slice);
            const sliced = Blob.prototype.slice.call(b, 0, 1);
            console.log("sliced", sliced.size, Blob.prototype.slice.apply(b, [1, 2]).size, Blob.prototype.slice.bind(b)(0).size);
            try { Blob.prototype.slice.call({}); console.log("miss"); }
            catch (e) { console.log("slice-bad", e.name, e.code); }
            try { Blob.prototype.stream.call({}); console.log("miss"); }
            catch (e) { console.log("stream-bad", e.name, e.code); }
        """)
        # Async Blob.prototype reads in vitest mode.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blob_proto.test.mjs"
            path.write_text("""
                import { test, expect } from "vitest";
                test("blob prototype borrow", async () => {
                    const b = new Blob(["hello"]);
                    expect(await Blob.prototype.text.call(b)).toBe("hello");
                    expect(await Blob.prototype.text.apply(b, [])).toBe("hello");
                    expect(await Blob.prototype.text.bind(b)()).toBe("hello");
                    expect(new Uint8Array(await Blob.prototype.arrayBuffer.call(b)).length).toBe(5);
                    expect((await Blob.prototype.bytes.call(b))[0]).toBe(104);
                    await expect(Blob.prototype.text.call({})).rejects.toThrow(/Blob/);
                    await expect(Blob.prototype.arrayBuffer.call(null)).rejects.toThrow(/Blob/);
                    await expect(Blob.prototype.bytes.call("x")).rejects.toThrow(/Blob/);
                });
            """, encoding="utf-8")
            proc = self.cli(BLOODJS, "--test", str(path), cwd=tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        # stream on a real Blob remains explicitly unsupported.
        self.assert_matches_node('console.log(Blob.prototype.stream.call(new Blob(["x"])) instanceof ReadableStream)')


if __name__ == "__main__":
    unittest.main()
