"""Self-contained checks for false greens in project comparisons."""

from collections import Counter
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from controls import mismatch
import measure_projects
from measure_projects import entry, ids, native_route, normal, read_detail, read_ref, validate_report, verdict
import replay
import report
from report import cases, same_bun_console
import setup
import verify_sample
import workspace
from workspace import cohort, read, selected, sha, write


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
        # A lane that never ran has no digest. The others are still compared.
        self.native = {"lane": "native", "blocked": "sandbox"}
        self.assertTrue(self.verify()["normal"])
        self.detail["inputDigest"] = "changed"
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
        swapped = "a.test.ts:\n(skip) group > same\n(pass) group > same [1.50ms]\n"
        self.assertFalse(same_bun_console(swapped, ref))

    def test_the_control_requires_its_own_mismatch(self):
        for text in (
            "AssertionError: expected 9 to be 6 // Object.is equality",
            "Expected: \x1b[32m6\x1b[39m\nReceived: \x1b[31m9\x1b[39m",
            "cart.test.ts > checkout > price: line 4: expected 9 toBe 6",
        ):
            self.assertTrue(mismatch(["suite failed", text]))
        for text in ("TypeError: x.toFixed is not a function", "expected 9 to be 60", "expected 6 to be 9", ""):
            self.assertFalse(mismatch([text]))

    def test_the_candidate_file_gives_the_sample(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(verify_sample.verify(workspace.HERE / "candidates.json"), cohort())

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


class StageTests(unittest.TestCase):
    """Stages, installations and archives on disk, without any project."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.q = Path(tmp.name).resolve()
        (self.q / "staging").mkdir()
        for module in (workspace, measure_projects, replay, report, setup):
            self.enterContext(patch.object(module, "Q", self.q))
        self.project = next(e for e in cohort() if e["id"] == "V01")

    def lane(self, stage, name, text="", **values):
        folder = self.q / "measure" / stage / "V01" / name
        folder.mkdir(parents=True)
        (folder / "console.log").write_text(text)
        write(folder / "result.json", {"lane": name, "consoleDigest": sha(text.encode()), **values})
        return folder

    def test_a_failed_setup_stays_in_the_report(self):
        with patch.object(setup, "setup_one", side_effect=RuntimeError("no space")):
            self.assertEqual(setup.prepare(self.project, False)["error"], "no space")
        write(self.q / "measure/first/binaries.json", {"plain": "a"})
        row = measure_projects.evaluate(self.project, self.q / "measure/first", None, None, 1)
        self.assertEqual((row["blocked"], row["normal"], row["native"]), ("setup", False, False))
        result = report.summarize(self.project, "first", report.rows_from("first", "V01"), {})
        self.assertEqual((result["status"], result["engine"], result["nativeReason"]), ("blocked", "unresolved", "setup"))
        self.assertEqual(report.stats([result])["states"], {"blocked": 1})
        opts = type("Options", (), {"reference": "first", "stage": "second"})
        self.assertEqual(replay.rerun(opts, self.project), row)
        write(self.q / "setup/V01/state.json", {"ok": True})
        with self.assertRaisesRegex(ValueError, "unexecuted lanes"):
            report.validate_lanes(self.project, "first", report.rows_from("first", "V01"))

    def test_a_replay_reads_inherited_lanes_from_their_stage(self):
        for native_only in (False, True):
            old, new = f"old{native_only}", f"new{native_only}"
            write(self.q / "measure" / new / "binaries.json", {"reference": old, "nativeOnly": native_only})
            write(self.q / "measure" / new / "V01/verdict.json", {"id": "V01"})
            own = {"native"} if native_only else {"plain", "diagnostic", "native"}
            tests = [dict(name="/work/a.test.ts", assertionResults=[dict(title="same", status="passed")])]
            structured = dict(
                success=True, numPassedTests=1, numFailedTests=0, numPendingTests=0, testResults=tests
            )
            common = dict(cmd=["x"], clean=True, changed=[], createdSnapshots=[], inputDigest="same")
            for name in report.LANES:
                cmd = {"plain": ["bloodtest"], "native": ["/opt/bin/bloodtest", "--blood", "--json", "--test-ids"]}
                values = {**common, "cmd": cmd.get(name, ["x"])}
                if name == "reference":
                    values["tests"] = [entry("a.test.ts", "", ["same"], "passed")]
                folder = self.lane(new if name in own else old, name, "from " + name, **values)
                if name == "reference":
                    (folder / "results").write_text(json.dumps(structured))
            runs = report.rows_from(new, "V01")
            self.assertEqual(list(runs), list(report.LANES))
            report.validate_lanes(self.project, new, runs)
            for name in report.LANES:
                text = (report.lane_folder(new, "V01", name) / "console.log").read_text()
                self.assertEqual(text, "from " + name)

    def test_builds_of_a_native_only_replay(self):
        inherited = {"plain": "a", "diagnostic": "a", "native": "b", "nativeOnly": True}
        report.check_builds(inherited, "b")
        report.check_builds({"plain": "a", "diagnostic": "a"}, "a")
        for builds, controlled in [
            (inherited, "a"),
            ({**inherited, "diagnostic": "c"}, "b"),
            ({**inherited, "nativeOnly": False}, "b"),
            ({"plain": "a", "diagnostic": "a"}, "b"),
        ]:
            with self.assertRaisesRegex(ValueError, "Control binary mismatch"):
                report.check_builds(builds, controlled)

    def test_every_route_has_a_label(self):
        self.assertIn(native_route("hybrid", ["a"], ["a"], 2), report.LABELS)

    def test_unknown_projects_are_rejected(self):
        self.assertEqual([e["id"] for e in selected(["V01", "B10"])], ["V01", "B10"])
        self.assertEqual(len(selected([])), 50)
        for wrong in (["V99"], ["V01", "V99"], ["V01", "V01"]):
            with self.assertRaisesRegex(ValueError, "Unknown or repeated"):
                selected(wrong)

    def test_an_interrupted_installation_is_repeated(self):
        source = self.q / "projects/V01"
        (source / "packages/a").mkdir(parents=True)
        write(self.q / "sources/V01.json", {})
        installs = []

        def install(folder, *args, **kwargs):
            installs.append(folder)
            for name in ("", "packages/a/"):
                write(folder / (name + "node_modules/vitest/package.json"), {"version": str(len(installs))})
            return {"exit": 0, "tail": ""}

        rename = Path.rename

        def interrupted(path, target):
            if "packages" in path.parts:
                raise KeyboardInterrupt
            return rename(path, target)

        with patch.object(setup, "sandbox", install), patch.object(setup.shutil, "disk_usage") as disk:
            disk.return_value.free = 1 << 60
            with patch.object(Path, "rename", interrupted), self.assertRaises(KeyboardInterrupt):
                setup.setup_one(self.project)
            self.assertTrue((source / "node_modules").is_dir())
            state = setup.setup_one(self.project)
        self.assertTrue(state["ok"])
        self.assertEqual(state["version"], "2")
        for name in ("", "packages/a/"):
            self.assertEqual(read(source / (name + "node_modules/vitest/package.json"))["version"], "2")

    def test_archive_links_stay_inside_the_folder(self):
        def unpack(links):
            shutil.rmtree(self.q / "case", ignore_errors=True)
            (self.q / "case/outside").mkdir(parents=True)
            path = self.q / "case/source.tgz"
            with tarfile.open(path, "w:gz") as tar:
                file = tarfile.TarInfo("root/lib/a.js")
                tar.addfile(file, io.BytesIO())
                for name, target in links:
                    link = tarfile.TarInfo("root/" + name)
                    link.type, link.linkname = tarfile.SYMTYPE, target
                    tar.addfile(link)
            with patch.object(workspace, "archive", return_value=path):
                return workspace.extract({}, self.q / "case/project")

        self.assertEqual(unpack([("b.js", "lib/a.js"), ("lib/up", "..")])["b.js"], "link:lib/a.js")
        for links in (
            [("d1", "."), ("d2", "d1/../outside"), ("d2/new", "../safe")],
            [("d2", "d1/../outside"), ("d1", ".")],
        ):
            with self.assertRaisesRegex(ValueError, "External link"):
                unpack(links)
            self.assertEqual(list((self.q / "case/outside").iterdir()), [])

    def test_lanes_cannot_write_to_the_shared_installation(self):
        shared = self.q / "projects/V01/node_modules"
        shared.mkdir(parents=True)
        bwrap = self.q / "bwrap"
        bwrap.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        bwrap.chmod(0o755)
        (self.q / "work/V01").mkdir(parents=True)
        with patch.object(workspace, "BWRAP", bwrap):
            workspace.sandbox(
                self.q / "work/V01", self.q / "out", ["true"], dependencies=[(shared, Path("node_modules"))]
            )
        args = (self.q / "out/console.log").read_text().splitlines()
        at = args.index(str(shared))
        self.assertEqual(args[at - 1 : at + 3], ["--overlay-src", str(shared), "--tmp-overlay", "/work/node_modules"])
        self.assertEqual(args.count(str(shared)), 1)


if __name__ == "__main__":
    unittest.main()
