"""--related, --changed, --last-failed, --why and --fail-fast against the built CLI.

Every selection is compared with a fresh full run in a separate process, which
has its own cache and never sees a selection flag.
"""
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
NATIVE = ("--native",)
VITEST = ("--framework", "vitest")


def suite(module, name="n", expected=1):
    return """import {test, expect} from "vitest";
import {%s} from "%s";
test("control", () => expect(1).toBe(1));
test("value", () => expect(%s).toBe(%s));
""" % (name, module, name, json.dumps(expected))


class Project(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "project"
        self.root.mkdir()
        self.caches = base / "cache", base / "oracle"
        for cache in self.caches:
            cache.mkdir()

    def env(self, oracle=False):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "BLOODTEST_NO_CACHE"}
        cache = str(self.caches[oracle])
        return {**env, "HOME": cache, "XDG_CACHE_HOME": cache, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        return path

    def cli(self, *args, oracle=False, cwd=None):
        return subprocess.run([BIN, *args], cwd=cwd or self.root, env=self.env(oracle),
                              capture_output=True, text=True, timeout=30)

    def run_json(self, *args, engine=NATIVE, status=None, **options):
        proc = self.cli(*engine, "--json", *args, **options)
        result = json.loads(proc.stdout)
        self.assertEqual(result["engine"], "blood")
        # No report may contradict its exit status.
        self.assertEqual(proc.returncode, 1 if result["failed"] or result.get("incomplete") else 0, proc)
        if status is not None:
            self.assertEqual(proc.returncode, status, proc)
        result["stderr"] = proc.stderr
        return result

    def files(self, result, status=None):
        return {str(Path(t["file"]).relative_to(self.root)) for t in result["tests"] if status in (None, t["status"])}

    def failures(self, result):
        return sorted((t["file"], t["titles"]) for t in result["tests"] if t["status"] == "failed")

    def select(self, *flags, engine=NATIVE, status=None, files=None):
        """Run a selection and check its failures against a full run."""
        result = self.run_json(*flags, "--test-ids", engine=engine, status=status)
        full = self.run_json("--test-ids", engine=engine, oracle=True)
        self.assertEqual(self.failures(result), self.failures(full), (flags, result, full))
        self.assertEqual(sorted(result["errors"]), sorted(full["errors"]))
        if files is not None:
            self.assertEqual(self.files(result), set(files), result)
            self.assertEqual(result["files"], len(files))
        return result

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       cwd=self.root, env=self.env(), check=True, capture_output=True, timeout=10)

    def commit(self):
        if not (self.root / ".git").exists():
            self.git("init", "-q")
        self.git("add", "-A")
        # A detached maintenance job can remove maintenance.lock during fixture cleanup.
        self.git("-c", "maintenance.auto=false", "commit", "-qm", "state", "--allow-empty")

    def kinds(self, result, name=None):
        return {r["kind"] for r in result["selection_reasons"]
                if (r.get("file") == str(self.root / name) if name else "file" not in r)}

    def shared(self):
        """a and b use math.ts, b through a second module. c does not."""
        self.write("src/math.ts", "export const n = 1;")
        self.write("src/twice.ts", 'import {n} from "./math"; export const m = n * 2;')
        self.write("src/other.ts", "export const n = 1;")
        self.write("a.test.ts", suite("./src/math"))
        self.write("b.test.ts", suite("./src/twice", "m", 2))
        self.write("c.test.ts", suite("./src/other"))


class Related(Project):
    def test_transitive_imports_match_a_full_run(self):
        self.shared()
        for engine in (NATIVE, VITEST):
            with self.subTest(engine):
                self.write("src/math.ts", "export const n = 1;")
                self.select("--related", "src/math.ts", engine=engine, status=0, files=["a.test.ts", "b.test.ts"])
                self.write("src/math.ts", "export const n = 5;")
                broken = self.select("--related", "src/math.ts", engine=engine, status=1, files=["a.test.ts", "b.test.ts"])
                self.assertEqual((broken["failed"], broken["passed"], broken["unchanged_files"]), (2, 2, 1))
                self.select("--related", "src/twice.ts", "--related=src/math.ts", engine=engine, status=1)
                self.write("src/math.ts", "export const n = 1;")
                self.select("--related", self.root / "src/math.ts", engine=engine, status=0, files=["a.test.ts", "b.test.ts"])

    def test_paths_and_directories(self):
        self.shared()
        self.select("--related=src/twice.ts", files=["b.test.ts"])
        self.select("--related", "src/twice.ts", "--related", "src/other.ts", files=["b.test.ts", "c.test.ts"])
        self.select("--related", "c.test.ts", files=["c.test.ts"])
        self.select("--related", "src", files=["a.test.ts", "b.test.ts", "c.test.ts"])
        # Other paths still limit the run.
        result = self.run_json("--related", "src/math.ts", "--test-ids", "a.test.ts", "c.test.ts")
        self.assertEqual(self.files(result), {"a.test.ts"})

    def test_why_shows_the_import_chain(self):
        self.shared()
        result = self.run_json("--related", "src/math.ts", "--why")
        at = lambda *names: [str(self.root / name) for name in names]
        self.assertEqual([(r["kind"], r["file"], r["path"], r["chain"]) for r in result["selection_reasons"]], [
            ("import", *at("a.test.ts", "src/math.ts"), at("a.test.ts", "src/math.ts")),
            ("import", *at("b.test.ts", "src/math.ts"), at("b.test.ts", "src/twice.ts", "src/math.ts")),
        ])
        proc = self.cli(*NATIVE, "--related", "src/math.ts", "--why")
        self.assertEqual(proc.returncode, 0, proc)
        human = proc.stdout
        self.assertIn("WHY %s: imports" % (self.root / "b.test.ts"), human)
        self.assertIn(" -> ".join(at("b.test.ts", "src/twice.ts", "src/math.ts")), human)
        self.assertNotIn("c.test.ts", human)

    def test_default_reports_are_unchanged(self):
        self.shared()
        plain = self.run_json()
        selected = self.run_json("--related", "src")
        explained = self.run_json("--related", "src", "--why")
        self.assertEqual(set(plain), set(selected))
        self.assertEqual(set(explained) - set(plain), {"selection_reasons"})
        self.assertFalse({"selection_reasons", "incomplete", "not_run_files"} & set(plain))

    def test_unknown_dependencies_run_everything(self):
        self.shared()
        self.write("unused.ts", "export {}")
        for name in ("unused.ts", "typo.ts", "typo.test.ts"):
            result = self.select("--related", name, "--why", files=["a.test.ts", "b.test.ts", "c.test.ts"])
            self.assertEqual(self.kinds(result), {"unknown"})
            self.assertIn("Running all 3 files", result["stderr"])
            self.assertIn(name, result["stderr"])

    def test_files_read_at_run_time_are_never_left_out(self):
        self.shared()
        self.write("c.test.ts", """import {test, expect} from "vitest"; import {readFileSync} from "node:fs";
            test("source", () => expect(readFileSync("src/math.ts", "utf8")).toContain("n = 1"));""")
        self.write("src/math.ts", "export const n = 2;")
        result = self.select("--related", "src/math.ts", "--why", status=1, files=["a.test.ts", "b.test.ts", "c.test.ts"])
        self.assertEqual((self.kinds(result), self.kinds(result, "c.test.ts")), (set(), {"runtime"}))

    def test_unresolved_graph_always_runs(self):
        self.shared()
        self.write("c.test.ts", suite("./src/missing"))
        result = self.run_json("--related", "src/math.ts", "--why", status=1)
        self.assertEqual((result["files"], self.kinds(result, "c.test.ts")), (3, {"unresolved"}))
        self.assertIn("missing", result["errors"][0])

    def test_shared_setup(self):
        self.shared()
        self.write("vitest.config.mjs", 'export default {test: {setupFiles: ["./setup.ts"]}}')
        self.write("setup.ts", 'import {value} from "./src/global"; globalThis.value = value;')
        self.write("src/global.ts", "export const value = 1;")
        self.write("c.test.ts", 'import {test, expect} from "vitest"; test("global", () => expect(value).toBe(1));')
        every = ["a.test.ts", "b.test.ts", "c.test.ts"]
        self.select("--related", "src/global.ts", engine=VITEST, status=0, files=every)
        self.write("src/global.ts", "export const value = 2;")
        result = self.select("--related", "src/global.ts", "--why", engine=VITEST, status=1, files=every)
        self.assertEqual((self.kinds(result), self.kinds(result, "c.test.ts")), (set(), {"setup"}))
        self.assertEqual(result["selection_reasons"][0]["chain"],
                         [str(self.root / n) for n in ("a.test.ts", "setup.ts", "src/global.ts")])
        # An ordinary dependency still selects just its importers.
        self.run_json("--related", "src/twice.ts", engine=VITEST)
        self.assertEqual(self.run_json("--related", "src/twice.ts", engine=VITEST)["files"], 1)
        self.assertEqual(self.kinds(self.run_json("--related", "vitest.config.mjs", "--why", engine=VITEST)), {"config"})

    def test_vitest_projects(self):
        self.shared()
        self.write("vitest.config.mjs", """export default {test: {projects: [
            {test: {name: "one", include: ["a.test.ts", "c.test.ts"], setupFiles: ["./one.ts"]}},
            {test: {name: "two", include: ["a.test.ts", "b.test.ts"]}}]}}""")
        self.write("one.ts", "export {}")
        result = self.select("--related", "src/math.ts", "--why", engine=VITEST)
        self.assertEqual([(t["project"], Path(t["file"]).name) for t in result["tests"][::2]],
                         [("one", "a.test.ts"), ("two", "a.test.ts"), ("two", "b.test.ts")])
        result = self.select("--related", "one.ts", "--why", engine=VITEST)
        self.assertEqual({(r["project"], r["kind"]) for r in result["selection_reasons"]}, {("one", "setup")})
        self.assertEqual(result["files"], 2)

    def test_jest(self):
        self.shared()
        self.write("package.json", '{"jest": {"setupFilesAfterEnv": ["./setup.js"]}}')
        self.write("setup.js", "")
        for name in "abc":
            path = self.root / (name + ".test.ts")
            path.write_text(path.read_text().replace('"vitest"', '"@jest/globals"'))
        jest = ("--framework", "jest")
        self.write("src/math.ts", "export const n = 3;")
        self.select("--related", "src/math.ts", engine=jest, status=1, files=["a.test.ts", "b.test.ts"])
        self.select("--related", "setup.js", engine=jest, status=1, files=["a.test.ts", "b.test.ts", "c.test.ts"])


@unittest.skipUnless(shutil.which("git"), "requires git")
class Changed(Project):
    every = ["a.test.ts", "b.test.ts", "c.test.ts"]

    def setUp(self):
        super().setUp()
        self.shared()
        self.commit()

    def changed(self, *flags, **options):
        return self.select("--changed", *flags, **options)

    def test_replayed_edits_match_full_runs(self):
        """Break and repair one file at a time, in new processes."""
        for engine in (NATIVE, VITEST):
            for name, source, affected in (
                ("src/math.ts", "export const n = 7;", ["a.test.ts", "b.test.ts"]),
                ("src/other.ts", "export const n = 7;", ["c.test.ts"]),
                ("src/twice.ts", "export const m = 7;", ["b.test.ts"]),
                ("src/twice.ts", "throw Error('load'); export const m = 2;", None),
                ("a.test.ts", suite("./src/math", expected=2), ["a.test.ts"]),
            ):
                with self.subTest(engine=engine, name=name, source=source):
                    before = (self.root / name).read_text()
                    self.write(name, source)
                    broken = self.changed(engine=engine, status=1, files=affected)
                    self.assertEqual(broken["unchanged_files"], 3 - broken["files"])
                    # The same change, still against HEAD, without the bug.
                    self.write(name, before + "\n// repaired")
                    self.changed(engine=engine, status=0, files=affected)
                    self.write(name, before)
                    self.assertEqual(self.run_json("--changed", engine=engine, status=0)["files"], 0)

    def test_clean_tree(self):
        result = self.run_json("--changed", "--why", status=0)
        self.assertEqual((result["files"], result["unchanged_files"], result["selection_reasons"]), (0, 3, []))
        self.assertIn("No test files are affected", result["logs"])
        # Finding no tests at all is still a failure.
        for path in self.root.glob("*.test.ts"):
            path.unlink()
        self.assertIn("No runnable tests matched", self.run_json("--changed", status=1)["errors"])

    def test_staged_unstaged_and_untracked(self):
        self.write("src/other.ts", "export const n = 2;")
        self.git("add", ".")
        self.changed(status=1, files=["c.test.ts"])
        self.write("src/twice.ts", "export const m = 3;")
        self.changed(status=1, files=["b.test.ts", "c.test.ts"])
        self.commit()
        self.write("src/new.ts", "export const n = 2;")
        self.write("d.test.ts", suite("./src/new"))
        result = self.run_json("--changed", "--test-ids", status=1)
        self.assertEqual(self.files(result), {"d.test.ts"})
        # The two committed failures are not affected by the new files.
        self.assertEqual(self.run_json(oracle=True)["failed"], 3)

    def test_renames_and_deletions(self):
        self.git("mv", "src/math.ts", "src/moved.ts")
        result = self.changed("--why", status=1)
        self.assertLessEqual({"a.test.ts", "b.test.ts"}, {Path(f).name for f in
                             (r.get("file", "") for r in result["selection_reasons"])})
        # Both importers follow the rename.
        self.write("a.test.ts", suite("./src/moved"))
        self.write("src/twice.ts", 'import {n} from "./moved"; export const m = n * 2;')
        self.changed(status=0)
        self.commit()
        (self.root / "src/other.ts").unlink()
        result = self.changed("--why", status=1)
        self.assertIn("unresolved", self.kinds(result, "c.test.ts"))

    def test_deletion_that_resolves_elsewhere(self):
        self.write("src/other/index.ts", "export const n = 2;")
        self.commit()
        (self.root / "src/other.ts").unlink()
        for engine in (NATIVE, VITEST):
            result = self.changed("--why", engine=engine, status=1, files=["c.test.ts"])
            self.assertEqual(self.kinds(result, "c.test.ts"), {"deleted" if engine == NATIVE else "resolution"})

    def test_deleted_and_renamed_tests(self):
        (self.root / "a.test.ts").unlink()
        self.assertEqual(self.run_json("--changed", status=0)["files"], 0)
        self.git("mv", "b.test.ts", "z.test.ts")
        self.changed(status=0, files=["z.test.ts"])

    def test_glob_matches(self):
        self.write("locales/en.json", '{"n": 1}')
        self.write("locales/de.json", '{"n": 1}')
        self.write("c.test.ts", """import {test, expect} from "vitest";
            const all = import.meta.glob("./locales/*.json", {eager: true});
            test("locales", () => expect(Object.keys(all)).toHaveLength(2));""")
        self.commit()
        for engine in (NATIVE, VITEST):
            with self.subTest(engine):
                (self.root / "locales/de.json").unlink()
                result = self.changed("--why", engine=engine, status=1, files=["c.test.ts"])
                self.assertEqual(self.kinds(result, "c.test.ts"), {"glob"})
                self.write("locales/de.json", '{"n": 1}')
                self.write("locales/fr.json", '{"n": 1}')
                self.changed(engine=engine, status=1, files=["c.test.ts"])
                (self.root / "locales/fr.json").unlink()

    def test_configuration_and_packages_run_everything(self):
        for name, source, kind, engine in (
            ("package.json", '{"type": "module"}', "package", NATIVE),
            ("package-lock.json", "{}", "package", NATIVE),
            ("tsconfig.json", "{}", "config", NATIVE),
            ("vitest.config.mjs", 'import "./shared.mjs"; export default {}', "config", VITEST),
            ("shared.mjs", "export {}", "config", VITEST),
            ("README.md", "text", "unknown", NATIVE),
        ):
            with self.subTest(name):
                self.write("shared.mjs", "")
                self.commit()
                self.write(name, source)
                result = self.changed("--why", engine=engine, status=0, files=self.every)
                self.assertEqual(self.kinds(result), {kind})
                self.assertIn(name, result["stderr"])
                self.commit()

    def test_package_edit_changes_the_result(self):
        self.write("node_modules/pkg/one.js", "export const n = 1")
        self.write("node_modules/pkg/two.js", "export const n = 2")
        self.write("node_modules/pkg/package.json", '{"main": "one.js"}')
        self.write("c.test.ts", suite("pkg"))
        self.commit()
        self.write("node_modules/pkg/package.json", '{"main": "two.js"}')
        self.changed(status=1, files=self.every)

    def test_subdirectory_of_a_repository(self):
        self.write("packages/one/x.test.ts", suite("../../src/math"))
        self.write("packages/one/y.test.ts", suite("./own"))
        self.write("packages/one/own.ts", "export const n = 1;")
        self.commit()
        self.write("src/math.ts", "export const n = 2;")
        result = self.run_json("--changed", "--test-ids", cwd=self.root / "packages/one", status=1)
        self.assertEqual(self.files(result), {"packages/one/x.test.ts"})

    def test_combines_with_related(self):
        self.write("src/twice.ts", "export const m = 2;")
        self.changed("--related", "src/other.ts", files=["b.test.ts", "c.test.ts"])

    def test_malformed_configuration_fails(self):
        for engine, name, source in (
            (VITEST, "vitest.config.mjs", "export default {test: {"),
            (("--framework", "jest"), "jest.config.json", "{"),
            (("--config", "missing.config.ts"), "unrelated.txt", ""),
        ):
            with self.subTest(name):
                path = self.write(name, source)
                for flags in (["--changed"], ["--related", "src/math.ts"], ["--last-failed"], ["--fail-fast"]):
                    result = self.run_json(*flags, engine=engine, status=1)
                    self.assertEqual((result["passed"], result["files"]), (0, 0), result)
                    self.assertTrue(result["errors"])
                path.unlink()

    def test_outside_a_repository(self):
        shutil.rmtree(self.root / ".git")
        result = self.run_json("--changed", status=1)
        self.assertEqual(result["files"], 0)
        self.assertIn("--changed cannot read the Git changes", result["errors"][0])

    def test_watcher_reruns_the_same_files(self):
        """A running watcher and a new process agree on failures and repairs."""
        proc = subprocess.Popen([BIN, "--native", "--watch", "--json"], cwd=self.root, env=self.env(True),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 5)
        self.addCleanup(proc.kill)
        pending = b""

        def report():
            nonlocal pending
            end = monotonic() + 10
            while b"\n" not in pending:
                self.assertTrue(select.select([proc.stdout], [], [], max(0, end - monotonic()))[0], "no watch report")
                chunk = os.read(proc.stdout.fileno(), 4096)
                self.assertTrue(chunk, "the watcher exited")
                pending += chunk
            line, _, pending = pending.partition(b"\n")
            return json.loads(line)

        self.assertEqual((report()["files"], self.run_json("--changed")["files"]), (3, 0))
        for value, status in ((4, 1), ("1 // repaired", 0)):
            staged = self.write(".next", "export const n = %s\n" % value)
            staged.replace(self.root / "src/math.ts")
            watched, selected = report(), self.run_json("--changed", status=status)
            for key in ("passed", "failed", "files", "unchanged_files"):
                self.assertEqual(watched[key], selected[key], key)
            # Watch mode links modules one by one, so its stacks have other positions.
            self.assertEqual(*([e.split("\n")[0] for e in r["errors"]] for r in (watched, selected)))
            self.assertEqual(selected["files"], 2)


class LastFailed(Project):
    def setUp(self):
        super().setUp()
        self.shared()

    def last(self, *flags, **options):
        return self.run_json("--last-failed", "--why", "--test-ids", *flags, **options)

    def test_failure_repair_and_full_rerun(self):
        self.write("src/math.ts", "export const n = 2;")
        self.assertEqual(self.run_json("--test-ids", status=1)["files"], 3)
        for _ in range(2):
            result = self.last(status=1)
            self.assertEqual(self.files(result), {"a.test.ts", "b.test.ts"})
            self.assertEqual(self.kinds(result, "a.test.ts"), {"failed"})
            self.assertIn("value", result["selection_reasons"][0]["message"])
        # Repair one of the two.
        self.write("a.test.ts", suite("./src/math", expected=2))
        self.assertEqual(self.last(status=1)["failed"], 1)
        self.assertEqual(self.files(self.last(status=1)), {"b.test.ts"})
        self.write("src/math.ts", "export const n = 1;")
        self.write("a.test.ts", suite("./src/math"))
        self.assertEqual(self.files(self.last(status=0)), {"b.test.ts"})
        # An earlier pass proves nothing, so without failures everything runs.
        result = self.last(status=0)
        self.assertEqual((result["files"], self.kinds(result)), (3, {"state"}))
        self.assertFalse(list(self.caches[0].glob("**/last-failed/*")))

    def test_other_runs_update_the_failures(self):
        self.write("src/other.ts", "export const n = 2;")
        self.run_json("a.test.ts", status=0)
        self.run_json("c.test.ts", status=1)
        self.assertEqual(self.last(status=1)["files"], 1)
        # A run of other files, or of other tests in the same file, repairs nothing.
        self.run_json("a.test.ts", status=0)
        self.run_json("-t", "control", status=0)
        self.assertEqual(self.files(self.last(status=1)), {"c.test.ts"})
        self.write("src/other.ts", "export const n = 1;")
        self.run_json("c.test.ts", status=0)
        self.assertEqual(self.last(status=0)["files"], 3)

    def test_projects_and_configurations_are_separate(self):
        self.write("src/other.ts", "export const n = 2;")
        self.run_json(status=1)
        self.assertEqual(self.last(status=1)["files"], 1)
        self.assertEqual(self.last(engine=VITEST, status=1)["files"], 3)
        self.assertEqual(self.last(engine=VITEST, status=1)["files"], 1)
        copy = self.root / "copy"
        shutil.copytree(self.root / "src", copy / "src")
        shutil.copy(self.root / "c.test.ts", copy)
        shutil.copy(self.root / "a.test.ts", copy)
        self.assertEqual(self.last(cwd=copy, status=1)["files"], 2)

    def test_renamed_and_deleted_files(self):
        self.write("src/other.ts", "export const n = 2;")
        self.run_json(status=1)
        (self.root / "c.test.ts").rename(self.root / "renamed.test.ts")
        # The failure can be anywhere now. Paths elsewhere don't settle that.
        self.run_json("a.test.ts", status=0)
        result = self.last(status=1)
        self.assertEqual((result["files"], self.kinds(result)), (3, {"stale"}))
        self.assertIn("c.test.ts", result["stderr"])
        self.assertEqual(self.files(self.last(status=1)), {"renamed.test.ts"})
        (self.root / "renamed.test.ts").unlink()
        self.assertEqual(self.kinds(self.last(status=0)), {"stale"})
        self.assertEqual(self.kinds(self.last(status=0)), {"state"})

    def test_renamed_test_still_reruns(self):
        self.write("src/other.ts", "export const n = 2;")
        self.run_json("--test-ids", status=1)
        self.write("c.test.ts", suite("./src/other").replace('"value"', '"renamed"'))
        result = self.last(status=1)
        self.assertEqual([t["titles"] for t in result["tests"] if t["status"] == "failed"], [["renamed"]])
        self.assertIn("renamed", self.last(status=1)["selection_reasons"][0]["message"])

    def test_load_failures_are_remembered(self):
        self.write("c.test.ts", suite("./src/missing"))
        self.run_json(status=1)
        self.assertEqual(self.last(status=1)["files"], 1)
        self.write("src/missing.ts", "export const n = 1;")
        self.assertEqual(self.files(self.last(status=0)), {"c.test.ts"})

    def test_damaged_state_runs_everything(self):
        self.write("src/other.ts", "export const n = 2;")
        self.run_json(status=1)
        state, = self.caches[0].glob("**/last-failed/*")
        state.write_text("{")
        result = self.last(status=1)
        self.assertEqual((result["files"], self.kinds(result)), (3, {"state"}))
        self.assertIn("unreadable", result["stderr"])
        self.assertEqual(self.last(status=1)["files"], 1)


class FailFast(Project):
    def setUp(self):
        super().setUp()
        for i in range(12):
            self.write("t%02d.test.ts" % i, """import {test, expect} from "vitest";
                test("x", () => { console.log("ran %d"); expect(1).toBe(%d) });""" % (i, 2 if i == 2 else 1))

    def ran(self, result):
        return [int(line.rsplit(" ", 1)[1]) for line in result["logs"]]

    def test_stops_after_the_first_failure(self):
        result = self.run_json("--fail-fast", "--serial", status=1)
        self.assertEqual((result["passed"], result["failed"], result["files"]), (2, 1, 3))
        self.assertEqual((result["incomplete"], result["not_run_files"], self.ran(result)), (True, 9, [0, 1, 2]))
        proc = self.cli(*NATIVE, "--fail-fast", "--serial")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("INCOMPLETE 9 selected files", proc.stderr)
        full = self.run_json("--serial", status=1)
        self.assertEqual((full["files"], len(self.ran(full)), "incomplete" in full), (12, 12, False))

    def test_parallel_runs_report_what_they_skipped(self):
        for _ in range(3):
            result = self.run_json("--fail-fast", status=1)
            self.assertEqual(result["files"] + result.get("not_run_files", 0), 12)
            self.assertEqual(result["files"], len(self.ran(result)))
            self.assertEqual(result.get("incomplete", False), result["files"] < 12)

    def test_complete_runs_are_not_marked(self):
        self.write("t02.test.ts", 'import {test} from "vitest"; test("x", () => {});')
        self.assertNotIn("incomplete", self.run_json("--fail-fast", "--serial", status=0))
        self.write("t11.test.ts", 'import {test} from "vitest"; test("x", () => { throw Error("last") });')
        result = self.run_json("--fail-fast", "--serial", status=1)
        self.assertEqual((result["files"], "incomplete" in result), (12, False))

    def test_interrupted_runs_keep_earlier_failures(self):
        self.write("t09.test.ts", 'import {test} from "vitest"; test("x", () => { throw Error("late") });')
        self.run_json(status=1)
        self.run_json("--fail-fast", "--serial", status=1)
        result = self.run_json("--last-failed", "--fail-fast", "--serial", status=1)
        self.assertEqual((result["files"], result["not_run_files"]), (1, 1))
        self.assertEqual(self.run_json("--last-failed", status=1)["failed"], 2)

    def test_load_errors_and_projects(self):
        self.write("t00.test.ts", 'import "./missing"')
        self.write("vitest.config.mjs", """export default {test: {projects: [
            {test: {name: "one", include: ["t0*.test.ts"]}}, {test: {name: "two", include: ["t1*.test.ts"]}}]}}""")
        result = self.run_json("--fail-fast", "--serial", engine=VITEST, status=1)
        self.assertEqual((result["files"], result["not_run_files"], result["incomplete"]), (1, 11, True))

    def test_shared_environments_stop_between_groups(self):
        self.write("vitest.config.mjs", "export default {test: {isolate: false}}")
        result = self.run_json("--fail-fast", engine=VITEST, status=1)
        self.assertEqual(result["files"] + result.get("not_run_files", 0), 12)
        self.assertEqual(result.get("incomplete", False), result["files"] < 12)

    def test_shared_groups_stay_intact_when_selecting_files(self):
        # Clean the base fixture files from FailFast.setUp and build a shared-state pair.
        for p in list(self.root.glob("t*.test.ts")):
            p.unlink()
        self.write("state.ts", "export const state = { value: 0 };\n")
        self.write("a.test.ts", """
            import {test, expect} from "vitest";
            import {state} from "./state";
            test("mutates shared state", () => { state.value = 1; expect(state.value).toBe(1); });
        """)
        self.write("b.test.ts", """
            import {test, expect} from "vitest";
            import {state} from "./state";
            test("observes shared state", () => { expect(state.value).toBe(0); });
        """)
        self.write("vitest.config.mjs", "export default {test: {isolate: false, fileParallelism: false}};")
        full = self.run_json(engine=VITEST, status=1)
        selected = self.run_json("--related", "a.test.ts", "--why", engine=VITEST, status=1)
        self.assertEqual((selected["files"], selected["passed"], selected["failed"]),
                         (full["files"], full["passed"], full["failed"]))
        self.assertTrue(any(r["kind"] == "shared" and r["file"].endswith("b.test.ts")
                            for r in selected["selection_reasons"]), selected)


class Options(Project):
    def test_invalid_combinations_run_nothing(self):
        self.write("a.test.ts", """import {test} from "vitest"; import {writeFileSync} from "node:fs";
            test("x", () => writeFileSync("ran", ""));""")
        for args, text in (
            (["--native", "--related"], "Missing argument for --related"),
            (["--native", "--related="], "Missing argument for --related"),
            (["--native", "--related", "--why"], "Missing argument for --related"),
            (["--native", "--why"], "--why requires"),
            (["--native", "--fail-fast", "--why"], "--why requires"),
            (["--changed"], "--changed requires --native"),
            (["--project", "--last-failed"], "--last-failed requires --native"),
            (["--native", "--last-failed", "--changed"], "cannot be combined"),
            (["--native", "--last-failed", "--related", "a.ts"], "cannot be combined"),
            *((["--native", flag, mode], "cannot be combined")
              for flag in ("--changed", "--last-failed", "--fail-fast") for mode in ("--watch", "--stdin", "--hot")),
            (["--native", "--fail-fast", "--no-isolate"], "cannot be combined"),
        ):
            with self.subTest(args):
                proc = self.cli(*args, "--json")
                self.assertEqual((proc.returncode, proc.stdout), (2, ""), proc)
                self.assertIn(text, proc.stderr)
        self.assertFalse((self.root / "ran").exists())
        proc = self.cli("--help")
        self.assertEqual(proc.returncode, 0, proc)
        for flag in ("--related PATH", "--changed", "--last-failed", "--why", "--fail-fast"):
            self.assertIn("  " + flag, proc.stdout)


if __name__ == "__main__":
    unittest.main()
