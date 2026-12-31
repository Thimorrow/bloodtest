"""Offline String.prototype.normalize controls for the standalone interpreter."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
FORMS = ("NFC", "NFD", "NFKC", "NFKD")


class Normalize(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "normalize.test.mjs"

    def run_cli(self, binary, *flags, status=0):
        proc = subprocess.run(
            [binary, *flags, self.entry.name], cwd=self.root, timeout=20,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, status, proc.stderr[:1000] + proc.stdout[:1000])
        return proc.stdout

    def compare(self, code):
        self.entry.write_text(code, encoding="utf-8")
        expected = self.run_cli(NODE)
        self.assertTrue(expected)
        self.assertEqual(self.run_cli(ROOT / "bloodjs"), expected)
        return expected

    def check_suite(self, code, error="", *, large=False, node=True):
        self.entry.write_text('import test from "node:test";\nimport assert from "node:assert/strict";\n'
                              + code, encoding="utf-8")
        failed = int(bool(error))
        if node:
            output = self.run_cli(NODE, "--test", status=failed)
            if error:
                self.assertIn(error, output)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary, error=error, large=large):
                flags = ["--json", "--large"] if large else ["--json"]
                report = json.loads(self.run_cli(ROOT / binary, mode, *flags, status=failed))
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 1 - failed, failed, 0], report)
                if error:
                    self.assertIn(error, report["errors"][0])

    def test_composition_ordering_exclusions_and_compatibility(self):
        samples = [
            "", "ASCII\0text", "café", "cafe\u0301", "\u212b", "\u01fa", "A\u030a\u0301",
            "\u0301\u0323a\u0315\u0300", "A\u0305\u030a", "A\u0327\u030a", "a\u0301\u0300",
            "\u0344", "\u0958", "\u09cb", "\u0f73", "\u1f82", "\u0385", "\u1e9b\u0323",
            "①ﬃⅧ㍿ＡＢＣ½\u00a0", "𝔸𝕓𝟙", "ｶﾞ", "が", "각", "각", "각",
            "ᄀ\u0301ᅡ", "\ufdfa", "𝅗𝅥", "👩🏽‍💻", "\U0002fa1d", "\ue000",
            "\U000105c9", "\U00016121", "\U00016d68", "\U0001ccd6",  # Unicode 16
        ]
        output = self.compare(f"""
            const forms = {json.dumps(FORMS)};
            for (const text of {json.dumps(samples)}) {{
                const out = [];
                for (const form of forms) {{
                    const value = text.normalize(form);
                    if (value !== value.normalize(form)) throw new Error("not idempotent");
                    out.push(value);
                }}
                console.log(JSON.stringify(out));
            }}
        """)
        rows = [json.loads(row) for row in output.splitlines()]
        self.assertEqual(len(rows), len(samples))
        self.assertEqual(rows[3], ["café", "cafe\u0301", "café", "cafe\u0301"])
        self.assertEqual(rows[-1], ["\U0001ccd6", "\U0001ccd6", "A", "A"])

    def test_every_hangul_syllable(self):
        syllables = "".join(map(chr, range(0xAC00, 0xD7A4)))
        output = self.compare(f"""
            const text = {json.dumps(syllables)};
            const jamo = text.normalize("NFD");
            console.log(jamo);
            console.log(jamo.normalize("NFC") === text, jamo.normalize("NFKC") === text);
        """)
        self.assertTrue(output.endswith("true true\n"))

    def test_form_coercion_default_and_errors(self):
        output = self.compare(r"""
            const normalize = String.prototype.normalize;
            const text = "e\u0301ﬃ";
            console.log(normalize.name, normalize.length, normalize === text.normalize);
            console.log(text.normalize(), text.normalize(undefined), text["normalize"]("NFC", 42));
            const calls = [];
            const obj = {toString() { calls.push("receiver"); return text; }};
            const form = {toString() { calls.push("form"); return "NFKC"; }};
            console.log(normalize.call(obj, form), calls.join(","), normalize.call(42));
            for (const f of ["", "nfc", "NFC ", "NFK", null, true, 4, {}, ["NFD"], Symbol()]) {
                try { console.log(text.normalize(f)); }
                catch (e) { console.log(e.name, e.message); }
            }
            try { normalize.call(null); } catch (e) { console.log(e.name, e.message); }
            try { normalize(); } catch (e) { console.log(e.name, e.message); }
            try { "".normalize({toString() { throw new Error("conversion"); }}); }
            catch (e) { console.log(e.message); }
        """)
        self.assertEqual(output.count("RangeError"), 8)
        self.assertIn("éffi receiver,form 42", output)
        self.assertIn("conversion", output)

    def test_stable_ordering_of_long_runs(self):
        self.check_suite(r"""
            test("descending marks with ties", () => {
                const n = 4096;
                const marks = "\u0315\u0301\u0300\u0323".repeat(n);
                const ordered = "\u0323".repeat(n) + "\u0301\u0300".repeat(n) + "\u0315".repeat(n);
                assert.equal((marks + "x" + marks).normalize("NFD"), ordered + "x" + ordered);
            });
        """)

    def test_lookup_fault_and_repair(self):
        for form in ("NFKC", "NFC", "NFKC"):
            self.check_suite(r"""
                test("normalized catalog key", () => {
                    const catalog = {"café-fi-1": "in stock"};
                    const key = "cafe\u0301-ﬁ-①".normalize("FORM");
                    assert.equal(catalog[key], "in stock", "wrong normalized key");
                });
            """.replace("FORM", form), "wrong normalized key" if form == "NFC" else "")

    def test_unknown_scalars_and_limits_cannot_be_swallowed(self):
        for expression, message, large in [
            ('"x".repeat(1048577).normalize()', "normalization length limit", False),
            (r'"\ufdfa".repeat(60000).normalize("NFKD")', "normalization length limit", True),
            (r'"\ufdfa".repeat(60000).normalize("NFKD")', "normalization length limit", False),
        ]:
            with self.subTest(expression=expression):
                self.check_suite('test("fatal limit", () => { try { ' + expression + '; } catch (e) {} });',
                                 message, large=large, node=False)


if __name__ == "__main__":
    unittest.main()
