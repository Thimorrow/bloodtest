"""What a test callback, a hook and an assertion observe on their shortest paths."""

import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]

CONTEXT = """
import { test, it, describe, expect, beforeEach, afterEach } from "vitest";
const seen = [];
describe("hooks", () => {
  beforeEach(function () { seen.push(arguments.length, arguments[0]?.task?.name); });
  afterEach((...rest) => { seen.push(rest.length, rest[0].task.suite.name); });
  test("ignores its context", () => {});
});
describe("quiet hooks", () => {
  beforeEach(() => { seen.push("before"); });
  test("ignores its context too", () => { seen.push("body"); });
});
test("reads what the hooks saw", () => {
  expect(seen).toEqual([1, "ignores its context", 1, "hooks", "before", "body"]);
});
test("arguments", function () { expect(arguments.length).toBe(1); expect(arguments[0].task.name).toBe("arguments"); });
test("nested arrow", function () { expect((() => arguments.length)()).toBe(1); });
test("rest", (...rest) => { expect(rest.length).toBe(1); });
test("default", (context = "missing") => { expect(context).not.toBe("missing"); });
test("bound", function () { expect(arguments.length).toBe(2); }.bind(null, 1));
test("eval", function () { expect(eval("arguments.length")).toBe(1); });
test("context", ({ task, expect: check }) => { check(task.name).toBe("context"); });
it.each([[1, 2]])("row %i", function () { expect(arguments.length).toBe(2); });
"""

MATCHERS = """
import { test, expect } from "vitest";
const own = {};
const list = [1, [2, { a: NaN }], own];
const getter = { get a() { return 1; } };
test("pass", () => {
  expect(list).toEqual([1, [2, { a: NaN }], {}]);
  expect(list).toStrictEqual([1, [2, { a: NaN }], {}]);
  expect({ a: undefined }).toEqual({});
  expect({ a: undefined }).not.toStrictEqual({});
  expect([undefined]).toEqual([,]);
  expect([undefined]).not.toStrictEqual([,]);
  expect(0).not.toBe(-0);
  expect([0]).not.toEqual([-0]);
  expect(undefined).toEqual();
  expect(list).toHaveLength(3);
  expect(list).toContain(own);
  expect(list).not.toContain({});
  expect(getter).toEqual({ a: 1 });
  expect(getter).not.toEqual({ a: 2 });
  expect(new Proxy([1], {})).toEqual([1]);
  expect({ a: 1 }).toEqual({ a: expect.any(Number) });
  expect({ a: 1 }).not.toEqual({ a: expect.any(String) });
});
test("plan", () => { expect.assertions(3); expect(1).toBe(1); expect(1).not.toBe(2); expect([]).toEqual([]); });
const fails = {
  toBe: () => expect(1).toBe(2),
  "not.toBe": () => expect("a").not.toBe("a"),
  message: () => expect(1, "why").toBe(2),
  toEqual: () => expect({ a: [1, { b: 2 }] }).toEqual({ a: [1, { b: 3 }] }),
  "not.toEqual": () => expect([1]).not.toEqual([1]),
  toStrictEqual: () => expect({ a: undefined }).toStrictEqual({}),
  toHaveLength: () => expect([1]).toHaveLength(2),
  negative: () => expect([1]).not.toHaveLength(-1),
  fraction: () => expect([1]).not.toHaveLength(0.5),
  toContain: () => expect([1]).toContain(2),
  toBeTruthy: () => expect(0).toBeTruthy(),
  argument: () => expect(1).toBeTruthy(1),
  toBeDefined: () => expect(undefined).toBeDefined(),
  toThrow: () => expect(() => { throw new Error("boom"); }).toThrow("bang"),
  "not.toThrow": () => expect(() => { throw new Error("boom"); }).not.toThrow(),
  silent: () => expect(() => {}).toThrow(),
  toMatchObject: () => expect({ a: 1 }).toMatchObject({ a: 2 }),
  arity: () => expect(1).toBe(1, 2),
  plan: () => { expect.assertions(2); expect(1).toBe(1); },
};
for (const [name, body] of Object.entries(fails)) test("fails " + name, body);
"""

FAILURES = [
    "toBe: line 27: expected 1 toBe 2",
    "not.toBe: line 28: expected a not.toBe a",
    "message: line 29: why: expected 1 toBe 2",
    'toEqual: line 30: expected {"a": [1, {"b": 2}]} toEqual {"a": [1, {"b": 3}]}',
    "not.toEqual: line 31: expected [1] not.toEqual [1]",
    'toStrictEqual: line 32: expected {"a": undefined} toStrictEqual {}',
    "toHaveLength: line 33: expected [1] toHaveLength 2",
    "negative: line 34: Expected a nonnegative integer length",
    "fraction: line 35: Expected a nonnegative integer length",
    "toContain: line 36: expected [1] toContain 2",
    "toBeTruthy: line 37: expected 0 toBeTruthy",
    "argument: line 38: toBeTruthy expects no arguments",
    "toBeDefined: line 39: expected undefined toBeDefined",
    "toThrow: line 40: expected function toThrow bang, but it threw Error: boom",
    "not.toThrow: line 41: expected function not.toThrow, but it threw Error: boom",
    "silent: line 42: expected function toThrow",
    'toMatchObject: line 43: expected {"a": 1} toMatchObject {"a": 2}',
    "arity: line 44: toBe requires one argument",
    "plan: Expected 2 assertions, got 1",
]

CUSTOM = """
import { test, expect } from "vitest";
test("before", () => { expect(1).toBe(1); });
test("replaces", () => {
  expect.extend({ toBe: (a, b) => ({ pass: a === -b, message: () => "custom" }) });
  expect(1).toBe(-1);
  expect(1).not.toBe(1);
  expect(() => expect(1).toBe(1)).toThrow("custom");
});
"""

FUNCTIONS = """
import { test, expect } from "vitest";
const kept = [];
for (let i = 0; i < 50; i++) { const f = function () {}; f.tag = i; kept.push(f); }
const later = [];
for (let i = 0; i < 40; i++) test("case " + i, () => {
  const local = function () {};
  local.tag = "local" + i;
  const error = new Error("e"); error.extra = i;
  const date = new Date(i); date.extra = i;
  if (i % 4 === 0) later.push(local, error, date);
  expect([local.tag, error.extra, date.extra]).toEqual(["local" + i, i, i]);
  expect(kept.map(f => f.tag)).toEqual(Array.from({ length: 50 }, (_, j) => j));
  for (let j = 0; j < later.length; j += 3) {
    expect(later[j].tag).toBe("local" + j / 3 * 4);
    expect(later[j + 1].extra).toBe(j / 3 * 4);
    expect(later[j + 2].extra).toBe(j / 3 * 4);
  }
});
"""


class TestPath(unittest.TestCase):
    def run_source(self, source, status=0):
        results = []
        with TemporaryDirectory() as tmp:
            Path(tmp, "case.test.js").write_text(source)
            for tool, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
                proc = subprocess.run([ROOT / tool, mode, "--json", "case.test.js"], cwd=tmp, capture_output=True,
                                      text=True, timeout=60, env={"PATH": "", "HOME": tmp})
                self.assertEqual(proc.returncode, status, proc)
                results.append(json.loads(proc.stdout))
        # One tool prints the file as given, the other its full path.
        errors = [[e[e.index("case.test.js"):] for e in data["errors"]] for data in results]
        self.assertEqual(errors[0], errors[1])
        counts = [[data[key] for key in ("passed", "failed", "skipped")] for data in results]
        self.assertEqual(counts[0], counts[1])
        self.assertEqual(counts[0][2], 0)
        return results[0]

    def test_callbacks_that_can_see_the_context_get_it(self):
        data = self.run_source(CONTEXT)
        self.assertEqual((data["passed"], data["failed"]), (11, 0), data)

    def test_matchers_keep_their_rules_and_failures(self):
        data = self.run_source(MATCHERS, 1)
        self.assertEqual((data["passed"], data["failed"]), (2, 19), data)
        self.assertEqual([re.split(r"\n(?:- Expected\n|    at )", e.split(" > fails ", 1)[1])[0] for e in data["errors"]], FAILURES)

    def test_an_extended_matcher_replaces_the_built_in_one(self):
        data = self.run_source(CUSTOM)
        self.assertEqual((data["passed"], data["failed"]), (2, 0), data)

    def test_functions_errors_and_dates_keep_their_fields_between_tests(self):
        data = self.run_source(FUNCTIONS)
        self.assertEqual((data["passed"], data["failed"]), (40, 0), data)


if __name__ == "__main__":
    unittest.main()
