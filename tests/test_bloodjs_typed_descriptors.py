"""Standalone descriptor checks against Node, without a network or external harness."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class TypedDescriptors(unittest.TestCase):
    def compare(self, source, expected):
        self.assertIsNotNone(NODE, "Node is required for differential tests")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "descriptor.js"
            script.write_text(source, encoding="utf-8")
            for binary in (NODE, ROOT / "bloodjs"):
                with self.subTest(binary=binary):
                    result = subprocess.run(
                        [binary, script], cwd=directory, env={"PATH": "", "HOME": directory},
                        capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected)

    def test_shared_typed_array_accessors(self):
        self.compare("""
            const proto = Object.getPrototypeOf(Uint8Array.prototype);
            console.log(proto === Object.getPrototypeOf(Float64Array.prototype));
            const descriptors = Object.getOwnPropertyDescriptors(proto);
            const buffer = new ArrayBuffer(32);
            const view = new Float64Array(buffer, 8, 2);
            for (const key of ["buffer", "byteLength", "byteOffset", "length"]) {
                const d = Object.getOwnPropertyDescriptor(proto, key);
                const read = Function.prototype.call.bind(d.get);
                console.log(d.get === descriptors[key].get, d.get.name, d.get.length,
                            d.set, d.enumerable, d.configurable, "value" in d, "writable" in d);
                console.log(Object.hasOwn(proto, key), Object.getOwnPropertyDescriptor(Uint8Array.prototype, key),
                            key === "buffer" ? read(view) === buffer : read(view));
            }
        """, "true\n" + "".join(
            f"true get {key} 0 undefined false true false false\ntrue undefined {value}\n"
            for key, value in [("buffer", "true"), ("byteLength", 16), ("byteOffset", 8), ("length", 2)]
        ))

    def test_data_view_has_its_own_accessors(self):
        self.compare("""
            const buffer = new ArrayBuffer(16);
            const view = new DataView(buffer, 3, 5);
            const proto = DataView.prototype;
            for (const key of ["buffer", "byteLength", "byteOffset"]) {
                const d = Reflect.getOwnPropertyDescriptor(proto, key);
                const value = d.get.call(view);
                console.log(d.get.name, d.get.length, d.set, d.enumerable, d.configurable,
                            key === "buffer" ? value === buffer : value);
            }
            console.log(Object.getOwnPropertyDescriptor(proto, "length"));
        """, "get buffer 0 undefined false true true\nget byteLength 0 undefined false true 5\n"
             "get byteOffset 0 undefined false true 3\nundefined\n")

    def test_brand_checks_and_borrowed_getters(self):
        self.compare("""
            const proto = Object.getPrototypeOf(Uint8Array.prototype);
            const typed = Object.getOwnPropertyDescriptor(proto, "byteLength").get;
            const data = Object.getOwnPropertyDescriptor(DataView.prototype, "byteLength").get;
            const view = new Uint16Array(3);
            const dv = new DataView(view.buffer, 1, 2);
            const fake = {byteLength: 99};
            Object.defineProperty(fake, "size", {get: typed});
            console.log(typed !== data, typed.call(view), data.call(dv), Reflect.get(proto, "byteLength", view));
            for (const read of [() => typed.call(dv), () => data.call(view), () => typed.call(view.buffer),
                                () => typed.call(new Proxy(view, {})), () => data.call(fake), () => typed(),
                                () => fake.size, () => proto.byteLength, () => Uint8Array.prototype.byteLength]) {
                try { console.log(read()); } catch (e) { console.log(e instanceof TypeError); }
            }
        """, "true 6 2 6\n" + "true\n" * 9)

    def test_method_metadata_writes_deletion_and_restoration(self):
        self.compare("""
            for (const [fn, key] of [[Math.abs, "length"], [Number.isNaN, "length"],
                                     [Object.keys, "name"], [String.prototype.slice, "length"]]) {
                const d = Object.getOwnPropertyDescriptor(fn, key);
                fn[key] = "changed";
                console.log(fn[key], d.value, d.writable, d.enumerable, d.configurable, Reflect.set(fn, key, 42));
                console.log(delete fn[key], fn.hasOwnProperty(key), Object.getOwnPropertyDescriptor(fn, key));
                Object.defineProperty(fn, key, d);
                console.log(Object.hasOwn(fn, key), fn[key]);
            }
        """, "".join(
            f"{value} {value} false false true false\ntrue false undefined\ntrue {value}\n"
            for value in [1, 1, "keys", 2]
        ))

    def test_strict_writes_and_configurable_redefinition(self):
        self.compare("""
            "use strict";
            const fn = Math.abs;
            try { fn.length = 5; } catch (e) { console.log(e.name); }
            Object.defineProperty(fn, "length", {writable: true, enumerable: true});
            fn.length = 4;
            console.log(fn.length, Object.keys(fn).join(), fn.propertyIsEnumerable("length"), fn(-3));
        """, "TypeError\n4 length true 3\n")

    def test_saved_getters_survive_prototype_changes(self):
        self.compare("""
            for (const view of [new Uint16Array(3), new DataView(new ArrayBuffer(6))]) {
                const proto = view instanceof DataView ? DataView.prototype : Object.getPrototypeOf(Uint8Array.prototype);
                const d = Object.getOwnPropertyDescriptor(proto, "byteLength");
                console.log(delete proto.byteLength, view.byteLength, d.get.call(view));
                Object.defineProperty(proto, "byteLength", {get() { return 42; }, configurable: true});
                console.log(view.byteLength, d.get.call(view));
                console.log(Reflect.defineProperty(proto, "byteLength", d), view.byteLength);
            }
        """, "true undefined 6\n42 6\ntrue 6\n" * 2)
