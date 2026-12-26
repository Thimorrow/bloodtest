"""Differential tests for asymmetric mock matchers, custom thenables, and bounded intervals."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODTEST = ROOT / "bloodtest"


def run_node(source: str, env: dict[str, str]) -> str:
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", source],
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed ({proc.returncode}): {proc.stderr or proc.stdout}")
    return proc.stdout.strip()


class MatchersThenablesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.root),
            "TMPDIR": str(self.root),
        }

    def run_blood(self, source: str, name: str = "case.test.js", extra_args: list[str] | None = None,
                  use_bloodtest: bool = False) -> tuple[int, dict]:
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        cmd = [str(BLOODTEST), "--blood"] if use_bloodtest else [str(BLOODJS), "--test"]
        cmd += ["--json", *(extra_args or []), str(path)]
        proc = subprocess.run(cmd, cwd=self.root, env=self.env, text=True, capture_output=True, timeout=15)
        self.assertTrue(proc.stdout.strip(), f"empty stdout (rc={proc.returncode}): {proc.stderr}")
        return proc.returncode, json.loads(proc.stdout)

    def assert_passes(self, source: str, expected_passed: int, name: str = "case.test.js",
                      extra_args: list[str] | None = None):
        rc, report = self.run_blood(source, name=name, extra_args=extra_args)
        self.assertEqual(rc, 0, report)
        self.assertEqual((report["passed"], report["failed"]), (expected_passed, 0), report)
        if BLOODTEST.exists():
            rc_bt, report_bt = self.run_blood(source, name=name, extra_args=extra_args, use_bloodtest=True)
            self.assertEqual(rc_bt, 0, report_bt)
            self.assertEqual((report_bt["passed"], report_bt["failed"]), (expected_passed, 0), report_bt)

    def test_custom_thenables_match_node(self):
        script = r"""
class QueryBuilder {
  constructor(rows) {
    this.rows = rows;
  }
  then(onFulfilled, onRejected) {
    return Promise.resolve(this.rows).then(onFulfilled, onRejected);
  }
}

async function run() {
  const order = [];
  const basic = {
    then(resolve) {
      order.push("then");
      resolve(42);
    }
  };
  const p = Promise.resolve(basic);
  order.push("sync");
  const v1 = await p;

  const query = new QueryBuilder([{ id: 1 }, { id: 2 }]);
  const rows = await query;

  const nested = {
    then(resolve) {
      resolve({
        then(res) {
          res(Promise.resolve("deep"));
        }
      });
    }
  };
  const vNested = await nested;

  const once = {
    then(resolve, reject) {
      resolve("first");
      reject(new Error("ignored"));
      throw new Error("also ignored");
    }
  };
  const vOnce = await once;

  let rejectedMsg = "";
  try {
    await { then(_, reject) { reject(new Error("boom")); } };
  } catch (e) {
    rejectedMsg = e.message;
  }

  let thrownMsg = "";
  try {
    await { then() { throw new Error("sync throw"); } };
  } catch (e) {
    thrownMsg = e.message;
  }

  let getterMsg = "";
  try {
    await { get then() { throw new Error("getter boom"); } };
  } catch (e) {
    getterMsg = e.message;
  }

  const nonCallable = { then: 123, ok: true };
  const getterNonCallable = { get then() { return 42; }, ok: true };
  const vNonCallable = await Promise.resolve(nonCallable);
  const vGetterNonCallable = await Promise.resolve(getterNonCallable);

  const combined = await Promise.all([
    { then(res) { res(1); } },
    new QueryBuilder(2),
    Promise.resolve(3),
  ]);

  return {
    order,
    v1,
    rows,
    vNested,
    vOnce,
    rejectedMsg,
    thrownMsg,
    getterMsg,
    samePlain: vNonCallable === nonCallable,
    sameGetter: vGetterNonCallable === getterNonCallable,
    combined,
  };
}
"""
        node_out = run_node(script + "\nconsole.log(JSON.stringify(await run()));", self.env)
        expected = json.loads(node_out)

        test_src = f"""
import {{ test, expect, vi }} from "vitest";
{script}
test("custom thenables match node", async () => {{
  const actual = await run();
  expect(actual).toEqual({json.dumps(expected)});

  const fn = vi.fn().mockResolvedValue({{ then(res) {{ res("mocked"); }} }});
  expect(await fn()).toBe("mocked");

  const lazy = vi.fn(() => new QueryBuilder([7, 8]));
  expect(await lazy()).toEqual([7, 8]);

  const chained = await Promise.resolve(1).then(() => ({{ then(res) {{ res(99); }} }}));
  expect(chained).toBe(99);

  let selfResolve;
  let cycleErr = "";
  selfResolve = new Promise(resolve => {{
    queueMicrotask(() => resolve(selfResolve));
  }});
  try {{
    await selfResolve;
  }} catch (e) {{
    cycleErr = String(e.message || e);
  }}
  expect(cycleErr.length).toBeGreaterThan(0);
}});
"""
        self.assert_passes(test_src, 1)

    def test_thenable_failure_propagates(self):
        src = """
import { test, expect } from "vitest";
test("bad assertion after thenable", async () => {
  const x = await { then(res) { res(10); } };
  expect(x).toBe(11);
});
test("unhandled rejection from thenable", async () => {
  await { then(_, rej) { rej(new Error("unhandled boom")); } };
});
"""
        rc, report = self.run_blood(src)
        self.assertEqual(rc, 1, report)
        self.assertEqual((report["passed"], report["failed"]), (0, 2), report)
        self.assertIn("expected 10 toBe 11", report["errors"][0])
        self.assertIn("unhandled boom", report["errors"][1])

    def test_asymmetric_matchers_in_mock_assertions(self):
        src = """
import { test, expect, vi } from "vitest";

class BasePayload {
  inherited() {}
}

test("recursive asymmetric matching in mock calls and equality", () => {
  const send = vi.fn();
  const payload = Object.create({ kind: "email", version: 2 });
  payload.url = "http://localhost:8025/api/v1/send";
  payload.headers = { "content-type": "application/json", "x-req": "abc-123" };
  payload.tags = ["transactional", "welcome", "v2"];
  payload.score = 3.14159;
  send(payload.url, payload);

  expect(send).toHaveBeenCalledWith(
    expect.stringContaining("/api/v1/send"),
    expect.objectContaining({
      kind: "email",
      version: 2,
      url: expect.stringMatching(/^http:\\/\\/localhost/),
      headers: expect.objectContaining({
        "content-type": expect.stringContaining("json"),
        "x-req": expect.anything(),
      }),
      tags: expect.arrayContaining(["welcome", expect.stringMatching(/^v\\d+$/)]),
      score: expect.closeTo(3.14, 2),
    })
  );
  expect(send).toHaveBeenLastCalledWith(expect.any(String), expect.objectContaining({ kind: "email" }));
  expect(send).toHaveBeenNthCalledWith(1, expect.any(String), expect.not.objectContaining({ kind: "sms" }));
  expect(send).toHaveBeenCalledExactlyOnceWith(expect.any(String), expect.objectContaining({ version: 2 }));

  const failFn = vi.fn();
  failFn(new TypeError("invalid port"));
  expect(failFn).toHaveBeenCalledWith(expect.objectContaining({ name: "TypeError", message: "invalid port" }));
  expect(failFn).not.toHaveBeenCalledWith(expect.objectContaining({ name: "RangeError" }));

  const retFn = vi.fn(() => ({ id: 7, meta: { ok: true } }));
  retFn();
  expect(retFn).toHaveReturnedWith(expect.objectContaining({
    id: expect.any(Number),
    meta: expect.objectContaining({ ok: true }),
  }));

  expect({ a: 1, b: [10, 20] }).toEqual(expect.objectContaining({
    a: expect.any(Number),
    b: expect.arrayContaining([20]),
  }));
});
"""
        self.assert_passes(src, 1)

    def test_asymmetric_mock_failures_propagate(self):
        src = """
import { test, expect, vi } from "vitest";
test("mismatch inside objectContaining", () => {
  const fn = vi.fn();
  fn({ a: 1, nested: { b: "nope" } });
  expect(fn).toHaveBeenCalledWith(expect.objectContaining({
    nested: expect.objectContaining({ b: "yes" }),
  }));
});
test("missing property inside objectContaining", () => {
  const fn = vi.fn();
  fn({ a: 1 });
  expect(fn).toHaveBeenCalledWith(expect.objectContaining({ missing: expect.anything() }));
});
test("negated objectContaining fails when matched", () => {
  const fn = vi.fn();
  fn({ a: 1, b: 2 });
  expect(fn).toHaveBeenCalledWith(expect.not.objectContaining({ a: 1 }));
});
"""
        rc, report = self.run_blood(src)
        self.assertEqual(rc, 1, report)
        self.assertEqual((report["passed"], report["failed"]), (0, 3), report)

    def test_bun_real_set_interval_and_clear_interval(self):
        src = """
import { test, expect } from "bun:test";

test("setInterval ticks with args and stops on clearInterval", done => {
  const ticks = [];
  const id = setInterval((label) => {
    ticks.push(label + ":" + (ticks.length + 1));
    if (ticks.length === 3) {
      clearInterval(id);
      expect(ticks).toEqual(["t:1", "t:2", "t:3"]);
      done();
    }
  }, 5, "t");
});

test("clearInterval prevents first tick", done => {
  let fired = false;
  const id = setInterval(() => { fired = true; }, 5);
  clearInterval(id);
  setTimeout(() => {
    expect(fired).toBe(false);
    done();
  }, 20);
});

test("toBeTypeOf in bun:test", () => {
  expect("hi").toBeTypeOf("string");
  expect(42).toBeTypeOf("number");
  expect(true).toBeTypeOf("boolean");
  expect(undefined).toBeTypeOf("undefined");
  expect(null).toBeTypeOf("object");
  expect(() => {}).toBeTypeOf("function");
  expect(Symbol("s")).toBeTypeOf("symbol");
});
"""
        self.assert_passes(src, 3, name="bun_interval.test.js")

    def test_vitest_unawaited_interval_does_not_hang(self):
        # Exercises bun_timer directly when Vitest mode also maps setInterval/clearInterval.
        # Kept as a direct check via bun:test unawaited timer rejection invariant:
        src = """
import { test } from "bun:test";
test("unawaited interval requires done", () => {
  setInterval(() => {}, 5);
});
"""
        rc, report = self.run_blood(src, name="bun_interval_fail.test.js")
        self.assertEqual(rc, 1, report)
        self.assertEqual((report["passed"], report["failed"]), (0, 1), report)
        self.assertIn("pending Bun timer", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
