"""Function.prototype accessors and ordinary instanceof in standalone BloodJS."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"


class FunctionRestrictions(unittest.TestCase):
    def compare(self, source, expected):
        with TemporaryDirectory() as tmp:
            case = Path(tmp) / "case.mjs"
            case.write_text(source)
            for binary in (BLOODJS, shutil.which("node")):
                if not binary:
                    continue
                with self.subTest(binary=binary):
                    result = subprocess.run(
                        [binary, case], cwd=tmp, capture_output=True, text=True,
                        timeout=10, env={"PATH": "", "HOME": tmp},
                    )
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected)

    def test_deleted_accessors_stay_absent(self):
        self.compare("""
            const f = () => {};
            for (const key of ["caller", "arguments"]) {
                const proto = Function.prototype;
                const desc = Object.getOwnPropertyDescriptor(proto, key);
                console.log(delete proto[key], Object.hasOwn(proto, key), key in proto);
                console.log(f[key], key in f, proto[key]);
                f[key] = 42;
                console.log(f[key], Object.hasOwn(f, key));
                delete f[key];
                Object.defineProperty(proto, key, desc);
                try { f[key]; } catch (e) { console.log(e.name); }
            }
        """, "true false false\nundefined false undefined\n42 true\nTypeError\n" * 2)

    def test_inherited_thrower_and_own_descriptors(self):
        self.compare("""
            function throwsTypeError(fn) {
                try { fn(); } catch (e) { return e instanceof TypeError && e.constructor === TypeError; }
                return false;
            }
            const arrow = () => {};
            const proto = Function.prototype;
            const thrower = Object.getOwnPropertyDescriptor(proto, "caller").get;
            for (const key of ["caller", "arguments"]) {
                const d = Object.getOwnPropertyDescriptor(proto, key);
                console.log(Object.hasOwn(proto, key), d.enumerable, d.configurable,
                            d.get === thrower, d.set === thrower, throwsTypeError(d.get));
                for (const f of [arrow, arrow.bind(null), function strict() {}, Object, class C {}]) {
                    console.log(key in f, Object.hasOwn(f, key),
                                Object.getOwnPropertyDescriptor(f, key) === undefined,
                                throwsTypeError(() => f[key]), throwsTypeError(() => { f[key] = 1; }),
                                Object.hasOwn(f, key));
                }
            }
        """, ("true false true true true true\n" + "true false true true true false\n" * 5) * 2)

    def test_shadowing_and_prototype_change(self):
        self.compare("""
            const f = () => {};
            Object.defineProperty(f, "caller", {value: 1, writable: true, configurable: true});
            f.caller++;
            console.log(f.caller, f.hasOwnProperty("caller"));
            delete f.caller;
            try { f.caller; } catch (e) { console.log(e.constructor === TypeError); }
            const parent = {
                get arguments() { return this.saved; },
                set arguments(value) { this.saved = value; }
            };
            Object.setPrototypeOf(f, parent);
            f.arguments = 7;
            console.log(f.arguments, f.saved, Object.hasOwn(f, "arguments"));
            Object.setPrototypeOf(f, null);
            console.log("caller" in f, f.caller, "arguments" in f);
            f.caller = 8;
            console.log(f.caller, Object.hasOwn(f, "caller"));
        """, "2 true\ntrue\n7 7 false\nfalse undefined false\n8 true\n")

    def test_forwarded_access_and_redefined_prototype(self):
        self.compare("""
            const f = () => {};
            const proxy = new Proxy(f, {});
            try { Reflect.get(proxy, "caller"); } catch (e) { console.log(e instanceof TypeError); }
            try { Reflect.set(proxy, "caller", 3); } catch (e) { console.log(e instanceof TypeError); }
            console.log(Object.hasOwn(f, "caller"));
            Object.defineProperty(Function.prototype, "caller", {
                get() { return this.saved; },
                set(value) { this.saved = value; }
            });
            f.caller = 5;
            console.log(f.caller, f.saved, Object.hasOwn(f, "caller"));
        """, "true\ntrue\nfalse\n5 5 false\n")

    def test_mutation_preserves_intrinsic_descriptors(self):
        self.compare("""
            const proto = Function.prototype;
            const key = Symbol.hasInstance;
            const method = proto[key];
            for (let i = 0; i < 2; i++) {
                const d = Object.getOwnPropertyDescriptor(proto, key);
                console.log(d.value === method, d.writable, d.enumerable, d.configurable);
                console.log(Object.getOwnPropertySymbols(proto).includes(key),
                            typeof Object.getOwnPropertyDescriptor(proto, "caller").get,
                            Object.getOwnPropertyDescriptor(proto, "name").writable,
                            Object.getOwnPropertyDescriptor(proto, "bind").writable);
                Object.defineProperty(proto, "extra", {value: 1});
                console.log(Reflect.defineProperty(proto, key, {value: () => false}));
            }
        """, "true false false false\ntrue function false true\nfalse\n" * 2)

    def test_instanceof_observes_getter_only_for_objects(self):
        self.compare("""
            const proto = Function.prototype;
            let calls = 0;
            const marker = {};
            Object.defineProperty(proto, "prototype", {get() {
                if (this !== proto) throw new Error("receiver");
                if (++calls === 2) throw marker;
                return Array.prototype;
            }});
            console.log(0 instanceof proto, calls, [] instanceof proto, calls);
            try { ({} instanceof proto); } catch (e) { console.log(e === marker, calls); }
            console.log(proto[Symbol.hasInstance].call(proto, []), calls);
        """, "false 0 true 1\ntrue 2\ntrue 3\n")
