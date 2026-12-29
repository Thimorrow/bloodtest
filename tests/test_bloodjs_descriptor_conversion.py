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

    def test_freeze_proxy_reads_live_descriptors_and_propagates_errors(self):
        self.compare("""
            const log = [], key = Symbol("key");
            const p = new Proxy({x: 1}, {});
            console.log(Object.freeze(p) === p, Object.isFrozen(p));
            const invalid = new Proxy({}, {ownKeys() { return ["missing"]; }});
            const another = new Proxy({x: 1}, {
                getOwnPropertyDescriptor() { throw key; }
            });
            try { Object.freeze(another); } catch (e) { console.log(e === key); }
            const frozen = new Proxy({get x() { throw 1 }, [key]: 42}, {
                getOwnPropertyDescriptor(t, k) {
                    log.push(String(k));
                    return Reflect.getOwnPropertyDescriptor(t, k);
                },
                defineProperty(t, k, d) {
                    log.push(Object.keys(d).join("+"));
                    return Reflect.defineProperty(t, k, d);
                }
            });
            console.log(Object.freeze(frozen) === frozen, log.join(","));
            try { Object.freeze(invalid); } catch (e) { console.log(e instanceof TypeError); }
        """, "true true\ntrue\ntrue x,configurable,Symbol(key),writable+configurable\ntrue")

    def test_nested_proxy_invariant_checks(self):
        self.compare("""
            const log = [], marker = {};
            const inner = new Proxy({x: 1}, {
                getOwnPropertyDescriptor(t, k) {
                    log.push(k);
                    return Reflect.getOwnPropertyDescriptor(t, k);
                },
                isExtensible() { throw marker; }
            });
            const outer = new Proxy(inner, {
                has() { return true; }, deleteProperty() { return false; },
                set() { return false; }, defineProperty() { return true; },
                getOwnPropertyDescriptor() { return undefined; }
            });
            console.log("x" in outer, Reflect.deleteProperty(outer, "x"), Reflect.set(outer, "x", 2));
            console.log(Object.getOwnPropertyDescriptor(outer, {toString() { return "missing"; }}));
            try { Reflect.defineProperty(outer, "x", {}); } catch (e) { console.log(e === marker); }
            console.log(log.join(","));
        """, "true false false\nundefined\ntrue\nmissing,x")

    def test_proxy_keys_descriptor_inherits_from_proxy(self):
        self.compare("""
            const log = [];
            const proto = new Proxy({}, {
                has(t, k) { log.push(k); return k === "enumerable"; },
                get(t, k, receiver) { return receiver === desc; }
            });
            const desc = Object.create(proto);
            Object.defineProperty(desc, "configurable", {value: true});
            const obj = new Proxy({x: 1}, { getOwnPropertyDescriptor() { return desc; } });
            console.log(Object.keys(obj).join(), log.join(","));
        """, "x enumerable,value,writable,get,set")

    def test_inherited_enumeration_shadowing_and_wrapper_brands(self):
        self.compare("""
            const root = {a: 1, hidden: 2};
            const mid = Object.create(root, {b: {value: 3, enumerable: true}});
            const leaf = Object.create(mid, {hidden: {value: 4}});
            function keys(obj) { const result = []; for (const k in obj) result.push(k); return result.join(); }
            console.log(keys(leaf), Object.keys(leaf).length);
            Object.defineProperty(Object.prototype, "extra", {enumerable: true, configurable: true});
            console.log(keys({}), keys(Object.create(null)).length);
            delete Object.prototype.extra;
            Object.defineProperty(Boolean.prototype, "flag", {value: 1, enumerable: true});
            Object.defineProperty(Function.prototype, "method", {value: 2, enumerable: true});
            Object.defineProperty(RegExp.prototype, "rx", {value: 3, enumerable: true});
            console.log(keys(new Boolean()), keys((function() {}).bind(null)), keys(/a/));
            console.log(Boolean.prototype.valueOf(), Boolean.prototype.toString(), Number.prototype == 0);
            try { Boolean.prototype.valueOf.call(Object.create(Boolean.prototype)); }
            catch (e) { console.log(e instanceof TypeError); }
            delete Boolean.prototype.toString;
            delete Number.prototype.toString;
            console.log(new Boolean().toString(), new Number().toString());
        """, "b,a 0\nextra 0\nflag method rx\nfalse false true\ntrue\n[object Boolean] [object Number]")

    def test_namespace_inherited_accessors_and_primitive_receivers(self):
        self.compare("""
            let assigned;
            Object.defineProperty(Object.prototype, "inherited", {
                get() { return this === JSON; },
                set(v) { assigned = this === JSON && v; }
            });
            JSON.inherited = 12;
            console.log(JSON.inherited, assigned, Object.hasOwn(JSON, "inherited"));
            Object.defineProperty(Object.prototype, "locked", {value: 23});
            console.log(Reflect.set(JSON, "locked", 4), JSON.locked);
            console.log(Reflect.set({p: 1}, "p", 2, "s"), "s".hasOwnProperty("p"),
                        "s".propertyIsEnumerable(0));
        """, "true 12 false\nfalse 23\nfalse false true")

    def test_proxy_key_list_conversion_and_lazy_target_invariants(self):
        self.compare("""
            const marker = {};
            const obj = new Proxy({x: 1}, {
                ownKeys() { return {0: "x", length: {valueOf() { return 1; }}}; }
            });
            console.log(Object.keys(obj).join());
            const bad = new Proxy({}, {
                ownKeys() { return {length: {valueOf() { throw marker; }}}; }
            });
            try { Object.keys(bad); } catch (e) { console.log(e === marker); }
            const numbers = new Proxy(Number, {ownKeys() { return []; }});
            try { Object.keys(numbers); } catch (e) { console.log(e instanceof TypeError); }
            console.log(Reflect.defineProperty(new Proxy(Math, {}), "PI", {value: 1}));
        """, "x\ntrue\ntrue\nfalse")

    def test_from_entries_closes_iterator_before_type_error(self):
        self.compare("""
            let closed = 0;
            const source = {
                [Symbol.iterator]() { return this; },
                next() { return {value: null, done: false}; },
                return() { closed++; throw 42; }
            };
            try { Object.fromEntries(source); }
            catch (e) { console.log(e instanceof TypeError, closed); }
        """, "true 1")
