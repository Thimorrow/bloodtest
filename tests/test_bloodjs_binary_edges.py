"""Binary intrinsic descriptors and reentrant conversions in standalone BloodJS."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BinaryEdges(unittest.TestCase):
    def compare(self, source, expected, *flags):
        for command in (["node", *flags], [ROOT / "bloodjs"]):
            with self.subTest(engine=command[0]):
                result = subprocess.run([*command, "-e", source], capture_output=True,
                                        text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stdout, expected)

    def test_codec_metadata_and_options(self):
        self.compare("""
            for (const owner of [Uint8Array, Uint8Array.prototype]) {
                for (const suffix of ["Hex", "Base64"]) {
                    const key = (owner === Uint8Array ? "from" : "to") + suffix;
                    const d = Object.getOwnPropertyDescriptor(owner, key);
                    console.log(d.value.name, d.value.length, d.writable, d.enumerable, d.configurable);
                    try { new d.value(""); } catch (e) { console.log(e.name); }
                }
            }
            const log = [];
            const opts = new Proxy({}, {get(t, key) { log.push(key); }});
            console.log(Uint8Array.fromBase64("Zg==", opts).toHex(), log.join());
        """, "".join(f"{key} {arity} true false true\nTypeError\n"
                     for key, arity in [("fromHex", 1), ("fromBase64", 1),
                                        ("toHex", 0), ("toBase64", 0)]) +
             "66 alphabet,lastChunkHandling\n", "--js-base-64")

    def test_atomic_index_snapshot_and_operand_order(self):
        self.compare("""
            const b = new ArrayBuffer(8, {maxByteLength: 16}), a = new Int32Array(b);
            let log = "";
            function arg(name, size, n) {
                return {valueOf() { log += name; b.resize(size); return n; }};
            }
            try { Atomics.add(a, arg("i", 16, 2), arg("v", 8, 3)); }
            catch (e) { console.log(e.name, log, a.join()); }
            a[1] = 9;
            console.log(Atomics.compareExchange(a, arg("i", 4, 1),
                arg("e", 4, 0), arg("r", 8, 42)), log, a.join());
            const fixed = new Int32Array(b, 4, 1);
            try { Atomics.load(fixed, arg("i", 7, 0)); }
            catch (e) { console.log(e.name, log, a.join()); }
            try { Atomics(); } catch (e) { console.log(e.name); }
        """, "RangeError i 0,0,0,0\n0 iier 0,42\nTypeError iieri 0\nTypeError\n")

    def test_typed_array_iterator_and_properties(self):
        self.compare("""
            const a = new Uint8Array(1);
            console.log(a.toString === Array.prototype.toString, a.toString());
            Object.setPrototypeOf(a, new Proxy(Uint8Array.prototype, {
                has(t, k) { throw new Error(k); }
            }));
            console.log(Reflect.has(a, 0), Reflect.has(a, 1));
            try { Reflect.has(a, "foo"); } catch (e) { console.log(e.message); }
            try { console.log("bar" in a); } catch (e) { console.log(e.message); }
            Object.defineProperty(a, "foo", {value: 1});
            console.log(Reflect.has(a, "foo"));
            const source = [1, 2];
            let reads = 0;
            Object.defineProperty(source, Symbol.iterator, {
                get() { ++reads; return Array.prototype.values; }
            });
            console.log(new Uint16Array(source).join(), reads);
            const proto = Object.getPrototypeOf([].values()), saved = proto.next;
            let n = 3;
            proto.next = function() { return {done: n === 0, value: n--}; };
            const result = new Uint16Array([0]);
            proto.next = saved;
            console.log(result.join());
        """, "true 0\ntrue false\nfoo\nbar\ntrue\n1,2 1\n3,2,1\n")

    def test_data_view_descriptor_and_restored_bounds(self):
        self.compare("""
            const b = new ArrayBuffer(6, {maxByteLength: 8}), v = new DataView(b, 2, 4);
            const d = Object.getOwnPropertyDescriptor(DataView.prototype, "setUint16");
            console.log(d.value === v.setUint16, d.enumerable, d.writable, d.configurable);
            b.resize(2);
            d.value.call(v, 2, {valueOf() { b.resize(6); return 0x1234; }});
            console.log(new Uint8Array(b).join());
            try { v.setUint16(3, 65535); } catch (e) { console.log(e.name, v.getUint16(2)); }
            delete DataView.prototype.setUint16;
            console.log(typeof v.setUint16);
            d.value.call(v, 2, 1);
            console.log(v.getUint16(2));
        """, "true false true true\n0,0,0,0,18,52\nRangeError 4660\nundefined\n1\n")

    def test_pinned_codec_setters_and_tracking_index(self):
        # Node 24 lacks both setters and throws TypeError for a lost tracking
        # index. Check these newer Test262 expectations directly in BloodJS.
        result = subprocess.run([ROOT / "bloodjs", "-e", """
            const a = new Uint8Array(new ArrayBuffer(4).transferToImmutable());
            let reads = 0;
            for (const name of ["setFromBase64", "setFromHex"]) {
                const d = Object.getOwnPropertyDescriptor(Uint8Array.prototype, name);
                console.log(d.value.name, d.value.length, d.writable, d.enumerable, d.configurable);
                try { new d.value(""); } catch (e) { console.log(e.name); }
                try { a[name]("0000", {get alphabet() { reads++; }}); }
                catch (e) { console.log(e.name, reads, a.join()); }
            }
            const b = new ArrayBuffer(8, {maxByteLength: 8}), view = new Int32Array(b);
            view[0] = 37;
            try { Atomics.add(view, {valueOf() { b.resize(7); return 1; }}, 1); }
            catch (e) { console.log(e.name, view.join()); }
        """], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, "".join(
            f"{name} 1 true false true\nTypeError\nTypeError 0 0,0,0,0\n"
            for name in ("setFromBase64", "setFromHex")) + "RangeError 37\n")
