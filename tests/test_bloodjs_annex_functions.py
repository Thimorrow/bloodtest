"""Annex B block and if declarations in classic scripts and dynamic code."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class AnnexFunctions(unittest.TestCase):
    def check(self, source, expected=None, suffix=".js", module=False):
        with tempfile.TemporaryDirectory() as root:
            if module:
                (Path(root) / "package.json").write_text('{"type":"module"}', encoding="utf-8")
            script = Path(root) / ("case" + suffix)
            script.write_text(source, encoding="utf-8")
            for binary in ([NODE, BLOODJS] if NODE else [BLOODJS]):
                with self.subTest(binary=str(binary), source=source):
                    result = subprocess.run([binary, script], cwd=root, capture_output=True,
                                            text=True, timeout=20)
                    if expected is None:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("SyntaxError", result.stderr)
                        self.assertEqual(result.stdout, "")
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, expected + "\n")

    def test_branch_instantiation(self):
        self.check("""
            function run(flag) {
                console.log(f === undefined, g === undefined);
                if (flag) function f() { return 1 }
                else function f() { return 2 }
                if (false) function g() {}
                console.log(f(), typeof g);
            }
            run(true); run(false);
            console.log(typeof f);
        """, "true true\n1 undefined\ntrue true\n2 undefined\nundefined")
        self.check("""
            var f = 7;
            if (false) function f() {}
            console.log(f);
            if (false) {} else if (true) function f() { return f }
            var saved = f;
            f = 3;
            console.log(saved() === saved, f);
        """, "7\ntrue 3")

    def test_block_binding_and_execution_order(self):
        self.check("""
            function read() { return f }
            { console.log(f(), read() === undefined);
              f = 42; function f() { return 8 }
              console.log(read()); }
            { let n = 9; if (true) function f() { return n } }
            console.log(f());
        """, "8 true\n42\n9")
        self.check("""
            function f() { return 1 }
            if (false) function f() { return 2 }
            console.log(f());
            if (true) function f() { return 3 }
            console.log(f());
        """, "1\n3")

    def test_suppressed_var_extension(self):
        self.check("""
            function run(f) {
                if (true) function f() {}
                if (true) function g() {}
                let g = 2;
                { let h = 3; if (true) function h() {} console.log(h) }
                for (let k of [4]) { if (true) function k() {} console.log(k) }
                console.log(f, g, typeof h, typeof k);
            }
            run(1);
        """, "3\n4\n1 2 undefined undefined")
        self.check('"use strict"; { function f() {} } console.log(typeof f)', "undefined")

    def test_repeated_execution_and_catch(self):
        self.check("""
            function run() {
                const saved = [];
                for (let i of [1, 2]) {
                    if (true) function f() { return i }
                    saved.push(f);
                }
                console.log(saved[0](), saved[1](), f === saved[1]);
                try { throw 7 } catch (e) {
                    if (true) function e() { return 8 }
                    console.log(e);
                }
                console.log(e());
                switch (1) {
                    case 1: console.log(g()); break;
                    case 2: function g() { return 9 }
                }
                console.log(g === undefined);
            }
            run();
        """, "1 2 true\n7\n8\n9\ntrue")

    def test_vm_script(self):
        self.check("""
            const vm = require("node:vm");
            console.log(vm.runInNewContext("if (true) function f(){return 4} f()"));
            console.log(vm.runInNewContext("if (false) function f(){}; f === undefined"));
        """, "4\ntrue")

    def test_dynamic_code(self):
        self.check("""
            function run() {
                console.log(eval("7; if (true) function f() { return 5 }"));
                console.log(f());
                eval("if (false) function g() {}");
                console.log(g === undefined);
            }
            run();
            console.log(Function("if (true) function f() {return 8} return f()")());
            (0, eval)("if (true) function indirect() { return 9 }");
            console.log(globalThis.indirect());
        """, "undefined\n5\ntrue\n8\n9")
        self.check("""
            function run(a) {
                let b = 2;
                eval("if (true) function a() { return 1 }");
                eval("if (true) function b() {}");
                console.log(a(), b);
            }
            run(0);
        """, "1 2")

    def test_early_errors(self):
        for source in [
            '"use strict"; if (true) function f() {}',
            'function run() { "use strict"; if (false) {} else function f() {} }',
            'if (true) async function f() {}',
            'if (true) {} else async function* f() {}',
            'if (true) function f() {} export {}',
            'if (true) {} else function* f() {}',
            'while (false) function f() {}',
            'for (;;) function f() {}',
            'do function f() {} while (false)',
            'if (true) function () {}',
        ]:
            self.check(source)
        self.check("if (true) function f() {}", suffix=".mjs")
        self.check("if (true) function f() {}", module=True)
        self.check("if (true) { function f() {} } console.log(typeof f)", "undefined", module=True)
        self.check('try { eval(\'"use strict"; if (true) function f() {}\') } catch(e) { console.log(e.name) }',
                   "SyntaxError")


if __name__ == "__main__":
    unittest.main()
