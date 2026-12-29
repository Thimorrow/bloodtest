"""Ordinary call receivers and observable function creation in classic scripts."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class ThisBinding(unittest.TestCase):
    def execute(self, source, status=0):
        with TemporaryDirectory() as tmp:
            Path(tmp, "case.js").write_text(source, encoding="utf-8")
            result = subprocess.run(
                [BLOODJS, "case.js"], cwd=tmp, env={"PATH": "", "HOME": tmp},
                text=True, capture_output=True, timeout=10,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def test_bind_boxes_once_per_call_before_defaults(self):
        result = self.execute("""
            function read(x = this) { return () => this === x && this; }
            for (const value of [false, -0, "abc", Symbol("x"), 4n]) {
                const bound = read.bind(value).bind(null);
                const a = bound.call({})(), b = bound.apply(null, [])();
                a.mark = 1;
                console.log(typeof a, Object.is(a.valueOf(), value), a !== b,
                            a.mark, b.mark, value.mark);
            }
            const obj = {valueOf() { throw Error("coerced"); }};
            console.log(read.call(obj)() === obj, read.apply(null)() === globalThis);
            function strict() { "use strict"; return this; }
            class C { method() { return this; } }
            console.log(strict.bind(false)(), strict.call(null), C.prototype.method.call(3));
        """)
        self.assertEqual(result.stdout, "object true true 1 undefined undefined\n" * 5 +
                         "true true\nfalse null 3\n")

    def test_inherited_accessors_keep_original_receiver(self):
        result = self.execute("""
            Object.defineProperty(Object.prototype, "raw", {
                get: function () { "use strict"; return this; }
            });
            Object.defineProperty(Object.prototype, "wrapped", {
                get: function () { return this; }
            });
            for (const value of [0, false, "x", 3n, Symbol("s")]) {
                console.log(value.raw === value, typeof value.wrapped,
                            value.wrapped.valueOf() === value);
            }
        """)
        self.assertEqual(result.stdout, "true object true\n" * 5)

    def test_reflect_set_boxes_a_sloppy_setter_receiver(self):
        result = self.execute("""
            let saved;
            const target = { set x(v) { this.n = v; saved = this; } };
            console.log(Reflect.set(target, "x", 3, 1), saved.valueOf(), saved.n, (1).n);
        """)
        self.assertEqual(result.stdout, "true 1 3 undefined\n")

    def test_dynamic_function_sees_script_but_not_caller(self):
        result = self.execute("""
            "use strict";
            let outer = 7;
            function top() { return this; }
            function run() {
                let outer = 8, hidden = 9;
                return Function("return [outer, typeof hidden, top() === undefined, typeof this]")();
            }
            console.log(run().join(","));
            function shared() { var x; return x(); function x() { return 2; } }
            function assigned() { var x = 4; return x; function x() { return 2; } }
            console.log(shared(), assigned());
        """)
        self.assertEqual(result.stdout, "7,undefined,true,object\n2 4\n")

    def test_apply_abrupt_conversion_and_repair(self):
        source = """
            const log = [];
            function sum(a, b) { log.push("call"); return a + b; }
            const args = {
                get length() {
                    log.push("length");
                    return { valueOf() { log.push("convert"); CONVERT } };
                },
                get 0() { log.push("zero"); return 2; },
                get 1() { log.push("one"); return 3; }
            };
            console.log(sum.apply(null, args), log.join(","));
        """
        for conversion in ["return 2.8;", 'throw Error("bad length");', "return 2.8;"]:
            failing = "throw" in conversion
            result = self.execute(source.replace("CONVERT", conversion), int(failing))
            if failing:
                self.assertIn("bad length", result.stderr)
            else:
                self.assertEqual(result.stdout, "5 length,convert,zero,one,call\n")

    def test_bind_observes_proxy_prototype_first(self):
        result = self.execute("""
            const log = [], parent = {};
            function sum(a, b) { return a + b; }
            const proxy = new Proxy(sum, {
                getPrototypeOf() { log.push("proto"); return parent; },
                getOwnPropertyDescriptor(t, k) {
                    log.push("own:" + k); return Reflect.getOwnPropertyDescriptor(t, k);
                },
                get(t, k) { log.push(k); return t[k]; }
            });
            const b = Function.prototype.bind.call(proxy, null, 2);
            console.log(Object.getPrototypeOf(b) === parent, b.name, b.length, b(4), log.join(","));
            try { JSON.bind(); } catch (e) { console.log(e.name); }
        """)
        self.assertEqual(result.stdout, "true bound sum 1 6 proto,own:length,length,name\nTypeError\n")

    def test_bound_metadata_is_captured_at_bind_time(self):
        result = self.execute("""
            const max = Math.max.bind(null, 1).bind(null, 2);
            console.log(max.name, max.length, max(3));
            const log = [];
            class C {
                constructor(a, b) { this.x = a + b; }
                static get length() { log.push("length"); return 2; }
                static get name() { log.push("name"); return "Example"; }
            }
            const B = C.bind(null, 4);
            console.log(log.join(","), B.name, B.length, new B(1).x);
        """)
        self.assertEqual(result.stdout, "bound bound max 0 3\nlength,name bound Example 1 5\n")

    def test_revocation_only_matters_for_default_prototype(self):
        result = self.execute("""
            for (const proto of [undefined, {}]) {
                const h = Proxy.revocable(function () {}, {
                    get() { h.revoke(); return proto; }
                });
                try { console.log(Object.getPrototypeOf(new h.proxy()) === proto); }
                catch (e) { console.log(e.name); }
            }
        """)
        self.assertEqual(result.stdout, "TypeError\ntrue\n")


if __name__ == "__main__":
    unittest.main()
