"""Differential tests for non-contiguous generator scope caches, Vitest console grouping, and globals."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ScopeCacheAndConsoleTests(unittest.TestCase):
    def run_vitest(self, source, *, expected_passed, expected_failed=0, expect_error=None, expect_logs=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "suite.test.mjs"
            path.write_text(source, encoding="utf-8")
            for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool):
                    proc = subprocess.run(
                        [str(ROOT / tool), mode, "--json", str(path)],
                        cwd=tmp,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        env={"HOME": tmp, "PATH": "", "BLOODTEST_NO_CACHE": "1", "TZ": "UTC"},
                    )
                    self.assertEqual(proc.returncode, int(expected_failed > 0), proc)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "passed", "failed", "skipped")],
                        ["bloodjs", expected_passed, expected_failed, 0],
                        report,
                    )
                    if expect_error is not None:
                        self.assertIn(expect_error, str(report["errors"]))
                    if expect_logs is not None:
                        for snippet in expect_logs:
                            self.assertTrue(
                                any(snippet in line for line in report.get("logs", [])),
                                f"expected log containing {snippet!r} in {report.get('logs')!r}",
                            )

    def run_node_and_blood(self, source, *, expected_passed=1, expected_failed=0):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.test.mjs"
            path.write_text(source, encoding="utf-8")
            if NODE:
                node_proc = subprocess.run(
                    [NODE, "--test", "--test-reporter=tap", str(path)],
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env={"HOME": tmp, "PATH": "", "TZ": "UTC"},
                )
                self.assertEqual(node_proc.returncode, int(expected_failed > 0), node_proc)
                self.assertIn(f"# pass {expected_passed}\n", node_proc.stdout)
                self.assertIn(f"# fail {expected_failed}\n", node_proc.stdout)
            for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool):
                    proc = subprocess.run(
                        [str(ROOT / tool), mode, "--json", str(path)],
                        cwd=tmp,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        env={"HOME": tmp, "PATH": "", "BLOODTEST_NO_CACHE": "1", "TZ": "UTC"},
                    )
                    self.assertEqual(proc.returncode, int(expected_failed > 0), proc)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "passed", "failed", "skipped")],
                        ["bloodjs", expected_passed, expected_failed, 0],
                        report,
                    )

    def test_async_generator_non_contiguous_scope_cache(self):
        source = """
import test from "node:test";
import assert from "node:assert/strict";

async function* streamWithRetry(label, options, shouldThrow) {
  const maxAttempts = options.maxAttempts;
  let lastError = null;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    const tag = `${label}:${attempt}`;
    try {
      if (shouldThrow && attempt === maxAttempts) {
        throw new Error(`boom:${tag}`);
      }
      yield `${tag}:${options.suffix}`;
    } catch (err) {
      lastError = err;
      throw lastError;
    }
  }
}

test("contiguous then non-contiguous async generator calls preserve locals", async () => {
  const out1 = [];
  for await (const chunk of streamWithRetry("A", { maxAttempts: 2, suffix: "ok" }, false)) {
    out1.push(chunk);
  }
  assert.deepEqual(out1, ["A:1:ok", "A:2:ok"]);

  const stream = streamWithRetry("B", { maxAttempts: 3, suffix: "hi" }, false);
  const out2 = [];
  for await (const chunk of stream) {
    out2.push(chunk);
  }
  assert.deepEqual(out2, ["B:1:hi", "B:2:hi", "B:3:hi"]);

  const failing = streamWithRetry("C", { maxAttempts: 2, suffix: "x" }, true);
  const seen = [];
  let caught = null;
  try {
    for await (const chunk of failing) {
      seen.push(chunk);
    }
  } catch (err) {
    caught = err;
  }
  assert.deepEqual(seen, ["C:1:x"]);
  assert.ok(caught instanceof Error);
  assert.equal(caught.message, "boom:C:2");
});
"""
        self.run_node_and_blood(source, expected_passed=1)

    def test_async_generator_wide_and_sync_generator_interleaved_scopes(self):
        source = """
import test from "node:test";
import assert from "node:assert/strict";

async function* wideGen(p0, p1, p2, p3, p4) {
  const a0 = p0 + 1;
  const a1 = p1 + 2;
  const a2 = p2 + 3;
  const a3 = p3 + 4;
  const a4 = p4 + 5;
  const a5 = a0 + a1;
  const a6 = a2 + a3;
  const a7 = a4 + a5;
  yield [p0, p1, p2, p3, p4, a6, a7].join(",");
}

function* syncGen(prefix, cfg) {
  const limit = cfg.limit;
  let captured = null;
  try {
    for (let i = 0; i < limit; i++) {
      const value = `${prefix}-${i}`;
      if (i === cfg.failAt) {
        throw new Error(`sync:${value}`);
      }
      yield value;
    }
  } catch (err) {
    captured = err;
    throw captured;
  }
}

test("wide async generator and sync generator stay uncorrupted across caller allocations", async () => {
  const first = [];
  for await (const row of wideGen(1, 2, 3, 4, 5)) first.push(row);
  assert.deepEqual(first, ["1,2,3,4,5,14,16"]);

  const pending = wideGen(10, 20, 30, 40, 50);
  const second = [];
  for await (const row of pending) second.push(row);
  assert.deepEqual(second, ["10,20,30,40,50,77,88"]);

  const s1 = [];
  for (const item of syncGen("X", { limit: 2, failAt: -1 })) s1.push(item);
  assert.deepEqual(s1, ["X-0", "X-1"]);

  const iter = syncGen("Y", { limit: 3, failAt: 1 });
  const s2 = [];
  let syncErr = null;
  try {
    for (const item of iter) s2.push(item);
  } catch (err) {
    syncErr = err;
  }
  assert.deepEqual(s2, ["Y-0"]);
  assert.ok(syncErr instanceof Error);
  assert.equal(syncErr.message, "sync:Y-1");
});
"""
        self.run_node_and_blood(source, expected_passed=1)

    def test_vitest_console_group_methods(self):
        source = """
import { describe, it, expect } from "vitest";

describe("console groups", () => {
  it("supports group, groupCollapsed, and groupEnd", () => {
    expect(typeof console.group).toBe("function");
    expect(typeof console.groupCollapsed).toBe("function");
    expect(typeof console.groupEnd).toBe("function");
    expect(console.group("outer-label")).toBe(undefined);
    expect(console.groupCollapsed("inner %s #%d", "item", 42)).toBe(undefined);
    expect(console.group()).toBe(undefined);
    const detached = console.groupCollapsed;
    expect(detached("detached-group")).toBe(undefined);
    expect(console.groupEnd()).toBe(undefined);
    expect(console.groupEnd()).toBe(undefined);
  });

  it("propagates intentional failure after console.groupCollapsed", () => {
    console.groupCollapsed("failing-group");
    console.groupEnd();
    expect(1).toBe(2);
  });
});
"""
        self.run_vitest(
            source,
            expected_passed=1,
            expected_failed=1,
            expect_error="2",
            expect_logs=["outer-label", "inner item #42", "detached-group"],
        )

    def test_wave10_globals_registered(self):
        source = """
import { it, expect } from "vitest";

it("registers CustomEvent and QueuingStrategy globals", () => {
  expect(typeof CustomEvent).not.toBe("undefined");
  expect(typeof ByteLengthQueuingStrategy).not.toBe("undefined");
  expect(typeof CountQueuingStrategy).not.toBe("undefined");
  expect(typeof Event).not.toBe("undefined");
  expect(typeof ReadableStream).not.toBe("undefined");
  expect(typeof WritableStream).not.toBe("undefined");
  expect(typeof TransformStream).not.toBe("undefined");
});
"""
        self.run_vitest(source, expected_passed=1)

    def test_prepare_stack_trace_capture_stack_trace(self):
        source = """
import test from "node:test";
import assert from "node:assert/strict";

test("Error.captureStackTrace invokes Error.prepareStackTrace with CallSites", () => {
  const saved = Error.prepareStackTrace;
  const savedLimit = Error.stackTraceLimit;
  try {
    let seenThis = null;
    let seenErr = null;
    Error.prepareStackTrace = function(err, callSites) {
      seenThis = this;
      seenErr = err;
      // Re-entrant captureStackTrace must not recurse infinitely.
      const inner = {};
      Error.captureStackTrace(inner);
      assert.equal(typeof inner.stack, "string");
      return callSites;
    };
    const target = {};
    Error.captureStackTrace(target);
    const stack = target.stack;
    assert.equal(seenThis, Error);
    assert.equal(seenErr, target);
    assert.ok(Array.isArray(stack));
    assert.ok(stack.length >= 1);
    const top = stack[0];
    assert.equal(typeof top.getFileName(), "string");
    assert.ok(top.getLineNumber() > 0);
    assert.ok(top.getColumnNumber() > 0);
    assert.equal(typeof top.isEval(), "boolean");
    assert.equal(typeof top.isToplevel(), "boolean");
    assert.equal(typeof top.isNative(), "boolean");
    assert.equal(typeof top.isConstructor(), "boolean");
    assert.equal(typeof top.toString(), "string");
    assert.equal(top.getEvalOrigin(), undefined);
    assert.equal(Object.keys(top).length, 0);

    const errTarget = new Error("depd-style");
    Error.captureStackTrace(errTarget);
    assert.ok(Array.isArray(errTarget.stack));

    Error.stackTraceLimit = 0;
    const emptyTarget = {};
    Error.captureStackTrace(emptyTarget);
    assert.deepEqual(emptyTarget.stack, []);

    Error.prepareStackTrace = () => {
      throw new Error("prepare boom");
    };
    assert.throws(() => {
      const boom = {};
      Error.captureStackTrace(boom);
      return boom.stack;
    }, /prepare boom/);
  } finally {
    Error.prepareStackTrace = saved;
    Error.stackTraceLimit = savedLimit;
  }
});
"""
        self.run_node_and_blood(source, expected_passed=1)


if __name__ == "__main__":
    unittest.main()
