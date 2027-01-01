"""Per-view properties and integer-indexed operations in standalone BloodJS."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TypedProperties(unittest.TestCase):
    def compare(self, source, expected):
        node = shutil.which("node")
        self.assertIsNotNone(node)
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "typed.js"
            script.write_text("""
                function error(fn) {
                    try { fn(); return "miss"; } catch (e) { return e.name; }
                }
            """ + source, encoding="utf-8")
            for binary in (node, ROOT / "bloodjs"):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, script], cwd=directory, timeout=15,
                                            env={"PATH": "", "HOME": directory},
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected)

    def test_per_view_properties_and_gc(self):
        self.compare("""
            const a = new Uint16Array(2), b = new Uint16Array(a.buffer);
            const s = Symbol("key");
            a.foo = {n: 7};
            a[s] = 9;
            a["01"] = 13;
            Object.defineProperties(a, {
                1: {value: 42},
                hidden: {get() { return this.foo.n; }, configurable: true}
            });
            for (let i = 0; i < 36000; i++) { const trash = [{i}, {i}]; }
            const c = a.subarray(0);
            console.log(a.hidden, b[1], b.foo, c[s], c.hidden, b["01"]);
            console.log(Object.keys(a).join(), Object.getOwnPropertyNames(a).join());
            console.log(Reflect.ownKeys(a)[5] === s, Object.getOwnPropertyDescriptors(a)[s].value);
            console.log(delete a.hidden, "hidden" in a, Reflect.deleteProperty(a, 1));
        """, "7 42 undefined undefined undefined undefined\n0,1,foo,01 0,1,foo,01,hidden\ntrue 9\ntrue false false\n")

    def test_canonical_indices_and_bigint(self):
        self.compare("""
            const a = new BigUint64Array(1);
            let calls = 0;
            const x = {valueOf() { calls++; return -1n; }};
            for (const k of ["-0", "NaN", "Infinity", "1.5", "4294967295", "1"]) {
                console.log(Reflect.defineProperty(a, k, {value:x}), Reflect.set(a, k, x),
                            Object.hasOwn(a, k), k in a, Reflect.deleteProperty(a, k));
            }
            Object.defineProperty(a, "0", {value:x});
            const d = Reflect.getOwnPropertyDescriptor(a, 0);
            console.log(calls, String(d.value), d.writable, d.enumerable, d.configurable);
            console.log(typeof Object.values(a)[0], Reflect.defineProperty(a, 0, {get:undefined}),
                        Reflect.defineProperty(a, 0, {configurable:false}),
                        error(() => Object.defineProperty(a, 0, {value:1})));
        """, "false true false false true\n" * 6 +
             "7 18446744073709551615 true true true\nbigint false false TypeError\n")

    def test_species_order_aliasing_and_validation(self):
        self.compare("""
            const a = new Uint8Array([1,2,3,4]);
            const log = [];
            Object.defineProperty(a, "constructor", {configurable:true, get() {
                log.push("ctor");
                return {get [Symbol.species]() { log.push("species"); return Uint16Array; }};
            }});
            const m = a.map(x => { log.push(x); return x + 256; });
            const f = a.filter(x => { log.push(x); return x > 2; });
            console.log(m.join(), f.join(), log.join());
            delete a.constructor;
            a.constructor = {[Symbol.species]: function(n) { return new Uint8Array(a.buffer, 1, n); }};
            console.log(a.slice(0, 3).join());
            a.constructor = {[Symbol.species]: BigInt64Array};
            console.log(error(() => a.map(x => x)), error(() => a.slice(0,1)));
            a.constructor = null;
            console.log(error(() => a.subarray()), a.toReversed().join());
        """, "257,258,259,260 3,4 ctor,species,1,2,3,4,1,2,3,4,ctor,species\n"
             "1,1,1\nTypeError TypeError\nTypeError 1,1,1,1\n")

    def test_bounds_during_coercion_and_species(self):
        self.compare("""
            const b = new ArrayBuffer(4, {maxByteLength:8});
            const a = new Uint8Array(b), fixed = new Uint8Array(b, 2, 2);
            fixed.label = "kept";
            a.constructor = {[Symbol.species]: function(...args) {
                console.log(args[0] === b, args[1], args[2]);
                return new Uint8Array(...args);
            }};
            const tail = a.subarray(1);
            const x = {valueOf() { b.resize(1); return 42; }};
            console.log(Reflect.defineProperty(fixed, 0, {value:x}), fixed[0], fixed.label);
            b.resize(6);
            console.log(fixed[0], tail.length, Reflect.preventExtensions(a));
            const detached = new Uint8Array(0);
            detached.buffer.transfer();
            a.constructor = {[Symbol.species]: function() { return detached; }};
            console.log(error(() => a.slice(0,0)), error(() => a.subarray(0,0)));
            b.transfer();
            console.log(Object.keys(fixed).join(), fixed.label, 0 in fixed);
        """, "true 1 undefined\ntrue undefined kept\n0 5 false\nTypeError TypeError\nlabel kept false\n")

    def test_nonextensible_and_distinct_receiver(self):
        self.compare("""
            const a = new Float32Array(2), other = {};
            a.extra = 3;
            Object.preventExtensions(a);
            console.log(Reflect.defineProperty(a, "extra", {value:4}), Reflect.set(a, "new", 1),
                        Reflect.defineProperty(a, 0, {value:2}), a[0], a.extra);
            console.log(Reflect.set(a, 0, 8, other), other[0], a[0]);
            console.log(Reflect.set(a, 2, 9, other), Object.hasOwn(other, 2), Object.isExtensible(a));
            console.log(error(() => Object.freeze(a)), Object.isFrozen(a));
        """, "true false true 2 4\ntrue 8 2\ntrue false false\nTypeError false\n")

    def test_missing_codec_is_catchable_and_can_be_shadowed(self):
        # Non-byte views have no built-in toHex. A missing method must
        # throw a JS TypeError and a user-defined method must be callable.
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "missing.mjs"
            script.write_text("""
                for (const a of [new Float32Array(4), new Uint16Array(2), new Uint32Array(4)]) {
                    try { a.toHex(); throw new Error("missing TypeError"); }
                    catch (e) { if (!(e instanceof TypeError)) throw e; }
                    a.toHex = function() { return this.length; };
                    console.log(a.toHex(), delete a.toHex, a.toHex === undefined);
                }
            """, encoding="utf-8")
            for binary in ("node", ROOT / "bloodjs", ROOT / "bloodrun"):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, script], cwd=directory, timeout=15,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, "4 true true\n2 true true\n4 true true\n")

    def test_new_target_and_prototype_members(self):
        self.compare("""
            function Target() {}
            Target.prototype = {get double() { return this[0] * 2; }};
            const a = Reflect.construct(Int16Array, [[14]], Target);
            console.log(a.double, a.constructor === Object, Object.getPrototypeOf(a) === Target.prototype,
                        a.length, a.map, ArrayBuffer.isView(a));
            const proto = Object.getPrototypeOf(Int16Array.prototype);
            console.log(Int16Array.prototype.hasOwnProperty("map"), proto.hasOwnProperty("map"),
                        Object.getOwnPropertyDescriptor(Int16Array.prototype, "map"),
                        proto[Symbol.iterator] === proto.values);
            const other = new Int16Array([5]);
            Object.defineProperty(other, "extra", {enumerable:true, get() { return this[0] + 1; }});
            console.log(Object.values(other).join(), Object.entries(other)[1].join());
        """, "28 true true undefined undefined true\nfalse true undefined true\n5,6 extra,6\n")

    def test_resource_failures_escape_js(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "limit.js"
            for body, message in [
                ("const a = new Uint16Array(1); a.join = a.toString; a.toString()", "Maximum call stack size exceeded"),
                ("Object.getOwnPropertyDescriptors(new Uint8Array(100000))", "allocation limit"),
                ("const a = new Uint8Array(1); Object.defineProperty(a, 'constructor', "
                 "{get() { return a.slice(); }}); a.slice()", "Maximum call stack size exceeded"),
            ]:
                with self.subTest(message=message):
                    # Only a recursion error may be caught, so any other limit must not reach the catch block.
                    rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in message else ""
                    script.write_text("try {" + body + "} catch (e) {" + rethrow + "}", encoding="utf-8")
                    result = subprocess.run([ROOT / "bloodjs", script], cwd=directory,
                                            capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 1, result)
                    self.assertIn(message, result.stderr)

    def test_inherited_species_and_shadowed_lengths(self):
        self.compare("""
            const T = Object.getPrototypeOf(Int16Array);
            const a = new Int16Array([257, 258]);
            a.constructor = Int16Array;
            Object.defineProperty(T, Symbol.species, {
                get() { if (this !== Int16Array) throw new Error("receiver"); return Uint8Array; }
            });
            Object.defineProperty(T.prototype, "length", {get() { return 100; }});
            Object.defineProperty(Int16Array.prototype, "length", {get() { return 200; }});
            console.log(a.length, a.slice().join());
            Object.defineProperty(a, "length", {value:300});
            console.log(a.length, a.map(x => x).join(), a.filter(() => true).join());
        """, "200 1,2\n300 1,2 1,2\n")
