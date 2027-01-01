"""Pure BloodJS runs start the Go runtime only when they need it."""

import json
import os
import signal
import subprocess as sp
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
STATUS = """
import { test, expect } from "bun:test";
import { execFileSync } from "node:child_process";
test("status", () => {
  for (const pid of ["$PPID", "self"])
    console.log(execFileSync("/bin/sh", ["-c", `grep ^Sig /proc/${pid}/status`], { encoding: "utf8" }));
});
"""


class RuntimeStart(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.root = home / "project"
        self.root.mkdir()
        # Go has its own folder on macOS and ignores the variable there.
        self.cache = home / ("Library/Caches" if sys.platform == "darwin" else "cache")
        self.env = {k: v for k, v in os.environ.items() if k not in ("BLOODTEST_NO_CACHE", "BLOOD_THREADS", "PWD")}
        self.env.update(HOME=str(home), XDG_CACHE_HOME=str(home / "cache"))

    def cli(self, *args, status=0, cwd=None, env=None, **options):
        p = sp.run([BIN, *args, "--json"], cwd=cwd or self.root, env={**self.env, **(env or {})},
                   capture_output=True, text=True, timeout=30, **options)
        self.assertEqual(p.returncode, status, p)
        return json.loads(p.stdout)

    def signals(self, *args, **options):
        """The signals that the runner and its child catch and ignore."""
        log = "\n".join(self.cli(*args, **options)["logs"])
        rows = [int(line.split()[-1], 16) for line in log.splitlines() if "SigCgt" in line or "SigIgn" in line]
        self.assertEqual(len(rows), 4, log)
        return [{n for n in range(1, 32) if row >> (n - 1) & 1} for row in rows]

    @unittest.skipUnless(sys.platform == "linux", "reads /proc")
    def test_go_waits_for_a_call(self):
        (self.root / "a.test.ts").write_text(STATUS)
        # Programs often start others in a directory that PWD does not name.
        for pwd in ("", "/", str(self.root)):
            with self.subTest(pwd=pwd):
                _, caught, _, _ = self.signals("--blood", env={"PWD": pwd})
                self.assertNotIn(signal.SIGURG, caught)
        # Go preempts its threads with SIGURG. Bun.build needs its compiler.
        (self.root / "dep.ts").write_text("export const n: number = 1;")
        (self.root / "a.test.ts").write_text(STATUS + """
            await Bun.build({ entrypoints: [import.meta.dir + "/dep.ts"] });
        """)
        _, caught, _, _ = self.signals("--blood")
        self.assertIn(signal.SIGURG, caught)
        self.assertIn(signal.SIGSEGV, caught)
        # With a failure to replace, Go starts while the tests run.
        (self.root / "b.test.ts").write_text('import { test } from "bun:test"; test("x", () => { throw Error("x"); });')
        self.cli("--blood", status=1)
        (self.root / "a.test.ts").write_text(STATUS)
        (self.root / "b.test.ts").unlink()
        _, caught, _, _ = self.signals("--blood")
        self.assertIn(signal.SIGURG, caught)
        _, caught, _, _ = self.signals("--blood")
        self.assertNotIn(signal.SIGURG, caught)

    @unittest.skipUnless(sys.platform == "linux", "reads /proc")
    def test_children_do_not_inherit_an_ignored_pipe_signal(self):
        (self.root / "a.test.ts").write_text(STATUS)
        for ignored in (False, True):
            with self.subTest(ignored=ignored):
                def prepare():
                    signal.signal(signal.SIGPIPE, signal.SIG_IGN if ignored else signal.SIG_DFL)
                own, _, child, _ = self.signals("--blood", preexec_fn=prepare, restore_signals=False)
                self.assertNotIn(signal.SIGPIPE, own)
                self.assertNotIn(signal.SIGPIPE, child)

    def test_a_passing_run_replaces_saved_failures(self):
        good = 'import { test, expect } from "%s"; test("x", () => expect(1).toBe(%d));'
        saved = self.cache / "bloodtest/last-failed"
        for folder, flags, api in (
            ("plain", (), "vitest"),
            ("quotes \" & <ü>", (), "vitest"),
            ("mocha", ("--framework", "bun"), "bun:test"),
            ("vitest", ("--framework", "vitest"), "vitest"),
            ("config", ("--config", "vitest.config.ts"), "vitest"),
        ):
            with self.subTest(folder=folder):
                root = self.root / folder
                root.mkdir()
                (root / "vitest.config.ts").write_text("export default {};")
                test = root / "a.test.ts"
                test.write_text(good % (api, 1))
                self.cli("--blood", *flags, cwd=root)
                self.assertEqual(list(saved.glob("*")), [])
                test.write_text(good % (api, 2))
                self.cli("--blood", *flags, cwd=root, status=1)
                self.assertEqual(len(list(saved.glob("*"))), 1)
                # A run of another file keeps the failure, a repair removes it.
                (root / "b.test.ts").write_text(good % (api, 1))
                if folder == "plain":
                    self.cli("--blood", "b.test.ts", cwd=root)
                    self.assertEqual(len(list(saved.glob("*"))), 1)
                test.write_text(good % (api, 1))
                self.cli("--blood", *flags, cwd=root)
                self.assertEqual(list(saved.glob("*")), [])

    def test_a_linked_directory_is_the_same_project(self):
        test = self.root / "a.test.ts"
        source = 'import { test, expect } from "vitest"; test("x", () => expect(1).toBe(%d));'
        link = self.root.parent / "link"
        link.symlink_to(self.root)
        test.write_text(source % 2)
        self.cli("--blood", status=1)
        test.write_text(source % 1)
        self.cli("--blood", cwd=link, env={"PWD": str(link)})
        self.assertEqual(list((self.cache / "bloodtest/last-failed").glob("*")), [])

    def test_cpu_count(self):
        (self.root / "a.test.ts").write_text("""
            import { test } from "bun:test";
            import os from "node:os";
            test("cpus", () => console.log(`count ${os.availableParallelism()} ${os.cpus().length}`));
        """)
        for count in (1, 3):
            log, = self.cli("--blood", env={"BLOOD_THREADS": str(count)})["logs"]
            self.assertTrue(log.endswith(f"count {count} {count}"), log)

    def test_parallel_files_keep_the_facts_of_their_package(self):
        source = 'test("version", () => console.log("bun " + process.versions.bun));\n'
        for name, pin in (("old", "bun@1.3.9"), ("new", "bun@1.5.0")):
            folder = self.root / name / "src"
            folder.mkdir(parents=True)
            (self.root / name / "package.json").write_text(json.dumps({"packageManager": pin, "scripts": {"test": "bun test"}}))
            for i in range(4):
                (folder / f"{i}.test.ts").write_text(source)
        for flags in ((), ("--serial",)):
            logs = self.cli("--blood", *flags)["logs"]
            self.assertEqual(len(logs), 8)
            for log in logs:
                self.assertTrue(log.endswith("bun 1.3.9" if "/old/" in log else "bun 1.5.0"), log)


if __name__ == "__main__":
    unittest.main()
