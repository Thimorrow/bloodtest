"""Typed array methods that copy elements. The same file passes on Node 24.22.2."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = r"""
const test = require("node:test");
const assert = require("node:assert/strict");

test("copyWithin", () => {
  const copy = (...args) => [...new Uint16Array([1, 2, 3, 4, 5]).copyWithin(...args)];
  assert.deepEqual(copy(0, 3), [4, 5, 3, 4, 5]);
  assert.deepEqual(copy(1, 0, 4), [1, 1, 2, 3, 4]);
  assert.deepEqual(copy(-2, "1", undefined), [1, 2, 3, 2, 3]);
  assert.deepEqual(copy(0, 4, 2), [1, 2, 3, 4, 5]);
  const view = new Uint8Array([9, 1, 2, 3, 9]).subarray(1, 4);
  view.copyWithin(0, 1);
  assert.deepEqual([...new Uint8Array(view.buffer)], [9, 2, 3, 3, 9]);
});

test("copying methods", () => {
  const base = new Float32Array([3, 1, 2]);
  assert.deepEqual([...base.toSorted()], [1, 2, 3]);
  assert.deepEqual([...base.toSorted((a, b) => b - a)], [3, 2, 1]);
  assert.deepEqual([...base.toReversed()], [2, 1, 3]);
  assert.deepEqual([...base.with(-1, "7")], [3, 1, 7]);
  assert.deepEqual([...base], [3, 1, 2]);
  assert.ok(base.toSorted() instanceof Float32Array);
  assert.deepEqual([...new BigInt64Array([2n, -1n]).toSorted()], [-1n, 2n]);
  assert.throws(() => base.with(3, 1), RangeError);
  assert.throws(() => base.toSorted(null), TypeError);
  assert.throws(() => new BigInt64Array(1).with(0, 1), TypeError);
});
"""


class TypedCopies(unittest.TestCase):
    def run_source(self, source):
        with TemporaryDirectory() as tmp:
            Path(tmp, "sample.test.cjs").write_text(source)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "sample.test.cjs"],
                                  cwd=tmp, capture_output=True, text=True, timeout=15)
            return proc, json.loads(proc.stdout)

    def test_matches_node(self):
        proc, report = self.run_source(SOURCE)
        self.assertEqual((proc.returncode, report["engine"], report["passed"]), (0, "bloodjs", 2), report)

    def test_wrong_expectation_fails(self):
        source = SOURCE.replace('[4, 5, 3, 4, 5]', '[4, 5, 3, 4, 4]')
        self.assertNotEqual(source, SOURCE)
        proc, report = self.run_source(source)
        self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 1, 1), report)


if __name__ == "__main__":
    unittest.main()
