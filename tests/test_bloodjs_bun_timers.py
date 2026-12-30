"""Bun callback timers and checkpoints, with no external JS runtime on PATH."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HEADER = """import {test, expect, describe, beforeEach, beforeAll, afterEach, afterAll,
    onTestFinished, setDefaultTimeout, jest} from "bun:test";
"""


class BloodBunTimers(unittest.TestCase):
    def check(self, code, passed, failed=0, header=HEADER):
        with TemporaryDirectory() as root:
            case = Path(root) / "timers.test.ts"
            case.write_text(header + code)
            for binary, mode in (("bloodtest", "--blood"), ("bloodjs", "--test")):
                proc = subprocess.run(
                    [ROOT / binary, mode, "--serial", "--json", case], cwd=root,
                    env={**os.environ, "PATH": "", "HOME": root}, text=True,
                    capture_output=True, timeout=12, check=False,
                )
                data = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, int(failed > 0), proc)
                self.assertEqual([data[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", passed, failed, 0], data)
                self.assertEqual(len(data["errors"]), failed, data)
            return data

    def test_microtasks_and_ticks_run_before_the_await_continuation_in_order(self):
        self.check("""
            test("checkpoint", async () => {
                const events = ["sync"];
                queueMicrotask(() => {
                    events.push("micro");
                    queueMicrotask(() => events.push("nested"));
                });
                process.nextTick(value => events.push(value), "tick");
                await 1;
                events.push("after");
                await Promise.resolve(true);
                events.push("after2");
                expect(events).toEqual(["sync", "tick", "micro", "after", "nested", "after2"]);
            });
            test("turn", done => {
                let events = [];
                setTimeout((x, y) => {
                    events.push(x, y);
                    expect(events).toEqual(["tick", "micro", "immediate", "timer", "end"]);
                    done();
                }, 3, "timer", "end");
                setImmediate(value => events.push(value), "immediate");
                queueMicrotask(() => events.push("micro"));
                process.nextTick(() => events.push("tick"));
            });
            test.failing("rejected promise", async () => { await Promise.reject("failure"); });
        """, 3)

    def test_timers_in_hooks_capture_state_and_can_be_cancelled(self):
        self.check("""
            const events = [];
            describe("group", () => {
                beforeAll(done => setImmediate(() => { events.push("start"); done(); }));
                beforeEach(async done => { events.push(await "before"); setTimeout(done, 1); });
                afterEach(done => { process.nextTick(() => { events.push("after"); done(); }); });
                afterAll(done => { setTimeout(() => { events.push("end"); done(); }, 2); });
                test("body", done => {
                    const local = { msg: "test" };
                    onTestFinished(cb => setImmediate(() => { events.push("finish"); cb(); }));
                    const invalid = () => { throw new Error("cancelled"); };
                    const id = setTimeout(invalid, 10);
                    clearTimeout(id);
                    clearImmediate(setImmediate(invalid));
                    setImmediate(() => { events.push(local.msg); done(); });
                });
            });
            test("verify", () => expect(events).toEqual(["start", "before", "test", "after", "finish", "end"]));
        """, 2)

    def test_timeouts_are_not_expected_failures_and_late_work_is_discarded(self):
        data = self.check("""
            let stale = false;
            setDefaultTimeout(4);
            test.failing("default", done => setTimeout(() => { stale = true; done(); }, 80));
            test("options", done => setTimeout(done, 60), {timeout: 3});
            test("number", done => setTimeout(done, 60), 3);
            test("sibling", done => setImmediate(() => { expect(stale).toBeFalse(); done(); }), 250);
        """, 1, 3)
        self.assertTrue(all("timed out" in e for e in data["errors"]), data)
        self.assertIn("4ms", data["errors"][0])

    def test_exceptions_reach_the_correct_case(self):
        data = self.check("""
            test("throw", done => setImmediate(() => { throw new Error("callback failure"); }));
            test("done error", done => process.nextTick(done, new Error("tick failure")));
            test("microtask", async () => {
                queueMicrotask(() => { throw new Error("checkpoint error"); });
                await 1;
                console.log("not reached");
            });
            test("done then throw", done => setTimeout(() => { done(); throw new Error("late throw"); }, 1));
            test("after", () => expect(1).toBe(1));
        """, 1, 4)
        self.assertEqual(data["logs"], [])
        for error, expected in zip(data["errors"], ["callback failure", "tick failure", "checkpoint error", "late throw"]):
            self.assertIn(expected, error)

    def test_untracked_jobs_and_unsupported_callbacks_do_not_disappear(self):
        data = self.check("""
            test.failing("pending", () => setTimeout(() => {}, 1));
            test.failing("async timer", done => setImmediate(async () => { await null; unsupportedHost(); done(); }));
            test.failing("late", done => { setTimeout(done, 5); done(); });
            test.failing("unsupported", done => setTimeout(() => { unsupportedHost(); done(); }, 1));
            test("clean", done => process.nextTick(done));
        """, 1, 4)
        self.assertIn("marked as failing passed", data["errors"][0])
        self.assertIn("unsupportedHost", data["errors"][1])
        self.assertIn("unsupportedHost", data["errors"][-1])

    def test_other_frameworks_share_the_timers_and_locals_win(self):
        self.check("""
            test("globals", () => {
                expect(typeof process).toBe("object");
                expect(process.env.NODE_ENV).toBe("test");
                expect(typeof process.nextTick).toBe("function");
                expect(typeof setImmediate).toBe("function");
                expect(typeof setTimeout).toBe("function");
                expect(typeof Bun).toBe("undefined");
                expect(typeof queueMicrotask).toBe("function");
                expect(queueMicrotask).toBe(globalThis.queueMicrotask);
            });
        """, 1, header='import {test, expect} from "vitest";\n')
        self.check("""
            const setImmediate = () => 19;
            test("shadow", () => {
                expect(setImmediate()).toBe(19);
                expect(typeof process).toBe("object");
            });
        """, 1)
