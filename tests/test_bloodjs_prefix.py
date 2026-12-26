"""Prefix updates are expressions and evaluate each reference once."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class PrefixUpdate(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state.mjs").write_text("""
            export let n = 1;
            export const step = () => ++n;
        """)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={**os.environ, "PATH": ""},
            capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def test_computed_update_and_live_namespace(self):
        (self.root / "entry.mjs").write_text("""
            import * as state from "./state.mjs";
            const box = { count: "3" };
            let lookups = 0, calls = 0;
            const key = () => { lookups++; return "count"; };
            const read = () => { calls++; return box; };
            console.log(++read()[key()] === 4, lookups, calls, --box.count);
            const array = [1];
            if (++array[0] < 3) console.log(state.n, state.step(), state.n);
            console.log(array[0], box.count);
        """)
        expected = "true 1 1 3\n1 2 2\n2 3\n"
        self.assertEqual(self.cli(ROOT / "bloodjs", "entry.mjs"), expected)
        self.cli(ROOT / "bloodpack", "entry.mjs", "-o", "packed.mjs")
        node = shutil.which("node")
        if node:
            self.assertEqual(self.cli(node, "entry.mjs"), expected)
            self.assertEqual(self.cli(node, "packed.mjs"), expected)

    def test_reject_invalid_targets_and_read_only_bindings(self):
        for source in ["const a=1; ++a;", "++1;", "const x={}; ++x?.n;",
                       'import {n} from "./state.mjs"; --n;',
                       'import * as host from "node:path"; ++host.sep;']:
            with self.subTest(source=source):
                (self.root / "case.mjs").write_text(source)
                self.cli(ROOT / "bloodjs", "case.mjs", status=1)
        (self.root / "case.mjs").write_text('import {n} from "./state.mjs"; ++n;')
        self.cli(ROOT / "bloodpack", "case.mjs", "-o", "packed.mjs", status=1)


if __name__ == "__main__":
    unittest.main()
