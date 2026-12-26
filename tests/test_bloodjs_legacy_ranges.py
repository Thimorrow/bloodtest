"""Annex B character class ranges in the standalone BloodJS interpreter."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class LegacyRanges(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.entry = self.root / "case.mjs"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run(
            [ROOT / tool, *args], cwd=self.root, text=True, capture_output=True,
            env={"PATH": "", "HOME": str(self.root)}, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.entry.write_text(source)
        for tool in ("bloodjs", "bloodrun", NODE):
            if tool:
                with self.subTest(tool=tool):
                    self.assertEqual(json.loads(self.cli(tool, self.entry).stdout), expected)

    def test_both_endpoints_and_negations(self):
        subject = "aZ09-_. \t\u00a0\u2028é"
        sets = {"d": "09", "s": " \t\u00a0\u2028", "w": "aZ09_"}
        members = {**sets, **{k.upper(): set(subject) - set(v) for k, v in sets.items()}}
        cases = []
        expected = []
        for escape, chars in members.items():
            for left, right, other in (
                ("\\" + escape, "a", "a"), ("a", "\\" + escape, "a"),
                ("\\" + escape, r"\s", sets["s"]),
            ):
                union = set(chars) | set(other) | {"-"}
                for negate in ("", "^"):
                    cases.append(f"[{negate}{left}-{right}]")
                    expected.append("".join(c for c in subject if (c in union) != bool(negate)))
        self.compare(
            f"const text = {json.dumps(subject)}; const patterns = {json.dumps(cases)};" + r"""
            console.log(JSON.stringify(patterns.map(s => (text.match(new RegExp(s, "g")) || []).join(""))));
            """, expected,
        )

    def test_hyphen_edges_and_range_consumption(self):
        self.compare(r"""
            const input = "-!09AZ_abcxyz";
            const patterns = [/[\d-a-z]/g, /[a-\d-z]/g, /[\d--a]/g, /[--\d]/g,
                /[-\d]/gu, /[\d-]/gu, /[\d\-a]/gu, /[\d\x2da]/gu,
                /[\d-a-c-e]/g, /[\d-a--b]/g, /[\d-aA-Z]/g, /[a-\d]/ig,
                /[\x61-\d]/g, /[\d-\u0061]/g, /[\d-\]]/g, /[a-z-]/g, /[\w-z]/g];
            console.log(JSON.stringify(patterns.map(r => input.match(r).join(""))));
        """, [
            "-09az", "-09az", "-09a", "-09", "-09", "-09", "-09a", "-09a",
            "-09ac", "-09AZ_ab", "-09AZa", "-09Aa", "-09a", "-09a", "-09", "-abcxyz", "-09AZ_abcxyz",
        ])

    def test_captures_split_replace_and_cursors(self):
        self.compare(r"""
            const input = "ref=a-29; other=7";
            const r = /([a-\d]+)(?=;|$)/g;
            const first = r.exec(input);
            const end = r.lastIndex;
            const second = r.exec(input);
            console.log(JSON.stringify([
                first[1], first.index, end, second[1], second.index, r.lastIndex,
                input.replace(r, "<$1>"), "abc".split(/[\s-a]/), "abc".split(/[a-\s]/),
                "A -_b".replace(/[\s-_]+/g, "."), "5é-ß".match(/[é-\d]+/g),
                "5é-ß".match(/[\d-ß]+/g), "ab-23".match(/(?:[a-\d]){2,3}/g)
            ]));
        """, ["a-29", 4, 8, "7", 16, 17, "ref=<a-29>; other=<7>", ["", "bc"],
              ["", "bc"], "A.b", ["5é-"], ["5", "-ß"], ["-23"]])

    def test_unicode_and_reversed_ranges_fail_before_literal_execution(self):
        for body, flags in (
            (r"[a-\d]", "u"), (r"[\s-_]", "u"), (r"[\W-\D]", "u"),
            (r"[\w-z]", "u"), (r"[\s-a]", "u"), (r"[a-\s]", "u"),
            (r"[\p{M}-a]", "u"), (r"[a-\P{Mark}]", "u"), (r"([a-\w])+", "iu"),
            ("[z-a]", ""), (r"[a--\d]", ""), (r"[\s-az-a]", ""),
            (r"[a-\d-z-a]", ""), (r"[\d--!z-a]", ""), (r"[\d-\x41z-\x61]", ""),
        ):
            with self.subTest(body=body, flags=flags):
                self.entry.write_text(f'console.log("started");\nconst r = /{body}/{flags};')
                for tool in ("bloodjs", "bloodrun"):
                    result = self.cli(tool, self.entry, status=1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("regular expression range", result.stderr)
                if NODE:
                    result = self.cli(NODE, self.entry, status=1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("SyntaxError: Invalid regular expression", result.stderr)
                error = self.cli("bloodjs", "--check", self.entry, status=1).stderr
                self.assertIn(":2:", error)
                self.entry.write_text(f'console.log("started");\nnew RegExp({json.dumps(body)}, "{flags}");')
                # Constructors pass syntax checking and fail when invoked.
                self.cli("bloodjs", "--check", self.entry)
                for tool in ("bloodjs", "bloodrun"):
                    result = self.cli(tool, self.entry, status=1)
                    self.assertIn("line 2:", result.stderr)
                    self.assertIn("regular expression range", result.stderr)
                if NODE:
                    result = self.cli(NODE, self.entry, status=1)
                    self.assertEqual(result.stdout, "started\n")
                    self.assertIn("SyntaxError: Invalid regular expression", result.stderr)

    def test_resource_limits_still_apply(self):
        self.compare(r"""
            const re = /[a-\dĀĂĄĆĈĊČĎĐ]/;
            console.log(JSON.stringify(["Đ","đ","-", "4"].map(ch => re.test(ch))));
        """, [True, False, True, True])
        for expression, error in (
            (r'new RegExp("[" + "a-\\d".repeat(1024) + "]")', "too long"),
            (r'new RegExp("[a-\\d]".repeat(600)).test("a".repeat(30000))', "work limit"),
            (r'new RegExp("([a-\\d]{1000}){1000}")', "instruction limit"),
            (r'new RegExp("[a-\\dĀĂĄĆĈĊČĎĐ]{4097}")', "limit"),
        ):
            with self.subTest(expression=expression):
                self.entry.write_text('try { ' + expression + '; } catch (e) { console.log("hidden"); }')
                for tool in ("bloodjs", "bloodrun"):
                    proc = self.cli(tool, self.entry, status=1)
                    self.assertIn(error, proc.stderr)
                    self.assertEqual(proc.stdout, "")
        self.compare(r"""
            const re = new RegExp("[" + "a-\\d".repeat(1023) + "bc]");
            console.log(JSON.stringify([re.test("-"), re.test("0"), re.test("c"), re.test("x")]));
        """, [True, True, True, False])

    def test_validation_and_assertion_failure_then_repair(self):
        case = self.root / "fields.test.js"
        source = r"""
            import {test, expect} from "vitest";
            test("reference", () => expect(/^[a-\d]+$/.test("a-20")).toBe(true));
            test("normalize", () => {
                const separators = new RegExp("[\\s-_]+", "g");
                expect("tax -_ code".replace(separators, ".")).toBe("tax.code");
            });
        """
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            for replacement, passed, diagnostic in (
                (source, 2, ""),
                (source.replace("$/.test", "$/u.test"), 0, "range"),
                (source, 2, ""),
                (source.replace('"g"', '"gu"'), 1, "range"),
                (source, 2, ""),
                (source.replace("tax.code", "tax_code"), 1, "tax_code"),
                (source, 2, ""),
            ):
                with self.subTest(binary=binary, passed=passed, error=diagnostic):
                    case.write_text(replacement)
                    proc = self.cli(binary, mode, "--json", case, status=int(bool(diagnostic)))
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, passed, int(bool(diagnostic)), 0], report,
                    )
                    self.assertEqual(len(report["errors"]), int(bool(diagnostic)), report)
                    if diagnostic:
                        self.assertIn(diagnostic, report["errors"][0])


if __name__ == "__main__":
    unittest.main()
