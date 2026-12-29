"""Verify String.prototype.toLocaleLowerCase, toLocaleUpperCase, and replaceAll callbacks."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class LocaleCaseAndReplaceAll(unittest.TestCase):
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

    def compare(self, source):
        if not NODE:
            self.skipTest("Node required for differential checks")
        self.entry.write_text(source, encoding="utf-8")
        expected = json.loads(self.cli(NODE, self.entry).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool, self.entry).stdout), expected)

    def test_contextual_casing_across_combining_marks(self):
        self.compare(r"""
            const out = [];
            for (const language of ["lt", "lt-LT", "az", "tr-TR", "en"]) {
                for (const text of [
                    "I\u0323\u0307", "I\u0300\u0307", "I\u0323a\u0307",
                    "I\u0307\u0307", "\u0130", "ÌÍĨ", "Į\u0300J\u0323\u0300",
                    "j\u0323\u0307", "\u012F\u0307", "i\u0300\u0307",
                    "i\u{1D185}\u0307", "\u{1D422}\u0307", "I\u0323\u0307Σ",
                ]) {
                    out.push([text.toLocaleLowerCase(language), text.toLocaleUpperCase(language)]);
                }
            }
            console.log(JSON.stringify(out));
        """)

    def test_locale_case_conversions(self):
        self.compare(r"""
            console.log(JSON.stringify([
                "Hello World".toLocaleLowerCase(),
                "Hello World".toLocaleUpperCase(),
                "Hello World".toLocaleLowerCase(undefined),
                "Hello World".toLocaleUpperCase("en-US"),
                "istanbul".toLocaleUpperCase("tr-TR"),
                "istanbul".toLocaleUpperCase(["tr", "TR", "tr-TR"]),
                "ISTANBUL".toLocaleLowerCase("tr-TR"),
                "İSTANBUL".toLocaleLowerCase("tr"),
                "I\u0307STANBUL".toLocaleLowerCase("az-AZ"),
                "i".toLocaleUpperCase("az"),
                "FOÈ-BAR".toLocaleLowerCase("en-GB"),
                "foè-bar".toLocaleUpperCase(["en-EN", "en-GB"]),
            ]));
        """)

    def test_locale_case_errors_are_catchable(self):
        self.compare(r"""
            const results = [];
            for (const arg of ["", "123", "a_b", ["", "tr"], [123], null, 42]) {
                try {
                    "abc".toLocaleLowerCase(arg);
                    results.push("ok");
                } catch (err) {
                    results.push(err.name);
                }
            }
            console.log(JSON.stringify(results));
        """)
        # ECMA-402 CanonicalizeLocaleList validates every entry in the locale list.
        self.entry.write_text(r"""
            const results = [];
            for (const arg of [["en", "bad_"], ["en", 123], ["tr", "en", "123"]]) {
                try {
                    "abc".toLocaleLowerCase(arg);
                    results.push("ok");
                } catch (err) {
                    results.push(err.name);
                }
            }
            console.log(JSON.stringify(results));
        """)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool, self.entry).stdout), ["RangeError", "TypeError", "RangeError"])

    def test_replace_all_callbacks(self):
        self.compare(r"""
            const log = [];
            const r1 = "foo-bar_baz".replaceAll(/[-_]([a-z])/gu, (m, ch, offset, str) => {
                log.push([m, ch, offset, str]);
                return ch.toUpperCase();
            });
            const r2 = "a-b-a".replaceAll("a", (m, offset, str) => `${m}@${offset}/${str.length}`);
            const r3 = "ab".replaceAll("", (m, offset) => `[${offset}]`);
            const astralOffsets = [];
            const r4 = "😀".replaceAll("", (m, offset) => { astralOffsets.push(offset); return ""; });
            const r5 = "😀".replaceAll("", (m, offset) => offset === 1 ? "-" : "");
            const r5Codes = [r5.charCodeAt(0), r5.charCodeAt(1), r5.charCodeAt(2)];
            let nonGlobalErr = "";
            try {
                "abc".replaceAll(/a/u, () => "x");
            } catch (err) {
                nonGlobalErr = err.name;
            }
            console.log(JSON.stringify({ r1, r2, r3, r4, astralOffsets, r5Len: r5.length, r5Codes, log, nonGlobalErr }));
        """)


if __name__ == "__main__":
    unittest.main()
