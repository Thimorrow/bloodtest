"""Script grammar and automatic semicolon insertion against V8's Script goal."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")
PARSE = "new (require('node:vm').Script)(require('node:fs').readFileSync(0, 'utf8'))"


class AsiParity(unittest.TestCase):
    def check(self, source, valid, unsupported=False):
        with self.subTest(source=source), TemporaryDirectory() as tmp:
            path = Path(tmp, "case.js")
            path.write_text(source, encoding="utf-8")
            reference = subprocess.run([NODE, "--no-lazy", "-e", PARSE], input=source,
                                       text=True, capture_output=True, timeout=10)
            actual = subprocess.run([BLOODJS, "--check-script", path],
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(reference.returncode, 0 if valid else 1, reference)
            self.assertEqual(actual.returncode, 0 if valid and not unsupported else 1, actual)
            self.assertEqual(actual.stdout, "", actual)
            if not valid:
                self.assertIn("SyntaxError:", reference.stderr, reference)
                self.assertIn("SyntaxError:", actual.stderr, actual)
            elif unsupported:
                self.assertIn("bloodjs: line", actual.stderr, actual)
                self.assertNotIn("SyntaxError:", actual.stderr, actual)
            else:
                self.assertEqual(actual.stderr, "", actual)

    def test_for_separators_are_explicit(self):
        for header in ("\n", ";\n", "a\nb;c", "a;b\nc", "a;b\n", ";;;", ";;i++;",
                       "var i=0\ni<2;i++", "let i=0; i<2\ni++", "const i=0\n;"):
            self.check("for (" + header + ") {}", False)
        self.check('"use strict"; for (var k = 1 in obj) {}', False)
        self.check("for (var k = obj.in\n) {}", False)
        for header in ("\n;\n;\n", "var i=0\n;i<2\n;i++", "let i=0;\ni<3;\n++i",
                       "x = ('k' in obj);; ", "var k\nin obj", "const k\nof xs"):
            self.check("for (" + header + ") { break }", True)

    def test_missing_operands_and_statements(self):
        for source in ("x\n++;", "x\n--", "x\n++\n++y", "x =\n;", "x +=\n}",
                       "x =\n= y", "x +\n* y", "{}\n* 2", "({};) * 2", "if (x)\nelse y",
                       "if (x) y else z", "do\nwhile (false)", "do x++ while (false)",
                       "while (x)\n", "if (x)\n}", "function f(){throw/*\n*/42}",
                       "function f(){x =\n}", "for (;;)", "if (x) y++ z()"):
            self.check(source, False)

    def test_tokens_that_can_start_an_operand(self):
        for source in ("x = +y", "x = -y", "x = /abc/.test(s)", "x = '= *'",
                       "x = '\u003b'", "x = [,,]", "x = (y => y)(2)", "x++\ny()"):
            self.check(source, True)

    def test_valid_unsupported_scripts(self):
        for source in ("for (var k = 1 in obj) {}", "for (;; f()++) {}", "f()--", "f()`tag`"):
            self.check(source, True, unsupported=True)

    def test_line_breaks_and_continuations(self):
        source = """
            let a = 1, b = 2
            a /*
            */ ++b
            a
            += b
            let n = 0
            do n++
            while (n++, n < 3) console.log(n)
            if (a) b++
            else b--
            function f() { return
                99 }
            console.log(a, b, f())
            console.log
            ([10, 20]
             [1])
        """
        self.check(source, True)
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "case.js")
            path.write_text(source, encoding="utf-8")
            for binary in (NODE, BLOODJS):
                result = subprocess.run([binary, path], text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stdout, "4\n4 4 undefined\n20\n", result)
                self.assertEqual(result.stderr, "", result)


if __name__ == "__main__":
    unittest.main()
