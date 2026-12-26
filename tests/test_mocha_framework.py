"""Explicit native framework selection must never start a package runner."""

import json
import os
import select
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class FrameworkSelection(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="native framework ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {**os.environ, "PATH": "", "HOME": str(self.root),
                    "XDG_CACHE_HOME": str(self.root / ".cache")}
        (self.root / "package.json").write_text('{"scripts":{"test":"mocha"}}')
        self.file = self.root / "one.test.cjs"
        self.file.write_text("""
            const assert = require("node:assert/strict");
            describe("body", function () {
              beforeEach(function (done) { this.n = 3; done(); });
              it("observe", function (done) {
                assert.equal(this.n, 3);
                assert.equal(globalThis.it, it);
                assert.equal(it, require("mocha").it);
                done();
              });
            });
        """)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            [BIN, "--json", *args], cwd=self.root, env=self.env,
            capture_output=True, text=True, timeout=12, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        if status == 2:
            self.assertIn("--framework", proc.stderr, proc)
            self.assertEqual(proc.stdout, "")
            return
        return json.loads(proc.stdout)

    def check_counts(self, report, passed, failed=0):
        self.assertEqual(
            [report[k] for k in ("engine", "passed", "failed", "skipped")],
            ["blood", passed, failed, 0], report,
        )

    def test_isolated_globals_and_imports(self):
        self.check_counts(self.cli("--framework", "mocha"), 1)
        self.check_counts(self.cli("--native", "--framework=mocha", "--serial"), 1)
        # No opt-in: the shared zero-argument API must remain unchanged.
        self.check_counts(self.cli("--native", status=1), 0, 1)
        self.file.write_text('require("mocha").it("works", done => done());')
        self.check_counts(self.cli("--native"), 1)

    def test_unknown_missing_duplicate_and_incompatible_arguments(self):
        for args in [
            ("--framework",), ("--framework", ""), ("--framework=",),
            ("--framework", "unknown"), ("--framework=other",),
            ("--framework=mocha", "--framework", "mocha"),
            ("--framework", "mocha", "--config", "vitest.config.js"),
        ] + [("--framework=mocha", flag) for flag in (
            "--project", "--hybrid", "--blood", "--hot", "--parallel", "--no-isolate",
        )]:
            with self.subTest(args=args):
                self.cli(*args, status=2)

    def test_separate_globals_in_each_file(self):
        for i in range(3):
            (self.root / f"{i}.spec.ts").write_text("""
                if (globalThis.used) throw Error("shared");
                globalThis.used = true;
                suite("tdd", function () {
                  setup(function (done: Function) { done(); });
                  test("callback", (done: Function) => done());
                });
            """)
        self.check_counts(self.cli("--framework=mocha"), 4)

    def test_file_identity_in_isolated_and_shared_runs(self):
        self.file.unlink()
        for i in range(4):
            path = self.root / f'case "{i}".test.cjs'
            path.write_text(f"""
                const {{ it }} = require("mocha");
                it("file identity", function () {{
                  if (this.test.file !== {json.dumps(str(path))}) throw Error(this.test.file);
                }});
            """)
        self.check_counts(self.cli("--native"), 4)
        self.check_counts(self.cli("--native", "--serial", "--no-isolate"), 4)

    def test_only_declared_mocha_pending_can_finish_without_running_tests(self):
        self.file.write_text("""
            it.skip("todo", () => { throw Error("not called") });
            describe("offline", () => {
              before(function () { this.skip() });
              it("also pending", () => { throw Error("not called") });
            });
        """)
        report = self.cli("--framework", "mocha")
        self.assertEqual((report["passed"], report["failed"], report["skipped"]), (0, 0, 2))
        for args in [("-t", "missing"), ("-t", "todo")]:
            r = self.cli("--framework=mocha", *args, status=1)
            self.assertIn("No runnable tests matched", r["errors"])
        for source in ["", 'describe.skip("empty", () => {})',
                       'it.only("no body")', 'describe.only("focus", () => it.skip("todo"))',
                       'before(() => { throw Error("broken") }); it.skip("later")']:
            with self.subTest(source=source):
                self.file.write_text(source)
                self.assertGreater(self.cli("--framework=mocha", status=1)["failed"], 0)
        self.file.write_text('require("mocha").it.skip("pending");')
        self.assertIn("No runnable tests matched", self.cli("--native", status=1)["errors"])

    def test_session_keeps_selection_across_dependency_repair(self):
        self.file.write_text("""
            const value = require("./value.cjs");
            it("quantity", function (done) {
              if (value !== 3) return done(Error("wrong quantity"));
              done();
            });
        """)
        for mode in ("--stdin", "--watch"):
            with self.subTest(mode=mode):
                dep = self.root / "value.cjs"
                dep.write_text("module.exports = 3")
                p = subprocess.Popen(
                    [BIN, "--framework", "mocha", "--json", mode],
                    cwd=self.root, env=self.env, stdout=subprocess.PIPE,
                    stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                try:
                    for idx, value in enumerate((3, 5, 3)):
                        if idx:
                            temp = self.root / "next"
                            temp.write_text(f"module.exports = {value}")
                            temp.replace(dep)
                        if mode == "--stdin":
                            p.stdin.write("\n")
                            p.stdin.flush()
                        self.assertTrue(select.select([p.stdout], [], [], 10)[0], mode)
                        line = p.stdout.readline()
                        self.assertTrue(line, p.poll())
                        report = json.loads(line)
                        self.check_counts(report, int(value == 3), int(value != 3))
                        if value != 3:
                            self.assertIn("wrong quantity", str(report["errors"]))
                    if mode == "--stdin":
                        p.stdin.close()
                        self.assertEqual(p.wait(timeout=8), 0)
                finally:
                    if p.poll() is None:
                        p.terminate()
                    p.wait(timeout=8)
                    p.stdin.close()
                    p.stdout.close()
                    p.stderr.close()


if __name__ == "__main__":
    unittest.main()
