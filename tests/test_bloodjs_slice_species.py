"""Array.prototype.slice species and property creation in standalone BloodJS."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class SliceSpecies(unittest.TestCase):
    def compare(self, source, expected):
        self.assertIsNotNone(NODE, "Node is required for differential tests")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "slice.js"
            script.write_text(source, encoding="utf-8")
            for binary in (NODE, ROOT / "bloodjs"):
                with self.subTest(binary=binary):
                    result = subprocess.run(
                        [binary, script], capture_output=True, text=True, timeout=15,
                        cwd=directory, env={"PATH": "", "HOME": directory},
                    )
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected)

    def test_subclass_slice_reads_live_instance_and_prototype(self):
        self.compare("""
            class Sub extends Array { static get [Symbol.species]() { return Array; } }
            const a = new Sub(5);
            a[2] = undefined;
            a[3] = 4;
            Object.defineProperty(a, "0", { get() {
                console.log("own", this === a);
                return 7;
            }});
            Object.defineProperty(Sub.prototype, "1", { get() {
                console.log("inherited", this === a);
                return 8;
            }});
            Object.defineProperty(Sub.prototype, "3", { value: 9 });
            for (const copy of [a.slice(), Array.prototype.slice.call(a)]) {
                console.log(copy[0], copy[1], 2 in copy, copy[3], 4 in copy);
            }
        """, "own true\ninherited true\n" * 2 + "7 8 true 4 false\n" * 2)

    def test_object_bounds_are_coerced_in_order_without_mutation(self):
        self.compare("""
            console.log(JSON.stringify([1].slice({})));
            const a = [1, 2, 3];
            const start = { valueOf() { console.log("start"); return 1; } };
            const end = { valueOf() { console.log("end"); return -1; } };
            console.log(JSON.stringify(a.slice(start, end)), JSON.stringify(a));
        """, "[1]\nstart\nend\n[2] [1,2,3]\n")

    def test_test262_non_extensible_target(self):
        data = json.loads((ROOT / "tests/test262/corpus.json").read_text(encoding="utf-8"))
        case = data["cases"]["test/built-ins/Array/prototype/slice/target-array-non-extensible.js"]
        self.compare("\n".join(data["harness"]) + "\n" + case["source"], "")

    def test_custom_target_and_sparse_range(self):
        self.compare("""
            function Result(size) {
                this.size = size;
                this[1] = "keep";
            }
            const a = [0, 1, , undefined, , 5];
            a.constructor = { [Symbol.species]: Result };
            for (const b of [a.slice(1, -1), Array.prototype.slice.call(a, 1, -1)]) {
                console.log(b instanceof Result, b.size, b.length, b[0], b[1], 2 in b, 3 in b);
            }
        """, "true 4 4 1 keep true false\n" * 2)

    def test_defines_indices_and_sets_length(self):
        self.compare("""
            const target = {};
            Object.defineProperty(target, "0", {
                set() { throw new Error("unexpected index setter"); }, configurable: true
            });
            Object.defineProperty(target, "length", {
                set(n) { console.log("length", n, this[0]); }
            });
            const a = [7];
            a.constructor = { [Symbol.species]: function() { return target; } };
            const b = a.slice();
            const d = Object.getOwnPropertyDescriptor(b, "0");
            console.log(b === target, d.value, d.writable, d.enumerable, d.configurable);
        """, "length 1 7\ntrue 7 true true true\n")

    def test_rejected_definitions_and_final_length(self):
        self.compare("""
            const a = [1];
            class Sub extends Array {}
            for (const target of [
                Object.preventExtensions([]), Object.preventExtensions(new Sub()), Object.seal([0]),
                Object.defineProperty({}, "0", {value: 0, writable: true}),
                Object.defineProperty({}, "length", {value: 1})
            ]) {
                a.constructor = { [Symbol.species]: function() { return target; } };
                try { a.slice(); } catch (e) { console.log(e.name, target[0]); }
            }
        """, "TypeError undefined\n" * 2 + "TypeError 0\nTypeError 0\nTypeError 1\n")

    def test_invalid_constructors_even_for_empty_ranges(self):
        self.compare("""
            const a = [1];
            for (const ctor of [null, 1, { [Symbol.species]: {} }, { [Symbol.species]: () => [] },
                                { [Symbol.species]: Math.max }, { [Symbol.species]: Symbol },
                                { [Symbol.species]: Object.preventExtensions }]) {
                a.constructor = ctor;
                try { a.slice(1); } catch (e) { console.log(e.name); }
            }
        """, "TypeError\n" * 7)

    def test_defaults_and_non_array_receiver(self):
        self.compare("""
            const a = [1, , undefined];
            for (const ctor of [Array, Object, undefined, {}, { [Symbol.species]: null }]) {
                a.constructor = ctor;
                const b = a.slice();
                console.log(Array.isArray(b), b.length, 1 in b, 2 in b);
            }
            const obj = {length: 1, 0: 42, get constructor() { throw new Error("read"); }};
            console.log(Array.prototype.slice.call(obj)[0]);
        """, "true 3 false true\n" * 5 + "42\n")

    def test_bounds_and_species_getters_run_before_live_copy(self):
        self.compare("""
            const a = [1, 2, 3];
            const start = {valueOf() { console.log("start"); return 0; }};
            Object.defineProperty(a, "constructor", {get() {
                console.log("constructor");
                return Object.defineProperty({}, Symbol.species, {get() {
                    console.log("species");
                    a.length = 1;
                    Object.defineProperty(a, 0, {get() { return 7; }});
                    return null;
                }});
            }});
            const b = a.slice(start);
            console.log(b.length, b[0], 1 in b, 2 in b);
        """, "start\nconstructor\nspecies\n3 7 false false\n")

    def test_subclasses_and_overridden_array_species(self):
        self.compare("""
            class A extends Array {}
            class B extends Array { static get [Symbol.species]() { return Array; } }
            const a = new A(1, 2).slice(1);
            const b = new B(3, 4).slice(1);
            console.log(a instanceof A, a.length, a[0], b instanceof B, b[0]);
            function Result(n) { this.size = n; }
            Object.defineProperty(Array, Symbol.species, {value: Result});
            const c = [5].slice();
            console.log(c instanceof Result, c.size, c[0]);
        """, "true 1 2 false 4\ntrue 1 5\n")

    def test_holes_copy_inherited_indices_as_own_values(self):
        self.compare("""
            const a = [0, , , , , 5];
            let reads = 0;
            Object.defineProperty(Object.prototype, "1", {
                configurable: true, get() {
                    reads++;
                    if (this !== a) throw new Error("wrong receiver");
                    Object.prototype[2] = undefined;
                    return 11;
                }
            });
            Object.prototype[3] = 13;
            Array.prototype[3] = 23;
            Object.prototype[5] = 15;
            const b = a.slice(1);
            delete Object.prototype[1];
            delete Object.prototype[2];
            delete Object.prototype[3];
            delete Array.prototype[3];
            delete Object.prototype[5];
            console.log(reads, b.length, b[0], Object.hasOwn(b, 1), b[1],
                        b[2], Object.hasOwn(b, 3), b[4]);
        """, "1 5 11 true undefined 23 false 5\n")

    def test_inherited_index_without_array_prototype_indices(self):
        self.compare("""
            const a = [1, , 3];
            Object.prototype[1] = 42;
            const b = a.slice();
            const c = Array.prototype.slice.call(Object.create(null, {length: {value: 2}}));
            delete Object.prototype[1];
            console.log(b[1], Object.hasOwn(b, 1), Object.hasOwn(c, 1));
        """, "42 true false\n")

    def test_subclass_inherits_present_undefined(self):
        self.compare("""
            class Sub extends Array { static get [Symbol.species]() { return Array; } }
            Array.prototype[1] = undefined;
            const b = new Sub(2).slice();
            delete Array.prototype[1];
            console.log(Object.hasOwn(b, 0), Object.hasOwn(b, 1), b[1]);
        """, "false true undefined\n")

    def test_inherited_constructor_and_index(self):
        self.compare("""
            function Result(n) { this.size = n; }
            const ctor = { [Symbol.species]: Result };
            const a = [1, , 3];
            Object.setPrototypeOf(a, {constructor: ctor, 1: 2});
            const b = Array.prototype.slice.call(a);
            console.log(b instanceof Result, b.size, b[1]);
            Array.prototype.constructor = ctor;
            console.log([1].slice() instanceof Result);
        """, "true 3 2\ntrue\n")

    def test_existing_elements_and_proxy_definition_failure(self):
        self.compare("""
            const a = [5];
            const target = Object.preventExtensions([0]);
            a.constructor = { [Symbol.species]: function() { return target; } };
            console.log(a.slice() === target, target[0]);
            const view = new Uint8Array(1);
            a.constructor[Symbol.species] = function() { return view; };
            try { a.slice(); } catch (e) { console.log(e.name, view[0]); }
            const proxy = new Proxy({}, {defineProperty(t, k, d) {
                console.log(k, d.value, d.configurable);
                return false;
            }});
            a.constructor[Symbol.species] = function() { return proxy; };
            try { a.slice(); } catch (e) { console.log(e.name); }
        """, "true 5\nTypeError 5\n0 5 true\nTypeError\n")

    def test_sparse_default_and_abrupt_species_lookup(self):
        self.compare("""
            const a = [0, , undefined, 3];
            const b = a.slice(1, -1);
            console.log(b.length, 0 in b, 1 in b, b[1]);
            const sentinel = {};
            Object.defineProperty(a, 0, {get() { throw new Error("early read"); }});
            a.constructor = Object.defineProperty({}, Symbol.species, {
                get() { throw sentinel; }
            });
            try { a.slice(); } catch (e) { console.log(e === sentinel); }
        """, "2 false true undefined\ntrue\n")
