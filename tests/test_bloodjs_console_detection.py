"""Compare Node's global console and inspector tasks with pure BloodJS."""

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


class ConsoleDetection(unittest.TestCase):
    def check(self, body, failure=None):
        source = """
            import assert from "node:assert/strict";
            import test from "node:test";
            import api, { Console } from "node:console";
            const createTask = console.createTask;
            test("console detection", () => {
        """ + body + "\n});\n"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "console.test.mjs"
            path.write_text(source, encoding="utf-8")

            def execute(*args):
                return subprocess.run(
                    [*args, path], cwd=tmp, capture_output=True, text=True,
                    env={"HOME": tmp, "PATH": ""}, timeout=20,
                )

            failed = int(failure is not None)
            if NODE:
                node = execute(NODE, "--test", "--test-reporter=tap")
                self.assertEqual(node.returncode, failed, node)
                self.assertIn(("not ok" if failed else "ok") + " 1 - console detection", node.stdout)
                if failure:
                    self.assertIn(failure, node.stdout)
            result = execute(BINARY, "--blood", "--json", "--test-ids")
            self.assertEqual(result.returncode, failed, result)
            report = json.loads(result.stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual((report["passed"], report["failed"], report["skipped"]),
                             (1 - failed, failed, 0), report)
            self.assertEqual([(t["titles"], t["status"]) for t in report["tests"]],
                             [(["console detection"], "failed" if failed else "passed")], report)
            if failure:
                self.assertIn(failure, " ".join(report["errors"]))

    def test_shared_console_formats_imported_methods(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "formats.test.mjs"
            path.write_text("""
                import api, { log, warn, error, info, debug } from "node:console";
                import test from "node:test";
                test("formats", () => {
                    if (api !== console || log !== console.log) throw new Error("identity");
                    log("%s", "hello");
                    warn("n=%d", 3);
                    error("error %s", "message");
                    info("value %i", 5);
                    debug("%s %%", "debug");
                    console.log("literal %%");
                });
            """, encoding="utf-8")
            result = subprocess.run([BINARY, "--blood", "--json", path], cwd=tmp,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result)
            report = json.loads(result.stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual([line.split(" > ", 1)[-1] for line in report["logs"]],
                             ["hello", "n=3", "error message", "value 5", "debug %", "literal %%"])

    def test_feature_detection_and_mutation(self):
        self.check("""
            assert.equal(api, console);
            assert.equal(createTask, api.createTask);
            for (const key of ["log", "warn", "table", "groupCollapsed", "dirxml",
                               "profile", "profileEnd", "timeStamp", "context", "createTask"]) {
                assert.equal(typeof console[key], "function");
                assert.equal(console[key].name, key);
                assert.equal(Object.hasOwn(console, key), true);
                assert.equal(key in console, true);
            }
            const other = new Console({stdout: {write() { return true; }}});
            assert.equal(typeof other.dirxml, "function");
            assert.equal(other.createTask, undefined);
            assert.equal(console.noSuchMethod, undefined);
            assert.equal("noSuchMethod" in console, false);
            assert.equal(console.noSuchMethod?.(), undefined);
            assert.throws(() => console.noSuchMethod(), TypeError);
            console.createTask = undefined;
            assert.equal(console.createTask, undefined);
            assert.equal("createTask" in console, true);
            delete console.createTask;
            assert.equal("createTask" in console, false);
            console.createTask = createTask;
            assert.equal(typeof console.createTask, "function");
        """)

    def test_task_runs_synchronously_and_forwards_results(self):
        self.check("""
            const makeTask = console.createTask;
            const task = makeTask("request");
            const other = makeTask("next");
            assert.equal(makeTask.length, 0);
            assert.equal(task.run.name, "run");
            assert.equal(task.run.length, 0);
            assert.deepEqual(Object.keys(task), ["run"]);
            assert.equal(task.run, other.run);
            let calls = 0;
            const value = {};
            const result = task.run(function () {
                calls++;
                assert.equal(this, undefined);
                assert.equal(arguments.length, 0);
                return value;
            }, "ignored");
            assert.equal(calls, 1);
            assert.equal(result, value);
            assert.equal(task.run.call(other, () => 42), 42);
            const pending = Promise.resolve(3);
            assert.equal(task.run(() => pending), pending);
            let caught;
            try { task.run(() => { throw value; }); } catch (e) { caught = e; }
            assert.equal(caught, value);
        """)

    def test_invalid_arguments_and_receivers(self):
        self.check("""
            function checkError(fn, message) {
                let caught;
                try { fn(); } catch (e) { caught = e; }
                assert.equal(caught.name, "Error");
                assert.equal(caught.message, message);
            }
            for (const name of [undefined, null, "", 42, {}]) {
                checkError(() => createTask(name), "First argument must be a non-empty string.");
            }
            const task = createTask("request");
            const run = task.run;
            checkError(() => task.run(), "First argument must be a function.");
            checkError(() => task.run({}), "First argument must be a function.");
            checkError(() => run(() => 1), "'run' called with illegal receiver.");
            checkError(() => run.call({}, () => 1), "'run' called with illegal receiver.");
        """)

    def test_uncaught_callback_error_fails_the_test(self):
        self.check('createTask("work").run(() => { throw new Error("task failed"); });',
                   failure="task failed")


if __name__ == "__main__":
    unittest.main()
