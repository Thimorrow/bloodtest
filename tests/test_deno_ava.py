"""Optional end-to-end checks for Deno on PATH and the pinned local AVA."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
RUNNERS = os.getenv("BLOODTEST_RUNNERS")


class Project(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="runner test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source)

    def run_cli(self, *args):
        # Keep Deno's compile cache inside the temporary project.
        deno = {"DENO_DIR": str(self.root / ".deno"), "DENO_NO_UPDATE_CHECK": "1"}
        return sp.run(
            [BIN, "--json", "--serial", *args],
            cwd=self.root,
            env=os.environ | deno,
            stdin=sp.DEVNULL,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )

    def check(self, *args, passed=0, failed=0, skipped=0, files=1):
        proc = self.run_cli(*args)
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        r = json.loads(proc.stdout)
        self.assertEqual(r["engine"], self.engine, proc)
        self.assertEqual(
            (r["passed"], r["failed"], r["skipped"], r["files"]),
            (passed, failed, skipped, files),
            proc,
        )
        self.assertEqual(bool(r["errors"]), failed > 0, proc)
        return "\n".join(r["errors"])

    def check_rejected(self, *args, message):
        proc = self.run_cli(*args)
        self.assertEqual((proc.returncode, proc.stdout), (2, ""), proc)
        self.assertIn(message, proc.stderr)


@unittest.skipUnless(shutil.which("deno"), "Deno is not installed")
class Deno(Project):
    engine = "deno"
    case = "one.test.ts"
    good = """
        Deno.test("read.value", () => { console.log("user output"); });
        Deno.test("read value", () => { if (Number("1") !== 1) throw Error("bad value"); });
        Deno.test.ignore("later", () => {});
    """

    def setUp(self):
        super().setUp()
        # No package.json: the commented config alone identifies the project.
        self.write("deno.jsonc", '{ // sample\n "tasks": {"test": "deno test"}, }')
        self.write(self.case, self.good)

    def test_failure_and_repair(self):
        self.write("other.test.ts", 'throw Error("outside selection")')
        self.check(self.case, passed=2, skipped=1)
        self.write(self.case, self.good.replace("!== 1", "!== 2"))
        self.assertIn("bad value", self.check(self.case, passed=1, failed=1, skipped=1))
        self.write(self.case, self.good)
        self.check(self.case, passed=2, skipped=1)

    def test_literal_filter(self):
        # Deno also counts filtered tests as skipped.
        self.check(self.case, "-t", "read.value", passed=1, skipped=2)
        for name in ("missing", "later"):
            self.check(self.case, "-t", name, failed=1, skipped=3)

    def test_file_selection(self):
        self.write("[o].test.ts", 'Deno.test("literal", () => {})')
        self.write("o.test.ts", 'throw Error("glob match")')
        self.check("[o].test.ts", passed=1)
        self.check(self.case, "[o].test.ts", passed=3, skipped=1, files=2)
        self.check_rejected(self.case, "missing.test.ts", message="missing.test.ts")

    def test_load_and_config_errors(self):
        self.write("bad.test.ts", 'import "./missing.ts"; Deno.test("x", () => {})')
        self.check(self.case, "bad.test.ts", failed=1, files=0)
        # A load error must not hide behind the tests that did pass.
        self.write("bad.test.ts", 'throw Error("load error")')
        errors = self.check(self.case, "bad.test.ts", passed=2, failed=1, skipped=1)
        self.assertIn("bad.test.ts", errors)
        # Nor behind a test that failed.
        self.write(self.case, self.good.replace("!== 1", "!== 2"))
        errors = self.check(self.case, "bad.test.ts", passed=1, failed=1, skipped=1)
        self.assertIn("bad.test.ts", errors)
        self.write("deno.jsonc", '{"compilerOptions": 7}')
        self.check(self.case, failed=1, files=0)
        self.write("deno.jsonc", "{ broken")
        self.check_rejected(self.case, message="deno.jsonc")


@unittest.skipUnless(RUNNERS, "set BLOODTEST_RUNNERS to the external runners project")
class AVA(Project):
    engine = "ava"
    case = "one.test.js"
    good = """
        import test from "ava";
        test("read.value", t => { console.log("user output"); t.pass(); });
        test("read value", t => { t.is(1, 1, "bad value"); });
        test.skip("later", t => t.pass());
    """

    def setUp(self):
        super().setUp()
        modules = Path(RUNNERS).expanduser().resolve() / "node_modules"
        if not (modules / ".bin" / "ava").is_file():
            self.skipTest("AVA is not installed")
        # Link only AVA, so its cache is written to the temporary project.
        local = self.root / "node_modules"
        (local / ".bin").mkdir(parents=True)
        for name in ("ava", ".bin/ava"):
            (local / name).symlink_to(modules / name)
        self.write("package.json", '{"type": "module", "scripts": {"test": "ava"}}')
        self.write(self.case, self.good)

    def test_failure_and_repair(self):
        self.write("other.test.js", 'throw Error("outside selection")')
        self.check(self.case, passed=2, skipped=1)
        self.write(self.case, self.good.replace("t.is(1, 1", "t.is(1, 2"))
        self.assertIn("bad value", self.check(self.case, passed=1, failed=1, skipped=1))
        self.write(self.case, self.good)
        self.check(self.case, passed=2, skipped=1)

    def test_literal_filter(self):
        extra = 'test("a*b", t => t.pass()); test("a-b", t => t.fail());'
        self.write(self.case, self.good + extra)
        self.check(self.case, "-t", "read.value", passed=1)
        self.check(self.case, "-t", "a*b", passed=1)
        self.check(self.case, "-t", "missing", failed=1)
        self.check(self.case, "-t", "later", failed=1, skipped=1)

    def test_file_selection(self):
        source = 'import test from "ava"; test("literal", t => t.pass())'
        self.write("[o].test.js", source)
        self.write("o.test.js", 'throw Error("glob match")')
        self.check("[o].test.js", passed=1)
        self.check(self.case, "[o].test.js", passed=3, skipped=1, files=2)
        self.check_rejected(self.case, "missing.test.js", message="missing.test.js")

    def test_load_and_config_errors(self):
        self.write("bad.test.js", 'import "./missing.js"')
        # AVA reports both the exception and the failed worker.
        errors = self.check(
            self.case, "bad.test.js", passed=2, failed=2, skipped=1, files=2
        )
        self.assertIn("missing.js", errors)
        self.write("ava.config.js", 'throw Error("config error")')
        self.check(self.case, failed=1, files=0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
