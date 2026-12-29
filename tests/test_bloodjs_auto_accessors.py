"""Class element syntax and auto-accessors in the standalone interpreter."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class ClassElements(unittest.TestCase):
    def execute(self, source, *options):
        with TemporaryDirectory() as root:
            Path(root, "case.js").write_text(source)
            return subprocess.run([BLOODJS, *options, "case.js"], cwd=root,
                                  env={"HOME": root, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                                  capture_output=True, text=True, timeout=15)

    def check_output(self, source, expected):
        result = self.execute(source)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, expected)

    def test_computed_names_descriptors_and_brand(self):
        self.check_output("""
            const key = Symbol("item");
            let calls = 0;
            class C {
                accessor [(++calls, key)] = function() {};
                static accessor count = 1;
            }
            class D extends C {}
            const a = new C(), b = new D();
            const d = Object.getOwnPropertyDescriptor(C.prototype, key);
            console.log(calls, a[key].name, d.get.name, d.set.name);
            console.log(d.get.length, d.set.length, d.enumerable, d.configurable, Object.hasOwn(a, key));
            Object.freeze(a);
            d.set.call(a, 7);
            console.log(a[key], b[key].name, ++C.count);
            for (const read of [() => d.get.call({}), () => D.count, () => new d.get()]) {
                try { read(); } catch (e) { console.log(e instanceof TypeError); }
            }
        """, "1 [item] get [item] set [item]\n0 1 false true false\n7 [item] 2\ntrue\ntrue\ntrue\n")

    def test_private_initialization_order_and_identity(self):
        self.check_output("""
            function make() {
                return class {
                    before = #x in this;
                    accessor #x = 2;
                    after = this.#x++;
                    static accessor #f = () => 1;
                    static nameOf() { return this.#f.name; }
                    read(o) { return o.#x; }
                };
            }
            const A = make(), B = make(), a = new A();
            console.log(a.before, a.after, a.read(a), A.nameOf(), Object.keys(a).join(","));
            try { a.read(new B()); } catch (e) { console.log(e instanceof TypeError); }
        """, "true 2 3 #f before,after\ntrue\n")

    def test_contextual_names_and_labels(self):
        self.check_output(r"""
            class C {
                accessor
                x = 1;
                static acc\u0065ssor = 2;
                getValue = () => { arguments: for (;;) { break arguments; } return this.x; };
            }
            class D { accessor() { return 3; } }
            console.log(Object.hasOwn(new C(), "accessor"), new C().getValue(), C.accessor, new D().accessor());
        """, "true 1 2 3\n")

    def test_early_errors(self):
        for source in [r"class C { g\u0065t value() {} }", "class C { x = 1 y; }",
                       "class C { #x #y; }", "class C extends async () => {} {}",
                       "class C { accessor #x; get #x() {} }", "class C { accessor constructor; }",
                       "class C { accessor x() {} }", "class C { static accessor prototype; }",
                       "class C { #x; m() { const { #x: x } = this; } }"]:
            with self.subTest(source=source):
                result = self.execute(source, "--check-script")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SyntaxError:", result.stderr)

    def test_initializer_order_and_overrides(self):
        self.check_output("""
            class Base {
                first = this.read();
                read() { try { return this.value; } catch (e) { return e instanceof TypeError; } }
                accessor value;
                static accessor next = 4;
                static { this.next++; }
            }
            class Derived extends Base { get value() { return 9; } }
            const a = new Base(), b = new Derived();
            console.log(a.first, a.value, Base.next, b.first, b.value);
        """, "true undefined 5 9 9\n")

    def test_decorators_still_report_unsupported(self):
        result = self.execute("class C { @decorate accessor x; }", "--check-script")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsupported character '@'", result.stderr)
        self.assertNotIn("SyntaxError:", result.stderr)


if __name__ == "__main__":
    unittest.main()
