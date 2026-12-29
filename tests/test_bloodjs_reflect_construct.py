"""Reflect.construct and direct construction under standalone BloodJS and Node."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = Path(os.environ.get("BLOODJS_BIN", ROOT / "bloodjs")).resolve()
NODE = shutil.which("node")


class ReflectConstruct(unittest.TestCase):
    def execute(self, binary, source):
        with TemporaryDirectory() as home:
            return subprocess.run(
                [binary, "-e", source], cwd=home, env={"PATH": "", "HOME": home},
                capture_output=True, text=True, timeout=10,
            )

    def compare(self, source, expected):
        for binary in (NODE, BLOODJS):
            if binary:
                with self.subTest(binary=binary):
                    result = self.execute(binary, source)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout.splitlines(), expected)

    def test_proxy_construct_forwarding_and_trap_identity(self):
        self.compare("""
            function F(x) { this.x = x; this.ctor = new.target; }
            function Other() {}
            const P = new Proxy(F, {});
            const x = new P(5);
            console.log(x.x, x.ctor === P, Object.getPrototypeOf(x) === F.prototype);
            const handler = { construct(t, args, ctor) {
                console.log(this === handler, t === F, Array.isArray(args), ctor === Other);
                args[0]++;
                return Reflect.construct(t, args, ctor);
            }};
            const Q = new Proxy(new Proxy(F, handler), {construct: null});
            const args = [7], y = Reflect.construct(Q, args, Other);
            console.log(args[0], y.x, y.ctor === Other, Object.getPrototypeOf(y) === Other.prototype);
            const R = new Proxy(F, {construct: Reflect.construct});
            console.log(new R(9).ctor === R);
        """, ["5 true true", "true true true true", "7 8 true true", "true"])

    def test_bound_proxy_with_builtin_and_class_targets(self):
        self.compare("""
            const P = new Proxy(Array, {});
            const Bound = P.bind(null, 3);
            const arr = new Bound(4);
            console.log(Array.isArray(arr), arr.length, arr[0], arr[1]);
            class Base { constructor() { this.ctor = new.target; } }
            const Q = new Proxy(Base, {});
            const obj = new Q();
            console.log(obj.ctor === Q, Object.getPrototypeOf(obj) === Base.prototype);
            const bad = new Proxy(() => {}, {}).bind(null);
            try { new bad(); } catch(e) { console.log(e instanceof TypeError); }
        """, ["true 2 3 4", "true true", "true"])

    def test_proxy_construct_errors_and_non_constructor(self):
        self.compare("""
            const token = {};
            let reads = 0;
            const bad = new Proxy(() => {}, {get construct(){ reads++; return () => ({}); }});
            try { new bad(); } catch(e) { console.log(e instanceof TypeError, reads); }
            for (const handler of [{construct: 1}, {construct(){return null;}},
                    {construct(){return 1;}}, {get construct(){throw token;}},
                    {construct(){throw token;}}]) {
                const P = new Proxy(function(){}, handler);
                try { new P(); } catch(e) { console.log(e === token, e instanceof TypeError); }
            }
        """, ["true 0", "false true", "false true", "false true", "true false", "true false"])

    def test_inherited_receiver_and_reflect_metadata(self):
        self.compare("""
            const target = Object.create({get x(){return this.y;}, set x(v){this.y = v;}});
            const p = new Proxy(target, {}), receiver = {y: 2};
            console.log(Reflect.get(p, "x", receiver), Reflect.set(p, "x", 4, receiver), receiver.y);
            console.log(Reflect.set(target, "y", 7, 0), Reflect.has(target, "y"));
            for (const f of [Reflect.set, Reflect.construct, Reflect.ownKeys]) {
                const d = Object.getOwnPropertyDescriptor(f, "length");
                console.log(f.name, d.value, d.writable, d.enumerable, d.configurable, f.prototype);
            }
        """, ["2 true 4", "false false", "set 3 false false true undefined",
              "construct 2 false false true undefined", "ownKeys 1 false false true undefined"])

    def test_callable_is_not_constructible(self):
        self.compare("""
            function check(f) {
                try { f(); return false; } catch (e) { return e.constructor === TypeError; }
            }
            console.log(Math.round(1.7), JSON.stringify(42), Reflect.construct.length);
            console.log(check(() => new Math.round()), check(() => new JSON.stringify({})));
            let reads = 0;
            const list = {get length() { reads++; return 0; }};
            const arrow = () => {};
            arrow.prototype = {};
            for (const f of [Math.round, JSON.stringify, Reflect.construct, Math.round.bind(null),
                             arrow, arrow.bind(null), undefined, null, {}, {m(){}}.m,
                             async function(){}, function*(){}]) {
                console.log(check(() => Reflect.construct(f, list)),
                            check(() => Reflect.construct(function(){}, list, f)));
            }
            console.log(reads, check(() => Reflect.construct(Object)),
                        check(() => Reflect.construct(Object, "abc")));
        """, ["2 42 2", "true true"] + ["true true"] * 12 + ["0 true true"])

    def test_throwing_constructors_are_valid_new_targets(self):
        self.compare("""
            for (const f of [Symbol, BigInt]) {
                const x = Reflect.construct(function(){ this.target = new.target; }, [], f);
                console.log(x.target === f, Object.getPrototypeOf(x) === f.prototype);
                try { Reflect.construct(f, [], Object); }
                catch (e) { console.log(e.constructor === TypeError); }
            }
        """, ["true true", "true"] * 2)

    def test_actual_new_target_and_argument_order(self):
        self.compare("""
            let log = "";
            function Other() { throw new Error("newTarget ran"); }
            function F(a, b) {
                log += "F";
                this.sum = a + b;
                this.target = new.target;
                return 1;
            }
            const list = {get length(){ log += "L"; return 2; },
                          get 0(){ log += "0"; return 3; }, get 1(){ log += "1"; return 4; }};
            const x = Reflect.construct(F, list, Other);
            console.log(log, x.sum, x.target === Other, x instanceof Other, x instanceof F);
            console.log(Reflect.construct(F, []).target === F, new F().target === F);
            const marker = {};
            console.log(Reflect.construct(function(){return marker;}, [], Other) === marker);
            Other.prototype = null;
            console.log(Object.getPrototypeOf(Reflect.construct(F, [], Other)) === Object.prototype);
        """, ["L01F 7 true true false", "true true", "true", "true"])

    def test_classes_builtins_and_bound_functions(self):
        self.compare("""
            class Base { constructor(x) { this.x = x; this.target = new.target; } }
            class Child extends Base {}
            const x = Reflect.construct(Child, [7]);
            console.log(x.x, x.target === Child, x instanceof Child);
            const y = Reflect.construct(function(){this.target = new.target;}, [], Base);
            console.log(y.target === Base, y instanceof Base, y.x === undefined);
            function F(x){ this.x = x; this.target = new.target; }
            const bound = F.bind(null, 5);
            const z = Reflect.construct(bound, []);
            console.log(z.x, z.target === F, z instanceof F);
            console.log(Reflect.construct(Array, [1, 2]).length,
                        Reflect.construct(Object, [{}], F) instanceof F);
        """, ["7 true true", "true true true", "5 true true", "2 true"])

    def test_proxy_prototype_order_and_abrupt_completion(self):
        self.compare("""
            const token = {};
            let log = "";
            function F() { log += "F"; throw token; }
            const C = new Proxy(function(){}, {get(t, k){ log += k; return t[k]; }});
            try { Reflect.construct(F, {get length(){ log += "L"; return 0; }}, C); }
            catch (e) { console.log(log, e === token); }
            try { Reflect.construct(F, {get length(){ throw token; }}, C); }
            catch (e) { console.log(log, e === token); }
        """, ["LprototypeF true"] * 2)

    def test_array_uses_new_target_and_preserves_elements(self):
        self.compare("""
            function Other() { throw 1; }
            Other.prototype = {get doubled() { return this[0] * 2; }};
            const a = Reflect.construct(Array, [7, 8], Other);
            console.log(Array.isArray(a), a instanceof Other, a instanceof Array,
                        a.length, a[1], a.doubled, a.constructor === Object);
            Other.prototype = 0;
            const holes = Reflect.construct(Array, [3], Other);
            console.log(holes.length, 0 in holes, Object.getPrototypeOf(holes) === Array.prototype);
            try { Reflect.construct(Array, [-1], Other); }
            catch (e) { console.log(e instanceof RangeError); }
        """, ["true true false 2 8 14 true", "3 false true", "true"])

    def test_get_prototype_timing_and_throw_identity(self):
        self.compare("""
            const token = {};
            let log = "";
            const C = Object.defineProperty(function(){}.bind(null), "prototype",
                {get() { log += "P"; throw token; }});
            const argument = {valueOf() { log += "V"; return 3; }};
            function check(f, args) {
                log = "";
                try { Reflect.construct(f, args, C); }
                catch (e) { console.log("[" + log + "]", e === token, e instanceof TypeError); }
            }
            check(Array, [-1]);
            check(Date, [argument]);
            check(Number, [argument]);
            check(WeakRef, [1]);
            check(FinalizationRegistry, [false]);
            check(Promise, [null]);
            check(Promise, [function() { log += "E"; }]);
            check(AggregateError, [{get [Symbol.iterator]() { log += "I"; }}]);
            check(ArrayBuffer, [argument, {get maxByteLength() { log += "M"; return 8; }}]);
            check(DataView, [new ArrayBuffer(8), argument, argument]);
        """, ["[P] true false"] + ["[VP] true false"] * 2 + ["[] false true"] * 3 +
             ["[P] true false"] * 2 + ["[VMP] true false", "[VVP] true false"])

    def test_bound_and_derived_constructor_forwarding(self):
        self.compare("""
            let log = "";
            const proto = {};
            const C = new Proxy(function(){}, {get(t, k) { log += k; return proto; }});
            function Base(a, b) { log += "B"; this.value = a + b; this.target = new.target; }
            const first = Base.bind(null, 3);
            const second = first.bind(null, 4);
            const x = Reflect.construct(second, [], C);
            console.log(log, x.value, x.target === C, Object.getPrototypeOf(x) === proto);
            const y = Reflect.construct(second, [], first);
            console.log(y.value, y.target === Base, y instanceof Base);
            class Derived extends Base {
                constructor() { log += "D"; super(4, 5); }
            }
            log = "";
            const z = Reflect.construct(Derived, [], C);
            console.log(log, z.value, z.target === C, Object.getPrototypeOf(z) === proto);
            class Early extends Base { constructor() { return proto; } }
            log = "";
            console.log(Reflect.construct(Early, [], C) === proto, log.length);
        """, ["prototypeB 7 true true", "7 true true", "DprototypeB 9 true true", "true 0"])

    def test_buffer_view_rechecks_and_identity(self):
        self.compare("""
            function Other() {}
            Other.prototype = {tag: 17};
            const b = Reflect.construct(ArrayBuffer, [4], Other);
            const v = new DataView(b);
            console.log(v.byteLength, v.buffer === b, v.buffer.tag, b instanceof Other);
            let log = "";
            const rab = new ArrayBuffer(8, {maxByteLength: 16});
            const C = new Proxy(function(){}, {get() { log += "P"; rab.resize(4); return {}; }});
            const size = {valueOf() { log += "S"; return 6; }};
            try { Reflect.construct(DataView, [rab, 0, size], C); }
            catch (e) { console.log(log, e instanceof RangeError); }
            const view = Reflect.construct(DataView, [rab, 1, 2], Other);
            DataView.prototype.setUint8.call(view, 1, 37);
            console.log(view.tag, new Uint8Array(rab)[2], view.constructor === Object);
        """, ["4 true 17 true", "SP true", "17 37 true"])

    def test_intrinsic_slots_and_inherited_properties(self):
        self.compare("""
            function Other() {}
            Other.prototype = {tag: 23};
            const d = Reflect.construct(Date, [42], Other);
            const n = Reflect.construct(Number, [12], Other);
            const a = Reflect.construct(AggregateError, [[42], "message"], Other);
            console.log(Date.prototype.getTime.call(d), Number.prototype.valueOf.call(n),
                        a.errors[0], a.message, d.tag, n.tag, a.tag);
            const marker = {};
            const ref = Reflect.construct(WeakRef, [marker], Other);
            console.log(WeakRef.prototype.deref.call(ref) === marker, ref.tag, typeof ref.deref);
            let result = 0;
            const p = Reflect.construct(Promise, [resolve => { result++; resolve(1); }], Other);
            console.log(result, p.tag, Object.getPrototypeOf(p) === Other.prototype, typeof p.then);
        """, ["42 12 42 message 23 23 23", "true 23 undefined", "1 23 true undefined"])

    def test_error_initialization_and_abrupt_cause(self):
        self.compare("""
            let log = "";
            const marker = {};
            const C = new Proxy(function(){}, {get() { log += "P"; return {code: 19}; }});
            const message = {toString() { log += "M"; return "reason"; }};
            const options = {get cause() { log += "C"; return marker; }};
            const err = Reflect.construct(TypeError, [message, options], C);
            console.log(log, err.message, err.cause === marker, err.code, err instanceof TypeError);
            log = "";
            const input = {get [Symbol.iterator]() { log += "I"; throw 1; }};
            const bad = {get cause() { log += "C"; throw marker; }};
            try { Reflect.construct(AggregateError, [input, message, bad], C); }
            catch (e) { console.log(log, e === marker); }
        """, ["PMC reason true 19 false", "PMC true"])

    def test_dynamic_function_and_builtin_base(self):
        self.compare("""
            function Other() {}
            const f = Reflect.construct(Function, ["x", "return x + 1;"], Other);
            console.log(f(8), Object.getPrototypeOf(f) === Other.prototype);
            class List extends Array {}
            const list = Reflect.construct(List, [1, 2], Other);
            console.log(Array.isArray(list), list instanceof Other, list instanceof List, list[1]);
            Object.setPrototypeOf(list, null);
            console.log(list.constructor === undefined, list.length);
        """, ["9 true", "true true false 2", "true 2"])

    def test_unsupported_new_target_cannot_silently_use_default(self):
        result = self.execute(BLOODJS, "Reflect.construct(URL, [], function Other(){})")
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("Unsupported Reflect.construct target with distinct newTarget", result.stderr)
