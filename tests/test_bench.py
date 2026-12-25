"""Portable report checks. No Bloodtest or Bun installation required."""

import json
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import bench
else:
    import bench


BUN = b"""bun test
edit-100

 1000 pass
 0 fail
 1000 expect() calls
Ran 1000 tests across 1 file. [time]
"""
BLOOD = {
    "engine": "blood",
    "passed": 1000,
    "failed": 0,
    "skipped": 0,
    "files": 1,
    "unchanged_files": 0,
    "errors": [],
    "logs": ["math.test.ts > edit-100"],
}


class Reports(unittest.TestCase):
    def test_pass_break_restore(self):
        broken = dict(
            BLOOD, passed=0, failed=1000, errors=["expected -1 toBe 0"] * 1000
        )
        for bun, good, bad in [
            (False, json.dumps(BLOOD), json.dumps(broken)),
            (True, BUN, BUN.replace(b"1000 pass\n 0 fail", b"0 pass\n 1000 fail")),
        ]:
            bench.check(good, bun)
            bench.check(bad, bun, broken=True)
            bench.check(good, bun)
            with self.assertRaises(ValueError):
                bench.check(good, bun, broken=True)
            with self.assertRaises(ValueError):
                bench.check(bad, bun)
            with self.assertRaises(ValueError):
                bench.check(good, bun, edit=1)
        broken["errors"][0] = "TypeError: twice is not a function"
        with self.assertRaises(ValueError):
            bench.check(json.dumps(broken), False, broken=True)

    def test_native_requires_engine_exact_integers_and_one_file(self):
        for change in [
            {"engine": "bun"},
            {"passed": 1001},
            {"failed": False},
            {"skipped": 1},
            {"files": 2},
            {"unchanged_files": 1},
            {"errors": ["unexpected"]},
            {"logs": []},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                bench.check(json.dumps({**BLOOD, **change}), False)

    def test_bun_rejects_inconsistent_or_extra_summaries(self):
        for invalid in [
            BUN.replace(b"1000 pass", b"11000 pass"),
            BUN.replace(b"0 fail", b"1 skip\n 0 fail"),
            BUN.replace(b"0 fail", b"1 todo\n 0 fail"),
            BUN.replace(b"0 fail", b"0 fail\n 0 fail"),
            BUN.replace(b"1000 expect", b"999 expect"),
            BUN.replace(b"1000 tests", b"1001 tests"),
            BUN.replace(b"1 file", b"2 files"),
            BUN.split(b"Ran ")[0],
            BUN + BUN,
        ]:
            with self.subTest(output=invalid), self.assertRaises(ValueError):
                bench.check(invalid, True)

    @patch.object(bench.select, "select", return_value=([1], [], []))
    @patch.object(bench.os, "read")
    def test_split_footer_and_early_eof(self, read, _select):
        read.side_effect = [BUN[:-3], BUN[-3:]]
        self.assertEqual(bench.read_report(Mock(), True), BUN)
        read.side_effect = [BUN[:-1], b""]
        with self.assertRaises(RuntimeError):
            bench.read_report(Mock(), True)

    @patch.object(bench.time, "monotonic", side_effect=[0, 0, bench.TIMEOUT])
    @patch.object(bench.select, "select", return_value=([1], [], []))
    @patch.object(bench.os, "read", return_value=b"partial")
    def test_activity_does_not_extend_the_deadline(self, *_mocks):
        with self.assertRaises(TimeoutError):
            bench.read_report(Mock(), False)


if __name__ == "__main__":
    unittest.main()
