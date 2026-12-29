"""UTF-16 code units in eval source and RegExp capture names."""

import json
import unittest

if __package__:
    from .test_bloodjs_eval_function import BLOODJS, NODE, ROOT, run_script
else:
    from test_bloodjs_eval_function import BLOODJS, NODE, ROOT, run_script


class EvalSurrogates(unittest.TestCase):
    def compare(self, source, expected):
        for binary in (BLOODJS, NODE) if NODE else (BLOODJS,):
            with self.subTest(binary=binary):
                result = run_script(binary, source, timeout=10)
                self.assertEqual((result.returncode, result.stdout), (0, expected), result.stderr)

    def test_invalid_group_names_with_original_harness(self):
        data = json.loads((ROOT / "tests/test262/corpus.json").read_bytes())
        case = data["cases"]["test/language/literals/regexp/named-groups/invalid-lone-surrogate-groupname.js"]
        source = "\n".join(data["harness"]) + "\n" + case["source"]
        for directive in ("", '"use strict";\n'):
            with self.subTest(directive=directive):
                self.compare(directive + source + '\nconsole.log("done");', "done\n")

    def test_invalid_names_stop_before_execution(self):
        self.compare(r"""
            let ran = false;
            for (const name of ["\ud800", "x\udfffy", "\\uD800", "\\u{dfff}", "\\u{10FFFF}", "9abc", "😀"]) {
                try { eval("ran = true; /(?<" + name + ">a)/"); }
                catch (e) { console.log(e.constructor === SyntaxError, ran); }
            }
        """, "true false\n" * 7)

    def test_unicode_names_and_backreferences(self):
        self.compare(r"""
            const letter = "\ud801\udc00";
            for (const flags of ["", "u"]) {
                for (const name of [letter, "\\uD801\\uDC00", "\\u{10400}"]) {
                    const re = eval("/(?<" + name + ">a)\\k<" + letter + ">/" + flags);
                    console.log(re.exec("aa").groups[letter], re.test("ab"));
                }
            }
        """, "a false\n" * 6)

    def test_valid_units_in_literals_and_comments(self):
        self.compare(r"""
            for (const unit of ["\ud800", "\udfff", "\ufdd0\ue001"]) {
                console.log(eval("'" + unit + "'") === unit,
                            eval("\x60" + unit + "\x60") === unit,
                            (0, eval)("/*" + unit + "*/42"));
                const re = eval("/" + unit + "/u");
                console.log(re.source === unit, re.test(unit), re.test("x"),
                            eval("/[(?<a" + unit + ">.)]/").test(unit));
            }
            console.log(eval("'\\\ud800'").charCodeAt(0));
            console.log(eval("'/(?<a\ud800>.)/'").length);
        """, "true true 42\ntrue true false true\n" * 3 + "55296\n10\n")

    def test_unsupported_source_is_not_a_catchable_syntax_error(self):
        result = run_script(BLOODJS, r"""try { eval("let x\ud800 = 1"); } catch (e) {}""")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unsupported unpaired surrogate in dynamic code", result.stderr)

    def test_legacy_identity_escape_is_not_a_group_name(self):
        self.compare(r"""
            for (const prefix of ["", "()", "(?<!x)", "[(?<]?", "\\(?"]) {
                const re = eval("/" + prefix + "\\k<\ud800>/");
                console.log(re.test("k<\ud800>"), re.test("k<x>"));
            }
            try { eval("/\\k<\ud800>(?<x>a)/"); }
            catch (e) { console.log(e.name); }
        """, "true false\n" * 5 + "SyntaxError\n")


if __name__ == "__main__":
    unittest.main()
