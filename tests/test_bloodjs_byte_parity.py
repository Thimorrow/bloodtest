"""Binary data conversions and observable ordering in standalone BloodJS."""

import subprocess
import tempfile
import unittest
from pathlib import Path

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class ByteParity(unittest.TestCase):
    def execute(self, binary, source):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "bytes.js"
            script.write_text("""
                function error(fn) {
                    try { fn(); return "miss"; } catch (e) { return e.name; }
                }
            """ + source, encoding="utf-8")
            result = subprocess.run([binary, script], cwd=directory, text=True,
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result)
            return result.stdout

    def compare(self, source, expected):
        for binary in ("node", BLOODJS):
            with self.subTest(binary=binary):
                self.assertEqual(self.execute(binary, source), expected)

    def test_typed_copy_uses_internal_length_but_generic_slice_reads_length(self):
        self.compare("""
            let reads = 0;
            const source = new Uint16Array([21, 22]);
            Object.defineProperty(source, "length", {get() { reads++; return 1; }});
            const copy = new Uint16Array(source);
            const other = new Float32Array(2);
            other.set(source);
            console.log(copy.length, copy[1], other[1], reads);
            console.log(Array.prototype.slice.call(source).length, reads);
        """, "2 22 22 0\n1 1\n")

    def test_float16_rounding_and_endianness(self):
        self.compare("""
            const d = new DataView(new ArrayBuffer(4));
            for (const n of [0, -0, 2 ** -25, 3 * 2 ** -25, 1 + 2 ** -11,
                             1 + 2 ** -11 + 2 ** -40, 65504, 65520, -Infinity]) {
                d.setFloat16(1, n, true);
                console.log(d.getUint16(1, true), d.getUint16(1), Object.is(d.getFloat16(1, true), -0));
            }
            d.setFloat16(0, NaN);
            console.log(Number.isNaN(d.getFloat16(0)), error(() => d.setFloat16(0, 1n)));
        """, "0 0 false\n32768 128 true\n0 0 false\n2 512 false\n15360 60 false\n"
             "15361 316 false\n31743 65403 false\n31744 124 false\n64512 252 false\ntrue TypeError\n")

    def test_reentrant_offset_and_value(self):
        self.compare("""
            const b = new ArrayBuffer(6, {maxByteLength: 8}), d = new DataView(b, 2);
            const bytes = new Uint8Array(b), log = [];
            const index = {valueOf() { log.push("index"); return 0; }};
            const value = {valueOf() { log.push("value"); b.resize(6); return 0x1234; }};
            b.resize(1);
            d.setUint16(index, value);
            console.log(log.join(), bytes.join());
            b.resize(1);
            console.log(d.getUint8({valueOf() { b.resize(6); bytes[2] = 77; return 0; }}));
            b.transfer();
            console.log(error(() => d.setUint16(-1, value)),
                error(() => d.setUint16(99, Symbol())), error(() => d.getUint8(index)), log.join());
        """, "index,value 0,0,18,52,0,0\n77\nRangeError TypeError TypeError index,value,index\n")

    def test_slice_species_and_live_bytes(self):
        self.compare("""
            for (const C of [ArrayBuffer, SharedArrayBuffer]) {
                const b = new C(4), bytes = new Uint8Array(b), log = [];
                let output;
                b.constructor = {get [Symbol.species]() {
                    log.push("species");
                    return function(n) {
                        log.push(n);
                        bytes[1] = 42;
                        output = new C(n + 1);
                        new Uint8Array(output).fill(9);
                        return output;
                    };
                }};
                const result = b.slice({valueOf() {log.push("start"); return 1; }},
                                       {valueOf() {log.push("end"); return 3; }});
                console.log(log.join(), result === output, new Uint8Array(result).join());
                b.constructor = {[Symbol.species]: function() { return b; }};
                console.log(error(() => b.slice()));
            }
        """, "start,end,species,2 true 42,0,9\nTypeError\n" * 2)

    def test_slice_rechecks_after_constructor_and_ignores_shadowed_length(self):
        self.compare("""
            const source = new ArrayBuffer(4, {maxByteLength: 8});
            const data = new Uint8Array(source);
            data.set([1, 2, 3, 4]);
            const log = [];
            Object.defineProperty(source, "byteLength", {get() { throw new Error(); }});
            Object.defineProperty(source, "constructor", {get() {
                log.push("constructor");
                return {[Symbol.species]: function(n) {
                    log.push(n);
                    source.resize(2);
                    const out = new ArrayBuffer(n);
                    new Uint8Array(out).fill(7);
                    return out;
                }};
            }});
            console.log(new Uint8Array(source.slice(1)).join(), log.join());
            const d = new DataView(source);
            Object.defineProperty(d, "x", {value: 3, configurable: true});
            console.log(d.hasOwnProperty("x"), d.x, delete d.x, d.hasOwnProperty("x"));
        """, "2,7,7 constructor,3\ntrue 3 true false\n")

    def test_binary_own_fields_and_extensibility(self):
        self.compare("""
            for (const b of [new ArrayBuffer(4), new SharedArrayBuffer(4)]) {
                for (const target of [b, new DataView(b)]) {
                    target.first = 1;
                    Object.defineProperty(target, "hidden", {value: 2});
                    target.last = 3;
                    const keys = [];
                    for (const key in target) keys.push(key);
                    Object.preventExtensions(target);
                    console.log(keys.join(), Object.keys(target).join(), Object.isExtensible(target),
                        Reflect.defineProperty(target, "more", {value: 4}));
                }
            }
        """, "first,last first,last false false\n" * 4)

    def test_immutable_buffer(self):
        # Node 24 lacks the immutable ArrayBuffer proposal.
        output = self.execute(BLOODJS, """
            const source = new ArrayBuffer(3, {maxByteLength: 5});
            new Uint8Array(source).set([1, 2, 3]);
            const b = source.transferToImmutable(4), d = new DataView(b);
            const bytes = new Uint8Array(b);
            let calls = 0;
            const arg = {valueOf() { calls++; return 0; }};
            console.log(source.detached, d.buffer.immutable, b.resizable, bytes.join());
            console.log(error(() => d.setFloat16(arg, arg)), calls, error(() => b.transfer(arg)), calls);
            console.log(error(() => bytes.fill(9)), error(() => bytes.set([0])),
                error(() => Atomics.store(bytes, 0, 5)), bytes.join());
            console.log(b.slice().immutable, b.sliceToImmutable(1).immutable);
        """)
        self.assertEqual(output, "true true false 1,2,3,0\nTypeError 0 TypeError 1\n"
                         "TypeError TypeError TypeError 1,2,3,0\nfalse true\n")


if __name__ == "__main__":
    unittest.main()
