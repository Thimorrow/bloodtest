"""Black-box checks with a trusted npm project that already has Vitest and Jest.

BLOODTEST_RUNNERS=/path/to/project python3 tests/test_project_runners.py
"""

import json
import os
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")


@unittest.skipUnless(
    RUNNERS, "set BLOODTEST_RUNNERS to an npm project with Vitest and Jest"
)
class ProjectRunners(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.case = self.root / "mock.test.js"
        project = Path(RUNNERS).expanduser().resolve()
        self.assertTrue((project / "package.json").is_file(), project / "package.json")
        self.modules = project / "node_modules"
        self.assertTrue(self.modules.is_dir(), self.modules)

    def once(self, *args, passed, failed=0, skipped=0):
        proc = sp.run(
            [BIN, "--json", "--serial", self.case.name, *args],
            cwd=self.root,
            env={**os.environ, "TMPDIR": str(self.root.parent)},
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if failed:
            self.assertGreater(proc.returncode, 0, proc)
        else:
            self.assertEqual(proc.returncode, 0, proc)
        self.assertTrue(proc.stdout, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["engine"], report["files"]), (self.engine, 1), proc)
        self.assertEqual(
            (report["passed"], report["failed"], report["skipped"]),
            (passed, failed, skipped),
            proc,
        )
        if not failed:
            self.assertFalse(report.get("errors"), proc)
        return report

    def check_runner(self, script, setup):
        self.engine = script.split()[0]
        executable = self.modules / ".bin" / self.engine
        self.assertTrue(executable.is_file(), executable)
        self.assertTrue(os.access(executable, os.X_OK), executable)
        # Keep caches such as node_modules/.vite inside the temporary project.
        local = self.root / "node_modules"
        (local / ".bin").mkdir(parents=True)
        (local / ".bin" / self.engine).symlink_to(executable)
        (local / self.engine).symlink_to(self.modules / self.engine)
        (self.root / "package.json").write_text(
            json.dumps({"scripts": {"test": script}})
        )
        (self.root / "other.test.js").write_text('throw Error("unselected file")')
        self.case.write_text(
            setup
            + """
            read.mockReturnValue("broken");
            test("read.value", () => {
                read("key");
                expect(read).toHaveBeenCalledWith("key");
            });
            test("read value", () => expect(read()).toBe("ready"));
            """
        )

        # An unescaped dot would also select the failing test.
        self.once("-t", "read.value", passed=1, skipped=1)
        failure = self.once("-t", "read value", passed=0, failed=1, skipped=1)
        self.assertIn("broken", "\n".join(failure["errors"]))

        self.case.write_text(self.case.read_text().replace('"broken"', '"ready"'))
        self.once("-t", "read value", passed=1, skipped=1)
        self.once(passed=2)

    def test_vitest(self):
        self.check_runner(
            "vitest run",
            'import {test, expect, vi} from "vitest"; const read = vi.fn();',
        )

    def test_jest(self):
        self.check_runner("jest", "const read = jest.fn();")


if __name__ == "__main__":
    unittest.main(verbosity=2)
