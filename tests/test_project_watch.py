"""Watch reports for runners that Bloodtest starts again after each edit."""

import json
import os
import select
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")


class ProjectWatch(unittest.TestCase):
    def watch(self, engine, config, header, module=None):
        if module and not (RUNNERS and Path(RUNNERS, "node_modules", module).is_dir()):
            self.skipTest(f"{module} is not installed")
        if not module and not shutil.which(engine):
            self.skipTest(f"{engine} is not installed")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            if module:
                source = Path(RUNNERS).resolve() / "node_modules"
                (root / "node_modules" / ".bin").mkdir(parents=True)
                for name in (module, f".bin/{module}"):
                    (root / "node_modules" / name).symlink_to(source / name)
            for name, text in config.items():
                (root / name).write_text(text)
            value = root / "value.js"
            value.write_text("export const n = 1;")
            (root / "one.test.js").write_text(
                'import { n } from "./value.js";\n'
                + header
                + '("value", () => { if (n !== 1) throw Error("bad value"); });'
            )
            proc = subprocess.Popen(
                [BIN, "--watch", "--json", "one.test.js"],
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            try:
                self.report(proc, engine, passed=1)
                value.write_text("export const n = 2;")
                self.report(proc, engine, failed=1)
                # A load error must not leave the last report standing.
                value.write_text("export const other = 1;")
                self.report(proc, engine, failed=None)
                value.write_text("export const n = 1;")
                self.report(proc, engine, passed=1)
                proc.terminate()
                self.assertEqual(proc.wait(timeout=5), 130)
            finally:
                proc.kill()
                proc.wait()
                proc.stdout.close()

    def report(self, proc, engine, passed=0, failed=0):
        ready = select.select([proc.stdout], [], [], 15)[0]
        self.assertTrue(ready, "no watch report")
        r = json.loads(proc.stdout.readline())
        self.assertEqual((r["engine"], r["passed"]), (engine, passed), r)
        if failed is None:
            self.assertGreater(r["failed"], 0, r)
        else:
            self.assertEqual(r["failed"], failed, r)

    def package(self, script):
        return {"package.json": json.dumps({"type": "module", "scripts": {"test": script}})}

    def test_node(self):
        self.watch("node", self.package("node --test"), 'import test from "node:test"; test')

    def test_deno(self):
        self.watch("deno", {"deno.json": "{}"}, "Deno.test")

    def test_mocha(self):
        self.watch("mocha", self.package("mocha"), "it", module="mocha")

    def test_ava(self):
        header = 'import ava from "ava"; const test = (s, f) => ava(s, t => { f(); t.pass(); }); test'
        self.watch("ava", self.package("ava"), header, module="ava")


if __name__ == "__main__":
    unittest.main()
