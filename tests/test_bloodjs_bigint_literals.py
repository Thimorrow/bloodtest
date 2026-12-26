"""Preserve BigInt literal precision from source through interpretation and emission."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BigIntLiterals(unittest.TestCase):
    def test_exact_values_and_keys(self):
        source = """
          const n = 12_345_678_901_234_567_890_123_456_789n;
          const table = {[n]: "exact"};
          console.log(typeof n, n === BigInt("12345678901234567890123456789"), n === 1);
          console.log((-n).toString(), (-(-n)) === n, table[n]);
          console.log(0xffn === 255n, 0b1_0n === 2n, 0o77n === 63n, -0n === 0n);
        """
        expected = ("bigint true false\n-12345678901234567890123456789 true exact\n"
                    "true true true true\n")
        with tempfile.TemporaryDirectory() as tmp:
            entry = Path(tmp) / "probe.mjs"
            entry.write_text(source)
            out = Path(tmp) / "packed.mjs"
            self.assertEqual(subprocess.check_output([ROOT / "bloodjs", entry], text=True,
                                                     env={"PATH": ""}, timeout=15), expected)
            subprocess.run([ROOT / "bloodpack", entry, "-o", out], check=True,
                           env={"PATH": ""}, timeout=15)
            self.assertIn("12345678901234567890123456789n", out.read_text())
            if shutil.which("node"):
                for file in (entry, out):
                    self.assertEqual(subprocess.check_output(["node", file], text=True,
                                                             timeout=15), expected)

    def test_bad_suffixes_cannot_be_silently_truncated(self):
        for token in ("2nn", "1.5n", ".1n", "1e2n", "2n3", "2nfoo", "0x1na", "00n", "1_n"):
            with self.subTest(token=token):
                proc = subprocess.run([ROOT / "bloodjs", "-e", "const n = " + token + ";"],
                                      env={"PATH": ""}, text=True, capture_output=True, timeout=15)
                self.assertEqual(proc.returncode, 1, proc)
