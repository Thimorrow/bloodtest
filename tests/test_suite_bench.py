"""Verify that the Bun comparison rejects incomplete or mislabeled results."""

import importlib.util
import io
import itertools
import json
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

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

    def test_cold_requires_compilation_only_for_jsc(self):
        mixed = dict(GOOD, engine="hybrid", bloodjs_files=["a"], jsc_files=["b"])
        for report in (GOOD, mixed):
            with self.subTest(engine=report["engine"]):
                suite.validate(dict(report, compiled=1), (3, 2), report["engine"], "cold")
                with self.assertRaisesRegex(ValueError, "empty cache"):
                    suite.validate(report, (3, 2), report["engine"], "cold")
        suite.validate(dict(GOOD, engine="hybrid", bloodjs_files=["a", "b"]), (3, 2), "hybrid", "cold")
        suite.validate(dict(GOOD, engine="bloodjs"), (3, 2), "bloodjs", "cold")

    def run_benchmark(self, run, *options):
        output = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch.object(suite, "BIN", PATH))
            stack.enter_context(patch.object(suite.shutil, "which", return_value="bun"))
            stack.enter_context(patch.object(suite.platform, "platform", return_value="test"))
            stack.enter_context(patch.object(suite.sp, "run", side_effect=run))
            stack.enter_context(patch.object(suite.sp, "check_output", return_value="1"))
            clock = itertools.count(0, 1_000_000)
            stack.enter_context(patch.object(suite.time, "perf_counter_ns", side_effect=clock))
            stack.enter_context(patch.object(suite.sys, "argv", ["suite.py", "--runs", "2", *options]))
            stack.enter_context(patch.object(suite.sys, "stdout", output))
            suite.main()
        return json.loads(output.getvalue())

    def test_cold_private_homes_and_generated_repair(self):
        homes, roots, calls = set(), set(), []

        def run(cmd, *, env, cwd, **kwargs):
            roots.add(cwd)
            home = Path(env["HOME"])
            self.assertEqual(env["XDG_CACHE_HOME"], str(home))
            self.assertEqual(env["BUN_RUNTIME_TRANSPILER_CACHE_PATH"], str(home))
            self.assertNotIn("BLOODTEST_NO_CACHE", env)
            self.assertNotIn(home, homes)
            homes.add(home)
            self.assertEqual(list(home.iterdir()), [])
            (home / "cache").touch()
            broken = "a - b" in (cwd / "add.ts").read_text()
            bun = cmd[0] == "bun"
            calls.append((bun, broken))
            if bun:
                self.assertEqual(cmd[1:], ["test", "--only-failures", "--isolate", "."])
                output = " 2 fail\n" if broken else SUMMARY.replace("3", "2")
            else:
                self.assertEqual(cmd[1:], ["--native", "--json", "--no-isolate", "--", "."])
                self.assertEqual(env["PATH"], "")
                report = dict(GOOD, passed=2, compiled=1)
                if broken:
                    report.update(passed=0, failed=2, errors=["a > row 0: bad", "b > row 1: bad"])
                output = json.dumps(report)
            return suite.sp.CompletedProcess(cmd, int(broken), output.encode(), b"")

        with patch.dict(suite.os.environ, BLOODTEST_NO_CACHE="1", BUN_RUNTIME_TRANSPILER_CACHE_PATH="0"):
            result = self.run_benchmark(run, "--cold", "--many", "2", "--isolate", "--shared")
        self.assertEqual(len(roots), 1)
        self.assertFalse(any(home.exists() for home in homes))
        self.assertEqual(calls[:6], [(bun, broken) for broken in (False, True, False) for bun in (True, False)])
        self.assertEqual(calls[6:], [(bun, False) for bun in (True, False, False, True)])
        self.assertIs(result["cold"], True)
        self.assertEqual(set(result["runners"]), {"bun", "bloodtest"})
        for row in result["runners"].values():
            self.assertEqual(row["samples_ms"], [1, 1])
        self.assertIs(result["faster"], False)

    def test_normal_cache_modes_and_cold_failures(self):
        def run(cmd, *, env, **kwargs):
            if cmd[0] == "bun":
                return suite.sp.CompletedProcess(cmd, 0, SUMMARY.encode(), b"")
            report = dict(GOOD, compiled=int(env.get("BLOODTEST_NO_CACHE", "0")))
            if "--blood" in cmd:
                report["engine"] = "bloodjs"
            return suite.sp.CompletedProcess(cmd, 0, json.dumps(report).encode(), b"")

        result = self.run_benchmark(run, ".")
        self.assertIs(result["cold"], False)
        self.assertEqual(set(result["runners"]), {"bun", "bloodtest", "uncached"})
        with self.assertRaisesRegex(ValueError, "empty cache"):
            self.run_benchmark(run, "--cold", ".")
        with self.assertRaisesRegex(SystemExit, "^1$"):
            self.run_benchmark(run, "--cold", "--engine", "blood", "--require-faster", ".")
        with self.assertRaisesRegex(ValueError, "bun exited 2"):
            self.run_benchmark([suite.sp.CompletedProcess(["bun"], 2, b"", b"failed")], "--cold", ".")


if __name__ == "__main__":
    unittest.main()
