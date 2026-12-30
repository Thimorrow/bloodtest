"""Self-contained checks for false greens in project comparisons."""

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from measure_projects import entry, ids, native_route, normal, read_detail, read_ref, validate_report, verdict
from report import cases, same_bun_console
from workspace import cohort


def fixture(engine="vitest"):
    return validate_report(
        dict(
            clean=True,
            exit=0,
            engine=engine,
            files=1,
            counts=[1, 0, 1],
            inputDigest="same",
            errors=[],
            tests=[
                entry("a.test.ts", "client", ["group", "same"], "passed"),
                entry("a.test.ts", "client", ["group", "same"], "todo"),
            ],
        )
    )


def summary(ref):
    return {k: v for k, v in ref.items() if k not in ("tests", "consistent", "errors", "namedCounts")}


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.ref = fixture()
        self.up = summary(self.ref)
        self.plain = summary(self.ref)
        self.detail = fixture()
        self.native = fixture("bloodjs")

    def verify(self):
        return verdict(self.ref, self.plain, self.detail, self.native, self.up)

    def test_denominator(self):
        projects = cohort()
        self.assertEqual(len(projects), 50)
        self.assertEqual(Counter(r["fw"] for r in projects), {"vitest": 17, "jest": 17, "bun": 16})
        self.assertEqual(Counter(r["size"] for r in projects), {"S": 16, "M": 18, "L": 16})
        self.assertEqual(len(set(x["id"] for x in projects)), 50)

    def test_each_occurrence_counts(self):
        self.assertTrue(self.verify()["normal"])
        self.assertTrue(self.verify()["native"])
        self.detail["tests"].reverse()
        result = self.verify()
        self.assertFalse(result["normal"])
        self.assertEqual((result["missing"], result["extra"]), (2, 2))
        self.assertTrue(result["native"])
        rows = cases(dict(reference=self.ref, diagnostic=self.detail, native=self.native))
        self.assertEqual(
            [x[3:] for x in rows], [[1, "passed", "skipped", "passed"], [2, "skipped", "passed", "skipped"]]
        )

    def test_unchanged_counts_are_insufficient(self):
        for field, value in (
            ("project", "other"),
            ("file", "b.test.ts"),
            ("titles", ["same"]),
            ("titles", ["group", "same 2026-03-01"]),
        ):
            with self.subTest(field=field):
                self.detail = fixture()
                self.detail["tests"][0][field] = value
                self.assertFalse(self.verify()["normal"])

    def test_project_is_only_ignored_when_the_reference_reports_none(self):
        for test in self.ref["tests"]:
            test["project"] = ""
        self.assertTrue(self.verify()["native"])
        self.native["tests"][0]["titles"] = ["same"]
        self.assertFalse(self.verify()["native"])
        self.native = fixture("bloodjs")
        for test in self.native["tests"]:
            test["project"] = ""
        self.ref = fixture()
        self.assertFalse(self.verify()["native"])

    def test_no_equal_empty_or_synthetic_sum(self):
        for f in (self.ref, self.detail, self.native):
            f.update(tests=[], counts=[0, 0, 0], files=0)
            validate_report(f)
        self.up = self.plain = summary(self.ref)
        self.assertFalse(self.verify()["normal"])
        self.assertFalse(self.verify()["native"])

    def test_each_run_must_match(self):
        for run in (self.up, self.plain, self.detail, self.ref):
            for field, value in (("clean", False), ("exit", 124), ("counts", [2, 0, 0]), ("files", 2)):
                with self.subTest(field=field, run=run["engine"]):
                    before = run[field]
                    run[field] = value
                    self.assertFalse(self.verify()["normal"])
                    run[field] = before
        self.plain["omitted"] = ["npm run test:node"]
        self.assertFalse(self.verify()["normal"])
        self.detail["omitted"] = self.plain["omitted"]
        self.assertTrue(self.verify()["normal"])

    def test_reject_input_changes(self):
        self.native["inputDigest"] = "changed"
        with self.assertRaises(ValueError):
            self.verify()

    def test_error_without_failed_count_is_not_green(self):
        for r in (self.ref, self.detail):
            r["errors"] = ["unhandled import"]
            self.assertFalse(self.verify()["normal"])
            r["errors"] = []

    def test_equal_failures_are_reported_separately(self):
        for r in (self.ref, self.detail):
            r.update(exit=1, errors=["real error"], counts=[0, 1, 1])
            r["tests"][0]["status"] = "failed"
            validate_report(r)
        self.plain = summary(self.ref)
        self.up = summary(self.ref)
        result = self.verify()
        self.assertTrue(result["failureMatch"])
        self.assertFalse(result["normal"])
        self.assertFalse(result["native"])
        self.detail["tests"][0]["titles"] = ["group", "another failure"]
        self.assertFalse(self.verify()["failureMatch"])

    def test_routing_is_not_transferable(self):
        for name in ("hybrid", "blood", "bun", "jest", "vitest"):
            self.native["engine"] = name
            self.assertFalse(self.verify()["native"])
            self.assertTrue(self.verify()["normal"])
        self.assertEqual(native_route("blood", ["a"], [], 1), "bloodjs")
        self.assertEqual(native_route("blood", [], ["a"], 1), "blood")
        self.assertEqual(native_route("hybrid", ["a"], ["b"], 2), "hybrid")
        self.assertEqual(native_route("hybrid", ["a"], ["a"], 2), "ambiguous")
        self.assertEqual(native_route("hybrid", ["a"], [], 3), "ambiguous")

    def test_bun_terminal_occurrences_and_recap(self):
        ref = fixture("bun")
        text = (
            "a.test.ts:\n(pass) group > same [1.50ms]\n(skip) group > same\n\n"
            "1 test skipped:\n(skip) group > same\n"
        )
        self.assertTrue(same_bun_console(text, ref))
        self.assertFalse(same_bun_console(text.replace("same", "wrong", 1), ref))
        self.assertFalse(same_bun_console(text.replace("a.test.ts:", "a.ts:"), ref))
        self.assertFalse(same_bun_console(text.replace("(skip)", "(pass)", 1), ref))
        self.assertFalse(same_bun_console(text.replace("(pass)", "(pass) group > same\n(pass)"), ref))

    def test_console_summaries_and_scopes(self):
        self.assertEqual(
            normal(" Test Files  2 passed (2)\n Tests  4 passed | 3 expected fail | 1 todo (8)\n", "vitest")[
                "counts"
            ],
            [7, 0, 1],
        )
        self.assertEqual(
            normal("Test Suites: 2 passed, 2 total\nTests: 2 todo, 3 skipped, 9 passed, 14 total\n", "jest")[
                "counts"
            ],
            [9, 0, 5],
        )
        self.assertEqual(
            normal(" 3 pass\n 1 skip\n  0 fail\nRan 4 tests across 2 files. [1ms]\n", "bun")["files"], 2
        )
        r = normal(
            "bloodtest · unit tests only. Omitted package steps: yarn build, pnpm lint. Use --project for all.\n"
            "bloodtest · bun (project)\n 3 pass\n 0 fail\nRan 3 tests across 1 file.\n"
        )
        self.assertEqual(r["omitted"], ["yarn build", "pnpm lint"])
        self.assertEqual(r["engine"], "bun")

    def test_report_and_synthetic_suite_error(self):
        with TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            content = dict(
                success=True,
                numPassedTests=1,
                numFailedTests=0,
                numPendingTests=1,
                testResults=[
                    dict(
                        name="/work/a.test.ts",
                        projectName="client",
                        assertionResults=[
                            dict(title="same", ancestorTitles=["group"], status=t)
                            for t in ("passed", "pending")
                        ],
                    )
                ],
            )
            report.write_text(json.dumps(content))
            ref = read_ref(report, "vitest")
            self.assertTrue(ref["consistent"])
            self.assertEqual(ids(ref), ids(self.ref))
            content["numRuntimeErrorTestSuites"] = 1
            report.write_text(json.dumps(content))
            self.assertFalse(read_ref(report, "jest")["consistent"])

    def test_nested_bun_failures_need_exact_ids(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.xml"
            path.write_text(
                '<testsuites tests="3" failures="1" skipped="1"><testsuite name="a.test.ts">'
                '<testsuite name="outer"><testsuite name="inner"><testcase name="dup"/>'
                '<testcase name="dup"><failure message="defect"/></testcase><testcase name="later"><skipped/>'
                "</testcase></testsuite></testsuite></testsuite></testsuites>"
            )
            ref = read_ref(path, "bun")
            self.assertEqual(ref["counts"], [1, 1, 1])
            self.assertEqual(ref["tests"][0]["titles"], ["outer", "inner", "dup"])
            self.assertEqual(list(ids(ref))[1][3:], (2, "failed"))
            self.assertTrue(ref["consistent"])

    def test_bad_json_or_unknown_state_is_rejected(self):
        for text in ("", "noise\n{", "{}"):
            with self.assertRaises(ValueError):
                read_detail(text)
        for file, titles, status in [("", ["name"], "passed"), ("a", [], "passed"), ("a", ["name"], "lost")]:
            with self.assertRaises(ValueError):
                entry(file, "", titles, status)


if __name__ == "__main__":
    unittest.main()
