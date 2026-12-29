"""String method semantics, UTF-16 indexing, limits, and Node parity in BloodJS."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class StringAPI(unittest.TestCase):
    def cli(self, binary, *args, status=0):
        cmd = [binary, *args] if Path(binary).is_absolute() else [ROOT / binary, *args]
        proc = subprocess.run(
            cmd,
            env={**os.environ, "PATH": ""},
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def assert_matches_node(self, code):
        blood = self.cli("bloodjs", "-e", code).stdout
        if NODE:
            node = self.cli(NODE, "-e", code).stdout
            self.assertEqual(blood, node, f"BloodJS vs Node mismatch:\n{code}")
        return blood

    def assert_rejected(self, code, fragment=None):
        proc = self.cli("bloodjs", "-e", code, status=1)
        self.assertIn("bloodjs:", proc.stderr)
        if fragment:
            self.assertIn(fragment, proc.stderr)

    def test_last_index_of_with_utf16_positions(self):
        out = self.assert_matches_node("""
            const s = "a😀😄a😀";
            for (const pos of [undefined, NaN, -Infinity, -2, 0, 1, 2, 3, 5, 6, 7, Infinity]) {
                console.log(s.lastIndexOf("😀", pos), s.lastIndexOf("", pos),
                            s.lastIndexOf("a😀", pos), s.lastIndexOf("😄a", pos));
            }
            console.log("aaaaa".lastIndexOf("aa", 1), "abc".lastIndexOf("x"));
        """)
        self.assertEqual(out.splitlines()[0], "6 8 5 3")
        self.assertEqual(out.splitlines()[-1], "1 -1")
        self.assertEqual(self.assert_matches_node('console.log("x".lastIndexOf({}))'), "-1\n")
        self.assert_rejected('"x".lastIndexOf(Symbol())')

    def test_slice_calls_value_of_left_to_right(self):
        self.assertEqual(self.assert_matches_node('console.log("abc".slice(0, {}).length)'), "0\n")
        out = self.assert_matches_node("""
            const log = [];
            const start = { n: 1, valueOf() { log.push("start"); return this.n; } };
            const end = { valueOf() { log.push("end"); return 3; } };
            console.log("abcd".slice(start, end), log.join(","));
            const bad = { valueOf() { throw "bad start"; } };
            try { "text".slice(bad, end); } catch (e) { console.log(e, log.length); }
        """)
        self.assertEqual(out.splitlines(), ["bc start,end", "bad start 2"])

    def test_literal_search_with_substitutions(self):
        out = self.assert_matches_node(r"""
            const s = "💡abéab";
            console.log(s.replace("ab", "$$:$&:$1:$<x>:$\x60:$'"));
            console.log("abc".replace("", "$&[$']"));
            console.log("abc".replace("x", "$&"), "x".replace("x", "$é$"));
        """)
        self.assertEqual(out.splitlines(), ["💡$:ab:$1:$<x>:💡:éabéab", "[abc]abc", "abc $é$"])

    def test_english_collation(self):
        out = self.assert_matches_node("""
            const options = {numeric:true, sensitivity:"base"};
            const names = ["zz", "A", "B", "a", "Z", "aA", "Aa", "-"];
            console.log(names.sort((a,b) => a.localeCompare(b, "en-US")).join(","));
            console.log("file2".localeCompare("file10"), "a2".localeCompare("A02", "en", options),
                        "A2".localeCompare("a10", undefined, options),
                        "a01-0".localeCompare("a1-2", undefined, options));
            console.log("2".localeCompare("10000000000000000000000", "en", options));
        """)
        self.assertEqual(out.splitlines(), ["-,a,A,aA,Aa,B,Z,zz", "1 0 -1 -1", "-1"])
        out = self.assert_matches_node("""
            console.log("f".localeCompare("g", "fr"), "a".localeCompare("à"),
                        "a".localeCompare("A", "en", {caseFirst:"upper"}));
            console.log("café".localeCompare("cafe\\u0301"), "ä".localeCompare("z", "sv"));
        """)
        self.assertEqual(out.splitlines(), ["-1 -1 1", "0 1"])
        for expr in ['"f".localeCompare("g", "_")',
                     '"a".localeCompare("A", "en", {caseFirst:"invalid"})']:
            self.assert_rejected(expr, "RangeError")

    def test_regexp_flags_cursor_and_replacements(self):
        actual = self.assert_matches_node(r"""
            const r = /[a-z]\w*/ig, other = r;
            console.log(r.source, r.flags, r.global, r.ignoreCase, r.sticky);
            for (let i=0; i<3; i++) console.log(other.test("a1 !BC_2"), r.lastIndex);
            r.lastIndex = 5.7;
            console.log(r.test("x!y! A"), r.lastIndex);
            r.lastIndex = Infinity;
            console.log(r.test("xyz"), r.lastIndex);
            r.lastIndex = 4;
            console.log("one two".replace(r, "*"), r.lastIndex);
            r.lastIndex = 5;
            console.log("abc1,ABC2".split(r).join("-"), r.lastIndex);
            const y = /a/y;
            console.log(y.test("baa"), y.lastIndex);
            y.lastIndex = 1;
            console.log("baa".replace(y, "_"), y.lastIndex, y.test("baa"), y.lastIndex);
            console.log("0102".replaceAll(/\d/g, "."), "bab".replace(/a*/g, "x"),
                        "abac".replace(/a/gy, "x"), "ABC\ncat".replace(/^cat$/im, "ok"));
            console.log(/\bword\b/i.test("_word"), /\Boo\B/.test("food"),
                        /[^\dA-Z_]/i.test("a0_"), /[\S\s]/.test("\n"), /\D/.test("1a"));
        """)
        self.assertIn("true 2\ntrue 8\nfalse 0\n", actual)
        self.assertIn(".... xbxxbx xbac ABC\nok", actual)

    def test_regexp_unicode_input_and_zero_length(self):
        actual = self.assert_matches_node(r"""
            for (const re of [/./g, /./gu]) {
                for (let i=0; i<4; i++) console.log(re.test("😄x"), re.lastIndex);
            }
            const r = /a*/g;
            console.log(r.test("x"), r.lastIndex, r.test("x"), r.lastIndex);
            console.log("a😄b".replace(/./gu, "x"), "é&🧪".replace(/&/g, "and"));
            console.log("😄a\u00a0ü2".split(/[\s\d]/u).length);
            console.log("a😄b".replace(/x*/gu, "_"), "a😄b".split(/x*/u).join("/"));
            console.log(/a.b/s.test("a\u2028b"), /^b/m.test("a\u2029b"),
                        /a.b/.test("a\u2028b"), /\s/.test("\uFEFF"), /\S/.test("ä"));
            console.log(/s/iu.test("ſ"), /k/iu.test("K"), /\w/iu.test("ſ"), /s/i.test("ſ"));
        """)
        self.assertIn("xxx éand🧪\n", actual)
        self.assertIn("_a_😄_b_ a/😄/b\n", actual)
        units = self.assert_matches_node(r"""
            console.log("😄".split(/x*/).map(s => s.charCodeAt(0)).join(","));
            console.log("abc".split(/\p+/).join(), "abc".split(/[\k]+/).join());
            console.log("apple".split(/\p+/).join(), "bookkeeper".split(/[\k]+/).join());
        """)
        self.assertEqual(units.splitlines(), ["55357,56836", "abc abc", "a,le boo,eeper"])
        for invalid in ["/a/gig", "/a/q", "/a/1", r"/\-/u", r"/[\w-z]/u", r"/[a-\d]/u"]:
            self.assert_rejected(invalid)

    def test_regexp_literals_survive_bundling(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "entry.ts"
            out = Path(tmp) / "out.mjs"
            src.write_text(r"""
                import assert from "node:assert/strict";
                const r = /\d+[a-z]/ig;
                assert.match("123A", r);
                assert.notDeepStrictEqual({r}, {r: /\d+[a-z]/gi});
                console.log(r.flags, r.lastIndex);
            """)
            self.assertEqual(self.cli("bloodjs", src).stdout, "gi 4\n")
            self.cli("bloodpack", src, "-o", out)
            if NODE:
                self.assertEqual(self.cli(NODE, out).stdout, "gi 4\n")

    def test_split_strings_and_limits_parity(self):
        out = self.assert_matches_node(r"""
            const show = arr => console.log(arr.length + ":" + arr.map(s => "<" + s + ">").join("|"));
            show("a,b,c".split(","));
            show("a,,b,".split(","));
            show(",".split(","));
            show("".split(","));
            show("aaa".split("aa"));
            show("aaaa".split("aa"));
            show("aaaa".split("aa", 2));
            show("ababab".split("aba"));
            show("a".split("ab"));
            show("abc".split());
            show("abc".split(undefined));
            show("abc".split(undefined, 0));
            show("abc".split(undefined, 1));
            show("abc".split(""));
            show("".split(""));
            show("".split("", 1));
            show("abc".split("", 0));
            show("abc".split("", 2));
            show("a,b,c".split(",", 0));
            show("a,b,c".split(",", 1));
            show("a,b,c".split(",", 2));
            show("a,b,c".split(",", 5));
            show("a,b,c".split(",", 1.9));
            show("a,b,c".split(",", -0.5));
            show("a,b,c".split(",", -1));
            show("a,b,c".split(",", NaN));
            show("a,b,c".split(",", Infinity));
            show("a,b,c".split(",", -Infinity));
            show("a,b,c".split(",", undefined));
            show("a,b,c".split(",", 4294967297));
            show("a,b,c".split(",", 4294967296));
            show("a,b,c".split(",", -4294967295));
            show("a,b,c".split(",", -4294967294));
            show("a,b,c".split(",", -4294967296));
            show("a,b,c".split(",", 1e20));
            show("a,b,c".split(",", 1e300));
            show("aéb".split(""));
            show("α,β,γ".split(","));
            show("a😄b😄c".split("😄"));
            show("a😄b".split("", 0));
            show("a😄b".split("", 1));
        """)
        self.assertIn("3:<a>|<b>|<c>", out)
        self.assertIn("3:<a>|<é>|<b>", out)

    def test_split_regex_and_empty_matches_parity(self):
        out = self.assert_matches_node(r"""
            const show = arr => console.log(arr.length + ":" + arr.map(s => "<" + s + ">").join("|"));
            show("  a   b\t\nc  ".split(/\s+/));
            show("a\vb\fc\r\nd".split(/\s+/));
            show("".split(/\s+/));
            show("".split(/\s*/));
            show("   ".split(/\s+/));
            show("   ".split(/\s*/));
            show("  a".split(/\s*/));
            show("a  ".split(/\s*/));
            show("a  b".split(/\s*/));
            show("ab".split(/\s*/));
            show("abc".split(/^/));
            show("abc".split(/$/));
            show("".split(/^/));
            show("".split(/$/));
            show("".split(/^$/));
            show("abc".split(/^a/));
            show("abc".split(/c$/));
            show("aaa".split(/a*/));
            show("aba".split(/a*/));
            show("ab".split(/a?/));
            show("abc".split(/a|b/));
            show("abc".split(/(a)/));
            show("ab".split(/b?/));
            show("aab".split(/a?/));
            show("ab".split(/x*/));
            show("a, b , c".split(/\s*,\s*/));
            show("a; b, c".split(/[\s,;]+/));
            show("a-b c".split(/[\s-]+/));
            show("foo---bar-baz".split(/-+/));
            show("a\nb".split(/.*/));
            show("a\nb".split(/[^\n]*/));
            show("  a   b  ".split(/\s+/, 2));
            show("a,b,c".split(/,/, 0));
            show("a,b,c".split(/,/, 2));
            show("a,b,c".split(/,/, -1));
            show("a,b,c".split(/,/, NaN));
            show("a,b,c".split(/,/, 4294967298));
            show("a\\sb".split(/\\s/));
            console.log(/\s+/.test(" \t\v\f\r\n"), /[^\s]+/.test("  \t\n"));
            console.log("a \t\nb".replace(/\s+/, "-"), "a, \tb".replace(/[\s,]+/, ";"));
        """)
        self.assertIn("5:<>|<a>|<b>|<c>|<>", out)
        self.assertIn("true false", out)

    def test_replace_all_parity(self):
        out = self.assert_matches_node(r"""
            console.log("a-b-c".replaceAll("-", "/"));
            console.log("aaa".replaceAll("aa", "b"));
            console.log("hello".replaceAll("x", "y"));
            console.log("".replaceAll("a", "b"));
            console.log("".replaceAll("", "X"));
            console.log("abc".replaceAll("", "-"));
            console.log("aéb".replaceAll("", "-"));
            console.log("aéb".replaceAll("é", "e"));
            console.log("a😄b😄c".replaceAll("😄", "!"));
            console.log("😄".replaceAll("", ""));
            console.log("a$b$c".replaceAll("$", "#"));
            console.log("aaaa".replaceAll("a", ""));
        """)
        self.assertEqual(out.splitlines(), [
            "a/b/c",
            "ba",
            "hello",
            "",
            "X",
            "-a-b-c-",
            "-a-é-b-",
            "aeb",
            "a!b!c",
            "😄",
            "a#b#c",
            "",
        ])

    def test_slice_and_substring_utf16_parity(self):
        self.assert_matches_node(r"""
            for (const pair of [
                ["abc", "abc".slice()],
                ["bc", "abc".slice(1)],
                ["bc", "abc".slice(1, undefined)],
                ["ab", "abc".slice(undefined, 2)],
                ["bc", "abc".slice(-2)],
                ["b", "abc".slice(-2, -1)],
                ["abc", "abc".slice(-100, 100)],
                ["", "abc".slice(2, 1)],
                ["ab", "abc".slice(NaN, 2)],
                ["", "abc".slice(1, NaN)],
                ["abc", "abc".slice(-Infinity, Infinity)],
                ["b", "abc".slice(1.9, 2.9)],
                ["c", "abc".slice(-1.9)],
                ["ab", "abc".slice(-0.9, 2)],
                ["", "abc".slice(0, -0.9)],
                ["é", "aéb".slice(1, 2)],
                ["😄", "a😄b".slice(1, 3)],
                ["😄", "a😄b".slice(-3, -1)],
                ["a", "a😄b".slice(0, 1)],
                ["b", "a😄b".slice(3)],
                ["", "a😄b".slice(1, 1)],
                ["", "a😄b".slice(2, 2)],
                ["", "a😄b".slice(2, 1)],
                ["👨", "👨‍👩‍👧".slice(0, 2)],
                ["\u200D", "👨‍👩‍👧".slice(2, 3)],
                ["👩", "👨‍👩‍👧".slice(3, 5)],
                ["👧", "👨‍👩‍👧".slice(6, 8)],
            ]) {
                console.log(pair[0] === pair[1], "<" + pair[1] + ">");
            }
            for (const pair of [
                ["abc", "abc".substring()],
                ["bc", "abc".substring(1)],
                ["bc", "abc".substring(1, undefined)],
                ["ab", "abc".substring(undefined, 2)],
                ["b", "abc".substring(2, 1)],
                ["ab", "abc".substring(-5, 2)],
                ["ab", "abc".substring(2, -5)],
                ["ab", "abc".substring(NaN, 2)],
                ["ab", "abc".substring(2, NaN)],
                ["bc", "abc".substring(Infinity, 1)],
                ["a", "abc".substring(1.9, 0.9)],
                ["ab", "abc".substring(-0.9, 2)],
                ["é", "aéb".substring(2, 1)],
                ["😄", "a😄b".substring(3, 1)],
                ["", "a😄b".substring(2, 2)],
                ["👩", "👨‍👩‍👧".substring(5, 3)],
            ]) {
                console.log(pair[0] === pair[1], "<" + pair[1] + ">");
            }
        """)

    def test_index_of_at_char_at_repeat_parity(self):
        self.assert_matches_node(r"""
            console.log(
                "banana".indexOf("na"),
                "banana".indexOf("na", 3),
                "banana".indexOf("na", 5),
                "banana".indexOf("x"),
                "banana".indexOf("", -5),
                "banana".indexOf("", 3),
                "banana".indexOf("", 99),
                "banana".indexOf("b", NaN),
                "banana".indexOf("b", -Infinity),
                "banana".indexOf("b", Infinity),
                "banana".indexOf("", Infinity),
                "banana".indexOf("na", undefined),
                "banana".indexOf("na", 2.9),
                "a😄b😄c".indexOf("😄"),
                "a😄b😄c".indexOf("😄", 1),
                "a😄b😄c".indexOf("😄", 2),
                "a😄b😄c".indexOf("b", 1),
                "a😄b😄c".indexOf("c"),
                "a😄b😄c".indexOf("", 2),
                "👨‍👩‍👧".indexOf("\u200D"),
                "👨‍👩‍👧".indexOf("\u200D", 3),
                "👨‍👩‍👧".indexOf("👧"),
                "abc".indexOf("é"),
                Object.is("abc".indexOf("a", -0), 0)
            );
            console.log(
                "<" + "aéb".charAt() + ">",
                "<" + "aéb".charAt(undefined) + ">",
                "<" + "aéb".charAt(1) + ">",
                "<" + "aéb".charAt(1.9) + ">",
                "<" + "aéb".charAt(-0.5) + ">",
                "<" + "aéb".charAt(-1) + ">",
                "<" + "aéb".charAt(3) + ">",
                "<" + "aéb".charAt(NaN) + ">",
                "<" + "aéb".charAt(Infinity) + ">",
                "<" + "aéb".charAt(-Infinity) + ">",
                "<" + "a😄b".charAt(0) + ">",
                "<" + "a😄b".charAt(3) + ">",
                "<" + "a😄b".charAt(4) + ">",
                "<" + "".charAt(0) + ">"
            );
            console.log(
                "aéb".at(),
                "aéb".at(undefined),
                "aéb".at(0),
                "aéb".at(1),
                "aéb".at(-1),
                "aéb".at(-3),
                "aéb".at(-4),
                "aéb".at(3),
                "aéb".at(NaN),
                "aéb".at(-0.9),
                "aéb".at(-1.9),
                "aéb".at(Infinity),
                "aéb".at(-Infinity),
                "a😄b".at(0),
                "a😄b".at(3),
                "a😄b".at(-1),
                "a😄b".at(-4),
                "a😄b".at(-5),
                "".at(0),
                "".at(-1)
            );
            console.log(
                "<" + "ab".repeat() + ">",
                "<" + "ab".repeat(undefined) + ">",
                "<" + "ab".repeat(0) + ">",
                "<" + "ab".repeat(-0) + ">",
                "<" + "ab".repeat(-0.5) + ">",
                "<" + "ab".repeat(NaN) + ">",
                "<" + "ab".repeat(2.9) + ">",
                "<" + "😄".repeat(3) + ">",
                "<" + "".repeat(0) + ">",
                "<" + "".repeat(1000000) + ">",
                "<" + "".repeat(1e300) + ">"
            );
        """)

    def test_isolated_surrogate_boundaries(self):
        for code, expected in (
            ('"a😄b".split("")', ["a", "\ud83d", "\ude04", "b"]),
            ('"a😄b".split("", 2)', ["a", "\ud83d"]),
            ('"😄".replaceAll("", "-")', "-\ud83d-\ude04-"),
            ('"😄".replaceAll("", "$&")', "😄"),
        ):
            with self.subTest(code=code):
                self.assertEqual(json.loads(self.assert_matches_node(f"console.log(JSON.stringify({code}))")),
                                 expected)

    def test_arguments_convert_like_node(self):
        for code, expected in (
            ('"abc".split(1)', ['abc']),
            ('"abc".split(null)', ['abc']),
            ('"abc".split(",", "2")', ['abc']),
            ('"abc".split(",", 1, 2)', ['abc']),
            ('"abc".replaceAll("a", "$&")', 'abc'),
            ('"abc".replaceAll("a", "$$")', '$bc'),
            ('"abc".replaceAll("a")', 'undefinedbc'),
            ('"abc".replaceAll(1, "b")', 'abc'),
            ('"abc".slice("1")', 'bc'),
            ('"abc".slice(0, 1, 2)', 'a'),
            ('"abc".substring("1")', 'bc'),
            ('"abc".substring(0, 1, 2)', 'a'),
            ('"abc".indexOf()', -1),
            ('"abc".indexOf(1)', -1),
            ('"abc".indexOf("a", "1")', -1),
            ('"abc".indexOf("a", 0, 1)', 0),
            ('"abc".at("0")', 'a'),
            ('"abc".at(0, 1)', 'a'),
            ('"abc".charAt("0")', 'a'),
            ('"abc".charAt(0, 1)', 'a'),
            ('"abc".repeat("2")', 'abcabc'),
            ('"abc".repeat(1, 2)', 'abc'),
        ):
            with self.subTest(code=code):
                self.assertEqual(json.loads(self.assert_matches_node(f"console.log(JSON.stringify({code}))")), expected)

    def test_object_separator_and_limit(self):
        self.assertEqual(self.assert_matches_node('console.log(JSON.stringify("abc".split({}, 1)))'),
                         '["abc"]\n')

    def test_unsupported_arguments_and_regexes_fail_closed(self):
        for code in (
            '"abc".split(/a|b)/)',
            '"abc".split(/(a/)',
            '"abc".split(/\\p+/u)',
            '"abc".split(/[\\k]+/u)',
            '"abc".split(/[\\s-a]/u)',
            '"abc".split(/[a-\\s]/u)',
            '"abc".split(/a+/, 0); "é".split(/\\s+/gg, 0)',
            '"a b".split(/[é-à]/i)',
            '"abc".split({[Symbol.split]: 42}, 1)',
            '"abc".replaceAll(/a/, "b")',
            '"abc".slice(0, Symbol())',
            '"abc".repeat(-1)',
            '"abc".repeat(-Infinity)',
            '"abc".repeat(Infinity)',
            '"".repeat(-1)',
            '"".repeat(Infinity)',
        ):
            with self.subTest(code=code):
                self.assert_rejected(code)

    def test_allocation_and_step_limits(self):
        self.assert_rejected('"a".repeat(20000000)', "allocation limit")
        self.assert_rejected('"a".repeat(1e300)', "allocation limit")
        self.assert_rejected('"abcd".repeat(5000000)', "allocation limit")
        self.assert_rejected('"a".repeat(500000).split("")', "allocation limit")
        self.assert_rejected('",".repeat(500000).split(",")', "allocation limit")
        self.assert_rejected(
            'const s = "a".repeat(10000); const r = "b".repeat(5000); s.replaceAll("a", r);',
            "allocation limit",
        )
        self.assert_rejected(
            'const s = "a".repeat(10000); const r = "b".repeat(5000); s.replaceAll("", r);',
            "allocation limit",
        )
        self.assert_rejected(
            'const s = "a ".repeat(20000); for (let i = 0; i < 100; i++) s.split(/\\s+/);',
            "limit exceeded",
        )

    def test_bloodtest_runner_and_error_propagation(self):
        with TemporaryDirectory() as root:
            case = Path(root) / "strings.test.ts"
            case.write_text(r"""
                import { test, expect } from "vitest";
                test("string workflow", () => {
                    const words = "  hello\t world\n  blood  ".trim().split(/\s+/);
                    expect(words).toEqual(["hello", "world", "blood"]);
                    expect("a-b-c".replaceAll("-", "_")).toBe("a_b_c");
                    expect("a😄b".slice(1, 3)).toBe("😄");
                    expect("a😄b".indexOf("b")).toBe(3);
                    expect("aéb".at(-2)).toBe("é");
                    expect("ab".repeat(3)).toBe("ababab");
                });
                test("assertion failure propagates", () => {
                    expect("a,b,c".split(",", 2)).toEqual(["a", "b", "c"]);
                });
                test("surrogate mismatch propagates", () => {
                    expect("a😄b".split("").length).toBe(3);
                });
            """, encoding="utf-8")
            proc = self.cli("bloodtest", "--blood", "--json", case, status=1)
            report = json.loads(proc.stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 1, 2), report)
        self.assertIn("assertion failure propagates", report["errors"][0])
        self.assertIn("surrogate", report["errors"][1])


if __name__ == "__main__":
    unittest.main()
