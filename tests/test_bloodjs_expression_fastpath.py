"""Numeric loop expressions and the boundaries of register evaluation."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class ExpressionFastPath(unittest.TestCase):
    def run_js(self, source, status=0):
        with TemporaryDirectory() as home:
            result = subprocess.run(
                [BLOODJS, "-e", source], cwd=home, env={"HOME": home, "PATH": ""},
                text=True, capture_output=True, timeout=10,
            )
        self.assertEqual(result.returncode, status, result)
        if status:
            self.assertEqual(result.stdout, "")
            return result.stderr.strip()
        return result.stdout.splitlines()

    def test_signed_results_and_dependent_writes(self):
        self.assertEqual(self.run_js("""
            let a = -1, b = 0, c = 1;
            for (let i = 0; i < 513; i++) {
                a &= 4294967295 - i * 2;
                b |= i ^ 2147483648;
                c ^= (i & 255) | a;
            }
            console.log(a, b, c);
            let i = 0, x = 11;
            while (i < 111) {
                x = (x * 3.1 ^ i) & 4294967295;
                i++;
            }
            console.log(x, i);
        """), ["-2047 -2147482625 -2046", "-127360287 111"])

    def test_repeated_reduction_checks_current_operands(self):
        self.assertEqual(self.run_js("""
            function run(mask) {
                let s = 0;
                for (let i = 0; i < 257; i++) s += (i ^ mask) & 255;
                console.log(s);
            }
            let calls = 0;
            run(3.9);
            run(-4294967297.75);
            run(NaN);
            run(Infinity);
            run({ valueOf() { calls++; return 3; } });
            console.log(calls);
            run(0);
        """), ["32643", "32895", "32640", "32640", "32643", "257", "32640"])

    def test_invalid_operands_and_writes_still_fail(self):
        for source, error in [
            ("const s = 3; for (let i = 0; i < 3; i++) s ^= i;", "TypeError: Cannot assign to 's'"),
            ("let s = 3n; for (let i = 0; i < 3; i++) s ^= i;", "TypeError: Cannot mix BigInt"),
            ("let s = 0; for (let i = 0; i < 3; i++) s |= i & mask; let mask = 1;",
             "ReferenceError: Cannot access 'mask' before initialization"),
        ]:
            with self.subTest(source=source):
                self.assertIn(error, self.run_js(source, status=1))

    def test_step_limit_preserves_the_failing_line(self):
        # At the default two million steps, one more iteration exhausts
        # the budget in the final log, then the next one in the body.
        source = """let s = 0;
for (let i = 0;
     i < LIMIT;
     i++)
    s += i & 255;
console.log(s);"""
        self.assertEqual(self.run_js(source.replace("LIMIT", "222220")), ["28331586"])
        for limit, line in [(222221, 6), (222222, 5)]:
            with self.subTest(limit=limit):
                error = self.run_js(source.replace("LIMIT", str(limit)), status=1)
                self.assertIn(f"line {line}: BloodJS execution limit exceeded", error)


if __name__ == "__main__":
    unittest.main()
