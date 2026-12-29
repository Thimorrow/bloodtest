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

test("helpers are ordinary properties", () => {
  const names = ["map", "filter", "take", "drop", "flatMap", "reduce", "toArray", "forEach", "some", "every", "find"];
  for (const it of [count(), count().map(x => x)]) {
    for (const name of names) {
      assert.equal(typeof it[name], "function", name);
      assert.equal(it[name].name, name);
      assert.equal(it[name].length, name === "toArray" ? 0 : 1);
    }
    assert.equal(it.missing, undefined);
  }
  const it = count();
  const {map, toArray, reduce, find, take} = it;
  assert.equal(map, count().map);
  assert.deepEqual([...map.call(it, x => x + 1)], [1, 2, 3]);
  assert.deepEqual(toArray.call(count().filter(x => x)), [1, 2]);
  assert.equal(reduce.apply(count(4), [(a, b) => a + b, 10]), 16);
  assert.equal(find.bind(count())(x => x > 0), 1);
  assert.deepEqual(take.call(map.call(count(Infinity), x => x * 2), 2).toArray(), [0, 2]);
  assert.throws(() => map.call(count(), 1), TypeError);
});

test("borrowing for other iterators", () => {
  const {map, toArray, reduce, some, take} = count();
  assert.deepEqual(toArray.call([1, 2].values()), [1, 2]);
  assert.deepEqual([...map.call(new Set(["a", "b"]).values(), (x, i) => x + i)], ["a0", "b1"]);
  let returned = 0;
  const custom = () => ({n: 0, next() { return {value: this.n++, done: this.n > 3}; }, return() { returned++; return {}; }});
  assert.deepEqual(toArray.call(custom()), [0, 1, 2]);
  assert.equal(reduce.call(custom(), (a, b) => a + b), 3);
  assert.equal(returned, 0);
  assert.equal(some.call(custom(), x => x === 1), true);
  assert.equal(returned, 1);
  assert.deepEqual([...take.call(custom(), 1)], [0]);
  assert.equal(returned, 2);
  const stop = map.call(custom(), () => { throw new RangeError("stop"); });
  assert.throws(() => stop.next(), RangeError);
  assert.equal(returned, 3);
  assert.throws(() => map.call(undefined, x => x), TypeError);
  assert.throws(() => map.call(1, x => x), TypeError);
  assert.throws(() => map.call({}, x => x).next(), TypeError);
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
        self.assertEqual((proc.returncode, report["engine"], report["passed"]), (0, "bloodjs", 5), report)

    def test_wrong_expectation_fails(self):
        for old, new in (('[0, 3, 6]', '[0, 3, 7]'),
                         ('x => x + 1)], [1, 2, 3]', 'x => x + 1)], [1, 2, 4]'),
                         ('["a0", "b1"]', '["a0", "b2"]')):
            with self.subTest(old=old):
                source = SOURCE.replace(old, new)
                self.assertNotEqual(source, SOURCE)
                proc, report = self.run_source(source)
                self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 4, 1), report)


if __name__ == "__main__":
    unittest.main()
