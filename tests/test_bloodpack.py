"""Verify the standalone compiler using fresh executables, including failures."""

import os
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class NativeCompilation(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="bloodpack output ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "multiplier.ts"
        self.src = self.root / "input file.ts"
        self.out = self.root / "my test"

    def compile(self, success=True):
        result = sp.run(
            [ROOT / "bloodpack", self.src, "--compile", "-o", self.out],
            text=True, check=False, capture_output=True, timeout=130,
        )
        self.assertEqual(result.returncode == 0, success, result)
        return result

    def execute(self, *args, status=0):
        result = sp.run(
            [self.out, *args], env={"PATH": ""}, cwd=self.root, text=True,
            check=False, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, status, result)
        return result

    def test_numeric_input_at_runtime_and_source_independence(self):
        self.lib.write_text("export const factor = 2; export const twice = (n: number) => n * factor;")
        self.src.write_text(
            'import { twice as fn } from "./multiplier";'
            'const argument = Number(process.argv[2]); console.log(fn(argument));'
        )
        self.compile()
        self.assertTrue(os.access(self.out, os.X_OK))
        self.src.unlink()
        self.lib.unlink()
        for arg, expected in (("4", "8"), ("-1.25", "-2.5"), ("bad", "NaN")):
            self.assertEqual(self.execute(arg).stdout, expected + "\n")

    def test_compiled_assertions_and_repair(self):
        self.lib.write_text("export function twice(x: number) { return x * 2; }")
        self.src.write_text(
            'import { test as spec, expect as check } from "bun:test";'
            'import { twice } from "./multiplier";'
            'spec("input $name", () => check(twice(Number(process.argv[2]))).toBe(6));'
            'spec("NaN", () => check(0 / 0).toBe(0 / 0));'
            'spec("zero", () => check(0).toBe(0));'
        )
        self.compile()
        self.assertEqual(self.execute("3").stdout, "3 passed, 0 failed\n")
        fault = self.execute("4", status=1)
        self.assertEqual(fault.stdout, "2 passed, 1 failed\n")
        self.assertIn("FAIL input $name", fault.stderr)
        self.assertEqual(self.execute("3").stdout, "3 passed, 0 failed\n")
        self.src.write_text(self.src.read_text().replace("toBe(0)", "toBe(-0)"))
        self.compile()
        self.assertIn("FAIL zero", self.execute("3", status=1).stderr)

    def test_unsupported_program_keeps_existing_output(self):
        self.out.write_bytes(b"old")
        for code in (
            'import { test } from "bun:test"; test("empty", () => {});',
            "const process = 1; console.log(Number(process.argv[2]));",
            "function recursion(x) { return recursion(x); }",
            "const a = [1,2]; console.log(a);",
            "const n = 1; console.log(n());",
        ):
            with self.subTest(code=code):
                self.src.write_text(code)
                result = self.compile(success=False)
                self.assertIn("AOT", result.stderr)
                self.assertEqual(self.out.read_bytes(), b"old")

    def test_output_must_not_overwrite_entry_or_dependency(self):
        self.lib.write_text("export const n = 1;")
        self.src.write_text('import { n } from "./multiplier"; console.log(n);')
        link = self.root / "link"
        link.symlink_to(self.lib)
        for out in (self.src, self.lib, link):
            old = out.read_bytes()
            result = sp.run(
                [ROOT / "bloodpack", self.src, "-o", out],
                check=False, capture_output=True, timeout=10,
            )
            self.assertGreater(result.returncode, 0)
            self.assertEqual(out.read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
