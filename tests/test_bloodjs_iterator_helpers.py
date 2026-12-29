"""Iterator helper methods on generators. The same file passes on Node 24.22.2."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = r"""
const test = require("node:test");
const assert = require("node:assert/strict");

let closed;
function* count(n = 3) { try { for (let i = 0; i < n; i++) yield i; } finally { closed++; } }

test("lazy helpers", () => {
  closed = 0;
  assert.deepEqual([...count().map((x, i) => x * 2 + i)], [0, 3, 6]);
  assert.deepEqual(Array.from(count(6).filter(x => x % 2).map(x => -x)), [-1, -3, -5]);
  assert.deepEqual(count(Infinity).drop("2").take(2).toArray(), [2, 3]);
  assert.deepEqual(count().flatMap(x => x === 1 ? new Set(["a", "b"]) : count(x)).toArray(), ["a", "b", 0, 1]);
  assert.equal(closed, 6);
  const calls = [];
  const lazy = count().map(x => { calls.push(x); return x; });
  assert.deepEqual(calls, []);
  assert.deepEqual({...lazy.next()}, {value: 0, done: false});
  assert.deepEqual(calls, [0]);
});

test("eager helpers", () => {
  assert.equal(count(4).reduce((a, b) => a + b), 6);
  assert.equal(count(4).reduce((a, b) => a + b, "x"), "x0123");
  assert.equal(count().some(x => x === 1), true);
  assert.equal(count().every(x => x < 1), false);
  assert.equal(count(Infinity).find(x => x > 4), 5);
  assert.equal(count().find(x => x > 4), undefined);
  const seen = [];
  assert.equal(count(2).forEach((x, i) => { seen.push([x, i]); }), undefined);
  assert.deepEqual(seen, [[0, 0], [1, 1]]);
});

test("closing and errors", () => {
  closed = 0;
  for (const x of count().map(x => x)) break;
  assert.equal(closed, 1);
  const it = count().filter(() => true);
  it.next();
  it.return();
  assert.equal(closed, 2);
  assert.deepEqual({...it.next()}, {value: undefined, done: true});
  assert.throws(() => count().map(() => { throw new Error("stop"); }).next(), /stop/);
  assert.equal(closed, 3);
  assert.throws(() => count().map(1), TypeError);
  assert.throws(() => count().take(NaN), RangeError);
  assert.throws(() => count().drop(-1), {name: "RangeError", message: "-1 must be positive"});
  assert.throws(() => count(0).reduce((a, b) => a), TypeError);
  assert.throws(() => count().flatMap(() => "ab").next(), TypeError);
  const again = count().map(() => again.next());
  assert.throws(() => again.next(), {name: "TypeError", message: "Generator is already running"});
});
"""


class IteratorHelpers(unittest.TestCase):
    def run_source(self, source):
        with TemporaryDirectory() as tmp:
            Path(tmp, "sample.test.cjs").write_text(source)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "sample.test.cjs"],
                                  cwd=tmp, capture_output=True, text=True, timeout=15)
            return proc, json.loads(proc.stdout)

    def test_matches_node(self):
        proc, report = self.run_source(SOURCE)
        self.assertEqual((proc.returncode, report["engine"], report["passed"]), (0, "bloodjs", 3), report)

    def test_wrong_expectation_fails(self):
        source = SOURCE.replace('[0, 3, 6]', '[0, 3, 7]')
        self.assertNotEqual(source, SOURCE)
        proc, report = self.run_source(source)
        self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 2, 1), report)


if __name__ == "__main__":
    unittest.main()
