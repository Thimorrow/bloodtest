"""Node comparisons for Object descriptor conversion and prototype receivers."""

from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ObjectDescriptors(unittest.TestCase):
    def compare(self, source):
        def execute(binary):
            result = subprocess.run([binary, "-e", source], capture_output=True,
                                    text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        self.assertEqual(execute(ROOT / "bloodjs"), execute("node"))

    def test_error_prototype_shadows_object(self):
        self.compare("""
            const stringify = Error.prototype.toString;
            console.log(stringify === Object.prototype.toString, stringify.call({}));
            for (const value of [undefined, null, { message: Symbol() },
                                 { get name() { throw new RangeError(); } }]) {
                try { console.log(stringify.call(value)); } catch (e) { console.log(e.name); }
            }
            Error.prototype.toString = function () { return "custom"; };
            console.log(new Error().toString());
        """)

    def test_inherited_descriptor_fields_and_receiver(self):
        self.compare("""
            for (const desc of [[], function () {}, Object('x'), Object(2),
                                Object(false), new Error(), {}, Object.create(null)]) {
                const proto = Object.getPrototypeOf(desc);
                if (proto) Object.defineProperty(proto, 'value', {
                    configurable: true, get() { return this === desc ? 42 : -1; }
                });
                const out = Object.defineProperties({}, {x: desc});
                if (proto) delete proto.value;
                console.log(out.x, Object.hasOwn(out, 'x'));
            }
        """)

    def test_descriptor_order_and_atomic_conversion(self):
        self.compare("""
            const log = [];
            const proto = {
                get enumerable() { log.push('e'); this.value = 5; return true; },
                get configurable() { log.push('c'); return false; },
                get writable() { log.push('w'); return true; }
            };
            const d = Object.create(proto);
            const out = Object.defineProperty({}, 'x', d);
            console.log(log.join(''), JSON.stringify(out));
            const target = {};
            try {
                Object.defineProperties(target, {x: d, y: {get value() { throw 17; }}});
            } catch (e) { console.log(e, Object.hasOwn(target, 'x')); }
        """)

    def test_assign_boxes_orders_and_rechecks(self):
        self.compare("""
            const key = Symbol();
            const log = [];
            const source = {
                get [key]() { log.push('symbol'); return 3; },
                get a() { delete this.b; log.push('a'); return 1; },
                b: 0,
                get 7() { log.push('7'); return 7; },
                get 2() { log.push('2'); return 2; }
            };
            const out = Object.assign(false, source);
            console.log(out.valueOf(), log.join(','), out[key], Object.hasOwn(out, 'b'));
            for (const target of [null, undefined, 'x']) {
                try { Object.assign(target, ['y']); } catch (e) { console.log(e instanceof TypeError); }
            }
        """)

    def test_legacy_accessors_shadowing_and_deletion(self):
        self.compare("""
            const obj = {}, proto = {};
            function get() { return this.n; }
            proto.__defineGetter__('x', get);
            obj.__proto__ = proto;
            obj.n = 6;
            console.log(obj.x, obj.__lookupGetter__('x') === get);
            Object.defineProperty(obj, 'x', {value: 2});
            console.log(obj.__lookupGetter__('x'), obj.x);
            const d = Object.getOwnPropertyDescriptor(Object.prototype, '__proto__');
            console.log(d.get.call(obj) === proto, d.get.name, d.set.length);
            delete Object.prototype.__lookupGetter__;
            console.log(Object.hasOwn(Object.prototype, '__lookupGetter__'), obj.__lookupGetter__);
        """)

    def test_integrity_trap_order(self):
        self.compare("""
            const log = [];
            const obj = new Proxy({x: 1, get y() { throw 1; }}, {
                getOwnPropertyDescriptor(t, k) {
                    log.push('get ' + k);
                    return Object.getOwnPropertyDescriptor(t, k);
                },
                defineProperty(t, k, d) {
                    log.push(k + ' ' + Object.keys(d).join(','));
                    return Reflect.defineProperty(t, k, d);
                }
            });
            console.log(Object.seal(obj) === obj, log.join('|'));
        """)

    def test_inherited_setters_and_arguments_methods(self):
        self.compare("""
            for (const obj of [[], (function() {}).bind(null)]) {
                const proto = Object.getPrototypeOf(obj);
                Object.defineProperty(proto, 'field', {
                    get() { return this.saved; },
                    set(v) { this.saved = v; },
                    configurable: true
                });
                obj.field = 13;
                console.log(obj.field, Object.hasOwn(obj, 'field'));
                delete proto.field;
            }
            (function() { console.log(arguments.hasOwnProperty('0')); })(5);
        """)

    def test_primitive_descriptors_and_missing_arguments(self):
        self.compare("""
            console.log(JSON.stringify(Object.getOwnPropertyDescriptors('ab')));
            console.log(Object.is(), Object.is(undefined), Object.is(1));
            console.log(Object.seal(null), Object.freeze(3), Object.getOwnPropertySymbols(true).length);
            try { Object.hasOwn(null, {toString() { throw 1; }}); }
            catch (e) { console.log(e instanceof TypeError); }
        """)
