"""Offline negative controls for upstream result verification."""
import json
import tempfile
import unittest
from pathlib import Path

from controls import native
from verify_ids import check_ids
from bench import check
from sources import BUILD, JS


class IdentityTests(unittest.TestCase):
    def test_duplicate_cannot_replace_missing_case(self):
        path = "src/fixture.test.js"
        cases = [{"status": "passed", "ancestorTitles": ["suite"], "title": title}
                 for title in ("one", "one", "two")]
        report = dict(success=True, numFailedTests=0, numPendingTests=0, numTodoTests=0,
                      numPassedTests=3, numTotalTests=3,
                      testResults=[dict(name=str(BUILD / JS / path), status="passed",
                                        assertionResults=cases)])
        ids = {path: ["suite > one", "suite > one", "suite > two"]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            out = folder / "result.json"
            out.write_text(json.dumps(report))
            check(JS, "jest", folder, ids, "", "control")
            cases[2]["title"] = "one"
            out.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "reporter IDs"):
                check(JS, "jest", folder, ids, "", "control")

    def test_native_duplicate_and_wrong_status(self):
        root = Path.cwd()
        path = "case.test.ts"
        cases = [dict(file=str(root / path), titles=[name], status="passed")
                 for name in ("a", "a", "b")]
        report = dict(engine="blood", files=1, passed=2, failed=1, skipped=0,
                      errors=["failure"], tests=cases)
        cases[1]["status"] = "failed"
        expected = {path: ["a", "a", "b"]}
        self.assertEqual(check_ids(root, expected, report, [(path, "a")]), 3)
        with self.assertRaises(ValueError):
            check_ids(root, expected, report, [(path, "b")])
        cases[2]["titles"] = ["a"]
        with self.assertRaises(ValueError):
            check_ids(root, expected, report, [(path, "a")])

    def test_wrong_failure_with_same_count(self):
        data = dict(engine="blood", files=1, passed=1, failed=1, skipped=0,
                    errors=["fixture.test.js > one: unexpected"])
        native(data, ["one", "two"], ["one"])
        with self.assertRaises(ValueError):
            native(data, ["one", "two"], ["two"])
        data["errors"] = ["fixture.test.js > one longer: unexpected"]
        with self.assertRaises(ValueError):
            native(data, ["one", "one longer"], ["one"])


if __name__ == "__main__":
    unittest.main()
