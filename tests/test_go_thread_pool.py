"""Go work of one file must not disturb the garbage collector of another VM."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .test_runtime import BIN
else:
    from test_runtime import BIN

# A VM boots on one thread and runs on another. Its collector scans both, so
# a boot thread that later runs Go on a goroutine stack aborts the process.
CASE = """
import {scryptSync} from "node:crypto";
import {test} from "vitest";
test("allocate during key derivation", () => {
  let keep = [];
  for (let i = 0; i < 12; i++) {
    for (let k = 0; k < 40000; k++) keep.push({k, text: "x" + k});
    if (i % 4 === 3) keep = [];
    scryptSync("password", "salt", 64, {N: 16384, r: 8});
  }
});
"""


class GoThreadPool(unittest.TestCase):
    def test_collection_during_go_calls_of_other_files(self):
        with TemporaryDirectory() as d:
            for i in range(24):
                (Path(d) / f"{i}.test.ts").write_text(CASE)
            result = subprocess.run([BIN, "--framework", "vitest", "--json"], cwd=d,
                                    capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr[:400] + result.stdout[:400])
        self.assertEqual(json.loads(result.stdout)["passed"], 24)


if __name__ == "__main__":
    unittest.main()
