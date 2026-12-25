"""Exercise garbage collection between native reruns that resolve packages."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class HotReruns(unittest.TestCase):
    def test_collection_during_package_resolution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "node_modules" / "values"
            package.mkdir(parents=True)
            (package / "package.json").write_text('{"exports":{"./*":"./*.js"}}')
            (package / "first.js").write_text("export const a = 1")
            (package / "second.js").write_text("export const b = 2")
            (root / "rows.test.js").write_text(
                """
                import { a } from "values/first";
                import { b } from "values/second";
                globalThis.run = (globalThis.run ?? 0) + 1;
                test("allocate", () => {
                  const rows = Array.from({length: 20000}, (_, i) =>
                    ({id: i, pair: [i + a, i + b], note: "row" + i}));
                  expect(rows[999].pair).toEqual([1000, 1001]);
                  console.log("batch=" + globalThis.run);
                });
                """
            )
            # A single run rarely overlaps a background GC with a Go call.
            batches = 32
            proc = subprocess.run(
                [BIN, "--native", "--hot", "--stdin", "--json"],
                cwd=root,
                input="\n" * batches,
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rows = proc.stdout.splitlines()
            self.assertEqual(len(rows), batches)
            for i, line in enumerate(rows):
                r = json.loads(line)
                self.assertEqual((r["engine"], r["passed"], r["failed"]), ("blood", 1, 0))
                self.assertEqual(r["compiled"], 0 if i else 3)
                self.assertTrue(r["logs"][0].endswith(f"batch={i + 1}"), r)


if __name__ == "__main__":
    unittest.main()
