"""Declaration instantiation in catch clauses, functions and sloppy eval."""

from pathlib import Path
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class DeclarationScopes(unittest.TestCase):
    def check(self, source, expected):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "case.js"
            script.write_text(source, encoding="utf-8")
            for command in ([BLOODJS, script], ["node", "-e", source]):
                with self.subTest(engine=command[0]):
                    result = subprocess.run(command, cwd=root, text=True, capture_output=True, timeout=20)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, expected + "\n")

    def test_catch_parameter_closure(self):
        self.check("""
            let x = "outer", fromDefault, fromBody;
            try { throw {} }
            catch ({read = () => x}) {
                fromDefault = read;
                fromBody = () => x;
                let x = "body";
            }
            console.log(fromDefault(), fromBody());
        """, "outer body")

    def test_suspended_catch(self):
        self.check("""
            function* values() {
                let x = "outside";
                try { throw [] }
                catch ([read = () => x]) {
                    let x = "inside";
                    yield read();
                    yield x;
                }
            }
            console.log([...values()].join(","));
        """, "outside,inside")

    def test_function_and_var_share_a_binding(self):
        self.check("""
            function run(a = 0) {
                console.log(f());
                var f = a;
                function f() { return 1 }
                if (false) { var f }
                function f() { return 2 }
                console.log(f);
            }
            run(3);
        """, "2\n3")

    def test_eval_delete_and_redeclare(self):
        self.check("""
            let x = "outer";
            // Enough bindings to exercise the scope's hash index.
            function run(a, b, c, d, e, f0, g, h, i, j, k, l) {
                var kept = 5;
                eval("var x = 1, kept; function f() {}");
                const read = () => x;
                console.log(read(), delete x, read(), delete f, typeof f, delete kept);
                eval("var x = 2");
                eval("function x() { return 3 }");
                console.log(read()(), delete x, read(), kept);
            }
            run();
        """, "1 true outer true undefined false\n3 true outer 5")

    def test_eval_global_validation_precedes_execution(self):
        self.check("""
            globalThis.existing = 1;
            Object.preventExtensions(globalThis);
            try { (0, eval)("var existing = 3, fresh;") }
            catch (e) { console.log(e.name, globalThis.existing); }
            (0, eval)("var existing = 2");
            console.log(globalThis.existing);
        """, "TypeError 1\n2")

    def test_failure_and_repair(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "case.js"
            for declaration in ("let f", "var f"):
                script.write_text(
                    f"function run() {{ {declaration}; function f() {{ return 4 }} return f() }} console.log(run());",
                    encoding="utf-8",
                )
                result = subprocess.run([BLOODJS, script], cwd=root, text=True, capture_output=True, timeout=20)
                if declaration == "let f":
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Duplicate declaration", result.stderr)
                    self.assertEqual(result.stdout, "")
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "4\n")

    def test_eval_metadata(self):
        self.check("""
            for (const key of ["name", "length"]) {
                const d = Object.getOwnPropertyDescriptor(eval, key);
                console.log(d.value, d.writable, d.enumerable, d.configurable, delete eval[key], eval[key]);
            }
            console.log(eval.prototype, eval("2 + 3"));
        """, "eval false false true true \n1 false false true true 0\nundefined 5")


if __name__ == "__main__":
    unittest.main()
