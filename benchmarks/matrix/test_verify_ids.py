"""Offline and targeted CLI checks for benchmarks/matrix/verify_ids.py."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_ids
from sources import JS, ROOT

BINARY = ROOT / "bloodtest"


def make_report(root, expected, *, engine="bloodjs", failed=(), skipped=0,
                errors=None, statuses=None, files=None, passed=None,
                failed_count=None, tests=None):
    if tests is None:
        fail_set = list(failed)
        tests = []
        for path, titles in expected.items():
            for title in titles:
                status = "passed"
                if (path, title) in fail_set:
                    fail_set.remove((path, title))
                    status = "failed"
                tests.append({
                    "file": str((root / path).resolve()),
                    "titles": title.split(" > "),
                    "status": status,
                })
        if statuses:
            for idx, status in statuses.items():
                tests[idx]["status"] = status
    if errors is None:
        errors = [f"{path} > {title}: failed" for path, title in failed]
    if files is None:
        files = len(expected)
    if passed is None:
        passed = sum(1 for item in tests if item["status"] == "passed")
    if failed_count is None:
        failed_count = sum(1 for item in tests if item["status"] == "failed")
    return {
        "engine": engine,
        "files": files,
        "passed": passed,
        "failed": failed_count,
        "skipped": skipped,
        "errors": errors,
        "tests": tests,
    }


class CheckIdsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.expected = {
            "src/a.test.js": ["suite > one", "suite > one", "suite > two"],
            "src/b.test.ts": ["solo"],
        }

    def test_valid_bloodjs_and_default_blood(self):
        report = make_report(self.root, self.expected, engine="bloodjs")
        self.assertEqual(
            verify_ids.check_ids(self.root, self.expected, report, engine="bloodjs", returncode=0),
            4,
        )
        # Existing default signature remains compatible with JSC callers.
        native = make_report(self.root, self.expected, engine="blood")
        self.assertEqual(verify_ids.check_ids(self.root, self.expected, native), 4)

    def test_valid_relative_paths_and_failures(self):
        failed = [("src/a.test.js", "suite > one")]
        report = make_report(self.root, self.expected, engine="bloodjs", failed=failed)
        report["tests"][0]["file"] = "src/a.test.js"
        self.assertEqual(
            verify_ids.check_ids(
                self.root, self.expected, report, failed=failed, engine="bloodjs", returncode=1
            ),
            4,
        )

    def test_rejects_wrong_or_missing_engine(self):
        for wrong in ("blood", "hybrid", "node", "", None, 123):
            with self.subTest(engine=wrong):
                report = make_report(self.root, self.expected, engine=wrong)
                with self.assertRaisesRegex(ValueError, "wrong engine"):
                    verify_ids.check_ids(self.root, self.expected, report, engine="bloodjs", returncode=0)

        missing = make_report(self.root, self.expected, engine="bloodjs")
        del missing["engine"]
        with self.assertRaisesRegex(ValueError, "missing report keys"):
            verify_ids.check_ids(self.root, self.expected, missing, engine="bloodjs", returncode=0)

        bloodjs_report = make_report(self.root, self.expected, engine="bloodjs")
        with self.assertRaisesRegex(ValueError, "wrong engine"):
            verify_ids.check_ids(self.root, self.expected, bloodjs_report, engine="blood", returncode=0)

    def test_rejects_missing_ids_and_duplicates(self):
        # Missing ID with summary adjusted to match so multiset check must catch it.
        report = make_report(self.root, self.expected, engine="bloodjs")
        report["tests"].pop(2)
        report["passed"] = 3
        with self.assertRaisesRegex(ValueError, "missing"):
            verify_ids.check_ids(self.root, self.expected, report, engine="bloodjs", returncode=0)

        # Duplicate replaces a missing case with identical total counts.
        dup_replace = make_report(self.root, self.expected, engine="bloodjs")
        dup_replace["tests"][2]["titles"] = ["suite", "one"]
        with self.assertRaisesRegex(ValueError, "missing"):
            verify_ids.check_ids(self.root, self.expected, dup_replace, engine="bloodjs", returncode=0)

        # Extra duplicate beyond expected multiplicity.
        dup_extra = make_report(self.root, self.expected, engine="bloodjs")
        dup_extra["tests"].append(dict(dup_extra["tests"][0]))
        dup_extra["passed"] = 5
        with self.assertRaisesRegex(ValueError, "unexpected"):
            verify_ids.check_ids(self.root, self.expected, dup_extra, engine="bloodjs", returncode=0)

        # Same failure repeated more times than expected occurrences.
        too_many_failures = make_report(self.root, self.expected, engine="bloodjs")
        with self.assertRaisesRegex(ValueError, "unknown failure"):
            verify_ids.check_ids(
                self.root,
                self.expected,
                too_many_failures,
                failed=[("src/a.test.js", "suite > two"), ("src/a.test.js", "suite > two")],
                engine="bloodjs",
                returncode=1,
            )

    def test_rejects_skips_outcomes_errors_and_exit_codes(self):
        skipped = make_report(self.root, self.expected, engine="bloodjs", skipped=1, statuses={0: "skipped"})
        with self.assertRaisesRegex(ValueError, "unexpected skips"):
            verify_ids.check_ids(self.root, self.expected, skipped, engine="bloodjs", returncode=0)

        skipped_count_only = make_report(self.root, self.expected, engine="bloodjs", skipped=1)
        with self.assertRaisesRegex(ValueError, "unexpected skips"):
            verify_ids.check_ids(self.root, self.expected, skipped_count_only, engine="bloodjs", returncode=0)

        unknown_status = make_report(self.root, self.expected, engine="bloodjs", statuses={0: "todo"})
        with self.assertRaisesRegex(ValueError, "invalid status"):
            verify_ids.check_ids(self.root, self.expected, unknown_status, engine="bloodjs", returncode=0)

        wrong_outcome = make_report(
            self.root, self.expected, engine="bloodjs", failed=[("src/a.test.js", "suite > two")]
        )
        with self.assertRaisesRegex(ValueError, "missing"):
            verify_ids.check_ids(self.root, self.expected, wrong_outcome, engine="bloodjs", returncode=0)

        unexpected_error = make_report(self.root, self.expected, engine="bloodjs", errors=["extra error"])
        with self.assertRaisesRegex(ValueError, "incorrect summary"):
            verify_ids.check_ids(self.root, self.expected, unexpected_error, engine="bloodjs", returncode=0)

        empty_error = make_report(
            self.root, self.expected, engine="bloodjs",
            failed=[("src/a.test.js", "suite > one")], errors=[""],
        )
        with self.assertRaisesRegex(ValueError, "invalid errors"):
            verify_ids.check_ids(
                self.root, self.expected, empty_error,
                failed=[("src/a.test.js", "suite > one")], engine="bloodjs", returncode=1,
            )

        for code in (1, 2, -1, False):
            with self.subTest(returncode=code):
                ok = make_report(self.root, self.expected, engine="bloodjs")
                with self.assertRaisesRegex(ValueError, "unexpected exit code"):
                    verify_ids.check_ids(self.root, self.expected, ok, engine="bloodjs", returncode=code)

        fail_zero = make_report(
            self.root, self.expected, engine="bloodjs", failed=[("src/b.test.ts", "solo")]
        )
        with self.assertRaisesRegex(ValueError, "unexpected exit code"):
            verify_ids.check_ids(
                self.root, self.expected, fail_zero,
                failed=[("src/b.test.ts", "solo")], engine="bloodjs", returncode=0,
            )

    def test_rejects_bad_paths_titles_bool_counts_and_incomplete(self):
        outside = make_report(self.root, self.expected, engine="bloodjs")
        outside["tests"][0]["file"] = str(self.root.parent / "outside.test.js")
        with self.assertRaisesRegex(ValueError, "outside root"):
            verify_ids.check_ids(self.root, self.expected, outside, engine="bloodjs", returncode=0)

        traversal = make_report(self.root, self.expected, engine="bloodjs")
        traversal["tests"][0]["file"] = "../outside.test.js"
        with self.assertRaisesRegex(ValueError, "outside root"):
            verify_ids.check_ids(self.root, self.expected, traversal, engine="bloodjs", returncode=0)

        bad_title = make_report(self.root, self.expected, engine="bloodjs")
        bad_title["tests"][0]["titles"] = ["suite", ""]
        with self.assertRaisesRegex(ValueError, "invalid titles"):
            verify_ids.check_ids(self.root, self.expected, bad_title, engine="bloodjs", returncode=0)

        bool_count = make_report(self.root, {"src/b.test.ts": ["solo"]}, engine="bloodjs")
        bool_count["passed"] = True
        with self.assertRaisesRegex(ValueError, "invalid passed"):
            verify_ids.check_ids(
                self.root, {"src/b.test.ts": ["solo"]}, bool_count, engine="bloodjs", returncode=0
            )

        incomplete = make_report(self.root, self.expected, engine="bloodjs")
        incomplete["incomplete"] = True
        with self.assertRaisesRegex(ValueError, "incomplete"):
            verify_ids.check_ids(self.root, self.expected, incomplete, engine="bloodjs", returncode=0)

        not_run = make_report(self.root, self.expected, engine="bloodjs")
        not_run["not_run_files"] = 1
        with self.assertRaisesRegex(ValueError, "not_run_files"):
            verify_ids.check_ids(self.root, self.expected, not_run, engine="bloodjs", returncode=0)


class CommandAndRunTests(unittest.TestCase):
    def test_command_separation(self):
        binary = Path("/bin/bloodtest")
        files = ["src/a.test.js", "src/b.test.js"]
        self.assertEqual(
            verify_ids.command_for(JS, binary, blood=True, files=files),
            ([binary, "--blood", "--json", "--test-ids", *files], "bloodjs", "bloodjs"),
        )
        self.assertEqual(
            verify_ids.command_for("zod", binary, blood=True, files=files),
            ([binary, "--blood", "--json", "--test-ids", *files], "bloodjs", "bloodjs"),
        )
        self.assertEqual(
            verify_ids.command_for(JS, binary, files=files),
            ([binary, "--native", "--serial", "--json", "--test-ids", "--framework", "jest", *files],
             "blood", "blood"),
        )
        self.assertEqual(
            verify_ids.command_for("zod", binary, files=files),
            ([binary, "--native", "--serial", "--json", "--test-ids", *files], "blood", "blood"),
        )
        self.assertEqual(
            verify_ids.command_for("zod", binary, vitest_config=True, files=files),
            ([binary, "--config", "configs/vitest.config.ts", "--json", "--test-ids", *files],
             "jsc-vitest", "blood"),
        )
        with self.assertRaisesRegex(ValueError, "cannot combine"):
            verify_ids.command_for("zod", binary, blood=True, vitest_config=True, files=files)

    def test_run_rejects_wrong_engine_and_invalid_json_and_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            build_root = Path(tmp).resolve()
            root = build_root / JS
            root.mkdir(parents=True)
            expected = {"src/a.test.js": ["suite > ok"]}
            wrong_report = make_report(root, expected, engine="blood")
            fake_proc = subprocess.CompletedProcess(
                args=[], returncode=0, stdout=json.dumps(wrong_report), stderr=""
            )
            with (
                mock.patch.object(verify_ids, "verify_project"),
                mock.patch.object(verify_ids, "load_expected", return_value=expected),
                mock.patch.object(verify_ids.subprocess, "run", return_value=fake_proc) as mocked_run,
            ):
                with self.assertRaisesRegex(ValueError, "wrong engine"):
                    verify_ids.run(JS, BINARY, blood=True, build_root=build_root)
                self.assertEqual(
                    mocked_run.call_args.args[0],
                    [BINARY, "--blood", "--json", "--test-ids", "src/a.test.js"],
                )

            bad_json = subprocess.CompletedProcess(args=[], returncode=1, stdout="not json", stderr="boom")
            with (
                mock.patch.object(verify_ids, "verify_project"),
                mock.patch.object(verify_ids, "load_expected", return_value=expected),
                mock.patch.object(verify_ids.subprocess, "run", return_value=bad_json),
            ):
                with self.assertRaisesRegex(ValueError, "invalid JSON \\(exit 1\\): boom"):
                    verify_ids.run(JS, BINARY, blood=True, build_root=build_root)

            write_path = build_root / "summary.json"
            with mock.patch.object(verify_ids, "run", side_effect=ValueError("mismatch")):
                code = verify_ids.main([
                    "--blood",
                    "--binary", str(BINARY),
                    "--build-root", str(build_root),
                    "--write", str(write_path),
                ])
            self.assertEqual(code, 1)
            self.assertFalse(write_path.exists())


@unittest.skipUnless(BINARY.is_file(), "requires centrally built ./bloodtest")
class RealBloodCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def _run_blood(self, *files):
        proc = subprocess.run(
            [str(BINARY), "--blood", "--json", "--test-ids", *files],
            cwd=self.root, capture_output=True, text=True, timeout=30,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_passing_duplicate_titles(self):
        (self.root / "dup.test.js").write_text(
            'describe("suite", () => {\n'
            '  test("a", () => { expect(1).toBe(1); });\n'
            '  test("a", () => { expect(2).toBe(2); });\n'
            '  test("b", () => { expect(3).toBe(3); });\n'
            '});\n',
            encoding="utf-8",
        )
        rc, report = self._run_blood("dup.test.js")
        expected = {"dup.test.js": ["suite > a", "suite > a", "suite > b"]}
        self.assertEqual(
            verify_ids.check_ids(self.root, expected, report, engine="bloodjs", returncode=rc),
            3,
        )
        with self.assertRaisesRegex(ValueError, "wrong engine"):
            verify_ids.check_ids(self.root, expected, report, engine="blood", returncode=rc)

    def test_failure_and_skip_are_strictly_caught(self):
        (self.root / "outcomes.test.js").write_text(
            'describe("suite", () => {\n'
            '  test("ok", () => { expect(1).toBe(1); });\n'
            '  test("bad", () => { expect(1).toBe(2); });\n'
            '  test.skip("later", () => { expect(1).toBe(2); });\n'
            '});\n',
            encoding="utf-8",
        )
        rc, report = self._run_blood("outcomes.test.js")
        expected = {"outcomes.test.js": ["suite > ok", "suite > bad", "suite > later"]}
        self.assertEqual(rc, 1)
        with self.assertRaisesRegex(ValueError, "unexpected skips"):
            verify_ids.check_ids(
                self.root, expected, report, failed=[("outcomes.test.js", "suite > bad")],
                engine="bloodjs", returncode=rc,
            )

    def test_failure_without_skip_matches_only_when_declared(self):
        (self.root / "fail.test.js").write_text(
            'describe("suite", () => {\n'
            '  test("ok", () => { expect(1).toBe(1); });\n'
            '  test("bad", () => { expect(1).toBe(2); });\n'
            '});\n',
            encoding="utf-8",
        )
        rc, report = self._run_blood("fail.test.js")
        expected = {"fail.test.js": ["suite > ok", "suite > bad"]}
        self.assertEqual(rc, 1)
        with self.assertRaisesRegex(ValueError, "missing"):
            verify_ids.check_ids(self.root, expected, report, engine="bloodjs", returncode=rc)
        self.assertEqual(
            verify_ids.check_ids(
                self.root, expected, report, failed=[("fail.test.js", "suite > bad")],
                engine="bloodjs", returncode=rc,
            ),
            2,
        )

    def test_top_level_error_is_rejected(self):
        (self.root / "err.test.js").write_text('throw new Error("boom");\n', encoding="utf-8")
        rc, report = self._run_blood("err.test.js")
        expected = {"err.test.js": ["suite > ok"]}
        self.assertEqual(rc, 1)
        with self.assertRaisesRegex(ValueError, "missing"):
            verify_ids.check_ids(self.root, expected, report, engine="bloodjs", returncode=rc)


if __name__ == "__main__":
    unittest.main()
