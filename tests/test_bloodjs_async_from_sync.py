"""Async iteration over synchronous iterators, symbol weak keys and RegExp flags. The same file passes on Node 24.22.2."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = r"""
const test = require("node:test");
const assert = require("node:assert/strict");

function source(log, last = 2) {
  let n = 0;
  return {[Symbol.iterator]() {
    return {
      next(value) { log.push(["next", value]); return n < last ? {value: Promise.resolve(n++), done: false} : {value: "end", done: true}; },
      return(value) { log.push(["return", value]); return {value, done: true}; },
    };
  }};
}

test("for await over a synchronous iterable object", async () => {
  const log = [], seen = [];
  for await (const x of source(log)) seen.push(x);
  assert.deepEqual(seen, [0, 1]);
  assert.equal(log.length, 3);
  for await (const x of source(log)) break;
  assert.equal(log.at(-1)[0], "return");
  class Bag { *[Symbol.iterator]() { yield "a"; yield Promise.resolve("b"); } }
  const items = [];
  for await (const x of new Bag()) items.push(x);
  assert.deepEqual(items, ["a", "b"]);
  await assert.rejects(async () => { for await (const x of {}) ; }, TypeError);
});

test("yield* forwards to a synchronous iterator", async () => {
  const log = [];
  async function* outer() { return yield* source(log, 1); }
  const it = outer();
  assert.deepEqual({...await it.next("ignored")}, {value: 0, done: false});
  assert.deepEqual({...await it.next("sent")}, {value: "end", done: true});
  assert.deepEqual(log.map(entry => entry[0]), ["next", "next"]);
  assert.equal(log[1][1], "sent");
  const closing = outer();
  await closing.next();
  assert.deepEqual({...await closing.return("bye")}, {value: "bye", done: true});
  const throwing = outer();
  await throwing.next();
  await assert.rejects(throwing.throw(new Error("x")), TypeError);
});

test("symbols as weak keys and converted flags", () => {
  const key = Symbol("key");
  const map = new WeakMap();
  assert.equal(map.set(key, 1), map);
  assert.equal(map.get(key), 1);
  assert.equal(map.has(Symbol("key")), false);
  assert.equal(map.delete(key), true);
  assert.equal(map.has(key), false);
  assert.ok(new WeakSet().add(Symbol.iterator).has(Symbol.iterator));
  assert.throws(() => map.set(Symbol.for("shared"), 1), TypeError);
  assert.throws(() => map.set("text", 1), TypeError);
  assert.throws(() => new RegExp("a", null), SyntaxError);
  assert.throws(() => new RegExp("a", 1), SyntaxError);
});
"""


class AsyncFromSync(unittest.TestCase):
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
        source = SOURCE.replace('assert.deepEqual(seen, [0, 1])', 'assert.deepEqual(seen, [0, 2])')
        self.assertNotEqual(source, SOURCE)
        proc, report = self.run_source(source)
        self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 2, 1), report)


if __name__ == "__main__":
    unittest.main()
