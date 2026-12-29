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

    def test_sloppy_identifier_targets(self):
        for source in ("var let = 1; ({let}); for (let in {}) {} for (let; ; ) break;",
                       "for (var let of []) {} try {} catch (let) {}",
                       "eval = 1; arguments++; [eval] = []; ({...arguments} = {});",
                       "yield = 1; yield in obj; yield instanceof C; for (yield of xs) {}"):
            self.check(source, True)
            self.check('"use strict"; ' + source, False)
        self.check("yield x = 1;", False)
        self.check("(yield x) = 1;", False)
        self.check("yield\nx = 1;", True)

    def compare_output(self, source, expected):
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "case.js")
            path.write_text(source, encoding="utf-8")
            for binary in (NODE, BLOODJS):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, path], text=True, capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected, result)
                    self.assertEqual(result.stderr, "", result)

    def test_numeric_string_escapes(self):
        self.compare_output(r"""
            console.log(JSON.stringify(["\0","\00","\08","\09","\18","\377","\400",
                                        "\777","\1234","\8","\99","\\7",eval('"\\101"')]))
        """, r'["\u0000","\u0000","\u00008","\u00009","\u00018","ÿ"," 0","?7","S4","8","99","\\7","A"]' + "\n")
        for escape in (r'\00', r'\08', r'\09', r'\1', r'\377', r'\8', r'\9'):
            self.check(f'"{escape}"; "use strict";', False)
            self.check(f'function f() {{ "use strict"\n return "{escape}" }}', False)
            self.check(f'`{escape}`', False)
        self.check(r'"use strict"; "\0"; "\\8"; "\x38";', True)
        self.check(r'function f() { "\1"; "use strict" }', False)
        self.check(r'function f() { "use strict"; ({"\1": 1}) }', False)
        self.check(r'"\1"; function f() { "use strict"; "\0"; } "\8"', True)
        self.check(r'"use\x20strict"; "\8"', True)
        self.check(r'"use strict" + ""; "\8"', True)
        self.check(r'"use strict"; tag`\8`', True)

    def test_module_strictness_before_execution(self):
        for suffix, tail in ((".mjs", ""), (".js", "; export {}")):
            for source in (r'"\07"', r'({"\8": 1})', 'var public = 1'):
                with self.subTest(source=source, suffix=suffix), TemporaryDirectory() as tmp:
                    path = Path(tmp, "case" + suffix)
                    path.write_text('console.log("started"); ' + source + tail, encoding="utf-8")
                    for binary in (NODE, BLOODJS):
                        result = subprocess.run([binary, path], text=True, capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 1, result)
                        self.assertEqual(result.stdout, "", result)
                        self.assertIn("SyntaxError", result.stderr, result)

    def test_future_reserved_words(self):
        for word in ("implements", "interface", "package", "private", "protected", "public", "static"):
            self.check(f'var {word} = 1; {word}++;', True)
            self.check(f'"use strict"; var {word} = 1;', False)
            self.check(f'"use strict"; obj.{word};', True)
        self.check(r'var p\u0075blic = 1; public;', True)
        self.check(r'"use strict"; p\u0075blic;', False)
        self.check("var enum = 1", False)

    def test_comment_boundaries_and_string_continuations(self):
        for separator in ("\r", "\n", "\r\n", "\u2028", "\u2029"):
            self.check("// comment" + separator + "two words", False)
            self.check('"a\\' + separator + 'b" "use strict"', False)
            self.compare_output("var n=0;<!-- ignored" + separator +
                                "n++; /*" + separator + "*/ --> ignored" + separator +
                                "n++; console.log(n)", "2\n")
        self.compare_output("var n=1; console.log(n-->0,n)", "true 0\n")

    def test_slash_after_identifier_and_function(self):
        self.compare_output("""
            var of=4, g=2;
            function f(){ return of / 2 }
            console.log(40/of/g, f(), isNaN(function(){} / 2))
            function declaration(){} /a/.test("a")
        """, "5 2 true\n")
        self.check("for (const x of /a/.exec('a')) {}", True)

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

    def test_call_expression_can_supply_a_template_tag(self):
        for source in ("f()`tag`", "f()\n`tag`", "f()/* comment */\n`tag`"):
            self.check(source, True)

    def test_valid_unsupported_scripts(self):
        for source in ("for (var k = 1 in obj) {}", "for (;; f()++) {}", "f()--"):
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
