"""Math.min and Math.max must convert every argument, even after NaN."""

from pathlib import Path
import subprocess
import unittest


class MinMaxCoercion(unittest.TestCase):
    def test_conversion_order_and_abrupt_completion(self):
        script = """
        for (const op of [Math.min, Math.max]) {
            const calls = [];
            const obj = {valueOf() { calls.push(1); return 42; }};
            const err = {};
            const bad = {valueOf() { calls.push(2); throw err; }};
            console.log(Number.isNaN(op(NaN, obj)));
            try { op(NaN, obj, bad, obj); }
            catch (e) { console.log(e === err, calls.join("")); }
        }
        """
        result = subprocess.run(
            [Path(__file__).resolve().parents[1] / "bloodjs", "-e", script],
            env={"PATH": ""}, text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, "true\ntrue 112\n" * 2)
