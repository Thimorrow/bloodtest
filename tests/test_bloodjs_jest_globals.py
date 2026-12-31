"""Jest's globalSetup and globalTeardown run once around the files of a run."""

import json
import subprocess
import unittest

from test_bloodjs_project_command import BIN, PASS, ProjectCase

LOG = 'const fs = require("node:fs"), path = require("node:path"); const log = text => fs.appendFileSync(path.join(__dirname, "log"), text + "\\n");'


def hook(text, body=""):
    return f'{LOG} module.exports = async (globalConfig, projectConfig) => {{ log("{text}"); {body} }};'


class JestGlobals(ProjectCase):
    def package(self, **config):
        return {"scripts": {"test": "jest"}, "jest": config}

    def run_hooks(self, files, code=0, *args):
        root = self.project(files)
        status, report = self.run_project(root, *args)
        self.assertEqual(status, code, report)
        log = root / "log"
        return report, log.read_text().split() if log.exists() else []

    def test_both_run_once_and_share_state_that_tests_do_not_see(self):
        test = f"""{LOG}
            test("ok", () => {{ log("test"); expect([process.env.PORT, process.env.GONE, typeof shared]).toEqual(["99", undefined, "undefined"]); }});"""
        files = {
            "package.json": {**self.package(globalSetup="<rootDir>/setup.js", globalTeardown="./down.ts"), "scripts": {"test": "GONE=1 jest"}},
            "setup.js": hook("setup", """await new Promise(done => setTimeout(done, 5));
                if (globalConfig.rootDir !== __dirname || projectConfig.rootDir !== __dirname) throw new Error("rootDir");
                globalThis.shared = "state"; process.env.PORT = 99; delete process.env.GONE; console.log("prepared");"""),
            "down.ts": """import { appendFileSync } from "node:fs";
                appendFileSync(__dirname + "/log", "load\\n");
                export default async function (): Promise<void> { appendFileSync("log", (globalThis as any).shared + "\\n"); }""",
            "a.test.js": test, "b.test.js": test,
        }
        report, log = self.run_hooks(files)
        self.assertEqual((report["passed"], log), (2, ["setup", "test", "test", "load", "state"]), report)
        self.assertIn("prepared", report["logs"])
        root = self.project(files)
        proc = subprocess.run([BIN, "--blood", "--vitest-cases"], cwd=root, text=True, capture_output=True, timeout=30)
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["summary"]["passed"]), (0, 2), proc)
        self.assertEqual((root / "log").read_text().split(), log)

    def test_a_setup_can_delete_default_variables(self):
        names = ["NODE_ENV", "PATH", "HOME", "TMPDIR", "TZ"]
        body = "".join(f"delete process.env.{name};" for name in names)
        test = f"""test("ok", () => expect({json.dumps(names)}.filter(name => name in process.env)).toEqual(%s));"""
        project = {"displayName": "a", "globalSetup": "./setup.js"}
        for config, setup, left in (
            ({"globalSetup": "./setup.js"}, body, []),
            ({"projects": [project]}, body, []),
            ({"globalSetup": "./setup.js"}, body + 'process.env.NODE_ENV = "again";', ["NODE_ENV"]),
        ):
            with self.subTest(config=config, left=left):
                report, _ = self.run_hooks({
                    "package.json": self.package(**config), "setup.js": hook("setup", setup), "a.test.js": test % json.dumps(left),
                })
                self.assertEqual(report["passed"], 1, report)

    def test_a_failed_setup_runs_no_test_and_no_teardown(self):
        for body, reason in (
            ('throw new TypeError("no database")', "no database"),
            ('throw "text"', "'text'"),
            ("globalConfig.maxWorkers", "Unsupported globalConfig.maxWorkers"),
            ("setInterval(() => {}, 100)", "leaves a server, timer or child process open"),
        ):
            with self.subTest(body=body):
                report, log = self.run_hooks({
                    "package.json": self.package(globalSetup="./setup.js", globalTeardown="./down.js"),
                    "setup.js": hook("setup", body), "down.js": hook("down"), "a.test.js": PASS,
                }, 1)
                self.assertEqual((log, report["passed"], report["failed"], len(report["errors"])), (["setup"], 0, 1, 1), report)
                self.assertRegex(report["errors"][0], r"Jest: Got error running globalSetup - .*/setup\.js, reason: ")
                self.assertIn(reason, report["errors"][0])

    def test_a_failed_teardown_and_a_wrong_export_fail_the_run(self):
        for source, reason in ((hook("down", 'throw new Error("still busy")'), "still busy"),
                               ("module.exports = {};", "globalTeardown file must export a function at")):
            with self.subTest(reason=reason):
                report, _ = self.run_hooks({
                    "package.json": self.package(globalTeardown="./down.js"), "down.js": source, "a.test.js": PASS}, 1)
                self.assertEqual((report["passed"], report["failed"], len(report["errors"])), (1, 1, 1), report)
                self.assertIn("Jest: Got error running globalTeardown - ", report["errors"][0])
                self.assertIn(reason, report["errors"][0])

    def test_projects_run_each_file_once_and_only_with_a_selected_test(self):
        project = lambda name, setup: {"displayName": name, "testMatch": [f"**/{name}/*.js"], "globalSetup": setup}
        report, log = self.run_hooks({
            "package.json": self.package(globalSetup="./root.js", projects=[project("a", "./one.js"), project("b", "./one.js"), project("none", "./two.js")]),
            "one.js": hook("one"), "two.js": hook("two"), "root.js": hook("root"), "a/x.js": PASS, "b/x.js": PASS,
        })
        self.assertEqual((report["passed"], log), (2, ["one", "root"]), report)

    def test_a_missing_file_fails_like_any_configuration_error(self):
        report, _ = self.run_hooks({"package.json": self.package(globalSetup="./absent.js"), "a.test.js": PASS}, 1)
        self.assertIn("absent.js", "\n".join(report["errors"]))


if __name__ == "__main__":
    unittest.main()
