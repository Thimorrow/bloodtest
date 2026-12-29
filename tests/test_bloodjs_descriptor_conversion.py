"""ToPropertyDescriptor and ObjectDefineProperties on standalone BloodJS."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class DescriptorConversion(unittest.TestCase):
    def compare(self, script, expected):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "case.mjs").write_text(script, encoding="utf-8")
            for binary in filter(None, [BLOODJS, shutil.which("node")]):
                with self.subTest(binary=binary):
                    result = subprocess.run(
                        [binary, "case.mjs"], cwd=tmp, text=True, capture_output=True,
                        env={"HOME": tmp, "PATH": ""}, timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(result.stdout, expected + "\n")

    def test_inherited_fields_and_getter_order(self):
        self.compare("""
            const trace = [];
            const proto = {
                get writable() { trace.push("w"); return 0; },
                get value() { trace.push("v"); return this.n; },
                get enumerable() { trace.push("e"); return 1; },
                get configurable() { trace.push("c"); return true; },
                get unrelated() { throw Error("not a descriptor field"); }
            };
            const d = Object.create(proto);
            d.n = 42;
            const o = Object.defineProperty({}, "x", d);
            const p = Object.getOwnPropertyDescriptor(o, "x");
            console.log(trace.join(""), o.x, p.writable, p.enumerable, p.configurable);
        """, "ecvw 42 false true true")

    def test_validation_precedes_definition(self):
        self.compare("""
            for (const target of [{}, []]) {
                let later = false;
                try {
                    Object.defineProperties(target, {
                        a: {value: 1},
                        b: {get get() { return 1; }, get set() { later = true; }},
                    });
                } catch (e) { console.log(e.name, later, Object.hasOwn(target, "a")); }
            }
        """, "TypeError false false\nTypeError false false")

    def test_snapshot_keys_and_recheck_enumerability(self):
        self.compare("""
            const sym = Symbol();
            const fields = {
                get a() {
                    delete this.b;
                    this.c = {value: 3};
                    return {value: 1};
                },
                b: {value: 2},
                [sym]: {value: 4},
            };
            const obj = Object.create(null, fields);
            console.log(obj.a, obj.b, obj.c, obj[sym]);
        """, "1 undefined undefined 4")

    def test_function_and_array_descriptors(self):
        self.compare("""
            const d = function () {};
            d.value = 7;
            const fields = [];
            fields.value = 9;
            const obj = Object.create({}, undefined);
            Object.defineProperties(obj, {a: d, b: fields});
            console.log(obj.a, obj.b, Reflect.defineProperty(obj, "c", fields), obj.c);
        """, "7 9 true 9")

    def test_proxy_field_access_and_abrupt_completion(self):
        self.compare("""
            const trace = [];
            const desc = new Proxy({value: 8}, {
                has(t, k) { trace.push(k); return k in t; },
                get(t, k) { trace.push("read"); return t[k]; },
            });
            const o = Object.defineProperty({}, "a", desc);
            console.log(o.a, trace.join(","));
            const err = {};
            try {
                Object.defineProperties(o, {b: {}, get c() { throw err; }});
            } catch (e) { console.log(e === err, Object.hasOwn(o, "b")); }
        """, "8 enumerable,configurable,value,read,writable,get,set\ntrue false")

    def test_extensibility_uses_the_same_record_as_property_definition(self):
        self.compare("""
            function args() { return arguments; }
            for (const o of [new Number(2), new Boolean(false), new String("a"), args(1), new Error("x")]) {
                const before = Reflect.isExtensible(o);
                Object.preventExtensions(o);
                let caught = false;
                try { Object.defineProperty(o, "extra", {value: 1}); }
                catch (e) { caught = e instanceof TypeError; }
                console.log(before, Object.isExtensible(o), caught, Object.hasOwn(o, "extra"));
            }
        """, "\n".join(["true false true false"] * 5))

    def test_integrity_of_builtins_and_wrappers(self):
        self.compare("""
            for (const o of [Object, Math, Array.prototype, new Number(1), new Error("x")]) {
                console.log(Object.isExtensible(o), Object.isSealed(o), Object.isFrozen(o));
                Object.freeze(o);
                console.log(Object.isExtensible(o), Object.isSealed(o), Object.isFrozen(o));
            }
        """, "\n".join(["true false false", "false true true"] * 5))

    def test_computed_accessor_names_receivers_and_order(self):
        self.compare("""
            let calls = 0;
            const key = Symbol("n");
            const k = { [Symbol.toPrimitive]() { calls++; return key; } };
            const o = {
                n: 1,
                get [k]() { return this.n; },
                set [k](v) { this.n = v; },
                get x() { return this.n; }
            };
            o[key] = 9;
            const d = Object.getOwnPropertyDescriptor(o, key);
            console.log(calls, o[key], o.x, d.get.name, d.set.name, d.get.length, d.set.length);
            console.log(Object.getOwnPropertyDescriptor(o, "x").get.name);
        """, "2 9 9 get [n] set [n] 0 1\nget x")

    def test_computed_accessors_survive_await(self):
        self.compare("""
            async function check() {
                const obj = {
                    value: await 1,
                    get [await "x"]() { return this.value; },
                    set [await "x"](v) { this.value = v; }
                };
                obj.x = 5;
                console.log(obj.x, Object.getOwnPropertyDescriptor(obj, "x").set.name);
            }
            check();
        """, "5 set x")

    def test_invalid_computed_accessor_parameters(self):
        for accessor in ("get [k](a)", "set [k]()", "set [k](a,b)", "set [k](...a)"):
            with self.subTest(accessor=accessor), tempfile.TemporaryDirectory() as tmp:
                Path(tmp, "case.mjs").write_text("({" + accessor + " {}})", encoding="utf-8")
                result = subprocess.run([BLOODJS, "--check", "case.mjs"], cwd=tmp,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Invalid accessor parameters", result.stderr)
