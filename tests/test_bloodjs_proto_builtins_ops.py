"""Differential tests for builtin prototype methods (.call/.apply/.bind),
Error.stackTraceLimit / Error.captureStackTrace, instanceof on builtin
constructors, missing Array properties, and binary + ToPrimitive."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


class ProtoBuiltinsOps(unittest.TestCase):
    def cli(self, binary, *args, status=0):
        cmd = [str(binary), *args]
        proc = subprocess.run(
            cmd,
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

    def assert_rejected(self, code, fragment=None):
        proc = self.cli(BLOODJS, "-e", code, status=1)
        self.assertIn("bloodjs:", proc.stderr)
        if fragment:
            self.assertIn(fragment, proc.stderr)

    def test_date_prototype_methods_and_borrow(self):
        self.assert_matches_node("""
            const d = new Date(1700000000123);
            const methods = [
                "toISOString", "getTime", "valueOf", "toJSON", "toUTCString",
                "getUTCFullYear", "getUTCMonth", "getUTCDate", "getUTCDay",
                "getUTCHours", "getUTCMinutes", "getUTCSeconds", "getUTCMilliseconds",
            ];
            for (const m of methods) {
                const fn = Date.prototype[m];
                console.log(
                    m,
                    typeof fn,
                    fn === d[m],
                    fn.name,
                    fn.length,
                    fn.call(d),
                    fn.apply(d, []),
                    fn.bind(d)(),
                );
            }
            console.log(Date.prototype.constructor === Date, typeof Date.prototype);
            const detached = d.toISOString;
            console.log(detached.call(new Date(0)));
            try { detached(); console.log("miss"); } catch (e) { console.log(e.name); }
            const inv = new Date(NaN);
            console.log(Date.prototype.toJSON.call(inv), Number.isNaN(Date.prototype.getTime.call(inv)));
            try { Date.prototype.toISOString.call(inv); console.log("miss"); } catch (e) { console.log(e.name); }
            for (const bad of [{}, null, undefined, 42, "x"]) {
                try { Date.prototype.toISOString.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
                try { Date.prototype.getTime.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
            }
            console.log(Date.prototype.toJSON.call({ toISOString() { return "custom"; } }));
            console.log(Date.prototype.toJSON.call({ valueOf() { return Infinity; } }));
            try { Date.prototype.toJSON.call({}); console.log("miss"); } catch (e) { console.log(e.name); }
            try { Date.prototype.toJSON.call(null); console.log("miss"); } catch (e) { console.log(e.name); }
            for (const m of ["getHours", "getFullYear", "setTime", "toString", "setUTCHours"]) {
                console.log(m, Date.prototype[m].name, Date.prototype[m].length);
                try { Date.prototype[m].call({}); console.log("miss"); } catch (e) { console.log(e.name); }
            }
        """)
        # The local methods use UTC in BloodJS, whatever the host time zone.
        p = self.cli(BLOODJS, "-e", "console.log(Date.prototype.getHours.call(new Date(0)), Date.prototype.setTime.call(new Date(0), 1))")
        self.assertEqual(p.stdout, "0 1\n")

    def test_string_prototype_methods_and_borrow(self):
        self.assert_matches_node("""
            const s = "  Hello, World!  ";
            console.log(String.prototype.slice === "x".slice, String.prototype.constructor === String);
            console.log(String.prototype.slice.name, String.prototype.slice.length);
            console.log(String.prototype.trimLeft.name, String.prototype.trimRight.name);
            console.log(String.prototype.trim.call(s));
            console.log(String.prototype.trimStart.call(s));
            console.log(String.prototype.trimEnd.call(s));
            console.log(String.prototype.trimLeft.call(s));
            console.log(String.prototype.trimRight.call(s));
            console.log(String.prototype.slice.apply(s, [2, 7]));
            console.log(String.prototype.slice.bind(s, 2)(7));
            console.log(String.prototype.slice.call(12345, 1, 4));
            console.log(String.prototype.toUpperCase.call(true));
            console.log(String.prototype.toLowerCase.call("ABC"));
            console.log(String.prototype.includes.call("abcdef", "cd", 2));
            console.log(String.prototype.startsWith.call("abcdef", "cd", 2));
            console.log(String.prototype.endsWith.call("abcdef", "cd", 4));
            console.log(String.prototype.indexOf.call("ababa", "ba"));
            console.log(String.prototype.lastIndexOf.call("ababa", "ba"));
            console.log(String.prototype.charAt.call("xyz", 1));
            console.log(String.prototype.charCodeAt.call("A", 0));
            console.log(String.prototype.at.call("xyz", -1));
            console.log(String.prototype.repeat.call("ab", 3));
            console.log(String.prototype.padStart.call("7", 3, "0"));
            console.log(String.prototype.padEnd.call("7", 3, "0"));
            console.log(String.prototype.split.call("a,b,c", ",").join("|"));
            console.log(String.prototype.replace.call("a1b2", /\\d/g, (m) => m + m));
            console.log(String.prototype.replaceAll.call("a-b-c", "-", "_"));
            console.log(String.prototype.substring.call("abcdef", 1, 4));
            console.log(String.prototype.substr.call("abcdef", 1, 3));
            console.log(String.prototype.concat.call("a", "b", "c"));
            console.log(String.prototype.search.call("abc123", /\\d/));
            console.log(String.prototype.match.call("abc123", /\\d+/)[0]);
            console.log(String.prototype.slice.call("abcdef", { valueOf() { return 1; } }, { valueOf() { return 4; } }));
            console.log(String.prototype.toString.call("ok"), String.prototype.valueOf.call("ok"));
            const detached = "hello".slice;
            console.log(detached.call("world", 1, 4));
            for (const bad of [null, undefined]) {
                try { String.prototype.slice.call(bad, 0); console.log("miss"); } catch (e) { console.log(e.name); }
            }
            try { String.prototype.slice.call(Symbol("x"), 0); console.log("miss"); } catch (e) { console.log(e.name); }
            for (const bad of [123, true, {}, null, undefined]) {
                try { String.prototype.toString.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
                try { String.prototype.valueOf.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
            }
            const bound = String.prototype.slice.bind("hello", 1);
            console.log(bound.name, bound.length, bound(4));
        """)

    def test_number_decimal_rounding(self):
        self.assert_matches_node("""
            for (const n of [0, -0, -0.0001, 0.1, 1.005, -1.25, 9.99, 99.5, 1e-6,
                             1e-7, 1000000000000000128, 1e21, Number.MIN_VALUE, Number.MAX_VALUE]) {
                console.log(n.toExponential(), n.toExponential(undefined), n.toPrecision());
                for (const p of [1, 2, 17, 100]) {
                    console.log(n.toPrecision(p), n.toExponential(p), n.toFixed(p));
                }
                console.log(n.toFixed(), n.toExponential(0));
            }
        """)

    def test_number_format_receivers_and_errors(self):
        self.assert_matches_node("""
            const proto = Number.prototype;
            console.log(proto.valueOf(), proto.toString(), Object.prototype.toString.call(proto));
            for (const key of ["toPrecision", "toExponential", "toFixed", "toString"]) {
                const f = proto[key];
                const d = Object.getOwnPropertyDescriptor(proto, key);
                console.log(f.name, f.length, d.value === f, d.enumerable, d.writable, d.configurable);
                console.log(f.call(proto, 2), f.call(new Number(1.25), 2));
                const arg = {valueOf() { console.log("coerced"); return 2.9; }};
                console.log(f.call(12.5, arg));
                try { f.call({}, arg); } catch (e) { console.log(e.name); }
                for (const n of [Infinity, NaN, 1]) {
                    for (const a of [-1, 0, NaN, 101, Symbol(), 1n]) {
                        try { console.log(f.call(n, a)); } catch (e) { console.log(e.name); }
                    }
                }
                try { f.call(1, {valueOf() { throw "sentinel"; }}); } catch (e) { console.log(e); }
            }
        """)
        for code in ["(1).toPrecision(0)", "(1).toExponential(101)"]:
            self.assertIn("RangeError", self.cli(NODE, "-e", code, status=1).stderr)
            self.assert_rejected(code, "RangeError")

    def test_number_and_boolean_prototype_methods_and_borrow(self):
        self.assert_matches_node("""
            console.log(Number.prototype.constructor === Number, Boolean.prototype.constructor === Boolean);
            console.log(Number.prototype.toFixed === (1).toFixed, Number.prototype.toFixed.name, Number.prototype.toFixed.length);
            console.log(Number.prototype.toString.name, Number.prototype.toString.length);
            console.log(Number.prototype.valueOf.name, Number.prototype.valueOf.length);
            console.log(Number.prototype.toFixed.call(3.14159, 2));
            console.log(Number.prototype.toFixed.apply(3.14159, [3]));
            console.log(Number.prototype.toFixed.bind(3.14159)(1));
            console.log(Number.prototype.toString.call(255, 16));
            console.log(Number.prototype.valueOf.call(42));
            console.log(Number.prototype.toFixed.call(NaN, 2));
            for (const bad of ["1", {}, null, undefined, true]) {
                try { Number.prototype.toFixed.call(bad, 1); console.log("miss"); } catch (e) { console.log(e.name); }
                try { Number.prototype.toString.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
                try { Number.prototype.valueOf.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
            }
            try { Number.prototype.toFixed.call(1.5, -1); console.log("miss"); } catch (e) { console.log(e.name); }
            try { Number.prototype.toString.call(10, 1); console.log("miss"); } catch (e) { console.log(e.name); }

            console.log(Boolean.prototype.toString === true.toString, Boolean.prototype.toString.name, Boolean.prototype.toString.length);
            console.log(Boolean.prototype.valueOf === false.valueOf, Boolean.prototype.valueOf.name, Boolean.prototype.valueOf.length);
            console.log(Boolean.prototype.toString.call(true), Boolean.prototype.toString.apply(false, []), Boolean.prototype.toString.bind(true)());
            console.log(Boolean.prototype.valueOf.call(true), Boolean.prototype.valueOf.call(false));
            for (const bad of [1, 0, "true", {}, null, undefined]) {
                try { Boolean.prototype.toString.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
                try { Boolean.prototype.valueOf.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
            }
        """)

    def test_regexp_error_map_set_prototype_methods_and_borrow(self):
        self.assert_matches_node("""
            console.log(RegExp.prototype.test.name, RegExp.prototype.test.length);
            console.log(RegExp.prototype.test.call(/abc/, "xabcy"));
            console.log(RegExp.prototype.exec.apply(/a(b)/, ["ab"])[1]);
            console.log(RegExp.prototype.test.bind(/hi/)("hi!"));
            console.log(RegExp.prototype.toString.call(/foo/gi));
            try { RegExp.prototype.exec.call({}, "a"); console.log("miss"); } catch (e) { console.log(e.name); }

            console.log(Error.prototype.toString.name, Error.prototype.toString.length);
            console.log(Error.prototype.toString.call({}));
            console.log(Error.prototype.toString.call({ name: "MyErr", message: "boom" }));
            console.log(Error.prototype.toString.call({ name: "", message: "only-msg" }));
            console.log(Error.prototype.toString.call({ name: "OnlyName", message: "" }));
            console.log(Error.prototype.toString.apply(new TypeError("bad"), []));
            console.log(Error.prototype.toString.bind(new RangeError("oob"))());
            for (const bad of [null, undefined, 42, "x"]) {
                try { Error.prototype.toString.call(bad); console.log("miss"); } catch (e) { console.log(e.name); }
            }

            const m = new Map([["a", 1], ["b", 2]]);
            console.log(m.get === Map.prototype.get, Map.prototype[Symbol.iterator] === Map.prototype.entries);
            console.log(Map.prototype.get.name, Map.prototype.get.length, Map.prototype.set.length);
            console.log(Map.prototype.get.call(m, "a"), Map.prototype.has.apply(m, ["b"]), Map.prototype.get.bind(m)("b"));
            Map.prototype.set.call(m, "c", 3);
            console.log(m.size, Map.prototype.delete.call(m, "a"), m.size);
            const mLog = [];
            const ctx = { tag: "M" };
            Map.prototype.forEach.call(m, function (v, k, self) {
                mLog.push(this.tag + ":" + k + "=" + v + ":" + (self === m));
            }, ctx);
            console.log(mLog.join(","));
            Map.prototype.clear.call(m);
            console.log(m.size);

            const s = new Set([10, 20]);
            console.log(s.has === Set.prototype.has, Set.prototype.keys === Set.prototype.values, Set.prototype[Symbol.iterator] === Set.prototype.values);
            console.log(Set.prototype.has.name, Set.prototype.has.length, Set.prototype.add.length);
            console.log(Set.prototype.has.call(s, 10), Set.prototype.has.apply(s, [99]), Set.prototype.has.bind(s)(20));
            Set.prototype.add.call(s, 30);
            console.log(s.size, Set.prototype.delete.call(s, 10), s.size);
            const sLog = [];
            Set.prototype.forEach.call(s, function (v, k, self) {
                sLog.push(k + "=" + v + ":" + (self === s));
            });
            console.log(sLog.join(","));
            Set.prototype.clear.call(s);
            console.log(s.size);

            for (const bad of [{}, null, undefined, new Set()]) {
                try { Map.prototype.get.call(bad, "a"); console.log("miss"); } catch (e) { console.log(e.name); }
            }
            for (const bad of [{}, null, undefined, new Map()]) {
                try { Set.prototype.has.call(bad, 1); console.log("miss"); } catch (e) { console.log(e.name); }
            }
            class MyMap extends Map {}
            const mm = new MyMap([["k", 9]]);
            console.log(Map.prototype.get.call(mm, "k"));
            class MySet extends Set {}
            const ms = new MySet([7]);
            console.log(Set.prototype.has.call(ms, 7));
        """)

    def test_error_stack_trace_limit_and_capture(self):
        self.assert_matches_node("""
            console.log(Error.stackTraceLimit);
            const prev = Error.stackTraceLimit;
            Error.stackTraceLimit = 20;
            console.log(Error.stackTraceLimit);
            Error.stackTraceLimit = 0;
            const e0 = new TypeError("zero");
            const eCall = Error("call-zero");
            Error.stackTraceLimit = prev;
            console.log(Error.stackTraceLimit);
            console.log(e0.stack);
            console.log(eCall.stack);
            console.log(Object.getOwnPropertyNames(e0).join(","));
            console.log(Object.keys(e0).length);
            const e10 = new Error("normal");
            console.log(typeof e10.stack, e10.stack.includes("\\n"));
            console.log(Error.captureStackTrace.name, Error.captureStackTrace.length);
            const target = { name: "Custom", message: "here" };
            const ret = Error.captureStackTrace(target);
            console.log(ret, typeof target.stack, target.stack.startsWith("Custom: here"), Object.keys(target).includes("stack"));
            try { Error.captureStackTrace(123); console.log("miss"); } catch (e) { console.log(e.name); }
        """)

    def test_instanceof_builtin_constructors(self):
        self.assert_matches_node("""
            console.log("x" instanceof String, 1 instanceof Number, true instanceof Boolean);
            console.log(Symbol("s") instanceof Symbol, 1n instanceof BigInt);
            console.log(null instanceof Error, "x" instanceof Error, undefined instanceof Object);
            console.log(Object.create(String.prototype) instanceof String);
            console.log(Object.create(Number.prototype) instanceof Number);
            console.log(Object.create(Boolean.prototype) instanceof Boolean);
            console.log(Object.create(Symbol.prototype) instanceof Symbol);
            console.log(Object.create(BigInt.prototype) instanceof BigInt);
            console.log(new URL("https://example.com/") instanceof URL);
            console.log(new URLSearchParams("a=1") instanceof URLSearchParams);
            console.log(new WeakRef({}) instanceof WeakRef);
            console.log(new FinalizationRegistry(() => {}) instanceof FinalizationRegistry);
            class MyErr extends Error {}
            class MyTypeErr extends TypeError {}
            const me = new MyErr("a");
            const mte = new MyTypeErr("b");
            console.log(me instanceof MyErr, me instanceof Error, me instanceof TypeError);
            console.log(mte instanceof MyTypeErr, mte instanceof TypeError, mte instanceof Error);
            console.log(Object.create(Error.prototype) instanceof Error);
            for (const bad of [Math, JSON, Date.prototype]) {
                try { ({}) instanceof bad; console.log("miss"); } catch (e) { console.log(e.name); }
            }
        """)
        # Node module constructors in ESM
        self.assert_matches_node("""
            import { EventEmitter } from "node:events";
            import { Writable, Duplex, Transform, PassThrough } from "node:stream";
            import { Console } from "node:console";
            const ee = new EventEmitter();
            const pt = new PassThrough();
            const con = new Console({ stdout: pt });
            console.log(ee instanceof EventEmitter, pt instanceof PassThrough, pt instanceof Transform, pt instanceof Duplex, pt instanceof Writable, pt instanceof EventEmitter);
            console.log(con instanceof Console, ({}) instanceof Console, ({}) instanceof Writable);
        """)

    def test_array_missing_properties(self):
        self.assert_matches_node("""
            const arr = [1, 2, 3];
            console.log(arr.getSQL, arr.foo, arr.nonExistent, arr.then, arr.length, arr[1]);
            arr.getSQL = "ok";
            console.log(arr.getSQL, arr.slice(1).join(","), [1, 2].toLocaleString());
        """)

    def test_binary_plus_to_primitive(self):
        self.assert_matches_node("""
            console.log({ valueOf() { return 10; } } + 5);
            console.log({ toString() { return "hi"; } } + "!");
            console.log({ valueOf() { return "2"; }, toString() { return "9"; } } + 3);
            console.log({ valueOf() { return {}; }, toString() { return "fb"; } } + 1);
            console.log(({}) + 1, 1 + ({}), [] + [], [1, 2] + [3, 4], [1, 2] + 3);
            console.log(/a/g + "!", new Error("boom") + "!");
            console.log(new Map() + "", new Set() + "");
            console.log(new Uint8Array([1, 2]) + "", new ArrayBuffer(2) + "");
            console.log(new URL("https://example.com/") + "?a=1");
            const order = [];
            const l = { valueOf() { order.push("L"); return 2; } };
            const r = { valueOf() { order.push("R"); return 3; } };
            console.log(l + r, order.join(","));
            let acc = 10;
            acc += { valueOf() { return 5; } };
            console.log(acc);
            console.log(1n + "x", "x" + 2n, typeof (1n + 2n), (1n + 2n) === 3n);
            for (const fn of [
                () => Object.create(null) + 1,
                () => ({ valueOf() { return {}; }, toString() { return {}; } }) + 1,
                () => Symbol("s") + 1,
                () => Symbol("s") + "",
                () => 1n + 1,
                () => ({ valueOf() { return 1n; } }) + 2,
            ]) {
                try { fn(); console.log("miss"); } catch (e) { console.log(e.name); }
            }
        """)
        # Date prefers string coercion in +, with the text of toString() (UTC in BloodJS).
        p = self.cli(BLOODJS, "-e", "const d = new Date(0); console.log(d + 1); console.log(d.toString() + 1)")
        self.assertEqual(p.stdout, "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)1\n" * 2)


if __name__ == "__main__":
    unittest.main()
