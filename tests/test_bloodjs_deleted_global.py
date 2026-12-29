"""Strict identifier updates when a global getter deletes its own binding."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODJS = Path(os.environ.get("BLOODJS_BIN", ROOT / "bloodjs")).resolve()
NODE = shutil.which("node")
SETUP = """
    let reads = 0;
    Object.defineProperty(globalThis, "x", {
        configurable: true,
        get() { reads++; delete this.x; return 2; }
    });
"""


class DeletedGlobal(unittest.TestCase):
    def check(self, source, expected):
        with TemporaryDirectory() as home:
            for binary in (NODE, BLOODJS):
                if binary:
                    with self.subTest(binary=binary):
                        result = subprocess.run(
                            [binary, "-e", SETUP + source], cwd=home, timeout=10,
                            env={"PATH": "", "HOME": home}, text=True, capture_output=True,
                        )
                        self.assertEqual(result.returncode, 0, result)
                        self.assertEqual(result.stdout.splitlines(), expected)

    def test_strict_write_checks_binding_after_getter(self):
        for update in ("x++", "x -= 1"):
            with self.subTest(update=update):
                self.check("""
                    (function () {
                        "use strict";
                        const run = () => { %s; };
                        try { run(); } catch (e) { console.log(e.constructor === ReferenceError); }
                    })();
                    console.log(reads, "x" in globalThis);
                """ % update, ["true", "1 false"])

    def test_rhs_can_restore_binding_before_write(self):
        self.check("""
            function restore() { globalThis.x = 10; return 1; }
            function run() { "use strict"; x -= restore(); }
            run();
            console.log(reads, globalThis.x);
        """, ["1 1"])

    def test_shadowed_name_and_explicit_property(self):
        self.check("""
            function run(x) {
                "use strict";
                console.log(x++, x, reads);
                console.log(globalThis.x++, globalThis.x, reads);
            }
            run(4);
        """, ["4 5 0", "2 3 1"])


if __name__ == "__main__":
    unittest.main()
