"""Exercise the embedded Vitest clock through the JavaScriptCore CLI."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

# Also runnable unchanged under Vitest.
CLOCK = """
import { afterEach, expect, test, vi } from "vitest";
afterEach(() => vi.useRealTimers());

test("date only, then timers", async () => {
  const original = Date, timeout = setTimeout;
  const start = new Date("2024-01-02T03:04:05.000Z");
  expect(vi.getMockedSystemTime()).toBeNull();
  vi.setSystemTime(start);
  expect(vi.isFakeTimers()).toBe(false);
  expect(setTimeout).toBe(timeout);
  await new Promise(resolve => setTimeout(resolve, 1));
  expect(Date.now()).toBe(+start);
  expect(Date()).toBe(start.toString());
  expect(new Date()).toEqual(start);
  expect(start).toBeInstanceOf(Date);
  expect(new Date(0)).toBeInstanceOf(original);
  expect(new Date(2001, 0, 3).getDate()).toBe(3);
  expect(Date.parse(start.toISOString())).toBe(+start);
  expect(Date.UTC(1970, 0, 1)).toBe(0);
  expect(vi.useFakeTimers()).toBe(vi);
  expect(vi.isFakeTimers()).toBe(true);
  expect(vi.getMockedSystemTime()).toEqual(start);
  expect(vi.getRealSystemTime()).not.toBe(+start);
  const seen = [];
  setTimeout(() => {
    seen.push(Date.now());
    vi.setSystemTime(20);
  }, 7);
  setTimeout(() => seen.push(Date.now()), 9);
  vi.advanceTimersByTime(3).setSystemTime("2030-01-01T00:00:00Z");
  expect(seen).toEqual([]);
  vi.advanceTimersByTime(10);
  expect(seen).toEqual([Date.UTC(2030, 0, 1) + 4, 22]);
  expect(+new Date()).toBe(26);
  expect(vi.useRealTimers()).toBe(vi);
  expect(Date).toBe(original);
  expect(setTimeout).toBe(timeout);
  expect(vi.getMockedSystemTime()).toBeNull();
});

test("registration order, nested timers and cancellation", () => {
  vi.useFakeTimers({ now: 0 });
  const calls = [];
  const id = setInterval((a, b) => {
    calls.push(a + b + Date.now());
    if (Date.now() === 6) clearInterval(id);
  }, 3, "i", ":");
  setTimeout(() => {
    calls.push("a");
    clearTimeout(cancelled);
    setTimeout(() => calls.push(Date.now()), 0);
  }, 3);
  const cancelled = setTimeout(() => { throw Error("cancelled"); }, 3);
  setTimeout(() => calls.push("b"), 3);
  setTimeout(() => calls.push("before repeat"), 6);
  setTimeout(() => calls.push("later"), 60000);
  expect(vi.getTimerCount()).toBe(6);
  vi.advanceTimersByTime(3);
  expect(calls).toEqual(["i:3", "a", "b"]);
  expect(vi.getTimerCount()).toBe(4);
  vi.runAllTimers();
  expect(calls).toEqual(["i:3", "a", "b", 4, "before repeat", "i:6", "later"]);
  expect(Date.now()).toBe(60000);
  setInterval(() => { throw Error("cleared"); }, 0);
  vi.clearAllTimers().runAllTimers();
  expect(vi.getTimerCount()).toBe(0);
  expect(Date.now()).toBe(0);
});

test("async advances drain promise chains between timers", async () => {
  vi.useFakeTimers({ now: 0 });
  const seen = [];
  Promise.resolve().then(() => setTimeout(() => seen.push("first"), 1));
  setTimeout(async () => {
    seen.push(Date.now());
    for (let i = 0; i < 20; i++) await Promise.resolve();
    queueMicrotask(() => seen.push("job"));
    await new Promise(resolve => setTimeout(resolve, 2));
    seen.push(Date.now());
    setTimeout(async (a, b) => {
      await Promise.resolve();
      setTimeout(() => seen.push(a + b), 3);
    }, 7, "la", "st");
  }, 2);
  setTimeout(() => seen.push("second"), 2);
  expect(await vi.advanceTimersByTimeAsync(5)).toBe(vi);
  expect(seen).toEqual(["first", 2, "job", "second", 4]);
  expect(Date.now()).toBe(5);
  expect(await vi.runAllTimersAsync()).toBe(vi);
  expect(seen).toEqual(["first", 2, "job", "second", 4, "last"]);
  expect(Date.now()).toBe(14);
  setTimeout(() => queueMicrotask(() => seen.push("after")), 0);
  vi.advanceTimersByTime(0);
  expect(seen.at(-1)).toBe("last");
  await Promise.resolve();
  expect(seen.at(-1)).toBe("after");
});

test("waitFor retries throws and rejections on real and fake clocks", async () => {
  let loaded = false;
  setTimeout(() => { loaded = true; }, 2);
  await vi.waitFor(() => expect(loaded).toBe(true), { interval: 1 });
  vi.useFakeTimers({ now: 0 });
  const checks = [];
  setTimeout(() => { loaded = false; }, 6);
  const value = await vi.waitFor(async () => {
    checks.push(Date.now());
    expect(loaded).toBe(false);
    return "ready";
  }, { interval: 2, timeout: 500 });
  expect(checks).toEqual([2, 4, 6]);
  expect(value).toBe("ready");
  let calls = 0;
  await vi.waitFor(async () => {
    calls++;
    await new Promise(resolve => setTimeout(resolve, 4));
  }, { interval: 2, timeout: 500 });
  expect(calls).toBe(1);
  expect(vi.getTimerCount()).toBe(0);
});

test("selective install and restoring real timers", async () => {
  const original = Date, realTimeout = setTimeout;
  vi.useFakeTimers({ now: new Date(500), toFake: ["Date"] });
  expect(setTimeout).toBe(realTimeout);
  vi.advanceTimersByTime(4);
  expect(Date.now()).toBe(504);
  vi.useFakeTimers();
  expect(Date.now()).toBe(504);
  setTimeout(() => { throw Error("stale"); }, 0);
  vi.useRealTimers();
  expect(Date).toBe(original);
  expect(setTimeout).toBe(realTimeout);
  await new Promise(resolve => setTimeout(resolve, 1));
});
"""


class FakeTimers(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "clock.test.ts"

    def check(self, *args, passed=0, failed=0, runs=1):
        proc = subprocess.run(
            [BIN, "--native", "--json", *args],
            cwd=self.root, env={**os.environ, "PATH": ""},
            input="\n" * runs, capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        rows = proc.stdout.splitlines()
        self.assertEqual(len(rows), runs, proc)
        for line in rows:
            report = json.loads(line)
            self.assertEqual(
                (report["engine"], report["passed"], report["failed"], report["skipped"]),
                ("blood", passed, failed, 0), report,
            )
        return report["errors"]

    def test_clock_failure_and_repair(self):
        self.case.write_text(CLOCK.replace("toBe(14)", "toBe(15)"))
        errors = self.check(passed=4, failed=1)
        self.assertIn("expected 14 toBe 15", errors[0])
        self.case.write_text(CLOCK)
        self.check(passed=5)
        self.check("--stdin", "--hot", passed=5, runs=2)

    def test_cleanup_even_after_failure(self):
        source = """
          import { test, vi, expect } from "vitest";
          const clean = !vi.isFakeTimers() && Date.now() > 1000 && !setTimeout.mock;
          test("clean", () => expect(clean).toBe(true));
          test("leave the clock installed", () => {
            vi.useFakeTimers({ now: 0 });
            expect(vi.getTimerCount()).toBe(0);
            vi.spyOn(globalThis, "setTimeout");
            setTimeout(() => { throw Error("leak"); }, 0);
            throw Error("intentional");
          });
        """
        self.case.write_text(source)
        self.check("--stdin", "--hot", passed=1, failed=1, runs=3)
        (self.root / "other.test.ts").write_text(source)
        self.check(passed=2, failed=2)
        self.check("--serial", "--no-isolate", passed=2, failed=2)

    def test_errors_are_not_silently_ignored(self):
        for body, message in [
            ("vi.runAllTimers()", "vi.useFakeTimers"),
            ("vi.useFakeTimers({ shouldAdvance: true })", "unsupported"),
            ('vi.useFakeTimers({ toFake: ["Date"], toNotFake: ["Date"] })', "cannot be used together"),
            ('vi.useFakeTimers({ toFake: ["nextTick"] })', "Unsupported"),
            ("vi.useFakeTimers().advanceTimersByTime(-1)", "non-negative"),
            ('await vi.waitFor(() => { throw Error("still waiting") }, 3)', "still waiting"),
            ("await vi.waitFor(() => new Promise(() => {}), 3)", "Timed out"),
            ("vi.useFakeTimers(); await new Promise(ok => setTimeout(ok, 1))", "did not settle"),
            ('vi.useFakeTimers(); setTimeout(() => { throw Error("tick") }); vi.runAllTimers()', "tick"),
            ('vi.useFakeTimers(); setTimeout(() => { throw Error("bad") }); await vi.runAllTimersAsync()', "bad"),
            ('vi.useFakeTimers(); setTimeout(async () => { throw Error("bad") }); await vi.runAllTimersAsync()', "Unhandled promise rejection"),
            ("vi.useFakeTimers({ loopLimit: 4 }); setInterval(() => {}, 1); vi.runAllTimers()", "infinite loop"),
            ("vi.useFakeTimers({ loopLimit: 4 }); setInterval(() => {}, 0); await vi.advanceTimersByTimeAsync(1)", "infinite loop"),
        ]:
            with self.subTest(body):
                self.case.write_text('import { test, vi } from "vitest"; test("failure", async () => {' + body + '})')
                self.assertIn(message, self.check(failed=1)[0])


if __name__ == "__main__":
    unittest.main()
