"""Leading-zero legacy RegExp escapes in the two BloodJS matching paths."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
BINARIES = (ROOT / "bloodjs", ROOT / "bloodrun")


class LeadingZeroEscapes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "case.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.entry.write_text(source)
        for binary in (*BINARIES, NODE):
            if binary:
                with self.subTest(binary=binary):
                    self.assertEqual(json.loads(self.cli(binary, self.entry).stdout), expected)

    def test_octal_digits_and_termination(self):
        # A fourth digit is always separate, even if it is itself octal.
        subject = "".join(map(chr, range(64)))
        cases = []
        expected = []
        for i in range(100):
            digits = f"0{i:02d}7"
            stop = next((j for j in (1, 2) if digits[j] in "89"), 3)
            text = chr(int(digits[:stop], 8)) + digits[stop:]
            source = "\\" + digits
            cases.append([source, text])
            expected.append([True, False, "".join(c for c in subject if c in text)])
        self.compare(
            f"const cases={json.dumps(cases)}, subject={json.dumps(subject)};" + r"""
            console.log(JSON.stringify(cases.map(([source,text])=>{
                const r=new RegExp("^"+source+"$");
                const members=subject.match(new RegExp("["+source+"]","g"));
                return [r.test(text),r.test(text+"7"),members.join("")];
            })));
            """, expected,
        )

    def test_literals_source_nul_and_quantifiers(self):
        self.compare(r"""
            const raw = new RegExp("\x0007","u");
            const octal = /\007/;
            console.log(JSON.stringify([
                /\0/u.test("\x00"), /[\0]/u.test("\x00"), /\00/.test("\x00"),
                raw.source, raw.test("\x0007"), raw.test("\x07"),
                octal.source, new RegExp(octal).source, octal.test("\x07"),
                /^\\007$/.test("\\007"), /^\077+$/.test("???"),
                /^\0777+$/.test("?777"), /^\08+$/.test("\x0088"),
                /^\098$/.test("\x0098"), /^\078$/.test("\x078"), /^\0000$/.test("\x000"),
                /^\07$/.test("7"), /^\010$/.test("\b")
            ]));
        """, [True, True, True, "\x0007", True, False, r"\007", r"\007", True,
              True, True, True, True, True, True, True, False, True])

    def test_class_ranges_captures_and_cursors(self):
        self.compare(r"""
            const r = /(\011|\012)(\077{1,2})/g;
            const input = "😀\t??a\n?";
            const first = r.exec(input);
            const end = r.lastIndex;
            const second = r.exec(input);
            console.log(JSON.stringify([
                first.index,first[1],first[2],end,second.index,second[2],r.lastIndex,
                input.replace(r,"<$2>"),"x\t\ny".split(/[\011-\015]+/),
                "A\x00\b \x1fB".replace(/[^\000-\037]/g,"."),
                /^(?:\040\041){2}$/.test(" ! !"), /[\08]/.test("8"),
                "a?7!".match(/[\0777]/g)
            ]));
        """, [2, "\t", "??", 5, 6, "?", 8, "😀<??>a<?>", ["x", "y"],
              ".\x00\b.\x1f.", True, True, ["?", "7"]])

    def test_unicode_rejects_all_decimal_followers(self):
        for digit in "0123456789":
            for body in (rf"\0{digit}", rf"[\0{digit}]"):
                with self.subTest(body=body):
                    self.entry.write_text(f'console.log("started");\nconst r=/{body}/u;')
                    for binary in BINARIES:
                        result = self.cli(binary, self.entry, status=1)
                        self.assertEqual(result.stdout, "")
                        self.assertIn(r"escape '\0'", result.stderr)
                    if NODE:
                        self.assertIn("SyntaxError", self.cli(NODE, self.entry, status=1).stderr)
        self.entry.write_text(r'new RegExp("([\\077])","u");')
        self.cli(ROOT / "bloodjs", "--check", self.entry)
        for binary in BINARIES:
            self.assertIn(r"escape '\0'", self.cli(binary, self.entry, status=1).stderr)

    def test_unrelated_numeric_escapes_and_limits(self):
        # A capture reference must never turn into an octal literal.
        self.compare(r"""
            console.log(JSON.stringify([/(a)\1/.test("aa"), /(a)\1/.test("a\x01")]));
        """, [True, False])
        for expr, diagnostic in (
            (r'/(a)\2/u.test("aa")', "invalid capture reference"),
            (r'/[\1]/u', r"escape '\1'"),
            (r'"\07"', "numeric escape"),
            (r'/[\077-\000]/', "Reversed regular expression range"),
            (r'new RegExp("\\007".repeat(1024)+"a")', "too long"),
            (r'new RegExp("\\007".repeat(600)).test("a".repeat(30000))', "work limit"),
            (r'new RegExp("(\\007{1000}){1000}")', "instruction limit"),
        ):
            self.entry.write_text('try { const result = ' + expr + '; } catch(e) { console.log("hidden"); }')
            for binary in BINARIES:
                with self.subTest(expr=expr, binary=binary):
                    result = self.cli(binary, self.entry, status=1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(diagnostic, result.stderr)
        self.compare(r"""
            const r=new RegExp("\\007".repeat(1024));
            console.log(JSON.stringify([r.source.length,r.test("\x07".repeat(1024))]));
        """, [4096, True])

    def test_failure_and_repair(self):
        entry = self.root / "fields.test.js"
        source = r"""
            import {test, expect} from "vitest";
            test("fields",()=>expect("a\tb\nc".split(/[\011\012]/)).toEqual(["a","b","c"]));
            test("separator",()=>expect(new RegExp("^\\037$").test("\x1f")).toBe(true));
        """
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            for broken in (False, True, False):
                with self.subTest(binary=binary, broken=broken):
                    entry.write_text(source.replace(r"\037", r"\036") if broken else source)
                    proc = self.cli(ROOT / binary, mode, "--json", entry, status=int(broken))
                    report = json.loads(proc.stdout)
                    self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                     ["bloodjs", 1, 2 - int(broken), int(broken), 0], report)
                    if broken:
                        self.assertIn("separator", report["errors"][0])
