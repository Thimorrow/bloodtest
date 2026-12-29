"""Unicode escapes and large character classes in both standalone BloodJS regex matchers."""

import json
from pathlib import Path
import random
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class UnicodeRanges(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "ranges.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, capture_output=True, text=True, timeout=12,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.entry.write_text(source, encoding="utf-8")
        actual = json.loads(self.cli(BLOODJS, self.entry).stdout)
        self.assertEqual(actual, expected)
        if NODE:
            self.assertEqual(actual, json.loads(self.cli(NODE, self.entry).stdout))

    def test_pattern_after_addition_and_comment_does_not_change_division(self):
        self.compare(r"""
            const pattern = "a" + // continued expression
                /(?=[\r\n]|\*\/)/.source;
            const n = 8 / 2 / 2;
            console.log(JSON.stringify([pattern, n, 3 + /\w/.test("A")]));
        """, [r"a(?=[\r\n]|\*\/)", 2, 4])

    def test_unquantified_braces_and_counted_ranges(self):
        self.compare(r"""
            console.log(JSON.stringify([
                /a{word}/.test("a{word}"), /a{2x}/.test("a{2x}"),
                /{3,word}/.test("{3,word}"), /a{2,3}/.test("aaa"),
                /^a{2,}$/.test("a"), /^a{}$/.test("a{}")
            ]));
        """, [True, True, True, True, False, True])
        for pattern in ["/a{word}/u", "/a{}/u", "/{2}/", "/a{4,2}/"]:
            self.entry.write_text(f"const pattern = {pattern};")
            self.cli(BLOODJS, "--check", self.entry, status=1)
            if NODE:
                self.cli(NODE, "--check", self.entry, status=1)

    def test_punctuation_identity_escapes_only_without_unicode(self):
        self.compare(r"""
            console.log(JSON.stringify([
                /\'/.test("'"), /[\'\"\:]/.test(":"),
                /(\')\1/.test("''"), new RegExp("\\!").test("!")
            ]));
        """, [True] * 4)
        for pattern in [r"/\'/u", r"/[\:]/u", r"/\!/u"]:
            self.entry.write_text(f"const pattern = {pattern};")
            self.cli(BLOODJS, "--check", self.entry, status=1)
            if NODE:
                self.cli(NODE, "--check", self.entry, status=1)

    def test_many_disjoint_singletons_and_counted_repetition(self):
        points = list(range(0x100, 0x100 + 3000, 2))
        random.Random(529).shuffle(points)
        charset = "".join(map(chr, points))
        subject = "".join(chr(i) for i in range(0x100, 0x100 + 3000))
        self.compare(f"""
            const text = {json.dumps(subject)};
            const positive = /[{charset}]/gu;
            const negative = new RegExp("[^{charset}]", "gu");
            const repeated = /^[{charset}]{{4096}}$/u;
            console.log(JSON.stringify([
                text.replace(positive, ""), text.replace(negative, ""),
                repeated.test("Ā".repeat(4096)), repeated.test("Ā".repeat(4095) + "ā"),
                /[{charset}]/u.test("ā"), /[{charset}]/u.test("Ā")
            ]));
        """, [subject[1::2], subject[::2], True, False, False, True])

    def test_unsorted_bridges_duplicates_and_separate_atom_slices(self):
        # Each third interval bridges the two before it. The nested and
        # duplicated intervals must never shrink a previously merged range.
        starts = list(range(0x400, 0x800, 16))
        intervals = "".join(
            f"{chr(n+7)}-{chr(n+10)}{chr(n)}-{chr(n+2)}{chr(n+3)}-{chr(n+7)}"
            f"{chr(n+2)}-{chr(n+5)}{chr(n)}"
            for n in reversed(starts)
        )
        text = "".join(chr(n) for n in range(0x400, 0x800))
        inside = "".join(c for c in text if ord(c) % 16 <= 10)
        outside = "".join(c for c in text if ord(c) % 16 > 10)
        self.compare(f"""
            const text = {json.dumps(text)};
            const a = /[{intervals}]+/gu;
            const b = /[^{intervals}]+/gu;
            const chain = /(?<=[{intervals}])([ĀĂĄĆĈĊČĎĐ]{{2}})(?=[^{intervals}])/gu;
            const match = chain.exec("😀ЀĀĐx");
            console.log(JSON.stringify([
                text.replace(a, ""), text.replace(b, ""), match[1], match.index, chain.lastIndex,
                "aЀЁbЏc".split(a), /[ĀĂĄĆĈĊČĎĐ][{intervals}]Ā/u.test("ĐЀĀ"),
                /[ĀĂĄĆĈĊČĎĐ][{intervals}]Ā/u.test("ЀĐĀ")
            ]));
        """, [outside, inside, "ĀĐ", 3, 5, ["a", "bЏc"], True, False])

    def test_negation_properties_classes_and_utf16_edges(self):
        self.compare(r"""
            const s = "A~\x7f\x80\x81\x82Āā\u00a0\u2028\u0301\ufffe\uffff😀";
            const re = /[~-\x81ĀĂĄĆĈĊČĎĐ\s\uffff\ufffe-\uffff]/gu;
            const neg = /[^~-\x81ĀĂĄĆĈĊČĎĐ\s\uffff\ufffe-\uffff]/gu;
            console.log(JSON.stringify([
                s.replace(re, ""), s.replace(neg, ""),
                s.replace(/[ĀĂĄĆĈĊČĎĐ\p{M}]/gu, ""),
                s.replace(/[^ĀĂĄĆĈĊČĎĐ\P{Mark}]/gu, ""),
                /[ĀĂĄĆĈĊČĎĐ\ud800-\udbff][ĀĂĄĆĈĊČĎĐ\udc00-\udfff]/.test("😀"),
                /[ĀĂĄĆĈĊČĎĐ\uffff]/u.test("😀"), /[^ĀĂĄĆĈĊČĎĐ\uffff]/u.test("😀")
            ]));
        """, [
            "A\x82ā\u0301😀", "~\x7f\x80\x81Ā\u00a0\u2028\ufffe\uffff",
            "A~\x7f\x80\x81\x82ā\u00a0\u2028\ufffe\uffff😀",
            "A~\x7f\x80\x81\x82Āā\u00a0\u2028\ufffe\uffff😀", True, False, True,
        ])

    def test_braced_code_points_and_cross_plane_ranges(self):
        self.compare(r"""
            const s = "\x00A\x7f\x80Ω\ud7ff\ue000\uffff𐀀😀🦊\u{10ffff}";
            const plane = new RegExp("[\\u{10000}-\\u{10FFFF}]", "gu");
            console.log(JSON.stringify([
                s.replace(plane, "#"), s.replace(/[^\u{10000}-\u{10ffff}]/gu, ""),
                s.replace(/[\u{0}-\u{10ffff}]/gu, "."),
                s.replace(/[\u{7F}-\u{10000}]/gu, "#"),
                s.replace(/[\u{1f600}-🦊\u{41}\p{M}]/gu, "#"),
                s.replace(/[ĀĂĄĆĈĊČĎĐ\ud7ff-\ue000]/gu, "#"),
                s.replace(/[ĀĂĄĆĈĊČĎĐ😀]/gu, "#"),
                s.replace(/[\u{1F980}-\u{1F98A}\u{1f600}-\u{1f980}]/gu, "#"),
                /^\u{0}\u{0000041}\u{7f}\u{80}/u.test(s),
                /\u{000000000000000001f600}/u.test(s), /\u{10ffff}$/u.test(s),
                /\u{2e}\u{2b}\u{5b}\u{7d}/u.test(".+[}"),
                /\u{2e}/u.test("x"), /\\u\{1f600\}/u.test("\\u{1f600}")
            ]));
        """, [
            "\0A\x7f\x80Ω\ud7ff\ue000\uffff####", "𐀀😀🦊\U0010ffff", "." * 12,
            "\0A#######😀🦊\U0010ffff", "\0#\x7f\x80Ω\ud7ff\ue000\uffff𐀀##\U0010ffff",
            "\0A\x7f\x80Ω##\uffff𐀀😀🦊\U0010ffff", "\0A\x7f\x80Ω\ud7ff\ue000\uffff𐀀#🦊\U0010ffff",
            "\0A\x7f\x80Ω\ud7ff\ue000\uffff𐀀##\U0010ffff", True, True, True, True, False, True,
        ])

    def test_adjacent_utf16_escapes_only_pair_in_unicode_mode(self):
        self.compare(r"""
            const s = "x😀😀🦊z";
            console.log(JSON.stringify([
                /\ud83d\ude00{2}/u.test(s), /\ud83d\ude00{2}/.test(s),
                /\ud83d\ude00/.test(s), /[\ud83d]/.test(s), /[\ud83d]/u.test(s),
                /\u{d83d}\u{de00}/u.test(s), /\u{d83d}\ude00/u.test(s), /\ud83d\u{de00}/u.test(s),
                /[\ud83d\u0078]/u.test(s), /[\ud800-\udfff]/u.test(s),
                s.replace(/[\ud800\udc00-\udbff\udfff]/gu, "#"),
                s.replace(/[😀-🦊]/gu, "#"), s.replace(/[^\u{d800}-\u{dfff}]/gu, "#")
            ]));
        """, [True, False, True, True, False, False, False, False, True, False, "x###z", "x###z", "#####"])

    def test_astral_last_index_captures_lookbehind_and_sticky(self):
        self.compare(r"""
            const text = "𐀀😀😀!𐀀🦊!";
            const re = /(?<=\u{10000})(?<face>[\u{1f600}-\u{1f98a}]{1,2})(?=!)/gu;
            const a = re.exec(text);
            const end = re.lastIndex;
            const b = re.exec(text);
            const last = re.lastIndex;
            const sticky = /\u{1f600}/uy;
            sticky.lastIndex = 2;
            console.log(JSON.stringify([
                a.groups.face, a.index, end, b[0], b.index, last, re.exec(text), re.lastIndex,
                sticky.exec(text)[0], sticky.lastIndex, sticky.test(text), sticky.lastIndex,
                sticky.test(text), sticky.lastIndex, text.replace(re, "<$<face>>"),
                text.split(/[\u{1f600}-\u{1f98a}]+/u)
            ]));
        """, ["😀😀", 2, 6, "🦊", 9, 11, None, 0, "😀", 4, True, 6, False, 0,
              "𐀀<😀😀>!𐀀<🦊>!", ["𐀀", "!𐀀", "!"]])

    def test_large_astral_classes_and_source_limits(self):
        points = list(range(0x10000, 0x10000 + 2046, 2))
        random.Random(512).shuffle(points)
        charset = "".join(map(chr, points))
        subject = "".join(chr(i) for i in range(0x10000, 0x10000 + 2046))
        exact = f"[{charset}AB]"
        self.assertEqual(len(exact.encode()), 4096)
        self.compare(f"""
            const s = "{subject}";
            const re = /{exact}/gu;
            console.log(JSON.stringify([
                s.replace(re, ""), s.replace(/[^{charset}]/gu, ""),
                /^[\\u{{10000}}-\\u{{10ffff}}]{{4096}}$/u.test("🦊".repeat(4096)),
                /^[\\u{{10000}}-\\u{{10ffff}}]{{4096}}$/u.test("🦊".repeat(4095) + "Ω")
            ]));
        """, [subject[1::2], subject[::2], True, False])
        for pattern, error in [(exact + "a", "too long"), (r"\u{10000}{4097}", "limit")]:
            result = self.cli(BLOODJS, "-e", f"const re = /{pattern}/u;", status=1)
            self.assertIn(error, result.stderr)
        expensive = r'const re = /\u{1f600}{4096}/u; try { re.test("😀".repeat(4095) + "Ω"); } catch (e) {}'
        self.assertIn("execution limit exceeded", self.cli(BLOODJS, "-e", expensive, status=1).stderr)

    def test_unmatched_delimiter_after_unicode_escape(self):
        for pattern in [r"\u{10ffff}}", r"\u{41}]"]:
            with self.subTest(pattern=pattern):
                self.entry.write_text(f'console.log("wrong");\nconst re = /{pattern}/u;')
                bad = self.cli(BLOODJS, "--check", self.entry, status=1)
                self.assertEqual(bad.stdout, "")
                self.assertIn(":2:", bad.stderr)
                self.assertIn("SyntaxError", bad.stderr)
                runtime = f'new RegExp({json.dumps(pattern)}, "u");'
                bad = self.cli(BLOODJS, "-e", runtime, status=1)
                self.assertRegex(bad.stderr, "pattern escape|regular expression")
                self.assertIn("SyntaxError", bad.stderr)
                caught = f'try {{ {runtime} }} catch (e) {{ console.log(e.name); }}'
                self.assertEqual(self.cli(BLOODJS, "-e", caught).stdout, "SyntaxError\n")
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, "--check", self.entry, status=1).stderr)
                    self.assertEqual(self.cli(NODE, "-e", caught).stdout, "SyntaxError\n")

    def test_invalid_unicode_escape_syntax_and_bounds(self):
        for pattern in [
            r"\u{}", r"\u{", r"\u{1", r"\u{110000}", r"\u{FFFFFFFFFFFFFFFF}",
            r"\u{00000110000}", r"\u{+1}", r"\u{0x41}", r"\u{ 41}", r"\u{4_1}",
            r"[\u{123x}]", r"[\u{10ffff}-\u{10000}]", r"[\u{10000}-\uffff]",
            r"[\u{41}-\u{110000}]", r"\ud800\u00gg",
        ]:
            with self.subTest(pattern=pattern):
                self.entry.write_text(f'console.log("wrong");\nconst re = /{pattern}/u;')
                bad = self.cli(BLOODJS, "--check", self.entry, status=1)
                self.assertEqual(bad.stdout, "")
                self.assertIn(":2:", bad.stderr)
                self.check_constructor_syntax(pattern, "u")
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, "--check", self.entry, status=1).stderr)

    def check_constructor_syntax(self, pattern, flags):
        runtime = (f'try {{ new RegExp({json.dumps(pattern)}, "{flags}"); }} '
                   'catch (e) { console.log(e instanceof SyntaxError, e.name); }')
        self.assertEqual(self.cli(BLOODJS, "-e", runtime).stdout, "true SyntaxError\n")
        if NODE:
            self.assertEqual(self.cli(NODE, "-e", runtime).stdout, "true SyntaxError\n")

    def test_legacy_astral_atoms_and_capture_boundaries(self):
        self.compare(r"""
            const r = /([😀])([😀])/d;
            const m = r.exec("a😀");
            const re = new RegExp("[ĀĂĄĆĈĊČĎĐ😀]", "g");
            console.log(JSON.stringify([
                m[0], m[1].charCodeAt(0), m[2].charCodeAt(0), m.indices,
                re.exec("😀")[0].charCodeAt(0), re.lastIndex,
                re.exec("😀")[0].charCodeAt(0), re.lastIndex,
                /^😀+$/.test("😀😀"), /^😀+$/.test("😀\ude00"),
                /^😀+$/u.test("😀😀"), /^\😀$/.test("😀"),
                /[ĀĂĄĆĈĊČĎĐ\u{10000}]/.test("u")
            ]));
        """, ["😀", 0xd83d, 0xde00, [[1, 3], [1, 2], [2, 3]],
              0xd83d, 1, 0xde00, 2, False, True, True, True, True])

    def test_simple_split_at_utf16_boundaries(self):
        self.compare(r"""
            const s = "𝌆";
            const units = parts => parts.map(p => p === "" ? -1 : p.charCodeAt(0));
            console.log(JSON.stringify([
                units(s.split(/(?:)/)), s.split(/(?:)/u), units(s.split(/./)),
                units(s.split(/\ud834/)), units(s.split(/\udf06/)), units(s.split(/\udf06/, 1)),
                units(("x" + s + "z").split(/\ud834/)), units(s.split(/.?/))
            ]));
        """, [[0xd834, 0xdf06], ["𝌆"], [-1,-1,-1],
              [-1,0xdf06], [0xd834,-1], [0xd834], [120,0xdf06], [-1,-1,-1]])

    def test_legacy_replacement_and_group_split_edges(self):
        self.compare(r"""
            const s = "😀";
            console.log(JSON.stringify([
                s.replace(/[😀]/g, "x"),
                s.replace(/\ude00/, "x").charCodeAt(0),
                s.replace(/(\ud83d)/, "$1") === s,
                s.replace(/([😀])/g, c => String(c.charCodeAt(0))),
                s.split(/(\ud83d)/).map(c => c.length ? c.charCodeAt(0) : null)
            ]));
        """, ["xx", 0xd83d, True, "5535756832", [None, 0xd83d, 0xde00]])

    def test_invalid_tail_and_reversed_ranges_still_fail(self):
        self.compare(r"""
            const re = /[ĀĂĄĆĈĊČĎĐ\s-a]/;
            console.log(JSON.stringify(["Đ", " ", "-", "a", "b"].map(x => re.test(x))));
        """, [True, True, True, True, False])
        for suffix, flags, error in [
            ("z-a", "u", "Reversed regular expression range"),
            (r"\u1100-\u10ff", "", "Reversed regular expression range"),
            (r"\u00gg", "u", "Invalid hexadecimal pattern escape"),
            (r"\s-a", "u", "Invalid Unicode regular expression range"),
            (r"a-\D", "u", "Invalid Unicode regular expression range"),
            (r"\u{110000}", "u", "Unicode pattern escape out of range"),
            ("😀-a", "", "Reversed regular expression range"),
        ]:
            with self.subTest(suffix=suffix, flags=flags):
                pattern = "[ĀĂĄĆĈĊČĎĐ" + suffix + "]"
                self.entry.write_text(f'console.log("wrong");\nconst re = /{pattern}/{flags};')
                bad = self.cli(BLOODJS, "--check", self.entry, status=1)
                self.assertIn(error, bad.stderr)
                self.check_constructor_syntax(pattern, flags)

    def test_limits_and_failure_propagation(self):
        exact = "[" + "Ā" * 2047 + "]"
        self.assertEqual(len(exact.encode()), 4096)
        self.compare(f'console.log(/{exact}/u.test("Ā"));', True)
        for pattern, error in [(exact + "a", "too long"), ("[ĀĂĄĆĈĊČĎĐ]{4097}", "limit")]:
            proc = self.cli(BLOODJS, "-e", f'try {{ new RegExp("{pattern}"); }} catch (e) {{}}', status=1)
            self.assertIn(error, proc.stderr)
        # An unanchored near miss retries the long prefix at every position.
        expensive = 'const re = /[ĀĂĄĆĈĊČĎĐ]{4096}/u; try { re.test("Ā".repeat(4095) + "ā"); } catch (e) {}'
        self.assertIn("execution limit exceeded", self.cli(BLOODJS, "-e", expensive, status=1).stderr)
        for char, status in [("Đ", 0), ("đ", 1), ("Đ", 0)]:
            self.entry.write_text(f"""
                import {{test, expect}} from "vitest";
                test("last range", () => expect(/[ĀĂĄĆĈĊČĎĐ]/u.test("{char}")).toBe(true));
            """)
            report = json.loads(self.cli(BLOODJS, "--test", "--json", self.entry, status=status).stdout)
            self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                             ["bloodjs", 1 - status, status, 0], report)
            if status:
                self.assertIn("last range", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
