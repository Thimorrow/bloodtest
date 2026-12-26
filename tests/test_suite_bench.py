"""Verify that the Bun comparison rejects incomplete or mislabeled results."""

import importlib.util
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "benchmarks" / "suite.py"
SPEC = importlib.util.spec_from_file_location("suite_bench", PATH)
suite = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(suite)

SUMMARY = " 3 pass\n 0 fail\n 3 expect() calls\nRan 3 tests across 2 files. [1ms]\n"
GOOD = {
    "engine": "blood", "passed": 3, "files": 2, "failed": 0,
    "skipped": 0, "errors": [], "compiled": 0,
}


class SuiteBench(unittest.TestCase):
    def test_require_complete_bun_results(self):
        self.assertEqual(suite.bun_counts(SUMMARY), (3, 2))
        one = " 1 pass\n 0 fail\nRan 1 test across 1 file. [1ms]\n"
        self.assertEqual(suite.bun_counts(one), (1, 1))
        for bad in (
            SUMMARY * 2, SUMMARY + " 1 skip\n", SUMMARY.replace("3 pass", "2 pass"),
            SUMMARY.replace("0 fail", "1 fail"), " 3 pass\n 0 fail\n",
            SUMMARY.replace("3 tests", "4 tests"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                suite.bun_counts(bad)

    def test_validate_engine_and_cache(self):
        suite.validate(GOOD, (3, 2), "blood", "hit")
        suite.validate(dict(GOOD, compiled=1), (3, 2), "blood", "off")
        for change in (
            {"compiled": 2}, {"compiled": False}, {"compiled": -1},
            {"engine": "bun"}, {"skipped": 1}, {"passed": 2}, {"failed": 1},
            {"files": 1}, {"errors": ["bad"]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                suite.validate(dict(GOOD, **change), (3, 2), "blood", "hit")
        with self.assertRaises(ValueError):
            suite.validate(GOOD, (3, 2), "blood", "off")

    def test_no_missing_or_duplicate_routes(self):
        report = dict(GOOD, engine="hybrid", bloodjs_files=["a"], jsc_files=["b"])
        suite.validate(report, (3, 2), "hybrid", "hit")
        for paths in (["a"], [], ["a", "b"]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                suite.validate(dict(report, jsc_files=paths), (3, 2), "hybrid", "hit")


if __name__ == "__main__":
    unittest.main()
