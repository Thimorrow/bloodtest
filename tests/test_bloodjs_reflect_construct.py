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

    def test_unsupported_new_target_cannot_silently_use_default(self):
        result = self.execute(BLOODJS, "Reflect.construct(Array, [], function Other(){})")
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("Unsupported Reflect.construct target with distinct newTarget", result.stderr)
