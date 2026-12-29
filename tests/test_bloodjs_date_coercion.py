"""Check Date coercion against Node in UTC and pure BloodJS in a different host zone."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("BLOODTEST_BIN", ROOT / "bloodtest")).resolve()
NODE = shutil.which("node")


class DateCoercion(unittest.TestCase):
    def check(self, body, *, unsupported=None):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "date.test.mjs"
            path.write_text("""
                import { test } from "node:test";
                import assert from "node:assert/strict";
                test("dates", () => {
            """ + body + "\n});\n", encoding="utf-8")

            def run(zone, *args):
                return subprocess.run(
                    [*args, path], cwd=tmp, timeout=20, text=True, capture_output=True,
                    env={**os.environ, "PATH": "", "TZ": zone},
                )

            if NODE and not unsupported:
                node = run("UTC", NODE, "--test")
                self.assertEqual(node.returncode, 0, node)
            result = run("Asia/Kolkata", BINARY, "--blood", "--json", "--test-ids")
            failed = int(bool(unsupported))
            self.assertEqual(result.returncode, failed, result)
            report = json.loads(result.stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual((report["passed"], report["failed"], report["skipped"]),
                             (1 - failed, failed, 0), report)
            self.assertEqual([case["status"] for case in report["tests"]],
                             ["failed" if failed else "passed"], report)
            if unsupported:
                self.assertIn(unsupported, " ".join(report["errors"]))

    def test_named_dates_use_midnight_and_zoned_times_keep_their_offset(self):
        self.check("""
            for (const iso of ["1969-12-31", "1970-01-01", "2024-02-29", "+010000-12-01"]) {
                const d = new Date(iso + "T23:59:58.123Z");
                const text = d.toDateString();
                assert.equal(Date.parse(text), Date.parse(iso));
                assert.equal(new Date(text).toISOString(), iso + "T00:00:00.000Z");
                assert.equal(Date.parse(d.toUTCString()), d.getTime() - 123);
            }
            assert.equal(Date.parse("Jan 1 2024"), Date.UTC(2024, 0, 1));
            assert.equal(Date.parse("01 Jan 1970 05:30 +0530"), 0);
        """)

    def test_numeric_strings_are_distinct_from_timestamps_and_iso_years(self):
        self.check("""
            for (const [text, iso] of [
                ["0", "2000-01-01"], ["1", "2001-01-01"], ["05", "2001-05-01"],
                ["012", "2001-12-01"], ["32", "2032-01-01"], ["49", "2049-01-01"],
                ["50", "1950-01-01"], ["99", "1999-01-01"], ["100", "0100-01-01"],
                ["0005", "0005-01-01"], ["10000", "+010000-01-01"], ["275760", "+275760-01-01"]
            ]) {
                assert.equal(Date.parse(text), Date.parse(iso));
                assert.equal(new Date(text).toISOString(), iso + "T00:00:00.000Z");
            }
            assert.equal(new Date(5).getTime(), 5);
            assert.equal(new Date({valueOf: () => "5"}).getTime(), Date.UTC(2001, 4, 1));
            for (const text of ["", "invalid", "13", "31", "275761", "999999"]) {
                assert.equal(Number.isNaN(Date.parse(text)), true);
                assert.equal(Number.isNaN(new Date(text).getTime()), true);
            }
        """)

    def test_unsupported_strings_still_fail(self):
        for text in ["Thu Jan 01 1970 00:00:00", "Jan 1 2024 trailing", "5x", "20240101"]:
            with self.subTest(text=text):
                self.check(f"new Date({json.dumps(text)});", unsupported="Unsupported date string")
        self.check('Date.parse("Feb 29 2023");', unsupported="Engines disagree")


if __name__ == "__main__":
    unittest.main()
