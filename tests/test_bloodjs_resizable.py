"""Resizable backing stores and reentrant view operations in standalone BloodJS."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ResizableBuffers(unittest.TestCase):
    def compare(self, source, expected):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "views.js"
            script.write_text("""
                function error(f) {
                    try { f(); return "miss"; } catch (e) { return e.name; }
                }
            """ + source, encoding="utf-8")
            node = shutil.which("node")
            self.assertIsNotNone(node)
            for binary in (node, ROOT / "bloodjs"):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, script], cwd=directory,
                                            env={"PATH": "", "HOME": directory},
                                            capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected)

    def test_shrink_zero_fill_and_recovery(self):
        self.compare("""
            const b = new ArrayBuffer(7, {maxByteLength: 13});
            const all = new Uint8Array(b), words = new Uint16Array(b, 2);
            const fixed = new Uint16Array(b, 2, 2), empty = new Uint8Array(b, 4, 0);
            const tail = words.subarray(1), pair = words.subarray(0, 2);
            all.set([1, 2, 3, 4, 5, 6, 7]);
            console.log(b.resizable, words.buffer === b, tail.buffer.maxByteLength, words.length);
            b.resize(5);
            console.log(words.length, tail.byteOffset, tail.length, fixed.byteOffset, pair.length,
                fixed[0], error(() => fixed.fill(1)), empty.byteOffset);
            b.resize(1);
            console.log(words.byteOffset, tail.byteOffset, empty.byteOffset, error(() => empty.values()));
            b.resize(10);
            console.log(all.join(), words.length, fixed.length, pair.byteOffset, tail.length, empty.byteOffset);
            tail[0] = 257;
            console.log(fixed[1], all[4], all[5]);
        """, "true true 13 2\n1 4 0 0 0 undefined TypeError 4\n0 0 0 TypeError\n"
             "1,0,0,0,0,0,0,0,0,0 4 2 2 3 4\n257 1 1\n")

    def test_all_element_widths(self):
        self.compare("""
            for (const C of [Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array,
                             Int32Array, Uint32Array, Float32Array, Float64Array, BigInt64Array, BigUint64Array]) {
                const w = C.BYTES_PER_ELEMENT;
                const b = new ArrayBuffer(4*w, {maxByteLength: 8*w});
                const a = new C(b, w), fixed = new C(b, w, 2);
                const sub = a.subarray(1, undefined);
                b.resize(3*w - 1);
                console.log(a.length, fixed.length, sub.length, error(() => new C(fixed)));
                b.resize(7*w);
                console.log(a.length, fixed.length, sub.length, sub.byteOffset === 2*w);
            }
        """, "1 0 0 TypeError\n6 2 5 true\n" * 11)

    def test_data_view(self):
        self.compare("""
            const b = new ArrayBuffer(6, {maxByteLength: 12});
            const d = new DataView(b, 2), f = new DataView(b, 2, 4);
            f.setUint32(0, 0x12345678);
            b.resize(4);
            console.log(d.byteLength, d.getUint16(0), error(() => d.getUint32(0)),
                error(() => f.byteLength), error(() => f.byteOffset), error(() => f.getUint8(0)));
            b.resize(1);
            console.log(d.buffer === b, error(() => d.byteLength), error(() => d.setUint8(0, 1)));
            b.resize(8);
            console.log(d.byteLength, f.byteLength, f.byteOffset, f.getUint32(0));
            console.log(error(() => f.setUint16(0, {valueOf() { b.resize(2); return 42; }})),
                d.byteLength, error(() => d.getUint8(0)));
        """, "2 4660 RangeError TypeError TypeError TypeError\ntrue TypeError TypeError\n"
             "6 4 2 0\nTypeError 0 RangeError\n")

    def test_limits_and_brand(self):
        self.compare("""
            const b = new ArrayBuffer(2, {get maxByteLength() { return 5.9; }});
            const resize = ArrayBuffer.prototype.resize;
            console.log(resize.name, resize.length, b.maxByteLength, resize.call(b, 4.5), b.byteLength);
            console.log(error(() => new ArrayBuffer(5, {maxByteLength: 4})),
                error(() => b.resize(-1)), error(() => b.resize(6)), error(() => b.resize(Infinity)),
                error(() => b.resize(1n)), b.byteLength);
            console.log(error(() => resize.call({})), error(() => resize.call(new SharedArrayBuffer(2))),
                error(() => new ArrayBuffer(1).resize(1)), error(() => new Uint16Array(b, 1)));
            b.resize();
            const z = new ArrayBuffer(0, {maxByteLength: 0});
            console.log(b.byteLength, z.resizable, z.resize(0), error(() => z.resize(1)));
        """, "resize 1 5 undefined 4\nRangeError RangeError RangeError RangeError TypeError 4\n"
             "TypeError TypeError TypeError RangeError\n0 true undefined RangeError\n")

    def test_saved_getters_and_detachment(self):
        self.compare("""
            const b = new ArrayBuffer(4, {maxByteLength: 8}), d = new DataView(b, 2);
            const get = Object.getOwnPropertyDescriptor(DataView.prototype, "byteOffset").get;
            const max = Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "maxByteLength").get;
            console.log(get.call(d), max.call(b));
            b.resize(1);
            console.log(error(() => get.call(d)));
            b.resize(8);
            console.log(get.call(d), ArrayBuffer.prototype.transfer.length,
                ArrayBuffer.prototype.transferToFixedLength.name);
            b.transfer();
            console.log(max.call(b), error(() => get.call(d)));
        """, "2 8\nTypeError\n2 0 transferToFixedLength\n0 TypeError\n")

    def test_transfer(self):
        self.compare("""
            const b = new ArrayBuffer(3, {maxByteLength: 5});
            const a = new Uint8Array(b), d = new DataView(b);
            a.set([11, 12, 13]);
            console.log(error(() => b.transfer(6)), b.detached);
            const c = d.buffer.transfer(4);
            console.log(b.detached, b.resizable, b.maxByteLength, b.byteLength, a.length, a[0], d.buffer === b);
            console.log(error(() => b.resize(1)), error(() => new Uint8Array(b)), error(() => d.byteLength),
                error(() => a.slice()), error(() => b.transfer()), error(() => b.slice()));
            console.log(c.resizable, c.maxByteLength, new Uint8Array(c).join());
            const fixed = c.transferToFixedLength(6);
            console.log(c.detached, fixed.resizable, fixed.maxByteLength, new Uint8Array(fixed).join());
            const z = new ArrayBuffer(0);
            console.log(z.transfer().detached, z.detached);
        """, "RangeError false\ntrue true 0 0 0 undefined true\n" + "TypeError " * 5 +
             "TypeError\ntrue 5 11,12,13,0\ntrue false 6 11,12,13,0,0,0\nfalse true\n")

    def test_clone_aliases_and_callbacks(self):
        self.compare("""
            const b = new ArrayBuffer(4, {maxByteLength: 8}), a = new Uint8Array(b);
            a.set([1,2,3,4]);
            const c = structuredClone({b, a, d: new DataView(b, 1)});
            c.b.resize(6);
            console.log(c.a.buffer === c.b, c.d.buffer === c.b, c.d.byteLength, c.a.join(), a.length);
            const seen = [];
            a.forEach((v, i) => { seen.push(String(v)); if (i === 0) b.resize(2); });
            console.log(seen.join(), a.join());
            const copy = b.slice({valueOf() { b.resize(1); return 0; }});
            console.log(copy.resizable, new Uint8Array(copy).join());
        """, "true true 5 1,2,3,4,0,0 4\n1,2,undefined,undefined 1,2\nfalse 1,0\n")

    def test_reentrant_methods_and_iterators(self):
        self.compare("""
            const b = new ArrayBuffer(4, {maxByteLength: 8}), a = new Uint8Array(b);
            a.fill(2);
            const it = a.values(), fixed = new Uint8Array(b, 1, 3).values();
            console.log(it.next().value, fixed.next().value);
            const shrink = {valueOf() { b.resize(1); return 4; }};
            console.log(a.with(0, shrink).join(), error(() => fixed.next()), it.next().done);
            b.resize(6);
            console.log(a.values().next().value, fixed.next().value, a.join());
            console.log(error(() => Atomics.add(a, 2, shrink)), a.join());
            b.resize(4);
            console.log(a.slice(shrink).length, a.length);
        """, "2 2\n4,0,0,0 TypeError true\n2 0 2,0,0,0,0,0\nTypeError 2\n0 1\n")

    def test_clone_transfer(self):
        self.compare("""
            const b = new ArrayBuffer(3, {maxByteLength: 7}), a = new Uint8Array(b);
            a[2] = 77;
            console.log(error(() => structuredClone(a, {transfer:[b,b]})), b.detached);
            const c = structuredClone({a, b}, {transfer:[b]});
            c.b.resize(5);
            console.log(b.detached, a.length, c.a.buffer === c.b, c.b.maxByteLength, c.a.join());
        """, "DataCloneError false\ntrue 0 true 7 0,0,77,0,0\n")

    def test_exhaustion_is_permanent(self):
        # Node 24 resumes an exhausted RAB iterator on growth. The iterator
        # protocol requires completion to be permanent.
        result = subprocess.run([ROOT / "bloodjs", "-p", """(() => {
            const b = new ArrayBuffer(1, {maxByteLength: 2});
            const it = new Uint8Array(b).values();
            it.next();
            const done = it.next().done;
            b.resize(2);
            return done && it.next().done;
        })()"""], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, "true\n")

    def test_allocation_limit_propagates(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "limit.js"
            script.write_text("""
                const b = new ArrayBuffer(1, {maxByteLength: 100000000});
                try { b.resize(100000000); } catch (e) { console.log("caught"); }
            """, encoding="utf-8")
            result = subprocess.run([ROOT / "bloodjs", script], cwd=directory,
                                    capture_output=True, text=True, timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("BloodJS allocation limit exceeded", result.stderr)
            self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
