"""Scanning a long string in a variable, one UTF-16 unit at a time."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class LongText(unittest.TestCase):
    def run_js(self, source, timeout=30):
        with TemporaryDirectory() as home:
            result = subprocess.run(
                [BLOODJS, "-e", source], cwd=home, env={"HOME": home, "PATH": ""},
                text=True, capture_output=True, timeout=timeout,
            )
        self.assertEqual(result.returncode, 0, result)
        return result.stdout.splitlines()

    def test_scan_does_not_copy_the_string_per_character(self):
        # 100,000 reads of 16 MiB each would move over a terabyte.
        self.assertEqual(self.run_js("""
            function scan(text) {
                let sum = 0;
                for (let i = 0; i < text.length && i < 50000; i++) {
                    sum += text.charCodeAt(i);
                    if (text[i] !== "a") sum = NaN;
                }
                return sum;
            }
            console.log(scan("a".repeat(16000000)));
        """), ["4850000"])

    def test_every_unit_matches_a_short_string(self):
        # The last reads are out of range. Short strings use the general path.
        self.assertEqual(self.run_js(r"""
            const tail = "xé\u{1f600}z\ud800q";
            function units(text, from) {
                const out = [];
                for (let k = 0; k < 2; k++)
                    for (let i = from - 2; i < from + 9; i++) out.push(text.charCodeAt(i), text.length - from);
                return out.join();
            }
            for (const n of [255, 256, 1000]) {
                const pad = "p".repeat(n);
                console.log(units(pad + tail, n) === units("pp" + tail, 2));
            }
            const text = "p".repeat(300) + "é";
            const at = [];
            for (let i = 298; i < 303; i++) at.push(text[i], text.charCodeAt(i + 0.5), text[i - 0.5]);
            const zero = -0, nan = NaN;
            for (let i = 0; i < 2; i++) at.push(text[zero], text[nan], text.charCodeAt(nan), text.charCodeAt(-1 + i - 1));
            console.log(JSON.stringify(at));
        """), ["true"] * 3 + ['["p",112,null,"p",112,null,"é",233,null,null,null,null,null,null,null,'
                              '"p",null,112,null,"p",null,112,null]'])

    def test_reassignment_and_shadowing_read_the_current_string(self):
        self.assertEqual(self.run_js("""
            let text = "a".repeat(400), other = "b".repeat(400);
            const seen = [];
            for (let i = 0; i < 4; i++) {
                seen.push(text.charCodeAt(i), other.charCodeAt(i), text.length);
                const swap = text; text = other; other = swap;
                if (i === 2) text += "c";
            }
            function inner(text) { return text.charCodeAt(0) + text[1]; }
            for (const s of ["d".repeat(300), "e".repeat(300), "f"]) seen.push(inner(s));
            // The receiver is read before an argument replaces the variable.
            for (let i = 0; i < 2; i++) seen.push(text.charCodeAt((text = "g".repeat(400), 0)));
            console.log(seen.join());
        """), ["97,98,400,98,97,400,97,98,400,98,97,401,100d,101e,NaN,97,103"])

    def test_changed_prototype_method_is_called(self):
        self.assertEqual(self.run_js("""
            const text = "a".repeat(400);
            const read = i => text.charCodeAt(i);
            console.log(read(1), read(2));
            String.prototype.charCodeAt = function (i) { return "patched " + this.length + " " + i; };
            console.log(read(3));
        """), ["97 97", "patched 400 3"])


if __name__ == "__main__":
    unittest.main()
