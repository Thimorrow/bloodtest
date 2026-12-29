"""Compare legacy number syntax and early errors with Node in isolated files."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class NumericLiterals(unittest.TestCase):
    def compare(self, source, expected, suffix=".js", module_package=False):
        with TemporaryDirectory() as tmp:
            case = Path(tmp) / ("case" + suffix)
            if module_package:
                (case.parent / "package.json").write_text('{"type":"module"}', encoding="utf8")
            case.write_text(source, encoding="utf8")
            for binary in ("node", BLOODJS):
                with self.subTest(binary=binary, source=source):
                    result = subprocess.run([binary, case], cwd=tmp, capture_output=True,
                                            text=True, timeout=5)
                    if expected is None:
                        self.assertNotEqual(result.returncode, 0, result)
                        self.assertIn("SyntaxError", result.stderr)
                        self.assertEqual(result.stdout, "")
                    else:
                        self.assertEqual(result.returncode, 0, result)
                        self.assertEqual(result.stdout, expected)

    def test_sloppy_values(self):
        self.compare("""
            console.log(00, 010, 0777, 0008, 012348, 090, 00019);
            console.log(08.1_2, 009e+2, 08e-0_1, 09., 010.toString(), 08..toString());
            console.log(1 / -00, 0o1_0, 0xF_F, 0b1_0, String(1_000n));
            const {010: x, 09: y} = {010: "octal", 09: "decimal"};
            console.log(x, y);
            function strict() { "use strict"; return 0o10; }
            console.log(strict(), 010);
        """, "0 8 511 8 12348 90 19\n8.12 900 0.8 9 8 8\n-Infinity 8 255 2 1000\n"
             "octal decimal\n8 8\n")

    def test_wide_numbers_and_member_access(self):
        octal = "0" + "7" * 35
        huge = "0x" + "f" * 260
        self.compare(f"console.log({octal}, {huge}, ({{_: 3}})._);",
                     "4.056481920730334e+31 Infinity 3\n")

    def test_strict_contexts(self):
        for source in (
            '"use strict"; 010;', '"first"; "use strict"\n08.2;',
            'function f() { "use strict"; return 09e1; }',
            '"use strict"; ({ 010: 1 });', '"use strict"; var {09: x} = {};',
            '"use strict"; let x; ({010: x} = {});',
            'class C { 010() {} }', 'class C { f() { return 08; } }',
        ):
            self.compare(source, None)
        self.compare("010;", None, ".mjs")
        self.compare("09; export {};", None)
        self.compare("010;", None, module_package=True)

    def test_dynamic_scopes(self):
        self.compare("""
            function f() {
                "use strict";
                try { eval("010"); } catch (e) { console.log(e.name); }
                console.log((0, eval)("010"), Function("return 09")());
            }
            f();
            console.log(eval("077"), eval("018"));
        """, "SyntaxError\n8 9\n63 18\n")

    def test_invalid_literals_fail_before_execution(self):
        for literal in (
            "00n", "08n", "010n", "01e2", "07.1", "0_1", "00_1", "08_9",
            "._", "._e1", "1__0", "1._0", "1e_1", "1e+_2", "1.0n", "1e2n", "1_n",
            "0x_1", "0o1_", "0b1__0", "0b12", "0x1n2", "1π", r"1\u0061",
        ):
            self.compare(f'console.log("executed"); {literal};', None)


if __name__ == "__main__":
    unittest.main()
