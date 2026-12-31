"""One event loop serves all eight test adapters and standalone scripts."""

import json
import os
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

# Each adapter registers through run(name, callback). AVA needs an assertion.
ADAPTERS = {
    "vitest": ("a.test.js", 'import {test as run} from "vitest";'),
    "jest": ("a.test.js", 'import {test as run} from "@jest/globals";'),
    "rstest": ("a.test.js", 'import {test as run} from "@rstest/core";'),
    "bun": ("a.test.js", 'import {test as run} from "bun:test";'),
    "node": ("a.test.mjs", 'import {test as run} from "node:test";'),
    "mocha": ("a.test.mjs", 'import {it as run} from "mocha";'),
    "ava": ("a.test.mjs", 'import test from "ava"; const run = (name, body) => test(name, async t => { await body(); t.pass(); });'),
    "deno": ("a_test.ts", "const run = (name, body) => Deno.test(name, body);"),
}

HELPERS = """
const sleep = (ms, value) => new Promise(resolve => setTimeout(resolve, ms, value));
const check = (actual, expected) => {
    const [a, b] = [JSON.stringify(actual), JSON.stringify(expected)];
    if (a !== b) throw new Error("got " + a + ", expected " + b);
};
"""

COMBINATORS = """
const double = async n => { await sleep(1); return n * 2; };
async function nested(n) { return (await double(n)) + (await double(n + 1)); }
class Service {
    #calls = 0;
    async load(v) { this.#calls++; await null; return v + this.#calls; }
    static async make() { return new Service(); }
}
const object = { async read() { return await sleep(1, "read"); } };
async function work() {
    check(await nested(1), 6);
    const service = await Service.make();
    check([await service.load(1), await service.load(1)], [2, 3]);
    check(await object.read(), "read");
    check(await Promise.all([double(1), 5, sleep(3, "slow")]), [2, 5, "slow"]);
    check(await Promise.race([sleep(40, "late"), sleep(1, "first")]), "first");
    check(await Promise.allSettled([Promise.reject("no"), double(2)]),
        [{status: "rejected", reason: "no"}, {status: "fulfilled", value: 4}]);
    check(await Promise.any([Promise.reject(1), sleep(1, "any")]), "any");
    try { await Promise.any([Promise.reject(1), Promise.reject(2)]); throw new Error("resolved"); }
    catch (e) { check([e.name, e.errors, e instanceof AggregateError], ["AggregateError", [1, 2], true]); }
    try { await (async () => { await sleep(1); throw new TypeError("late"); })(); throw new Error("resolved"); }
    catch (e) { check([e instanceof TypeError, e.message], [true, "late"]); }
    let cleaned = 0;
    check(await double(4).finally(() => { cleaned++; }).then(v => v + cleaned), 9);
}
"""

ORDER = """
async function order() {
    const log = [];
    await sleep(1);
    await new Promise(finish => setTimeout(() => {
        setTimeout(() => log.push("timeout"), 0);
        setImmediate(value => log.push(value), "immediate");
        queueMicrotask(() => {
            log.push("micro");
            process.nextTick(() => log.push("late tick"));
            queueMicrotask(() => log.push("nested micro"));
        });
        process.nextTick(value => {
            log.push(value);
            process.nextTick(() => log.push("nested tick"));
        }, "tick");
        Promise.resolve().then(() => log.push("then"));
        log.push("sync");
        setTimeout(finish, 15);
    }, 1));
    check(log, ["sync", "tick", "nested tick", "micro", "then", "nested micro", "late tick", "immediate", "timeout"]);
}
"""

CANCEL = """
async function cancel() {
    const log = [];
    clearTimeout(setTimeout(() => log.push("timeout"), 1));
    clearInterval(setInterval(() => log.push("interval"), 1));
    clearImmediate(setImmediate(() => log.push("immediate")));
    clearTimeout(undefined);
    let count = 0;
    await new Promise(resolve => {
        const id = setInterval((a, b) => {
            log.push(a + b + count);
            if (++count === 3) { clearInterval(id); resolve(); }
        }, 1, "t", "-");
    });
    await sleep(8);
    check(log, ["t-0", "t-1", "t-2"]);
    for (const name of ["setTimeout", "clearTimeout", "setInterval", "clearInterval",
            "setImmediate", "clearImmediate", "queueMicrotask"])
        check(typeof globalThis[name], "function");
    check([globalThis.setTimeout === setTimeout, typeof globalThis.process.nextTick], [true, "function"]);
}
"""

# The queue used by p-limit, with the same deferred start of each task.
LIMIT = """
function pLimit(concurrency) {
    const queue = [];
    let active = 0;
    const resume = () => { if (active < concurrency && queue.length) { active++; queue.shift()(); } };
    const next = () => { active--; resume(); };
    const run = async (fn, resolve, args) => {
        const result = (async () => fn(...args))();
        resolve(result);
        try { await result; } catch {}
        next();
    };
    const enqueue = (fn, resolve, args) => {
        new Promise(internal => { queue.push(internal); }).then(run.bind(undefined, fn, resolve, args));
        if (active < concurrency) resume();
    };
    const limit = (fn, ...args) => new Promise(resolve => { enqueue(fn, resolve, args); });
    Object.defineProperties(limit, {
        activeCount: { get: () => active }, pendingCount: { get: () => queue.length },
    });
    return limit;
}
const shared = pLimit(2);
async function limited() {
    let running = 0, peak = 0;
    const task = async n => {
        peak = Math.max(peak, ++running);
        await sleep(1 + n % 3);
        running--;
        if (n === 4) throw new Error("task 4");
        return n * n;
    };
    const jobs = [0, 1, 2, 3, 4, 5, 6].map(n => shared(task, n));
    await Promise.resolve();
    check([shared.activeCount, shared.pendingCount], [2, 5]);
    const results = await Promise.allSettled(jobs);
    check(results.map(r => r.status === "fulfilled" ? r.value : r.reason.message), [0, 1, 4, 9, "task 4", 25, 36]);
    check([peak, shared.activeCount, shared.pendingCount], [2, 0, 0]);
}
"""


class EventLoop(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood event loop ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {**os.environ, "PATH": "", "HOME": str(self.root)}

    def spawn(self, *args):
        return subprocess.run([str(a) for a in args], cwd=self.root, env=self.env, text=True,
                              capture_output=True, timeout=30, check=False)

    def adapter(self, name, source, passed, failed=0, binary=("bloodtest", "--blood")):
        file, header = ADAPTERS[name]
        path = self.root / file
        path.write_text(header + HELPERS + source)
        proc = self.spawn(ROOT / binary[0], binary[1], "--json", path)
        report = json.loads(proc.stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", passed, failed), report)
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        self.assertEqual(len(report["errors"]), failed, report)
        return report

    def every(self, source, passed, failed=0):
        for name in ADAPTERS:
            with self.subTest(adapter=name):
                yield name, self.adapter(name, source, passed, failed)

    def script(self, source, status=0, reference=True, name="main.mjs", tool="bloodjs"):
        path = self.root / name
        path.write_text(source)
        proc = self.spawn(ROOT / tool, path)
        self.assertEqual(proc.returncode, status, proc)
        if NODE and reference:
            self.assertEqual(proc.stdout, self.spawn(NODE, path).stdout)
        return proc

    def test_shared_behavior_in_every_adapter(self):
        source = COMBINATORS + ORDER + CANCEL + LIMIT + """
            run("combinators", work);
            run("returned", () => work());
            run("order", order);
            run("cancel", async () => { await cancel(); });
            run("limit", limited);
            run("shared limit again", limited);
        """
        for name, _ in self.every(source, 6):
            self.adapter(name, source, 6, binary=("bloodjs", "--test"))

    def test_standalone_scripts_match_node(self):
        body = HELPERS + COMBINATORS + ORDER + CANCEL + LIMIT
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.script(body + """
                    work().then(order).then(cancel).then(limited).then(() => console.log("done"));
                    console.log("first");
                """, tool=tool)
        self.script(body + """
            const label = await sleep(1, "ready");
            console.log(label);
            for (const n of [1, 2]) console.log(await double(n));
            if (label) await work();
            for await (const v of [double(5), 6]) console.log(v);
        """)
        self.script("var await = 3; console.log(await + 1);", name="classic.cjs")
        proc = self.spawn(ROOT / "bloodjs", "-e", "console.log(await new Promise(r => setTimeout(r, 1, 7)))")
        self.assertEqual((proc.returncode, proc.stdout), (0, "7\n"), proc)
        self.assertIn("planned", self.script('await 1; throw new Error("planned");', 1, reference=False).stderr)

    def test_failures_propagate_from_every_adapter(self):
        source = """
            run("async throw", async () => { await sleep(1); throw new Error("after await"); });
            run("detached rejection", async () => { sleep(1).then(() => { throw new Error("nobody listens"); }); await sleep(6); });
            run("timer throw", async () => {
                try { setTimeout(() => { throw new Error("from timer"); }, 1); await sleep(6); } catch { }
            });
            run("never settles", () => new Promise(() => {}));
            run("host gap", async () => { try { await (async () => missingHost.call())(); } catch (e) { if (e instanceof ReferenceError) throw e; } });
            run("unaffected", async () => { check(await sleep(1, 1), 1); });
        """
        for _, report in self.every(source, 1, 5):
            for error, part in zip(report["errors"], ["after await", "nobody listens", "from timer",
                                                      "did not settle", "missingHost"]):
                self.assertIn(part, error)

    def test_scripts_fail_cleanly(self):
        for source, message in [
            ('Promise.reject(new Error("lost")); setTimeout(() => console.log("late"), 1);', "Unhandled promise rejection: Error: lost"),
            ('setTimeout(() => { throw new Error("boom"); }, 1);', "boom"),
            ("(async () => { await new Promise(() => {}); })();", "Unsettled promise"),
            ("await new Promise(() => {});", "did not settle"),
            ("setTimeout(() => {}, 60000);", "five-second"),
            ("setTimeout(7);", "must be of type function"),
            ("const spin = () => queueMicrotask(spin); spin();", "limit exceeded"),
            ("const spin = () => process.nextTick(spin); spin();", "limit exceeded"),
        ]:
            with self.subTest(source=source):
                proc = self.script(source, 1, reference=False)
                self.assertIn(message, proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_runaway_interval_is_bounded(self):
        # The interval either reaches its run limit or the file's time limit.
        for name in ("jest", "deno"):
            with self.subTest(adapter=name):
                report = self.adapter(name, """
                    run("runaway", async () => { setInterval(() => {}, 0); await new Promise(() => {}); });
                """, 0, 1)
                self.assertRegex(report["errors"][0], "Too many pending timers|five-second")
        proc = self.script("setInterval(() => {}, 0);", 1, reference=False)
        self.assertRegex(proc.stderr, "Too many pending timers|five-second")

    def test_timers_continue_into_later_callbacks(self):
        source = """
            let ticks = 0, late = false, resolve;
            const ready = new Promise(r => { resolve = r; });
            const id = setInterval(() => { if (++ticks === 3) resolve("ready"); }, 1);
            run("starts", async () => { setTimeout(() => { late = true; }, 1); });
            run("observes", async () => {
                check(await ready, "ready");
                await sleep(5);
                check([ticks >= 3, late], [true, true]);
                clearInterval(id);
            });
        """
        for _ in self.every(source, 2):
            pass
        # Bun does not wait for a timer that a synchronous callback leaves.
        self.adapter("bun", 'run("sync", () => { setTimeout(() => {}, 1); });', 1)

    def test_process_lifetime_follows_the_framework(self):
        source = 'run("ends first", () => { setTimeout(() => { throw new Error("after file"); }, 2); });'
        for name in ("node", "mocha"):
            with self.subTest(adapter=name):
                self.assertIn("after file", self.adapter(name, source, 1, 1)["errors"][0])
        # These runners tear the environment down with timers still pending.
        for name in ("vitest", "jest", "rstest", "ava", "deno"):
            with self.subTest(adapter=name):
                self.adapter(name, source, 1)

    def test_abandoned_promises(self):
        # p-map links its workers to a promise that deliberately never settles.
        abandon = "Promise.resolve(1).then(() => new Promise(() => {})).then(() => {});"
        self.script(abandon + 'console.log("ok");')
        for name in ADAPTERS:
            with self.subTest(adapter=name):
                self.adapter(name, 'run("async", async () => { ' + abandon + " await sleep(1); });", 1)
        report = self.adapter("jest", 'run("forgotten", () => { new Promise(() => {}); });', 0, 1)
        self.assertIn("Unsettled promise", report["errors"][0])

    def test_every_adapter_has_a_wall_clock(self):
        for _ in self.every("""
            run("clock", async () => {
                const start = Date.now();
                await sleep(12);
                check([start > 1.6e12, Date.now() - start >= 10], [true, true]);
            });
        """, 1):
            pass

    def test_immediate_polling_cannot_starve_a_timer(self):
        self.script("""
            let done = false;
            setTimeout(() => { done = true; }, 4);
            while (!done) await new Promise(resolve => setImmediate(resolve));
            console.log("polled");
        """)

    def test_jest_async_mocks_and_matchers(self):
        self.root.joinpath("mock.test.js").write_text("""
            const sleep = ms => new Promise(r => setTimeout(r, ms));
            test("mocks", async () => {
                const load = jest.fn(async id => { await sleep(1); return { id }; });
                expect(await load(3)).toEqual({ id: 3 });
                expect(load).toHaveBeenCalledWith(3);
                const value = jest.fn().mockResolvedValue(4).mockRejectedValueOnce(new Error("once"));
                await expect(value()).rejects.toThrow("once");
                await expect(value()).resolves.toBe(4);
                await expect(sleep(1).then(() => 5)).resolves.not.toBe(4);
            });
            test("wrong", async () => { await expect(Promise.resolve(1)).resolves.toBe(2); });
        """)
        proc = self.spawn(ROOT / "bloodtest", "--blood", "--json", self.root / "mock.test.js")
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], proc.returncode), (1, 1, 1), report)
        self.assertIn("wrong", report["errors"][0])

    def test_ava_async_assertions(self):
        path = self.root / "a.test.mjs"
        path.write_text('import test from "ava";' + HELPERS + """
            test("pass", async t => {
                t.plan(3);
                const e = await t.throwsAsync(async () => { await sleep(1); throw new TypeError("bad"); }, { message: "bad" });
                t.is(e.name, "TypeError");
                await t.notThrowsAsync(sleep(1));
            });
            test("resolved", async t => { await t.throwsAsync(sleep(1, "fine")); });
            test("rejected", async t => { try { await t.notThrowsAsync(Promise.reject(new Error("no"))); } catch {} });
        """)
        proc = self.spawn(ROOT / "bloodjs", "--test", "--json", path)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], proc.returncode), (1, 2, 1), report)
        self.assertIn("resolved to fine", report["errors"][0])
        self.assertIn("rejected with", report["errors"][1])

    def test_mocha_deadline_applies_to_promises_and_done(self):
        report = self.adapter("mocha", """
            run("promise", async function () { this.timeout(5); await sleep(200); });
            run("done", function (done) { this.timeout(5); setTimeout(done, 200); });
            run("next", async () => { await sleep(1); });
        """, 1, 2)
        for error in report["errors"]:
            self.assertIn("Timeout of 5ms exceeded", error)

    def test_fake_timers_stay_virtual(self):
        path = self.root / "fake.test.js"
        path.write_text("""
            import { test, expect, vi, afterEach } from "vitest";
            afterEach(() => { vi.useRealTimers(); });
            test("virtual", async () => {
                const log = [];
                vi.useFakeTimers();
                setTimeout(() => log.push("hour"), 3600000);
                const id = setInterval(() => log.push("minute"), 1800000);
                await Promise.resolve();
                expect(log).toEqual([]);
                vi.advanceTimersByTime(3600000);
                expect(log).toEqual(["minute", "hour", "minute"]);
                clearInterval(id);
                expect(vi.getTimerCount()).toBe(0);
            });
            test("real again", async () => {
                let fired = false;
                setTimeout(() => { fired = true; }, 1);
                await new Promise(resolve => setTimeout(resolve, 5));
                expect(fired).toBe(true);
            });
        """)
        proc = self.spawn(ROOT / "bloodtest", "--blood", "--json", path)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], proc.returncode), (2, 0, 0), report)

    def test_timers_end_on_time(self):
        """macOS stretches a plain sleep of 10 ms to 15 ms, in a CI job to 100 ms."""
        path = self.root / "timers.js"
        path.write_text("""
            const wait = () => new Promise(done => { const at = performance.now(); setTimeout(() => done(performance.now() - at), 10); });
            (async () => {
                const took = [];
                for (let i = 0; i < 21; i++) took.push(await wait());
                console.log(JSON.stringify(took.sort((a, b) => a - b)));
            })();
        """, encoding="utf-8")
        # A busy machine can delay any timer, so one calm round is enough.
        # Plain sleeps are late in every round.
        end = time.monotonic() + 60
        while time.monotonic() < end:
            took = json.loads(subprocess.run([ROOT / "bloodjs", path], capture_output=True, text=True, timeout=20, check=True).stdout)
            self.assertGreater(took[0], 9.9)
            if took[10] < 13:
                return
            time.sleep(1)
        self.fail(f"late timers: {took}")


if __name__ == "__main__":
    unittest.main()
