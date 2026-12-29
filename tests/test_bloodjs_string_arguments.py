"""String method argument conversion. The same file passes on Node 24.22.2."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = r"""
const test = require("node:test");
const assert = require("node:assert/strict");

test("numeric positions", () => {
  assert.equal("abcdef".slice("1", null), "");
  assert.equal("abcdef".slice("1", "3", "ignored"), "bc");
  assert.equal("abcdef".substring(true, "0x3"), "bc");
  assert.equal("abc".charAt("2"), "c");
  assert.equal("abc".charAt("x"), "a");
  assert.equal("abc".at("-1"), "c");
  assert.equal("ab".repeat("2"), "abab");
  assert.equal("a1b1".indexOf(1, "2"), 3);
  assert.equal("undefined null".indexOf(), 0);
  assert.equal("undefined null".lastIndexOf(null), 10);
  assert.throws(() => "a".slice(1n), TypeError);
  assert.throws(() => "a".charAt(Symbol()), TypeError);
  assert.throws(() => "a".indexOf(Symbol()), TypeError);
  assert.throws(() => "a".repeat(-1), {name: "RangeError", message: "Invalid count value: -1"});
  assert.throws(() => "a".repeat(Infinity), RangeError);
});

test("split", () => {
  assert.deepEqual("1a2a3".split("a", "2"), ["1", "2"]);
  assert.deepEqual("a1b1c".split(1), ["a", "b", "c"]);
  assert.deepEqual("anullb".split(null), ["a", "b"]);
  assert.deepEqual("a1b".split(1, 0), []);
  assert.deepEqual("\ud83dx".split(""), ["\ud83d", "x"]);
});

test("replaceAll", () => {
  assert.equal("a1b1".replaceAll(1, 2), "a2b2");
  assert.equal("aundefined".replaceAll(undefined), "aundefined");
  assert.equal("a.b.c".replaceAll(".", "[$&$$$`|$']"), "a[.$a|b.c]b[.$a.b|c]c");
  assert.equal("ab".replaceAll("", "<$`|$'>"), "<|ab>a<a|b>b<ab|>");
  assert.equal("".replaceAll("", "$$"), "$");
  assert.equal("x$1".replaceAll("x", "$1$<n>"), "$1$<n>$1");
  assert.throws(() => "a".replaceAll(Symbol(), "b"), TypeError);
});

test("callback results", () => {
  assert.equal("a1".replace(1, () => [2, 3]), "a2,3");
  assert.equal("a1".replaceAll(1, () => ({toString: () => "z"})), "az");
  assert.equal("ab".replace(/[ab]/g, () => undefined), "undefinedundefined");
  assert.equal("ab".replaceAll("", () => null), "nullanullbnull");
  assert.throws(() => "a".replace("a", () => Symbol()), TypeError);
});
"""


class StringArguments(unittest.TestCase):
    def run_source(self, source):
        with TemporaryDirectory() as tmp:
            Path(tmp, "strings.test.cjs").write_text(source)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "strings.test.cjs"],
                                  cwd=tmp, capture_output=True, text=True, timeout=15)
            return proc, json.loads(proc.stdout)

    def test_conversions_match_node(self):
        proc, report = self.run_source(SOURCE)
        self.assertEqual((proc.returncode, report["engine"], report["passed"]), (0, "bloodjs", 4), report)

    def test_wrong_expectation_fails(self):
        proc, report = self.run_source(SOURCE.replace('"abab"', '"ab"'))
        self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 3, 1), report)


if __name__ == "__main__":
    unittest.main()
