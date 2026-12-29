"""Unicode 17 general category escapes in the standalone BloodJS matcher."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class UnicodeProperties(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "properties.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, capture_output=True, text=True, timeout=12,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected, unicode17=False):
        self.entry.write_text(source, encoding="utf-8")
        actual = json.loads(self.cli(BLOODJS, self.entry).stdout)
        self.assertEqual(actual, expected)
        if NODE and (not unicode17 or self.cli(NODE, "-p", "process.versions.unicode").stdout.strip() == "17.0"):
            self.assertEqual(actual, json.loads(self.cli(NODE, self.entry).stdout))

    def test_exact_names_and_complements(self):
        text = "Az_7β🦊８Ⅷ½٣कʰ雪𐐀𐒠\u0301𝅥!"
        expressions = []
        expected = []
        for names, selected in [
            (["L", "Letter"], "Azβकʰ雪𐐀"),
            (["Lu", "Uppercase_Letter"], "A𐐀"),
            (["Ll", "Lowercase_Letter"], "zβ"),
            (["Lo", "Other_Letter"], "क雪"),
            (["LC", "Cased_Letter"], "Azβ𐐀"),
            (["P", "Punctuation", "punct"], "_!"),
            (["N", "Number"], "7８Ⅷ½٣𐒠"),
            (["Nd", "Decimal_Number", "digit"], "7８٣𐒠"),
            (["M", "Mark", "Combining_Mark"], "\u0301𝅥"),
            (["Cs", "Surrogate"], ""), (["Cn", "Unassigned"], ""),
        ]:
            for name in names:
                for prefix in ("", "gc=", "General_Category="):
                    for kind in ("p", "P"):
                        pattern = json.dumps("\\" + kind + "{" + prefix + name + "}")
                        expressions.append(f'text.replace(new RegExp({pattern}, "gu"), "")')
                        expected.append(selected if kind == "P" else "".join(c for c in text if c not in selected))
        self.compare(f'const text = "{text}"; console.log(JSON.stringify([{",".join(expressions)}]));', expected)

    def test_class_union_negation_and_ranges(self):
        self.compare(r"""
            const s = "A_!雪β7𝟛Ⅷ½🌿\u0301𝅥";
            console.log(JSON.stringify([
                s.replace(/[^\p{Letter}\p{Mark}\p{Decimal_Number}_]/gu, ""),
                s.replace(/[\p{Letter}\p{Number}]/gu, ""),
                s.replace(/[\P{Number}\p{Nd}]/gu, ""),
                s.replace(/[^\P{Number}\p{Nd}]/gu, ""),
                s.replace(/[\P{N}\P{L}]/gu, ""),
                s.replace(/[\P{L}Aα-γ]/gu, ""),
                s.replace(/[^\p{Letter}\d]/gu, ""),
                s.split(/[\p{N}\p{M}]+/u),
                /[\p{L}-]/u.test("-"), /[-\p{N}]/u.test("-")
            ]));
        """, ["A_雪β7𝟛\u0301𝅥", "_!🌿\u0301𝅥", "Ⅷ½", "A_!雪β7𝟛🌿\u0301𝅥",
              "", "雪", "A雪β7", ["A_!雪β", "🌿", ""], True, True])

    def test_astral_captures_lookaround_and_utf16_last_index(self):
        self.compare(r"""
            const s = "👀𐐀字𝟛𐒠!x7.";
            const re = /(?<=\P{L})(\p{Letter}{1,2})(?<n>\p{Nd}+)(?=\P{N})/gu;
            const a = re.exec(s);
            const end = re.lastIndex;
            const b = re.exec(s);
            const last = re.lastIndex;
            const sticky = /\p{Nd}/uy;
            sticky.lastIndex = 5;
            console.log(JSON.stringify([
                a[1], a.groups.n, a.index, end, b[0], b.index, last,
                re.exec(s), re.lastIndex, sticky.exec(s)[0], sticky.lastIndex,
                s.replace(re, "$<n>:$1")
            ]));
        """, ["𐐀字", "𝟛𐒠", 2, 9, "x7", 10, 12, None, 0, "𝟛", 7, "👀𝟛𐒠:𐐀字!7:x."])

    def test_iu_complements_fold_before_class_negation(self):
        # U+0345 is a mark whose simple fold is the letter U+03B9.
        self.compare(r"""
            const s = "\u0345ΙιιxKſ1";
            console.log(JSON.stringify([
                s.replace(/\p{L}/gu, ""), s.replace(/\P{L}/gu, ""),
                s.replace(/\p{L}/giu, ""), s.replace(/\P{L}/giu, ""),
                s.replace(/[^\p{L}]/giu, ""), s.replace(/[^\P{L}]/giu, ""),
                s.replace(/[\p{M}\p{Nd}]/giu, ""), s.replace(/\P{Mark}/giu, "")
            ]));
        """, ["\u03451", "ΙιιxKſ", "1", "xKſ", "\u0345ΙιιxKſ", "\u0345Ιιι1", "xKſ", ""])

    def test_unicode_17_boundaries(self):
        # Tolong Siki letters and digits, with adjacent unassigned points.
        points = [0x11DAF, 0x11DB0, 0x11DD8, 0x11DD9, 0x11DDB, 0x11DDC, 0x11DDF, 0x11DE0, 0x11DE9, 0x11DEA, 0x10FFFF]
        s = "".join(map(chr, points))
        self.compare(f'const s = "{s}";' + r"""
            console.log(JSON.stringify([
                s.replace(/\P{L}/gu, ""), s.replace(/\P{N}/gu, ""),
                s.replace(/\P{Nd}/gu, ""), s.replace(/[\p{L}\p{N}]/gu, "")
            ]));
        """, [s[1:5], s[7:9], s[7:9], s[0] + s[5:7] + s[9:]], unicode17=True)

    def test_unassigned_surrogate_and_private_use_boundaries(self):
        # Cn includes reserved code points and noncharacters. Cs excludes
        # whole astral scalars, even when both surrogate halves are escaped.
        assigned = "\u0377\u037a\ud7fb\ue000\uf8ff\ufffd\U00010000\U000f0000\U0010fffd"
        unassigned = "\u0378\u0379\ud7fc\ud7ff\ufdd0\ufdef\ufffe\uffff\U0001fffe\U0010fffe\U0010ffff"
        s = assigned + unassigned
        self.compare(f'const s = "{s}";' + r"""
            const re = /[\p{gc=Cs}\p{General_Category=Unassigned}]+/gu;
            const m = re.exec(s);
            console.log(JSON.stringify([
                m[0], m.index, re.lastIndex, s.replace(/\p{Cn}/gu, ""),
                s.replace(/\P{gc=Unassigned}/gu, ""), s.replace(/[\P{Cn}\p{Cs}]/giu, ""),
                s.replace(/[^\p{Cn}\p{Cs}]/gu, ""), s.replace(/\P{Surrogate}/gu, ""),
                s.replace(/\p{General_Category=Cs}/gu, ""), s.replace(/[^\P{Cs}]/gu, ""),
                /[\p{Cs}\p{Cn}]/u.test("\ud800\udc00\udbff\udffd"),
                /[\P{Cn}\P{Cs}]/u.test("\u{10ffff}"),
                s.replace(/[\p{Cs}\p{Cn}\u{10000}-\u{10ffff}]/gu, "")
            ]));
        """, [unassigned, 12, 26, assigned, unassigned, unassigned, unassigned, "", s, s,
              False, True, assigned[:6]])

    def test_unicode_17_unassigned_edges(self):
        # Newly assigned Tolong Siki code points next to holes in the block.
        self.compare(r"""
            const s = "\u{11daf}\u{11db0}\u{11ddb}\u{11ddc}\u{11ddf}\u{11de0}\u{11de9}\u{11dea}";
            console.log(JSON.stringify([
                s.replace(/\P{Cn}/gu, ""), s.replace(/[\p{Cs}\p{Unassigned}]/gu, ""),
                s.replace(/[^\p{General_Category=Cn}]/giu, "")
            ]));
        """, ["\U00011daf\U00011ddc\U00011ddf\U00011dea", "\U00011db0\U00011ddb\U00011de0\U00011de9",
              "\U00011daf\U00011ddc\U00011ddf\U00011dea"], unicode17=True)

    def test_invalid_names_syntax_and_range_endpoints(self):
        for pattern in [
            r"\p", r"\P{}", r"\p{Nd", r"\p{Letter}}", r"\p{letter}", r"\p{Decimal Number}",
            r"\p{GC=L}", r"\p{gc=}", r"\p{gc=gc=N}", r"\p{General_Category=Nd }",
            r"\p{cs}", r"\P{UnAssigned}", r"\p{General_Category=Surrogates}",
            r"[\p{Letters}]", r"[\P{L}-x]", r"[a-\p{Number}]",
        ]:
            with self.subTest(pattern=pattern):
                self.entry.write_text(f'console.log("wrong");\nconst re = /{pattern}/u;')
                bad = self.cli(BLOODJS, "--check", self.entry, status=1)
                self.assertEqual(bad.stdout, "")
                self.assertIn(":2:", bad.stderr)
                self.assertIn("SyntaxError", bad.stderr)
                runtime = f'new RegExp({json.dumps(pattern)}, "u");'
                bad = self.cli(BLOODJS, "-e", runtime, status=1)
                self.assertRegex(bad.stderr, "Unicode property|regular expression")
                self.assertIn("SyntaxError", bad.stderr)
                caught = f'try {{ {runtime} }} catch (e) {{ console.log(e.name); }}'
                self.assertEqual(self.cli(BLOODJS, "-e", caught).stdout, "SyntaxError\n")
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, "--check", self.entry, status=1).stderr)
                    self.assertEqual(self.cli(NODE, "-e", caught).stdout, "SyntaxError\n")
        self.compare(r"""console.log(JSON.stringify(["Δ","A"].map(c => /\p{Script=Greek}/u.test(c))));""",
                     [True, False])
        self.compare(r"""
            console.log(JSON.stringify([/\p{L}/.test("p{L}"), /\p{L}/.test("Á"),
                new RegExp("\\p{L}").test("p{L}"), /\p{L}/u.test("Á")]));
        """, [True, False, True, True])
        for pattern, flags in [(r"\p{Unknown}", "u"), (r"\p{Script=NotAScript}", "u"), (r"\p{gc=ExtPict}", "u")]:
            self.cli(BLOODJS, "-e", f"const re = /{pattern}/{flags};", status=1)

    def test_standalone_assertions_propagate(self):
        for char, status in [("𝟛", 0), ("Ⅷ", 1), ("𝟛", 0)]:
            self.entry.write_text(r'''
                import {test, expect} from "vitest";
                test("decimal only", () => expect(/^\p{Nd}$/u.test("CHAR")).toBe(true));
            '''.replace("CHAR", char))
            result = json.loads(self.cli(BLOODJS, "--test", "--json", self.entry, status=status).stdout)
            self.assertEqual([result[k] for k in ("engine", "passed", "failed", "skipped")],
                             ["bloodjs", 1 - status, status, 0], result)
            if status:
                self.assertIn("decimal only", result["errors"][0])


if __name__ == "__main__":
    unittest.main()
