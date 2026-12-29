"""Standalone RegExp backreferences, with Node as an independent oracle."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Backreferences(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "case.test.js"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.entry.parent,
                              env={**os.environ, "PATH": ""}, timeout=12,
                              text=True, capture_output=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, body):
        if not NODE:
            self.skipTest("Node required for differential checks")
        self.entry.write_text(r"""
            function hit(r, s) {
                const m = r.exec(s);
                return m === null ? null : [[...m], m.index, m.groups];
            }
            function run() {
        """ + body + "\n}\nconsole.log(JSON.stringify(run()));\n")
        expected = self.cli(NODE, self.entry).stdout
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool, self.entry).stdout, expected)

    def test_choices_repetition_and_unset_groups(self):
        self.compare(r"""
            const inputs = ["", "a", "b", "aa", "ab", "aba", "abb", "abab", "aaaa", "baabb"];
            const patterns = [/^(a|ab)\1$/, /^(.+?)\1+$/, /^(a)?b\1$/, /^(\1a)$/,
                /^\1(a)$/, /^(a|(b))+\2$/, /^((a)?b){2}\2$/, /^(a*)\1*$/,
                /^(a)?\1{2,4}?b$/, /^(?<x>a)|b\k<x>$/, /^\k<x>(?<x>a)$/,
                /^(?<x>a)?b\k<x>$/, /^(?:(a)\1|b)+$/, /^(a)(b)\2\1$/];
            return patterns.map(r => inputs.map(s => [r.test(s), hit(r, s)]));
        """)

    def test_lookaround_and_capture_dependent_retries(self):
        self.compare(r"""
            // Reach the fork at b? twice with different registers after 128 retries.
            const retry = /^(?:a{0,150}z|a{149}(?:(a)|a)b?\1)$/;
            return [hit(retry, "a".repeat(150)), hit(/(?=(a+))a*b\1/, "baabac"),
                hit(/(?!(a))b\1/, "b"), hit(/(?<=\1(ab))x/, "ababx"),
                hit(/(?<=\1(ab))x/, "zzabx"), hit(/(?<=(ab)\1)x/, "abx"),
                hit(/(?<=(?<x>ab))\k<x>/, "abab"), hit(/(?<=\k<x>(?<x>ab))x/, "ababx")];
        """)

    def test_units_case_and_escapes(self):
        self.compare(r"""
            const pairs = ["aA", "aa", "éé", "éê", "Éé", "ßẞ", "Σς", "ſs", "Kk",
                "ıi", "İi", "😀😀", "😀😄", "\u3000 ", "ᾀᾈ", "𐐀𐐨", "ﬅﬆ", "ΐΐ", "ΰΰ"];
            const last = new RegExp("^" + "()".repeat(127) + "(x)\\128$", "u");
            return [pairs.map(s => [/^(.)\1$/.test(s), /^(.)\1$/i.test(s),
                /^(.)\1$/iu.test(s), /^(..)\1$/.test(s), hit(/^(.)\1$/u, s)]),
                /^(a)\\1$/.test("a\\1"), /^\\1$/.test("\\1"), /^(a)\0\1$/.test("a\0a"),
                /^(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)\10\1$/.test("abcdefghijja"),
                last.test("xx"), last.test("xy")];
        """)

    def test_cursors_and_string_methods(self):
        self.compare(r"""
            const s = "😄aa-Bb-cc";
            const r = new RegExp("(?<letter>[a-z])\\k<letter>", "igu");
            const sticky = /(.)\1/uy;
            sticky.lastIndex = 2;
            return [hit(r, s), r.lastIndex, r.test(s), r.lastIndex, hit(r, s), r.lastIndex,
                r.test(s), r.lastIndex, sticky.test(s), sticky.lastIndex, sticky.test(s),
                sticky.lastIndex, s.search(r), s.match(r), s.split(/([a-z])\1/gi),
                s.replace(r, "<$<letter>>"), s.replace(/([a-z])\1/gi, (m, c) => c),
                [...s.matchAll(r)].map(m => [m[0], m[1], m.index, m.groups.letter])];
        """)

    def test_reject_invalid_references(self):
        for pattern in (r"\1", r"(a)\2", r"(a)\10", r"(a)\9999999999999999999999",
                        r"(a)\2{0}", r"(a)[\1]", r"(?<x>a)\k<y>", r"(?<x>a)\k<>",
                        r"(?<x>a)\k<x", r"(?<x>a)(?<x>b)\k<x>"):
            with self.subTest(pattern=pattern):
                self.entry.write_text(f'console.log("wrong"); const r = /{pattern}/u;')
                self.assertEqual(self.cli("bloodjs", "--check", self.entry, status=1).stdout, "")
                code = f'new RegExp({json.dumps(pattern)}, "u")'
                self.assertIn("regular expression", self.cli("bloodjs", "-p", code, status=1).stderr.lower())
        for expr in (r"/(?<x>a)\k/", r"/(a)\01/u", r"/(?<x>a)[\k]/"):
            self.assertIn("regular expression", self.cli("bloodjs", "-p", expr, status=1).stderr.lower())

    def test_legacy_decimal_fallback_and_forward_references(self):
        self.compare(r"""
            return [
                hit(/^(a)\2$/, "a\x02"), hit(/^(a)[\1]$/, "a\x01"),
                hit(/^\2(a)(b)$/, "ab"), hit(/^\1(?<x>a)$/, "a"),
                hit(/^\1(?:a)(?=b)b[(]\($/, "\x01ab(("),
                hit(/^(a)\10$/, "a\b"), hit(/^(a)\18+$/, "a\x01888"),
                hit(/^\377\400\777$/, "\xff 0?7"), hit(/^[\1-\7\8\9]+$/, "\x0189"),
                hit(new RegExp("^(a)\\9999999999999999999999$"), "a" + "9".repeat(22)),
                hit(/^\k\a\é\x4\u12$/, "kaéx4u12"), hit(/^\u{2}$/, "uu"),
            ];
        """)

    def test_leading_zero_is_octal_without_unicode_flag(self):
        self.compare(r"""
            return ["a\x01", "aa", "a\x001"].map(s => hit(/^(a)\01$/, s));
        """)

    def test_budget_includes_comparison_and_retries(self):
        for expr in (r'/^(a+)\1b$/.test("a".repeat(6000))',
                     r'/^(a|aa)+\1b$/.test("a".repeat(35))'):
            with self.subTest(expr=expr):
                code = "try { const result = " + expr + "; } catch (e) {}"
                self.assertIn("execution limit exceeded", self.cli("bloodrun", "-e", code, status=1).stderr)

    def test_assertion_failure_then_repair(self):
        source = r"""
            import {test, expect} from "vitest";
            test("pair", () => expect("INPUT").toMatch(/^(\w+):\1$/));
            test("different", () => expect("ab:cd").not.toMatch(/^(?<w>\w+):\k<w>$/));
        """
        for value, failed in (("ab:ab", 0), ("ab:cd", 1), ("ab:ab", 0)):
            self.entry.write_text(source.replace("INPUT", value))
            report = json.loads(self.cli("bloodjs", "--test", "--json", self.entry, status=failed).stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2 - failed, failed, 0))
            if failed:
                self.assertIn("pair", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
