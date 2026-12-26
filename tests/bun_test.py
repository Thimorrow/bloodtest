"""Exercise the Bun adapter through the compiled CLI, with no external runner."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
HEADER = """
    import {test, it, describe, expect, beforeEach, beforeAll, afterEach, afterAll,
            onTestFinished, setDefaultTimeout, setSystemTime, mock, jest, vi, spyOn} from 'bun:test';
"""


class NativeBun(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "example.test.ts"
        (self.root / "package.json").write_text('{"scripts":{"test":"bun test"}}')
        self.env = {**os.environ, "PATH": "", "HOME": tmp.name,
                    "XDG_CACHE_HOME": str(self.root / ".cache"), "BLOODTEST_NO_CACHE": "1"}

    def check(self, code, passed, failed=0, skipped=0, *, args=(), runs=1, header=HEADER):
        self.case.write_text(header + code)
        stdin = ["--stdin"] if runs > 1 else []
        proc = subprocess.run(
            [BIN, "--native", "--json", *args, *stdin], cwd=self.root, env=self.env,
            capture_output=True, text=True, timeout=12, check=False,
            input="\n" * runs if stdin else None,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        reports = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(reports), runs, proc)
        for report in reports:
            self.assertEqual(
                tuple(report[k] for k in ("engine", "passed", "failed", "skipped")),
                ("blood", passed, failed, skipped), report,
            )
            self.assertEqual(bool(report["errors"]), bool(failed), report)
        return reports[-1]

    def test_registration_order_hooks_callback_and_repair(self):
        code = """
            import {multiply} from './math';
            const trace = [];
            beforeAll(done => setImmediate(() => { trace.push("start"); done(); }));
            beforeEach(async () => { await 0; trace.push("in"); });
            afterEach(() => trace.push("out"));
            describe.each(["nested"])("group %s", async name => {
                await 0;
                beforeEach(done => queueMicrotask(() => { trace.push(name); done(); }));
                afterEach(() => trace.push("after"));
                it.each([[1, 2], [2, 4], [3, 6]])("row %# / %i", (n, expected, done) => {
                    expect.assertions(1);
                    onTestFinished(() => trace.push("finish"));
                    afterAll(() => trace.push("inside"));
                    trace.push(n);
                    expect(multiply(n)).toBe(expected);
                    done();
                });
            });
            afterAll(() => console.log(trace.join(",")));
        """
        for value in (4, 7, 4):
            (self.root / "math.ts").write_text(
                f"export const multiply = n => n === 2 ? {value} : n * 2;"
            )
            failed = int(value != 4)
            report = self.check(code, 3 - failed, failed)
            if failed:
                self.assertIn("group nested > row 1 / 2", report["errors"][0])
            self.assertEqual(len(report["logs"]), 1)
            self.assertTrue(report["logs"][0].endswith("start" + "".join(
                f",in,nested,{n},inside,after,out,finish" for n in range(1, 4)
            )), report)

    def test_conditional_rows_and_name_filter(self):
        report = self.check("""
            test.if(true).each([{id:"a"}, {id:"b"}])("pick $id", row => console.log(row.id));
            test.skipIf(true)("pick b disabled", () => { throw Error("not selected"); });
            describe.if(false)("pick b group", () => {
                beforeAll(() => { throw Error("not selected"); });
                test("body", () => { throw Error("not selected"); });
            });
            test.todoIf(true)("pick b later");
        """, 1, skipped=4, args=("-t", "pick b"))
        self.assertEqual(len(report["logs"]), 1)
        self.assertTrue(report["logs"][0].endswith(" > b"))

    def test_callbacks_assertions_and_expected_failure(self):
        report = self.check("""
            test("rejects", async done => { await 0; done(Error("from done")); });
            test("throws after done", done => { done(); throw Error("late"); });
            test("no assertions", () => { expect.hasAssertions(); expect(2); });
            test("ignored promise", () => { expect(Promise.resolve(2)).resolves.toBe(3); });
            test("negative", () => expect(2).not.toBeEven());
            test.failing("unexpected pass", () => expect(true).toBeTrue());
            test.failing("unsupported API", () => expect(2).unknown?.());
            test.failing("expected rejection", async () => { await Promise.reject(Error("known")); });
            test("caught promise", async () => {
                await expect(expect(Promise.resolve(2)).resolves.toBe(1)).rejects.toThrow("toBe");
            });
            test("count", () => {
                expect.assertions(2);
                const same = expect(3);
                same.toBeOdd();
                same.toBeInteger();
            });
        """, 3, 7)
        for reason, error in zip(["from done", "late", "at least one assertion", "toBe",
                                  "toBeEven", "marked as failing", "Unsupported bun:test"], report["errors"]):
            self.assertIn(reason, error)

    def test_timeouts_are_final_and_do_not_lose_siblings(self):
        report = self.check("""
            setDefaultTimeout(40);
            const end = [];
            afterEach(() => end.push("end"));
            test("never", done => {});
            test.failing("deadline", () => new Promise(() => {}), {timeout: 10});
            test("timer", async () => { await Bun.sleep(2000); console.log("late"); }, 20);
            describe("setup", () => {
                beforeEach(done => {}, 15);
                test("body", () => console.log("unexpected"));
            });
            test("sibling", () => expect(end).toHaveLength(4));
        """, 1, 4)
        self.assertFalse(report["logs"], report)
        for title, error in zip(["never", "deadline", "timer", "setup > body"], report["errors"]):
            self.assertIn(title, error)
            self.assertIn("timed out", error)

    def test_retry_repeats_and_hook_failures(self):
        report = self.check("""
            let attempts = 0, repeated = 0;
            const log = [];
            describe("suite", () => {
                beforeEach(() => log.push("before"));
                afterEach(() => log.push("after"));
                test("flaky", () => {
                    onTestFinished(() => log.push("finish"));
                    if (++attempts < 3) throw Error("retry");
                }, { retry: 2 });
                test("repeat", () => { repeated++; }, { repeats: 2 });
            });
            test("record", () => {
                expect(log.join(",")).toBe("before,after,finish,".repeat(3) + "before,after,before,after,before,after");
                expect(repeated).toBe(3);
            });
            test("failure", () => { throw Error("last"); }, { retry: 1 });
            test("teardown", () => onTestFinished(() => { throw Error("failed cleanup"); }));
            test("both", () => expect(() => test("late", () => {})).toThrow("after collection"));
            expect(() => test("invalid", () => {}, {retry:1, repeats:1})).toThrow("Cannot set both");
        """, 4, 2)
        self.assertIn("failure: Error: last", report["errors"][0])
        self.assertIn("failed cleanup", report["errors"][1])

    def test_timer_errors_are_attributed_and_cleanup_runs(self):
        report = self.check("""
            let after = 0;
            afterEach(() => { after++; });
            test("timer throws", done => {
                setTimeout(() => { throw Error("inside timer"); }, 1);
            });
            test("tick throws", done => {
                process.nextTick(() => { throw Error("inside tick"); });
            });
            test("kept", () => expect(after).toBe(2));
        """, 1, 2)
        self.assertIn("timer throws: Error: inside timer", report["errors"][0])
        self.assertIn("tick throws: Error: inside tick", report["errors"][1])

    def test_scoped_focus_and_typed_arrays(self):
        self.check("""
            test("outside", () => { throw Error("unfocused"); });
            describe.only("focus", () => {
                test("view", () => {
                    const bytes = new Uint8Array([5, 6, 7]);
                    expect(bytes.subarray(1)).toEqual(new Uint8Array([6, 7]));
                    expect(bytes.subarray(1)).not.toEqual(new Uint8Array([5, 6]));
                });
                it.skip("disabled", () => { throw Error("disabled"); });
            });
        """, 1, skipped=1)

    def test_concurrent_cases_overlap_and_report_individually(self):
        code = """
            let release;
            const signal = new Promise(resolve => { release = resolve; });
            let done = false;
            test.concurrent("selected waits", async () => { await signal; done = true; }, 500);
            test.concurrent("selected releases", () => {
                release();
                expect(() => onTestFinished(() => {})).toThrow("concurrent test");
            });
            test.concurrent("filtered", () => { throw Error("specific"); });
            test.serial("selected joins", () => expect(done).toBeTrue());
        """
        report = self.check(code, 3, 1)
        self.assertIn("filtered: Error: specific", report["errors"][0])
        self.check(code, 3, skipped=1, args=("-t", "selected"))

    def test_mock_lifetimes_and_spy_descriptors(self):
        self.check("""
            test("disposal", () => {
                const proto = { greet: () => "hello" }, obj = Object.create(proto);
                expect(mock).toBe(jest.fn);
                expect(mock).toBe(vi.fn);
                expect(spyOn).toBe(jest.spyOn);
                {
                    using spy = spyOn(obj, "greet").mockReturnValueOnce("bye");
                    expect(spyOn(obj, "greet")).toBe(spy);
                    expect(obj.greet()).toBe("bye");
                    expect(obj.greet()).toBe("hello");
                    expect(spy.mock.contexts[0]).toBe(obj);
                    expect(spy.mock.instances).toBeEmpty();
                    expect(spy).nthReturnedWith(2, "hello");
                }
                expect(Object.hasOwn(obj, "greet")).toBeFalse();
            });
            test("property", () => {
                const obj = {count: 2};
                const original = Object.getOwnPropertyDescriptor(obj, "count");
                const spy = spyOn(obj, "count");
                expect(obj.count).toBe(2);
                obj.count = 7;
                expect(spy.mock.calls).toEqual([[], [7]]);
                spy.mockReturnValue(9);
                expect(obj.count).toBe(9);
                mock.restore();
                expect(Object.getOwnPropertyDescriptor(obj, "count")).toEqual(original);
                expect(spy).not.toHaveBeenCalled();
            });
            test("temporary implementations", async () => {
                const fn = mock(() => 4).mockName("count").mockReturnValueOnce(8);
                await expect(fn.withImplementation(() => 3, async () => {
                    await 0;
                    expect(fn()).toBe(3);
                    throw Error("inside");
                })).rejects.toThrow("inside");
                expect(fn()).toBe(8);
                expect(fn()).toBe(4);
                const history = fn.mock;
                mock.clearAllMocks();
                expect(history.calls).toHaveLength(3);
                expect(fn.mock.calls).toBeEmpty();
                expect(fn.getMockName()).toBe("count");
                expect(fn()).toBe(4);
                expect(fn.mockReset()).toBe(fn);
                expect(fn()).toBeUndefined();
            });
        """, 3, runs=2)

    def test_clock_hot_reset_and_scope(self):
        self.check("""
            const start = Date.now();
            test("clock and spies", () => {
                expect(Math.max(1, 2)).toBe(2);
                expect(start).toBeGreaterThan(1000);
                setSystemTime(new Date(10));
                expect(Date.now()).toBe(10);
                setSystemTime();
                expect(jest.useFakeTimers()).toBe(jest);
                jest.setSystemTime(50);
                const callback = mock();
                setTimeout(callback, 20);
                jest.advanceTimersByTime(20);
                expect(callback).toHaveBeenCalledOnce();
                expect(jest.now()).toBe(70);
                spyOn(Math, "max").mockReturnValue(0);
            });
        """, 1, args=("--hot",), runs=3)

    def test_explicit_globals_and_imports(self):
        self.check("""
            test.if(true)("globals", done => {
                expect(test).toBe(require("bun:test").test);
                expect(vi.fn).toBe(jest.fn);
                setImmediate(done);
            });
        """, 1, args=("--framework=bun",), header="")
        self.check("""
            test("ordinary globals", () => {
                expect(globalThis.Bun).toBeUndefined();
                expect(test.if).toBeUndefined();
            });
        """, 1, header="")


if __name__ == "__main__":
    unittest.main()
