"""Standalone BloodJS binary memory checks with Node as a second oracle."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BinaryParity(unittest.TestCase):
    def compare(self, source, expected):
        node = shutil.which("node")
        self.assertIsNotNone(node)
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "binary.js"
            script.write_text(source, encoding="utf-8")
            for binary in (node, ROOT / "bloodjs"):
                with self.subTest(binary=binary):
                    result = subprocess.run(
                        [binary, script], cwd=directory, env={"PATH": "", "HOME": directory},
                        capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected)

    def test_aliases_and_copy(self):
        self.compare("""
            const s = new SharedArrayBuffer(12);
            const words = new Int32Array(s, 4, 2), bytes = new Uint8Array(s);
            const data = new DataView(s, 3, 5);
            console.log(s instanceof SharedArrayBuffer, s instanceof ArrayBuffer,
                Object.getPrototypeOf(s) === SharedArrayBuffer.prototype, s.constructor === SharedArrayBuffer);
            console.log(Object.prototype.toString.call(s), typeof Atomics, Object.prototype.toString.call(Atomics));
            data.setUint32(1, 0x12345678, true);
            console.log(Atomics.load(words, 0), bytes.subarray(4, 8).join(","), words.buffer === s, data.buffer === s);
            const copy = s.slice(-8, -4);
            Atomics.store(words, 0, -1);
            console.log(data.getInt32(1), new Int32Array(copy)[0], copy instanceof SharedArrayBuffer,
                copy.growable, copy.maxByteLength, words.slice().buffer instanceof ArrayBuffer);
        """, "true false true true\n[object SharedArrayBuffer] object [object Atomics]\n"
             "305419896 120,86,52,18 true true\n-1 305419896 true false 4 true\n")

    def test_growth_and_clone(self):
        self.compare("""
            const s = new SharedArrayBuffer(5, {maxByteLength: 13});
            const a = new Uint16Array(s, 2), fixed = new Uint16Array(s, 2, 1);
            const d = new DataView(s, 1), f = new DataView(s, 1, 2);
            const tail = a.subarray(1), limited = a.subarray(0, 1);
            const c = structuredClone({s, a, d});
            console.log(c.s !== s, c.a.buffer === c.s, c.d.buffer === c.s, s.growable, s.maxByteLength);
            c.s.grow(11);
            console.log(s.byteLength, a.length, c.a.length, fixed.length, d.byteLength, f.byteLength,
                tail.length, limited.length, tail.buffer === s);
            console.log(Atomics.add(c.a, 3, 4660), d.getUint16(7, true), tail[2]);
            d.setUint16(10, { valueOf() { s.grow(13); return 42; } });
            console.log(c.d.getUint16(10), c.s.byteLength);
        """, "true true true true 13\n11 4 4 1 10 2 3 1 true\n0 4660 4660\n42 13\n")

    def test_conversion_and_wrapping(self):
        self.compare("""
            for (const C of [Int8Array, Uint8Array, Int16Array, Uint16Array, Int32Array, Uint32Array]) {
                const a = new C(2);
                const x = Atomics.store(a, 1.8, -1.7);
                const y = Atomics.compareExchange(a, 1, 4294967295, 5);
                console.log(x, y, Atomics.add(a, 1, 2), Atomics.sub(a, 1, 4), Atomics.or(a, 1, 8),
                    Atomics.and(a, 1, 6), Atomics.xor(a, 1, 3), Atomics.exchange(a, 1, 9), a[1]);
            }
            const a = new BigUint64Array(new SharedArrayBuffer(8));
            console.log(String(Atomics.store(a, 0, "18446744073709551617")), String(a[0]));
            console.log(String(Atomics.sub(a, 0, 2n)), String(Atomics.add(a, 0, true)), String(a[0]));
            const b = new BigInt64Array(a.buffer);
            console.log(String(Atomics.compareExchange(b, 0, 0n, -2n)), String(b[0]), String(a[0]));
        """, "".join(f"-1 {old} 5 7 3 11 2 1 9\n" for old in [-1, 255, -1, 65535, -1, 4294967295])
             + "18446744073709551617 1\n1 18446744073709551615 0\n0 -2 18446744073709551614\n")

    def test_order_and_errors(self):
        self.compare("""
            const s = new SharedArrayBuffer(8, {maxByteLength: 16}), a = new Int32Array(s);
            let log = "";
            function arg(k, n) { return {valueOf() { log += k; a[0]++; return n; }}; }
            console.log(Atomics.compareExchange(a, arg("i", 0), arg("e", 3), arg("r", 42)), log, a[0]);
            for (const fn of [
                () => Atomics.add(a, 2, arg("x", 0)), () => Atomics.load(a, -1),
                () => new Int32Array(s, 2), () => new DataView(s, 7, 2),
                () => s.grow(7), () => s.grow(17), () => new SharedArrayBuffer(4, {maxByteLength: 3}),
                () => new SharedArrayBuffer(1).grow(1), () => Atomics.store(a, 0, 1n),
                () => Atomics.load(new Uint8ClampedArray(1), arg("x", 0)),
                () => Atomics.add(new Float32Array(2), 0, 2), () => Atomics.store(new BigInt64Array(1), 0, 1),
                () => Atomics.wait(new Int32Array(1), 0, 0, 0), () => SharedArrayBuffer(8),
                () => SharedArrayBuffer.prototype.slice.call(new ArrayBuffer(4)),
                () => ArrayBuffer.prototype.slice.call(s)
            ]) {
                try { fn(); console.log("missing throw"); } catch (e) { console.log(e.name); }
            }
            console.log(log, a[0]);
        """, "3 ier 42\n" + "RangeError\n" * 7 + "TypeError\n" * 9 + "ier 42\n")

    def test_wait_immediate_and_descriptors(self):
        self.compare("""
            const s = new SharedArrayBuffer(8), a = new Int32Array(s);
            const r = Atomics.waitAsync(a, 0, 0, 0);
            console.log(Atomics.wait(a, 0, 1), Atomics.wait(a, 0, 0, -1), r.async, r.value, Atomics.notify(a, 0));
            const get = Object.getOwnPropertyDescriptor(SharedArrayBuffer.prototype, "byteLength").get;
            console.log(get.name, get.length, get.call(s), Atomics.compareExchange.length, Atomics.load.name);
            console.log(Atomics.isLockFree(4), Atomics.isLockFree(3), Atomics.isLockFree(1.5), Atomics.pause());
        """, "not-equal timed-out false timed-out 0\nget byteLength 0 8 4 load\ntrue false false undefined\n")

    def test_async_atomic_notifications_share_locations_and_keep_fifo_order(self):
        self.compare("""
            const store = new SharedArrayBuffer(24);
            const a = new Int32Array(store);
            const b = new Int32Array(store, 8, 2);
            const c = new BigInt64Array(store, 8, 1);
            const calls = [];
            function wait(view, index, value, timeout, label) {
                const r = Atomics.waitAsync(view, index, value, timeout);
                console.log(r.async, r.value instanceof Promise);
                r.value.then(v => calls.push(label + "-" + v));
                return r.value;
            }
            const jobs = [wait(a, 2, 0, 1000, "a"), wait(b, 0, 0, undefined, "b"),
                          wait(c, 0, 0n, 1000, "c")];
            const other = new Int32Array(new SharedArrayBuffer(24));
            console.log(Atomics.notify(other, 2), Atomics.notify(a, 1), Atomics.notify(b, 0, 0),
                        Atomics.notify(c, 0, 1.5));
            queueMicrotask(() => calls.push("tick"));
            console.log(Atomics.notify(a, 2, Infinity), Atomics.notify(c, 0));
            Promise.all(jobs).then(v => console.log(v.join(), calls.join()));
        """, "true true\n" * 3 + "0 0 0 1\n2 0\nok,ok,ok tick,a-ok,b-ok,c-ok\n")

    def test_atomic_timeout_and_unreferenced_waiter(self):
        self.compare("""
            const view = new Int32Array(new SharedArrayBuffer(8));
            console.log(Atomics.wait(view, 1, 0, 1), Atomics.wait(view, 0, 1, 1));
            const expiring = Atomics.waitAsync(view, 0, 0, 2);
            const idle = Atomics.waitAsync(view, 1, 0, Infinity);
            console.log(expiring.async, idle.async);
            idle.value.then(() => { throw Error("woke the wrong waiter"); });
            const hold = setTimeout(() => { throw Error("missed timeout"); }, 1000);
            expiring.value.then(value => {
                clearTimeout(hold);
                console.log(value, Atomics.notify(view, 0));
            });
        """, "timed-out not-equal\ntrue true\ntimed-out 0\n")

    def test_atomic_wait_failure_and_file_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            setup = "const view = new Int32Array(new SharedArrayBuffer(8));"
            for body, reason in [
                ("Atomics.wait(view,0,0)", "indefinite atomic wait"),
                ("Atomics.wait(view,0,0,60001)", "file limit"),
                ("Atomics.waitAsync(view,0,0).value.then(() => {throw Error('woke');}); "
                 "Atomics.notify(view,0)", "woke"),
            ]:
                with self.subTest(body=body):
                    proc = subprocess.run([ROOT / "bloodjs", "-e", setup + body], cwd=directory,
                                          capture_output=True, text=True, timeout=5)
                    self.assertEqual(proc.returncode, 1, proc)
                    self.assertIn(reason, proc.stderr)

    def test_typed_array_intrinsics(self):
        self.compare("""
            const T = Object.getPrototypeOf(Int16Array);
            console.log(T.name, T.length, T === Object.getPrototypeOf(Uint8Array), T.prototype.constructor === T,
                T.of === Uint32Array.of, T.from === BigInt64Array.from);
            const bytes = new Uint8Array([5,6]);
            console.log(bytes instanceof T, T.prototype.set === bytes.set,
                T.prototype.map === Float32Array.prototype.map, T.prototype.slice.length);
            T.prototype.set.call(bytes, [258], 1);
            console.log(T.prototype.join.call(bytes, ":"), Int16Array.prototype.constructor === Int16Array);
            for (const fn of [() => new T(), () => T(), () => T.prototype.map.call([], x => x)]) {
                try { fn(); console.log("missing throw"); } catch (e) { console.log(e.name); }
            }
        """, "TypedArray 0 true true true true\ntrue true true 2\n5:2 true\n" + "TypeError\n" * 3)

    def test_typed_subclasses(self):
        self.compare("""
            class Words extends Int16Array {
                #n = 2;
                read(i) { return this[i] * this.#n; }
                fill(x) { return super.fill(x + 1); }
            }
            const s = new SharedArrayBuffer(8, {maxByteLength: 12});
            const a = new Words(s, 2);
            const tail = a.subarray(1);
            a.fill(6);
            const copy = a.slice(1);
            s.grow(12);
            console.log(a instanceof Words, a instanceof Int16Array, Words.BYTES_PER_ELEMENT, a.read(1));
            console.log(tail instanceof Words, tail.length, copy instanceof Words, copy.length, tail.buffer === s);
            console.log(Atomics.add(tail, 0, 3), a[1], copy[0], Words.of(65535)[0], Words.from([2]).read(0));
            class Small extends Uint32Array { static get [Symbol.species]() { return Uint8Array; } }
            const x = new Small([258, 259]);
            const y = x.filter((v, i) => { x[i] = 0; return true; });
            console.log(y instanceof Uint8Array, y.join(), x.map(() => 511).join(), new Small([300]).slice()[0]);
            class Big extends BigInt64Array {}
            const b = new Big([1n, -2n]);
            console.log(b.map(n => n + 2n) instanceof Big, String(b.subarray(1)[0]), b.slice().buffer !== b.buffer);
        """, "true true 2 14\ntrue 4 true 2 true\n7 10 7 -1 4\ntrue 2,3 255,255 44\ntrue -2 true\n")

    def test_buffer_conversions_and_brand_checks(self):
        self.compare("""
            let log = "";
            const length = {valueOf() { log += "L"; return "4.9"; }};
            const options = {get maxByteLength() { log += "M"; return undefined; }};
            const a = new ArrayBuffer(length, options), s = new SharedArrayBuffer(length, options);
            console.log(log, a.maxByteLength, a.resizable, s.maxByteLength, s.growable,
                Object.getPrototypeOf(Atomics) === Object.prototype);
            for (const [C, b, wrong] of [[ArrayBuffer, a, s], [SharedArrayBuffer, s, a]]) {
                const get = Object.getOwnPropertyDescriptor(C.prototype, "maxByteLength").get;
                console.log(get.name, get.call(b));
                try { get.call(wrong); } catch (e) { console.log(e.name); }
            }
        """, "LMLM 4 false 4 false true\n" + "get maxByteLength 4\nTypeError\n" * 2)

    def test_subclass_widths_and_alignment(self):
        self.compare("""
            for (const C of [Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array,
                             Int32Array, Uint32Array, Float32Array, Float64Array, BigInt64Array, BigUint64Array]) {
                class Child extends C {}
                const s = new SharedArrayBuffer(32);
                const x = new Child(s, C.BYTES_PER_ELEMENT, 2);
                const y = x.subarray(1);
                const n = C === BigInt64Array || C === BigUint64Array ? 17n : 17;
                y[0] = n;
                console.log(x instanceof Child, x instanceof C, y instanceof Child, x[1] === n,
                    y.byteOffset === 2 * C.BYTES_PER_ELEMENT, y.buffer === s);
            }
        """, "true true true true true true\n" * 11)

    def test_uncaught_failure_propagates(self):
        result = subprocess.run(
            [ROOT / "bloodjs", "-e", "Atomics.load(new Int32Array(new SharedArrayBuffer(4)), 1)"],
            env={"PATH": ""}, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("RangeError", result.stderr)
