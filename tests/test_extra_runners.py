"""Optional end-to-end adapters using the catalog's pinned local packages."""

import json
import os
import select
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
RUNNERS = os.getenv("BLOODTEST_RUNNERS")


@unittest.skipUnless(RUNNERS, "set BLOODTEST_RUNNERS to the external runners project")
class ExtraRunners(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="runner test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "one.test.js"

    def project(self, name):
        modules = Path(RUNNERS).expanduser().resolve() / "node_modules"
        exe = modules / ".bin" / name
        if not exe.is_file():
            self.skipTest(f"{name} is not installed")
        self.name = name
        local = self.root / "node_modules"
        (local / ".bin").mkdir(parents=True)
        (local / ".bin" / name).symlink_to(exe)
        if name == "rstest":
            (local / "@rstest").symlink_to(modules / "@rstest")
        command = "rstest run --globals" if name == "rstest" else "mocha"
        (self.root / "package.json").write_text(
            json.dumps({"scripts": {"test": command}})
        )
        (self.root / "other.test.js").write_text('throw Error("outside selection")')

    def check(self, *args, passed=0, failed=0, skipped=0):
        proc = sp.run(
            [BIN, "--json", "--serial", self.case.name, *args],
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        r = json.loads(proc.stdout)
        self.assertEqual(r["engine"], self.name, proc)
        self.assertEqual(
            (r["passed"], r["failed"], r["skipped"]), (passed, failed, skipped), proc
        )
        self.assertEqual(bool(r["errors"]), bool(failed), proc)
        return r

    def exercise(self, name):
        self.project(name)
        self.case.write_text("""
            it('read.value', () => { console.log('user output'); });
            it('read value', () => { throw Error('bad value'); });
            it.skip('later', () => {});
        """)
        hidden = 2 if name == "rstest" else 0
        self.check("-t", "read.value", passed=1, skipped=hidden)
        failure = self.check("-t", "read value", failed=1, skipped=hidden)
        self.assertIn("bad value", "\n".join(failure["errors"]))
        self.check(passed=1, failed=1, skipped=1)
        self.case.write_text(
            self.case.read_text().replace("throw Error('bad value');", "")
        )
        self.assertEqual(self.check(passed=2, skipped=1)["files"], 1)
        self.case.write_text("throw Error('load error')")
        self.check(failed=1)

    def test_mocha(self):
        self.exercise("mocha")

    def test_rstest(self):
        (self.root / "one.test.jsx").write_text('throw Error("substring collision")')
        self.exercise("rstest")

    def test_rstest_watch_failure_and_repair(self):
        self.project("rstest")
        good = 'it("ok", () => expect(1).toBe(1))'
        self.case.write_text(good)
        proc = sp.Popen(
            [BIN, "--watch", "--json", self.case.name],
            cwd=self.root,
            stdin=sp.DEVNULL,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
        )
        try:
            for i, expected in enumerate([(1, 0), (0, 1), (1, 0)]):
                if i:
                    stage = self.root / ".next"
                    stage.write_text(
                        good.replace("toBe(1)", "toBe(2)") if i == 1 else good
                    )
                    stage.replace(self.case)
                self.assertTrue(
                    select.select([proc.stdout], [], [], 12)[0], "no watch report"
                )
                line = proc.stdout.readline()
                self.assertTrue(line, f"early exit {proc.poll()}")
                row = json.loads(line)
                self.assertEqual(row["engine"], "rstest", row)
                self.assertEqual((row["passed"], row["failed"]), expected, row)
        finally:
            proc.terminate()
            proc.wait(timeout=6)
            proc.stdout.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
