"""Differential checks against Node 24 for the pure BloodJS RegExp engine."""

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")


def run(tool, source):
    return subprocess.run([tool, "-e", source], capture_output=True, text=True, timeout=15)


class ExtendedRegex(unittest.TestCase):
    def compare(self, source):
        expected = run("node", source)
        self.assertEqual(expected.returncode, 0, expected)
        self.assertTrue(expected.stdout)
        for tool in TOOLS:
            with self.subTest(tool=tool):
                actual = run(tool, source)
                self.assertEqual(actual.returncode, 0, actual)
                self.assertEqual(actual.stdout, expected.stdout)
        return expected.stdout.strip()

    def test_scripts_and_extensions(self):
        self.compare(r"""
            const chars = ["a","K","µ","μ","\u0301","\u0345","ー","あ","カ",
                           "\u0378","\ud800","\u{10ffff}","𐐀","𓀀","\u{11db0}"];
            const patterns = [/\p{Script=Greek}/u,/\p{sc=Grek}/iu,/\P{sc=Greek}/iu,
                /[\p{scx=Hira}\p{sc=Kana}]/u,/\p{Script_Extensions=Common}/u,
                /\p{sc=Zzzz}/u,/\p{scx=Unknown}/u,/\p{sc=Inherited}/u,
                /\p{scx=Dsrt}/u,/\p{sc=Egyptian_Hieroglyphs}/u,/\p{sc=Tols}/u];
            console.log(JSON.stringify(patterns.map(r => chars.map(c => r.test(c)))));
        """)

    def test_binary_properties_and_folding(self):
        self.compare(r"""
            const text = "aAKſΣςß\u0345\u00ad\u200d\u202e\u3000\u0085\uFEFF❄️(–豈雪🇨🇭\u{10ffff}";
            const patterns = [/\p{space}/gu,/\p{WSpace}/gu,/\p{Pat_WS}/gu,/\p{Dash}/gu,
                /\p{CWKCF}/gu,/\p{CWL}/giu,/\P{CWL}/giu,/\P{CWL}/giv,/\p{Bidi_M}/gu,
                /\p{Bidi_Control}/gu,/\p{Gr_Ext}/gu,/\p{VS}/gu,/\p{RI}/gu,/\p{Join_C}/gu,
                /\p{XID_Start}/gu,/\p{XIDC}/gu,/\p{UIdeo}/gu,/\p{NChar}/gu,/\p{Cased}/gu];
            console.log(JSON.stringify(patterns.map(r => text.match(r))));
        """)

    def test_scoped_modifiers(self):
        self.compare(r"""
            const patterns = [/(?i-:a)/, /(?i:a(?-i:b)c)d/, /(?-i:a(?i:b)c)d/i, /(?m:^a$)/,
                /(?s:a.b)/, /(?-s:a.b)/s, /(?is-m:^a.b$)/m, /(a)(?i:\1)/,
                /(?<x>a)(?-i:\k<x>)/i, /(?i:(?<=a)b)/, /(?i:\b\w+\b)/u,
                /(?-i:\b\w+\b)/iu, /(?i:k)(?-i:K)/u, /(?i:[a-z]+)(?-i:[A-Z])/v];
            const samples = ["AbCd","aBcD","ABCD","a\nb","x\na\nz","A\nB","aA","aB","Kſ","kK","kK"];
            console.log(JSON.stringify(patterns.map(r => [r.flags, samples.map(c => r.exec(c)?.[0])])));
        """)

    def test_nested_sets_and_complements(self):
        self.compare(r"""
            const text = "abcAZſKſΣμµσς⛄🏽1\n-!&/";
            const patterns = [/[a-zA-Z]/gv,/[[a-z]--[a-c]]/giv,/[\p{L}&&\p{sc=Grek}]/gv,
                /[[\p{Letter}--[\x00-\x7f]]&&[^Σ]]/giv,/[^\w]/giv,/[\!\-\&\/]/gv,
                /[\P{Lowercase_Letter}&&\p{Uppercase_Letter}]/giv,/\P{Ll}/giu,/\P{Ll}/giv,
                /[\p{Emoji}--\p{Emoji_Modifier}]/gv,/[[^a]--[^b]]/gv,/[]/gv,/[^]/gv];
            console.log(JSON.stringify(patterns.map(r => [r.flags,r.unicode,r.unicodeSets,text.match(r)])));
        """)

    def test_string_sets_priority_backtracking_and_reverse(self):
        self.compare(r"""
            const patterns = [/[\q{a|abc|ab|}]/v, /^[\q{abc|ab}]c$/v, /(?<=[\q{a|ab}])c/v,
                /[\q{Kſ|ab|c}]/iv, /[\q{ab|cd|c}&&\q{cd|ab}]/v,
                /[\q{ab|abc|a}--\q{abc|b}]/v, /[\q{a|b}&&a]/v, /[\q{|abc}]+/v];
            const samples = ["abc","cd","KS","Kſ","c","","a","abab"];
            console.log(JSON.stringify(patterns.map(r => samples.map(c => r.exec(c)?.[0]))));
        """)

    def test_unicode_properties_of_strings(self):
        self.compare(r"""
            const text = "A🇦🇹🇦🇦1️⃣#️⃣👍🏽👍👩‍💻👨‍👩‍👧‍👦❤️©️🏴\u{e0067}\u{e0062}\u{e0065}\u{e006e}\u{e0067}\u{e007f}";
            const patterns = [/\p{Basic_Emoji}/gv,/\p{Emoji_Keycap_Sequence}/gv,
                /\p{RGI_Emoji_Modifier_Sequence}/gv,/\p{RGI_Emoji_Flag_Sequence}/gv,
                /\p{RGI_Emoji_Tag_Sequence}/gv,/\p{RGI_Emoji_ZWJ_Sequence}/gv,/\p{RGI_Emoji}/gv,
                /[\p{RGI_Emoji}--\p{Basic_Emoji}]/gv,/[\p{RGI_Emoji}&&\q{👩‍💻|👍}]/gv];
            console.log(JSON.stringify(patterns.map(r => text.match(r))));
        """)

    def test_string_set_captures_indices_and_cursors(self):
        self.compare(r"""
            const r = /([\q{ab|a|😀x}]){2}/dgv;
            const input = "😀xab aab";
            let hit;
            while ((hit = r.exec(input)) !== null) {
                console.log(JSON.stringify([hit[0], hit[1], hit.indices, r.lastIndex]));
            }
            console.log(r.lastIndex, input.replace(r, "<$1>"));
            console.log("abab".split(/[\q{ab|a}]/v).length);
            console.log(/[\q{ab|a}]b/v.test("ab"), /[\q{|a}]b/v.test("b"));
        """)

    def test_invalid_syntax(self):
        cases = [(p, "") for p in ["(?i)", "(?-:a)", "(?ii:a)", "(?i-i:a)",
                                  "(?g:a)", "(?m--s:a)", "(?", "(", ")", "a{2,1}", "[z-a]"]]
        cases += [(p, "v") for p in [r"[a&&]", "[a-b&&c]", "[ab--c]", "[a--b&&c]", "[a&&&b]",
                                     "[!!]", "[()]", "[a-]", "[a/b]", r"[^\q{ab}]",
                                     r"[\q{a|}--b", r"\P{RGI_Emoji}", r"[^\p{Basic_Emoji}]"]]
        cases += [("a", "uv"), ("a", "vv"), (r"\1", "u"), (r"(?=a)+", "u"), (r"\p{sc=Hrkt}", "u")]
        source = "const cases = " + json.dumps(cases) + r""";
            let caught = 0;
            for (const pair of cases) {
                try { new RegExp(pair[0],pair[1]); }
                catch (e) { if (!(e instanceof SyntaxError)) throw e; caught++; }
            }
            console.log(caught);
        """
        self.assertEqual(self.compare(source), str(len(cases)))
        for literal in ["/(?i-i:a)/", "/[z-a]/", "/[a&&]/v", "/a/uv", r"/[^\q{ab}]/v"]:
            for tool in ("node", *TOOLS):
                with self.subTest(tool=tool, literal=literal):
                    result = run(tool, 'console.log("ran"); if(false){' + literal + ';}')
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("SyntaxError", result.stderr)

    def test_limits_remain_uncatchable(self):
        for tool in TOOLS:
            for expr in [r'new RegExp("[".repeat(49)+"a"+"]".repeat(49),"v")',
                         r'new RegExp("\\p{RGI_Emoji}".repeat(30),"v")',
                         r'new RegExp("(?i:a){4097}")']:
                with self.subTest(tool=tool, expr=expr):
                    result = run(tool, "try {" + expr + "} catch(e) {console.log('hidden')}")
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("limit exceeded", result.stderr)


if __name__ == "__main__":
    unittest.main()
