"""The JSON report against docs/json-report.schema.json, and GitHub annotations."""
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "docs/json-report.schema.json").read_text())
MODES = ("--native", "--blood", "--hybrid")
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int}

SUITE = """import {test, expect, describe, beforeAll, beforeEach} from "vitest";
describe("outer > part", () => {
  test("same", () => expect(1).toBe(1));
  test("same", () => {
    expect(2).toBe(3);
  });
  test("same", () => { throw new Error("two\\nlines"); });
});
describe("hooks", () => {
  beforeEach(() => { throw new Error("no each"); });
  test("late", () => {});
});
describe("blocked", () => {
  describe("inner", () => {
    beforeAll(() => { throw new Error("no setup"); });
    test("never", () => {});
  });
});
"""
OUTER = ["outer > part", "same"]


def check(value, schema, at="report"):
    """The keywords that the schema uses. Any other one is an error."""
    if "$ref" in schema:
        return check(value, SCHEMA["$defs"][schema["$ref"].rsplit("/", 1)[1]], at)
    for key, rule in schema.items():
        if key == "type":
            assert type(value) is TYPES[rule], f"{at}: {value!r} is no {rule}"
        elif key == "const":
            assert value == rule, f"{at}: {value!r}"
        elif key == "enum":
            assert value in rule, f"{at}: {value!r}"
        elif key == "minimum":
            assert value >= rule, f"{at}: {value!r}"
        elif key == "pattern":
            assert re.search(rule, value), f"{at}: {value!r}"
        elif key == "required":
            assert not set(rule) - set(value), f"{at} lacks {set(rule) - set(value)}"
        elif key == "properties":
            for name in rule.keys() & value.keys():
                check(value[name], rule[name], f"{at}.{name}")
        elif key == "items":
            for i, item in enumerate(value):
                check(item, rule, f"{at}[{i}]")
        else:
            assert key in ("$schema", "$id", "$defs", "title", "description"), key


class JsonReport(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "project"
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "GITHUB_")) and k not in ("BLOODTEST_NO_CACHE", "BLOODTEST_ANNOTATIONS")}
        self.env.update(HOME=str(base), XDG_CACHE_HOME=str(base / "cache"),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def write(self, name, source):
        path = self.root / name
        path.write_text(source)
        return str(path)

    def cli(self, *args, **env):
        return subprocess.run([ROOT / "bloodtest", *args], cwd=self.root, env={**self.env, **env},
                              capture_output=True, text=True, timeout=30)

    def report(self, *args, status=1, **env):
        proc = self.cli(*args, "--json", **env)
        self.assertEqual(proc.returncode, status, proc)
        self.assertEqual(proc.stdout.count("\n"), 1, proc.stdout)
        report = json.loads(proc.stdout)
        check(report, SCHEMA)
        self.assertEqual(len(report.get("failures", [])), len(report["errors"]), report)
        for failure in report.get("failures", []):
            self.assertNotRegex(failure["message"], r"(?m)^\s+at .*:\d+\)?$|^\S*@/.*:\d+$")
        self.assertNotIn("origins", report)
        self.assertNotIn("owners", report)
        return report

    def test_every_mode_matches_the_schema(self):
        path = self.write("a.test.js", SUITE)
        for mode in MODES:
            for ids in ((), ("--test-ids",)):
                with self.subTest(mode=mode, ids=ids):
                    report = self.report(mode, *ids, path)
                    failures = report["failures"]
                    self.assertEqual([f["titles"] for f in failures],
                                     [OUTER, OUTER, ["hooks", "late"], ["blocked", "inner"]])
                    self.assertEqual({f["file"] for f in failures}, {path})
                    self.assertIn("two\nlines", failures[1]["message"])
                    self.assertNotIn("same", failures[1]["message"])
                    self.assertIn("no each", failures[2]["message"])
                    self.assertIn("beforeAll", failures[3]["message"])
                    self.assertEqual(failures[0]["location"]["file"], path)
                    self.assertEqual(failures[0]["location"]["line"], 5)
                    self.assertEqual("engine" in failures[0], mode == "--hybrid")
                    if not ids:
                        self.assertNotIn("tests", report)
                        self.assertFalse([f for f in failures if "id" in f])
                        continue
                    name = f"{path} > outer > part > same"
                    self.assertEqual([t["id"] for t in report["tests"]], [
                        name, name + " #2", name + " #3", f"{path} > hooks > late", f"{path} > blocked > inner > never"])
                    self.assertEqual([f.get("id") for f in failures],
                                     [None, None, f"{path} > hooks > late", None])

    def test_passing_runs_have_no_failures(self):
        path = self.write("a.test.js", 'import {test} from "vitest"; test("a", () => {});')
        for mode in MODES:
            with self.subTest(mode=mode):
                self.assertNotIn("failures", self.report(mode, path, status=0))

    def test_failures_without_a_test(self):
        self.write("broken.js", "export const x = ;\n")
        sources = {
            "syntax.test.js": 'import {test} from "vitest";\ntest("x", () => {\n  const = 3;\n});\n',
            "missing.test.js": 'import {test} from "vitest";\nimport {a} from "./nowhere";\ntest("x", () => a());\n',
            "import.test.js": 'import {test} from "vitest";\nimport {x} from "./broken";\n\ntest("x", () => x);\n',
        }
        for name, source in sources.items():
            path = self.write(name, source)
            for mode in MODES:
                with self.subTest(mode=mode, name=name):
                    failure, = self.report(mode, "--test-ids", path)["failures"]
                    self.assertEqual((failure["file"], failure["titles"]), (path, []))
                    self.assertNotIn("id", failure)
                    at = failure.get("location")
                    if name == "syntax.test.js":
                        self.assertEqual((at["file"], at["line"]), (path, 3))
                    elif at and name == "import.test.js":
                        # Never blame the importer for a line of its import.
                        self.assertEqual((at["file"], at["line"]), (str(self.root / "broken.js"), 1))
        failure, = self.report("--blood", "absent.test.js")["failures"]
        self.assertEqual((failure["file"], failure["titles"], failure["stack"]), ("", [], []))

    def test_a_line_of_another_module_is_not_guessed(self):
        helper = self.write("helper.js", 'export function boom() {\n\n\n  throw new TypeError("deep");\n}\n')
        path = self.write("a.test.js", 'import {test} from "vitest";\nimport {boom} from "./helper";\ntest("a", () => boom());\n')
        for mode in MODES:
            with self.subTest(mode=mode):
                report = self.report(mode, path)
                failure, = report["failures"]
                self.assertIn("deep", failure["message"])
                at = failure["location"]
                self.assertEqual((at["file"], at["line"]), (helper, 4))

    def test_every_adapter_reports_titles(self):
        nested = 'describe("a > b", () => { test("c", () => { throw new Error("no"); }); });'
        cases = {
            "jest": (nested, ["a > b", "c"]),
            "bun": ('import {test, describe} from "bun:test";' + nested, ["a > b", "c"]),
            "mocha": ('describe("a > b", () => { it("c", () => { throw new Error("no"); }); });', ["a > b", "c"]),
            "rstest": ('import {test, describe} from "@rstest/core";' + nested, ["a > b", "c"]),
            "deno": ('Deno.test("a > b", async t => { await t.step("c", () => { throw new Error("no"); }); });', ["a > b", "c"]),
            "": ('import {test} from "node:test";'
                 'test("a > b", async t => { await t.test("c", () => { throw new Error("no"); }); });', ["a > b", "c"]),
            "ava": ('import test from "ava"; test("a > b", t => t.is(1, 2));', ["a > b"]),
            "ava hook": ('import test from "ava"; test.afterEach.always(() => { throw new Error("no"); });'
                         'test("a > b", t => t.is(1, 2));', ["a > b"]),
        }
        for name, (source, titles) in cases.items():
            path = self.write("a.test.js", source)
            framework = ("--framework", name) if name not in ("", "ava", "ava hook") else ()
            for mode in ("--native", "--blood"):
                with self.subTest(name=name, mode=mode):
                    report = self.report(mode, *framework, "--test-ids", path)
                    # A parent also fails for its subtest. A hook of AVA fails for its test.
                    failures = report["failures"] if name == "ava hook" else report["failures"][:1]
                    self.assertEqual(len(failures), 2 if name == "ava hook" else 1, report)
                    for failure in failures:
                        self.assertEqual(failure["titles"], titles, report)
                        self.assertEqual(failure["id"], f"{path} > " + " > ".join(titles))
                        self.assertIn(failure["id"], [t["id"] for t in report["tests"] if t["status"] == "failed"])
                        self.assertFalse(failure["message"].startswith("a > b"), failure)

    def test_hooks_of_a_suite_or_file_have_no_test(self):
        boom = '() => { throw new Error("no"); }'
        suite = f'test("a", {boom}); describe("a", () => {{ beforeAll({boom}); test("b", () => {{}}); }});'
        for mode in MODES:
            with self.subTest(mode=mode):
                path = self.write("a.test.js", 'import {test, describe, beforeAll} from "vitest";' + suite)
                failures = self.report(mode, "--test-ids", path)["failures"]
                self.assertEqual([(f["titles"], f.get("id")) for f in failures], [(["a"], f"{path} > a"), (["a"], None)])
                path = self.write("a.test.js", f'import test from "ava"; test.before({boom}); test("a", t => t.pass());')
                failure, = self.report(mode, "--test-ids", path)["failures"]
                self.assertEqual((failure["titles"], failure.get("id")), ([], None))
        path = self.write("a.test.js", f'describe("s", () => {{ before({boom}); it("b", () => {{}}); }});')
        failure, = self.report("--native", "--framework", "mocha", "--test-ids", path)["failures"]
        self.assertEqual((failure["titles"], failure.get("id")), (["s"], None))

    def test_vitest_projects_and_global_setup(self):
        path = self.write("a.test.js", 'import {test} from "vitest"; test("x", () => { throw new Error("no"); });')
        project = '{test:{name:"%s",include:["a.test.js"]}}'
        self.write("vitest.config.js", "export default {test:{projects:[%s,%s]}}" % (project % "one", project % "two"))
        for mode in ("--native", "--blood"):
            with self.subTest(mode=mode):
                failures = self.report(mode, "--config", "vitest.config.js", "--test-ids")["failures"]
                self.assertEqual([(f["project"], f["id"]) for f in failures],
                                 [(name, f"[{name}] {path} > x") for name in ("one", "two")])
                self.assertTrue(all("no" in f["message"] and "[" not in f["message"] for f in failures))
        setup = self.write("setup.js", 'export default () => { throw new Error("no database"); }')
        self.write("vitest.config.js", 'export default {test:{globalSetup:"./setup.js"}}')
        failure, = self.report("--framework", "vitest")["failures"]
        self.assertEqual((failure["file"], failure["titles"]), (setup, []))

    def test_project_runner_only_has_the_version(self):
        self.write("package.json", '{"type":"module","scripts":{"test":"node --test"}}')
        self.write("a.test.js", 'import test from "node:test"; test("a", () => {});')
        proc = self.cli("--project", "--json")
        report = json.loads(proc.stdout)
        check(report, SCHEMA)
        self.assertEqual((proc.returncode, report["passed"]), (0, 1), proc)

    def annotations(self, *args, **env):
        proc = self.cli(*args, **{"GITHUB_ACTIONS": "true", "GITHUB_WORKSPACE": str(self.root), **env})
        self.assertEqual(proc.returncode, 1, proc)
        return [line for line in proc.stdout.splitlines() if line.startswith("::")]

    def test_annotations(self):
        path = self.write("a,b.test.js", 'import {test} from "vitest";\ntest("50%: x", () => {\n  throw new Error("one\\ntwo: 5%");\n});\n')
        for mode in MODES:
            with self.subTest(mode=mode):
                line, = self.annotations(mode, path)
                self.assertRegex(line, r"^::error file=a%2Cb\.test\.js,line=\d+(,col=\d+)?,title=50%25%3A x::.*one%0Atwo: 5%25$")
                self.assertEqual(self.annotations(mode, path, BLOODTEST_ANNOTATIONS="0"), [])
                self.assertEqual(self.annotations(mode, path, GITHUB_ACTIONS="false"), [])
                self.report(mode, path, GITHUB_ACTIONS="true")

    def test_annotations_are_capped(self):
        path = self.write("a.test.js", 'import {test} from "vitest";\nfor (let i = 0; i < 53; i++) test("t" + i, () => { throw new Error("no"); });\n')
        for mode in ("--native", "--blood"):
            with self.subTest(mode=mode):
                lines = self.annotations(mode, path)
                self.assertEqual(sum(line.startswith("::error ") for line in lines), 50)
                self.assertEqual(len(lines), 51)
                self.assertIn("3 more failures", lines[-1])

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       cwd=self.root, env=self.env, check=True, capture_output=True)

    def test_edit_changed_last_failed_loop(self):
        good = "export const add = (a, b) => a + b;\n"
        self.write("math.js", good)
        math = self.write("math.test.js", 'import {test, expect} from "vitest";\nimport {add} from "./math";\ntest("adds", () => expect(add(1, 2)).toBe(3));\n')
        self.write("other.test.js", 'import {test} from "vitest";\ntest("other", () => {});\n')
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "start")
        for mode in MODES:
            with self.subTest(mode=mode):
                self.write("math.js", good.replace("+", "-"))
                changed = self.report(mode, "--changed")
                self.assertEqual((changed["files"], changed["unchanged_files"]), (1, 1), changed)
                self.assertEqual((changed["failures"][0]["file"], changed["failures"][0]["titles"]), (math, ["adds"]))
                failed = self.report(mode, "--last-failed")
                self.assertEqual((failed["files"], failed["failures"][0]["file"]), (1, math))
                self.write("math.js", good)
                fixed = self.report(mode, "--last-failed", status=0)
                self.assertEqual((fixed["files"], fixed["passed"]), (1, 1))
                # Nothing is recorded any more, so everything runs.
                self.assertEqual(self.report(mode, "--last-failed", status=0)["files"], 2)


if __name__ == "__main__":
    unittest.main()
