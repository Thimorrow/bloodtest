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

    def test_isolated_surrogates_are_rejected(self):
        for code in (
            '"a😄b".charAt(1)',
            '"a😄b".charAt(2)',
            '"a😄b".at(1)',
            '"a😄b".at(2)',
            '"a😄b".at(-2)',
            '"a😄b".at(-3)',
            '"a😄b".slice(0, 2)',
            '"a😄b".slice(1, 2)',
            '"a😄b".slice(2, 4)',
            '"a😄b".substring(2, 0)',
            '"a😄b".substring(2, 1)',
            '"a😄b".split("")',
            '"a😄b".split("", 2)',
            '"😄".replaceAll("", "-")',
            '"👨‍👩‍👧".at(0)',
            '"👨‍👩‍👧".slice(0, 1)',
        ):
            with self.subTest(code=code):
                self.assert_rejected(code, "surrogate")

    def test_unsupported_arguments_and_regexes_fail_closed(self):
        for code in (
            '"abc".split(/a|b/)',
            '"abc".split(/(a)/)',
            '"abc".split(/\\d+/)',
            '"abc".split(/[\\w]+/)',
            '"abc".split(/[\\s-a]/)',
            '"abc".split(/[a-\\s]/)',
            '"abc".split(/a+/, 0); "é".split(/\\s+/, 0)',
            '"a b".split(/é/)',
            '"abc".split(1)',
            '"abc".split(null)',
            '"abc".split({}, 1)',
            '"abc".split(",", "2")',
            '"abc".split(",", 1, 2)',
            '"abc".replaceAll(/a/, "b")',
            '"abc".replaceAll("a", x => x)',
            '"abc".replaceAll("a", "$&")',
            '"abc".replaceAll("a", "$$")',
            '"abc".replaceAll("a")',
            '"abc".replaceAll(1, "b")',
            '"abc".slice("1")',
            '"abc".slice(0, {})',
            '"abc".slice(0, 1, 2)',
            '"abc".substring("1")',
            '"abc".substring(0, 1, 2)',
            '"abc".indexOf()',
            '"abc".indexOf(1)',
            '"abc".indexOf("a", "1")',
            '"abc".indexOf("a", 0, 1)',
            '"abc".at("0")',
            '"abc".at(0, 1)',
            '"abc".charAt("0")',
            '"abc".charAt(0, 1)',
            '"abc".repeat(-1)',
            '"abc".repeat(-Infinity)',
            '"abc".repeat(Infinity)',
            '"".repeat(-1)',
            '"".repeat(Infinity)',
            '"abc".repeat("2")',
            '"abc".repeat(1, 2)',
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
                test("surrogate rejection cannot be swallowed by catch", () => {
                    try { "a😄b".at(1); } catch { }
                });
            """, encoding="utf-8")
            proc = self.cli("bloodtest", "--blood", "--json", case, status=1)
            report = json.loads(proc.stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 1, 2), report)
        self.assertIn("assertion failure propagates", report["errors"][0])
        self.assertIn("surrogate", report["errors"][1])


if __name__ == "__main__":
    unittest.main()
