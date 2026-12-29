"""String concatenation via the standalone interpreter, including its allocation limit."""
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class StringConcat(unittest.TestCase):
    def run_js(self, source, success=True):
        result = subprocess.run(
            [ROOT / "bloodjs", "-e", source], check=False, capture_output=True, text=True, timeout=10,
            env={**os.environ, "PATH": ""},
        )
        self.assertEqual(result.returncode, 0 if success else 1, result)
        return result.stdout if success else result.stderr + result.stdout

    def test_multiple_arguments_and_conversions(self):
        self.assertEqual(
            self.run_js('console.log("🎯".concat()); console.log("a".concat("b", 3, null, false, undefined, -0));'),
            "🎯\nab3nullfalseundefined0\n",
        )

    def test_object_symbol_conversions_and_large_output(self):
        self.assertEqual(self.run_js('console.log("a".concat({}))'), "a[object Object]\n")
        self.assertIn("TypeError", self.run_js('"a".concat(Symbol("id"))', False))
        self.assertIn("allocation limit", self.run_js(
            'let s = "x"; for (let i = 0; i < 30; i++) s = s.concat(s);', False,
        ))
