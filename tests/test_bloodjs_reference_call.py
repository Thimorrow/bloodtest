"""Unresolved callees in standalone BloodJS scripts."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


class ReferenceCall(unittest.TestCase):
    def execute(self, binary, source, status=0):
        with TemporaryDirectory() as tmp:
            Path(tmp, "case.js").write_text(source, encoding="utf-8")
            result = subprocess.run(
                [binary, "case.js"], cwd=tmp, env={"PATH": "", "HOME": tmp},
                text=True, capture_output=True, timeout=10,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, source, expected):
        for binary in (BLOODJS, NODE) if NODE else (BLOODJS,):
            with self.subTest(binary=binary):
                self.assertEqual(self.execute(binary, source).stdout, expected)

    def test_block_with_original_harness(self):
        data = json.loads((ROOT / "tests/test262/corpus.json").read_text(encoding="utf-8"))
        case = data["cases"]["test/language/statements/block/S12.1_A2.js"]
        source = "\n".join(data["harness"]) + "\n" + case["source"]
        for directive in ("", '"use strict";\n'):
            with self.subTest(directive=directive):
                self.compare(directive + source + '\nconsole.log("completed");', "completed\n")
        wrong_type = source + "\nassert.throws(TypeError, function () { absent(); });"
        result = self.execute(BLOODJS, wrong_type, status=1)
        self.assertIn("Expected a TypeError but got a ReferenceError", result.stderr)

    def test_lookup_precedes_arguments_and_throws_a_reference_error(self):
        self.compare("""
            let calls = 0;
            function invoke() { absent(++calls); }
            try { invoke(); } catch (e) {
                console.log(e.name, e.constructor === ReferenceError,
                            e instanceof ReferenceError, e instanceof Error, e.message,
                            e.stack.includes("at invoke"));
            }
            console.log(calls, typeof absent);
            try { absent?.(); } catch (e) { console.log(e.name); }
            try { new absent(); } catch (e) { console.log(e.name); }
            const present = undefined;
            try { present(); } catch (e) { console.log(e.name); }
        """, "ReferenceError true true true absent is not defined true\n"
             "0 undefined\nReferenceError\nReferenceError\nTypeError\n")

    def test_uncaught_diagnostics(self):
        for expression, prefix in (("absent()", ""), ("absent", "ReferenceError: ")):
            with self.subTest(expression=expression):
                result = self.execute(BLOODJS, "\n" + expression, status=1)
                self.assertEqual(result.stderr, f"bloodjs: {prefix}line 2: Undefined name 'absent'\n")


if __name__ == "__main__":
    unittest.main()
