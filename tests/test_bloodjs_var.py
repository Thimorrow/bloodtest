"""Straight-line var declarations in modules and function bodies."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class HoistedVariables(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={**os.environ, "PATH": ""},
            capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout if not status else proc.stderr

    def test_hoisting_initializer_order_and_captured_bindings(self):
        (self.root / "values.mjs").write_text("""
            console.log(value);
            export var value = 2;
            export function next() { value++; }
        """)
        (self.root / "entry.mjs").write_text("""
            import { value, next } from "./values.mjs";
            function read() {
              const get = () => x;
              console.log(typeof x, get());
              x = 5;
              var x;
              var y = x, z = y + 3;
              return function () { x += z; return get(); };
            }
            const f = read();
            const g = () => { var value = 9; return value; };
            console.log(f(), f(), typeof x, value, g());
            next();
            console.log(value);
        """)
        expected = "undefined\nundefined undefined\n13 21 undefined 2 9\n3\n"
        self.assertEqual(self.cli(ROOT / "bloodjs", "entry.mjs"), expected)
        self.cli(ROOT / "bloodpack", "entry.mjs", "-o", "packed.mjs")
        node = shutil.which("node")
        if node:
            self.assertEqual(self.cli(node, "entry.mjs"), expected)
            self.assertEqual(self.cli(node, "packed.mjs"), expected)

    def test_unsupported_scopes_cannot_accidentally_become_lexical(self):
        for source in ["if (true) { var x = 1; }", "if (false) var x;",
                       "for (var i = 0; i < 1; i++) {}",
                       "const f = () => { try { var x; } finally {} };",
                       "var [x] = [1];", "var x = 1; var x = 2;",
                       "function f(x) { var x; }"]:
            with self.subTest(source=source):
                error = self.cli(ROOT / "bloodjs", "-e", source, status=1)
                self.assertRegex(error, "var|Duplicate declaration")


if __name__ == "__main__":
    unittest.main()
