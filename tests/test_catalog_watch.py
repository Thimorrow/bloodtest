"""Portable checks of the catalog callback proof and watch report boundaries."""

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks/catalog"))
try:
    from watch import FAULTS, receive, summarize, verify
finally:
    sys.path.pop(0)


class CatalogWatch(unittest.TestCase):
    def test_summary_retains_sample_order_and_uses_nearest_rank(self):
        samples = list(range(21, 0, -1))
        self.assertEqual(
            summarize(samples),
            {
                "min_ms": 1,
                "median_ms": 11,
                "p95_ms": 20,
                "max_ms": 21,
            },
        )
        self.assertEqual(samples[0], 21)
        self.assertEqual(summarize([]), {})

    def test_native_fault_and_repair(self):
        marker = f"BLOODTEST_CATALOG 1 64 16 [{'|'.join(FAULTS)}]"
        report = {
            "engine": "blood",
            "files": 1,
            "skipped": 0,
            "passed": 64,
            "failed": 16,
            "logs": ["catalog.test.mjs > " + marker],
        }
        verify(json.dumps(report), False, 1)
        with self.assertRaises(RuntimeError):
            verify(json.dumps(report).replace("minimum stock", "other", 1), False, 1)
        report.update(passed=80, failed=0, logs=["BLOODTEST_CATALOG 2 80 0 []"])
        verify(json.dumps(report), False, 2)
        with self.assertRaises(RuntimeError):
            verify(json.dumps(report), False, 3)
        with self.assertRaises(RuntimeError):
            verify(json.dumps(report), False, 2, engine="bloodjs")
        report.update(engine="bloodjs")
        verify(json.dumps(report), False, 2, engine="bloodjs")
        with self.assertRaises(RuntimeError):
            verify(json.dumps(report), False, 2)
        report.update(engine="bun")
        with self.assertRaises(RuntimeError):
            verify(json.dumps(report), False, 2)

    def test_bun_requires_one_complete_matching_report(self):
        marker = b"BLOODTEST_CATALOG 3 80 0 []\n"
        counts = b" 80 pass\n 0 fail\n 80 expect() calls\n"
        report = marker + counts + b"Ran 80 tests across 1 file. [10ms]\n"
        verify(report, True, 3)
        for bad in (
            marker + counts,
            marker + report,
            counts + report,
            report.replace(b"80 pass", b"79 pass"),
            report.replace(b"3 ", b"2 "),
        ):
            with self.assertRaises(RuntimeError):
                verify(bad, True, 3)

    def test_partial_footer_times_out_or_hits_eof(self):
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb") as pipe:
            with os.fdopen(writer, "wb", buffering=0) as stream:
                stream.write(b"Ran 80 tests across 1 file.")
                with self.assertRaisesRegex(RuntimeError, "Timed out"):
                    receive(pipe, True, timeout=0.02)
            with self.assertRaisesRegex(RuntimeError, "exited"):
                receive(pipe, True)


if __name__ == "__main__":
    unittest.main()
