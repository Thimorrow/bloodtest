"""Classic-script object environments, checked against Node 24."""

from pathlib import Path
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class WithScope(unittest.TestCase):
    def compare(self, source, expected=None, suffix=".js", node_expected=None, module=False):
        with tempfile.TemporaryDirectory() as root:
            if module:
                (Path(root) / "package.json").write_text('{"type":"module"}', encoding="utf-8")
            script = Path(root) / ("case" + suffix)
            script.write_text(source, encoding="utf-8")
            for binary in ("node", BLOODJS):
                with self.subTest(binary=str(binary), source=source):
                    result = subprocess.run([binary, script], cwd=root, text=True,
                                            capture_output=True, timeout=5)
                    if expected is None:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("SyntaxError", result.stderr)
                        self.assertEqual(result.stdout, "")
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        want = node_expected if binary == "node" and node_expected else expected
                        self.assertEqual(result.stdout, want + "\n")

    def test_strict_and_invalid_bodies(self):
        for source in [
            '"use strict"; console.log(0); with ({}) {}',
            'console.log(0); function f() { "use strict"; with ({}) {} }',
            'console.log(0); with = 1;',
            'console.log(0); with ({}) let x = 1;',
            'console.log(0); with ({}) function f() {}',
        ]:
            self.compare(source)
        self.compare('console.log(0); with ({}) {}', suffix=".mjs")
        self.compare('console.log(0); with ({}) {}', module=True)
        self.compare('console.log(0); with ({}) {} export {};')

    def test_nonwritable_global_var_in_classic_script(self):
        source = """
            var NaN = 3, Infinity = 2, undefined = 1;
            NaN = 4;
            function local(Infinity) { Infinity = 9; return Infinity; }
            console.log(Number.isNaN(NaN), Infinity, undefined, local(0));
            try { (function () { "use strict"; Infinity = 0; })(); }
            catch (e) { console.log(e.name); }
        """
        for binary in ("node", BLOODJS):
            with self.subTest(binary=str(binary)):
                result = subprocess.run([binary, "-e", source], capture_output=True,
                                        text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stdout.splitlines(), ["true Infinity undefined 9", "TypeError"])

    def test_script_function_var_redeclaration(self):
        self.compare("""
            var f;
            console.log(f());
            function f() { return 1; }
            var f = 2;
            function f() { return 3; }
            console.log(f);
        """, "3\n2")
        self.compare("var f; function f() {} let f;")
        self.compare("var f; function f() {}", suffix=".mjs")
        self.compare("var f; function f() {}", module=True)

    def test_fixed_descriptors_follow_the_callers_strictness(self):
        self.compare("""
            const object = {};
            Object.defineProperty(object, "x", { value: 1 });
            object.x = 2;
            console.log(delete object.x, object.x);
            function strictFunction() {
                "use strict";
                try { object.x = 2; } catch (e) { console.log(e.name); }
                try { delete object.x; } catch (e) { console.log(e.name); }
            }
            strictFunction();
        """, "false 1\nTypeError\nTypeError")

    def test_live_closure_and_shadowing(self):
        self.compare("""
            let x = 1, read;
            const obj = {};
            with (obj) {
                read = () => x;
                { let x = 8; console.log(x); }
            }
            console.log(read());
            obj.x = 2;
            console.log(read());
            obj[Symbol.unscopables] = { x: 1 };
            console.log(read());
            obj[Symbol.unscopables].x = false;
            console.log(read());
            delete obj.x;
            console.log(read());
        """, "8\n1\n2\n1\n2\n1")

    def test_references_and_receiver(self):
        self.compare("""
            let x = 10;
            const obj = { x: 1, f() { return this.x; } };
            with (obj) {
                console.log(x++, f(), f?.());
                x += 3;
                x = (delete obj.x, 7);
                console.log(typeof f, typeof missing, f());
                console.log(delete x, x);
            }
            console.log(x);
        """, "1 2 2\nfunction undefined 7\ntrue 10\n10",
                     # V8 resolves x again after the RHS deletes obj.x.
                     # ECMAScript keeps the original object reference.
                     node_expected="1 2 2\nfunction undefined undefined\nfalse 7\n7")

    def test_nested_and_abrupt(self):
        self.compare("""
            let x = 1;
            const obj = Object.create({ x: 2 });
            try {
                with (obj) with ({ x: 3, [Symbol.unscopables]: { x: true } }) {
                    console.log(x);
                    x = 4;
                    throw 5;
                }
            } catch (e) { console.log(x, obj.x, e); }
            try { with (null) {} } catch (e) { console.log(e instanceof TypeError); }
        """, "2\n1 4 5\ntrue")

    def test_eval_and_primitive_conversion(self):
        self.compare("""
            let x = 1, values = 42;
            with ("abc") console.log(length);
            with ([]) console.log(values);
            with ({ x: 4 }) console.log(eval("x + 1"));
            console.log(eval("1; with ({ x: 3 }) { x; }"));
            console.log(eval("1; with ({}) {}"));
        """, "3\n42\n5\n3\nundefined")

    def test_accessors_and_var_binding(self):
        self.compare("""
            var x = 1;
            const obj = {
                n: 0,
                get x() { return this.n; },
                set x(v) { this.n = v; }
            };
            with (obj) { var x = 6; x += 2; }
            console.log(obj.n, x);
            const frozen = Object.freeze({ x: 5 });
            with (frozen) { x = 9; }
            console.log(frozen.x, x);
        """, "8 1\n5 1")

    def test_inherited_exclusions_and_destructuring(self):
        self.compare("""
            let values = 42;
            const obj = { x: 1 };
            with (obj) { var { x } = { x: 3 }; }
            console.log(obj.x, x);
            with ([]) console.log(values);
            Array.prototype[Symbol.unscopables].values = false;
            with ([]) console.log(typeof values);
        """, "3 undefined\n42\nfunction")

    def test_unbound_call_and_strict_closure(self):
        self.compare("""
            function f() { return this === globalThis; }
            function g() { "use strict"; return this === undefined; }
            let x = 4;
            const obj = { x: 5 };
            with (obj) {
                console.log(f(), g(), (function() { "use strict"; return x; })());
            }
        """, "true true 5")

    def test_suspension_preserves_object_and_reference(self):
        self.compare("""
            function* run(obj) {
                with (obj) {
                    x += yield x;
                    return f(yield x);
                }
            }
            const obj = { x: 2, f(n) { return this.x + n; } };
            const it = run(obj);
            console.log(it.next().value);
            console.log(it.next(3).value);
            console.log(it.next(4).value, obj.x);
        """, "2\n5\n9 5")

    def test_global_object_environment(self):
        # Use the Script goal in Node so top-level var has no CommonJS wrapper.
        source = """
            var outer = 1;
            function run() {
                var outer = 2;
                with (globalThis) { outer = 3; }
                globalThis[Symbol.unscopables] = { outer: true };
                with (globalThis) { outer = 4; }
                console.log(outer, globalThis.outer);
            }
            run();
            console.log(outer);
        """
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "case.js"
            script.write_text(source, encoding="utf-8")
            for cmd in (["node", "-e", source], [BLOODJS, script]):
                with self.subTest(binary=str(cmd[0])):
                    result = subprocess.run(cmd, cwd=root, text=True, capture_output=True, timeout=5)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "4 3\n3\n")
