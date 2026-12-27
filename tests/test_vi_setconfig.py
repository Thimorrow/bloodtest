"""Vitest file-level timeout overrides in isolated native JavaScriptCore runs."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class VitestSetConfig(unittest.TestCase):
    def check(self, source, passed, failed, timeout=None):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "case.test.js").write_text(source)
            args = ["--native"]
            if timeout is not None:
                (root / "vitest.config.js").write_text(
                    f"export default {{ test: {{ testTimeout: {timeout} }} }}"
                )
                args = ["--config", "vitest.config.js"]
            result = subprocess.run(
                [BIN, *args, "--json", "case.test.js"], cwd=root, timeout=15,
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, int(bool(failed)), result)
            report = json.loads(result.stdout)
            self.assertEqual(report["engine"], "blood", report)
            self.assertEqual((report["passed"], report["failed"]), (passed, failed), report)
            return report["errors"]

    def test_override_and_repair(self):
        source = """
            import { vi, test, beforeEach } from "vitest"
            const slow = () => new Promise(resolve => setTimeout(resolve, 60))
            vi.setConfig({ testTimeout: LIMIT })
            beforeEach(slow)
            test("file default", slow)
            test("explicit", slow, 1000)
            vi.resetConfig()
            test("restored", slow)
        """
        errors = self.check(source.replace("LIMIT", "15"), 2, 1)
        self.assertIn("file default", errors[0])
        self.assertIn("Test timed out in 15ms", errors[0])
        self.check(source.replace("LIMIT", "2000"), 3, 0)

    def test_reset_restores_project_default(self):
        errors = self.check("""
            import { test, vi, vitest } from "vitest"
            const slow = () => new Promise(resolve => setTimeout(resolve, 60))
            vi.setConfig({ testTimeout: 1000 })
            vitest.setConfig({ testTimeout: 0 })
            test("disabled", slow)
            vi.resetConfig()
            test("project default", slow)
        """, 1, 1, timeout=15)
        self.assertIn("project default", errors[0])
        self.assertIn("Test timed out in 15ms", errors[0])

    def test_invalid_changes_are_atomic(self):
        errors = self.check("""
            import { test, vi, expect } from "vitest"
            vi.setConfig({ testTimeout: 15 })
            expect(() => vi.setConfig({ testTimeout: 0, unknown: true })).toThrow("unknown")
            for (const value of [-1, NaN, "1000", null])
                expect(() => vi.setConfig({ testTimeout: value })).toThrow("testTimeout")
            test("unchanged", () => new Promise(resolve => setTimeout(resolve, 60)))
        """, 0, 1)
        self.assertIn("Test timed out in 15ms", errors[0])


if __name__ == "__main__":
    unittest.main()
