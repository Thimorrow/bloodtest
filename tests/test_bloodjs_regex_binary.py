"""Check Unicode 17 binary properties in the standalone BloodJS matcher."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class BinaryProperties(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "binary.test.js"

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

    def test_every_boundary(self):
        if not NODE or self.cli(NODE, "-p", "process.versions.unicode").stdout.strip() != "17.0":
            self.skipTest("Unicode 17 Node required for the boundary oracle")
        # Discover transitions independently of the generated Blood tables.
        points = json.loads(self.cli(NODE, "-e", r"""
            const points = new Set([0, 127, 128, 0xd7ff, 0xe000, 0xffff, 0x10000, 0x10ffff]);
            for (const r of [/\p{Extended_Pictographic}/u, /\p{Default_Ignorable_Code_Point}/u]) {
                let prev = false;
                for (let cp = 0; cp <= 0x10ffff; ++cp) {
                    const yes = r.test(String.fromCodePoint(cp));
                    if (yes !== prev) {
                        points.add(cp - 1);
                        points.add(cp);
                    }
                    prev = yes;
                }
            }
            console.log(JSON.stringify([...points].sort((a, b) => a - b)));
        """).stdout)
        samples = [chr(cp) for cp in points]
        self.compare("const samples = " + json.dumps(samples) + r""";
            const patterns = [/\p{Extended_Pictographic}/u, /\P{Extended_Pictographic}/u,
                /\p{Default_Ignorable_Code_Point}/u, /\P{Default_Ignorable_Code_Point}/u];
            console.log(JSON.stringify(patterns.map(r => samples.map(c => r.test(c)))));
        """)

    def test_identifier_properties_and_case_folded_complements(self):
        self.compare(r"""
            const s = "A9_!$\u0301\u0345Ιιι雪𐐀Ⓜⓜ";
            const re = [/[\p{ID_Start}]/u, /\p{IDC}/u, /\P{IDS}/u, /\P{ID_Continue}/iu,
                /\p{IDS}/iu, /\P{IDS}/iu, /\p{ExtPict}/iu, /\P{ExtPict}/iu,
                /[^\p{ID_Start}\p{ID_Continue}]/u];
            console.log(JSON.stringify(re.map(r => [...s].map(c => r.test(c)))));
        """)

    def test_alphabetic_case_emoji_and_ascii_properties(self):
        self.compare(r"""
            const s = "aAzZ09fFgG_#*\u00df\u017f\u212a\u03a3\u03c3\u03c2\u0399\u03b9\u0345\u24c2\u24dc😀👍🏽👩\u200d💻雪";
            const re = [
                /\p{Alphabetic}/u, /\p{Alpha}/u, /\P{Alpha}/u, /[\p{Alpha}\p{N}_]/u,
                /\p{Uppercase}/u, /\p{Upper}/iu, /\P{Uppercase}/u, /\P{Upper}/iu,
                /\p{Lowercase}/u, /\p{Lower}/iu, /\P{Lowercase}/u, /\P{Lower}/iu,
                /\p{Emoji}/u, /\p{Emoji}/iu, /\P{Emoji}/iu,
                /\p{Emoji_Presentation}/u, /\p{EPres}/u,
                /\p{Emoji_Modifier}/u, /\p{EMod}/u,
                /\p{Emoji_Modifier_Base}/u, /\p{EBase}/u,
                /\p{Emoji_Component}/u, /\p{EComp}/u,
                /\p{ASCII}/u, /\p{ASCII}/iu, /\P{ASCII}/u, /\P{ASCII}/iu,
                /\p{ASCII_Hex_Digit}/u, /\p{AHex}/u, /\P{AHex}/u,
                /\p{Any}/u, /\P{Any}/u,
                /[\p{Alpha}\p{Emoji_Presentation}]/u,
            ];
            console.log(JSON.stringify(re.map(r => [...s].map(c => r.test(c)))));
        """)

    def test_classes_aliases_complements_and_cursors(self):
        self.compare(r"""
            const s = "A©\u0301☀️👩\u200d💻\ufeff\u{e0100}🇧🇷\nZ";
            const r = new RegExp("\\p{Extended_Pictographic}", "gu");
            const sticky = /\p{DI}/uy;
            sticky.lastIndex = 7;
            console.log(JSON.stringify([
                s.match(/[\p{ExtPict}\p{DI}]/gu), s.match(/[^\P{ExtPict}]/gu),
                s.match(/[\P{DI}\p{Mark}]/gu), s.match(/[\p{DI}\P{DI}]/gu),
                s.match(/[^\p{Extended_Pictographic}\p{Default_Ignorable_Code_Point}]/gu),
                s.replace(/\p{Default_Ignorable_Code_Point}+/gu, ""),
                s.replace(/[\P{Extended_Pictographic}]/giu, ""),
                s.split(/\p{DI}/u), [...s.matchAll(r)].map(m => [m[0], m.index]),
                sticky.test(s), sticky.lastIndex, sticky.test(s), sticky.lastIndex,
                /^(\p{ExtPict})\1$/u.test("😀😀"), /^(\p{ExtPict})\1$/u.test("😀😄")
            ]));
        """)

    def test_invalid_names_ranges_and_budgets(self):
        self.compare(r"""
            const legacy = /\p{Extended_Pictographic}/;
            console.log(JSON.stringify([legacy.test("p{Extended_Pictographic}"),
                legacy.test("🐘"), /\p{Extended_Pictographic}/u.test("🐘")]));
        """)
        for expr in (r"/\p{extended_pictographic}/u", r"/\P{default_ignorable_code_point}/u",
                     r"/\p{Extended Pictographic}/u", r"/\p{DI=Yes}/u", r"/[\p{DI}-z]/u",
                     r"/[a-\P{ExtPict}]/u", r'new RegExp("\\p{ExtPict", "u")'):
            with self.subTest(expr=expr):
                self.assertRegex(self.cli("bloodjs", "-p", expr, status=1).stderr.lower(),
                                 "regular expression|unicode property")
        for expr in (r'"x".repeat(300000).match(/\P{DI}/gu)',
                     r'/^(\p{Extended_Pictographic}+)\1b$/u.test("😃".repeat(6000))'):
            with self.subTest(expr=expr):
                code = "try { const result = " + expr + "; } catch (e) {}"
                self.assertIn("limit exceeded", self.cli("bloodrun", "-e", code, status=1).stderr)

    def test_failure_then_repair(self):
        source = r"""
            import {test, expect} from "vitest";
            test("pictograph", () => expect("INPUT").toMatch(/^\p{Extended_Pictographic}$/u));
            test("ignore", () => expect("a\u200db".replace(/\p{Default_Ignorable_Code_Point}/gu, "")).toBe("ab"));
        """
        for value, failed in (("😀", 0), ("A", 1), ("😀", 0)):
            self.entry.write_text(source.replace("INPUT", value), encoding="utf-8")
            result = self.cli("bloodjs", "--test", "--json", self.entry, status=failed)
            report = json.loads(result.stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2 - failed, failed, 0))
            if failed:
                self.assertIn("pictograph", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
