"""BloodJS promise jobs. Set BLOODTEST_RUNNERS for a Node/Vitest comparison."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BINARY = Path(__file__).resolve().parents[1] / "bloodjs"
HEADER = 'import { test, expect, vi } from "vitest";\n'
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")
NODE = shutil.which("node")


class PromiseCombinators(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "jobs.test.ts"
        if RUNNERS and NODE:
            (self.root / "node_modules").symlink_to(Path(RUNNERS).resolve() / "node_modules")

    def check(self, source, passed, failed=0, compare=True):
        self.case.write_text(HEADER + source, encoding="utf-8")
        proc = subprocess.run(
            [BINARY, "--test", "--json", self.case.name], cwd=self.root,
            env={"PATH": "", "HOME": str(self.root)}, timeout=10,
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        data = json.loads(proc.stdout)
        self.assertEqual(
            tuple(data[k] for k in ("engine", "files", "passed", "failed", "skipped")),
            ("bloodjs", 1, passed, failed, 0), data,
        )
        self.assertEqual(len(data["errors"]), failed, data)
        if compare and RUNNERS and NODE:
            proc = subprocess.run(
                [NODE, "node_modules/vitest/vitest.mjs", "run", "--no-cache",
                 "--reporter=json", "--outputFile=report.json", self.case.name],
                cwd=self.root, timeout=30, capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, int(failed > 0), proc)
            report = json.loads((self.root / "report.json").read_text())
            self.assertEqual(
                tuple(report[k] for k in ("numPassedTests", "numFailedTests",
                                          "numPendingTests", "numTodoTests")),
                (passed, failed, 0, 0), report,
            )
        return data["errors"]

    def test_keyed_combinators(self):
        self.check("""
            test("snapshot keys but recheck descriptors after each getter", async () => {
                const sym = Symbol("last");
                const input = {
                    get first() {
                        delete this.second;
                        this.late = 4;
                        return Promise.resolve(1);
                    },
                    second: 2,
                    [sym]: 3,
                };
                Object.defineProperty(input, "__proto__", {value: 5, enumerable: true});
                const out = await Promise.allKeyed(input);
                expect(Object.getPrototypeOf(out)).toBe(null);
                expect(Reflect.ownKeys(out)).toEqual(["first", "__proto__", sym]);
                expect(out.first).toBe(1);
                expect(out.__proto__).toBe(5);
                expect(out[sym]).toBe(3);
            });
            test("subclass and mixed results in input order", async () => {
                class Sub extends Promise {}
                const pair = Promise.withResolvers();
                const promise = Sub.allSettledKeyed({
                    a: pair.promise, b: Promise.reject("bad"), c: undefined
                });
                expect(promise instanceof Sub).toBe(true);
                pair.resolve(7);
                const result = await promise;
                expect(Object.keys(result)).toEqual(["a", "b", "c"]);
                expect(result.a).toEqual({status: "fulfilled", value: 7});
                expect(result.b).toEqual({status: "rejected", reason: "bad"});
                expect(Object.hasOwn(result.c, "value")).toBe(true);
            });
            test("shared once guard per key and completion after traversal", () => {
                let result;
                function C(executor) {
                    expect(executor.length).toBe(2);
                    executor(undefined, undefined);
                    executor(x => { result = x }, e => { throw e });
                    expect(() => executor()).toThrow(TypeError);
                }
                C.resolve = x => x;
                const both = { then(ok, bad) { ok(1); bad(2); ok(3); } };
                Promise.allSettledKeyed.call(C, {
                    first: both,
                    get second() { expect(result).toBe(undefined); return both; },
                });
                expect(result.first.value).toBe(1);
                expect(result.second.value).toBe(1);
            });
            test("abrupt descriptor lookup rejects with the original error", async () => {
                const reason = new Error("descriptor");
                const input = new Proxy({x: 1}, {
                    getOwnPropertyDescriptor() { throw reason; }
                });
                await expect(Promise.allKeyed(input)).rejects.toBe(reason);
            });
        """, 4, compare=False)

    def test_keyed_rejection_fails_the_test(self):
        errors = self.check("""
            test("failure", () => Promise.allKeyed({x: Promise.reject("key failed")}));
        """, 0, 1, compare=False)
        self.assertIn("key failed", str(errors))

    def test_private_references_survive_suspension(self):
        self.check("""
            class Box {
                #value = 0;
                #double = n => n * 2;
                async save(n) {
                    this.#value = await Promise.resolve(n);
                    this.#value += await 1;
                    return this.#double(await (await Promise.resolve(this)).#value);
                }
                async has(p) { return #value in (await p); }
            }
            test("private state", async () => {
                const box = new Box();
                expect(await box.save(4)).toBe(10);
                expect(Object.keys(box)).toEqual([]);
                expect(await box.has(Promise.resolve(box))).toBe(true);
                expect(await box.has(Promise.resolve({}))).toBe(false);
            });
        """, 1)

    def test_generator_inputs_and_abrupt_completion(self):
        self.check("""
            function* inputs() {
                yield Promise.resolve(3);
                yield 4;
            }
            function* broken(reason) {
                yield Promise.resolve("first");
                throw reason;
            }
            test("collect", async () => {
                expect(await Promise.all(inputs())).toEqual([3, 4]);
                expect(await Promise.race(inputs())).toBe(3);
            });
            test("iterator error rejects the result", async () => {
                const reason = new Error("generator stopped");
                const pending = Promise.allSettled(broken(reason));
                await expect(pending).rejects.toBe(reason);
            });
        """, 2)

    def test_combinators_order_identity_and_empty_inputs(self):
        self.check("""
            test("inputs", async () => {
                const reason = new Error("planned");
                const slow = Promise.resolve(2).then(x => x + 1);
                const settled = Promise.allSettled([slow, Promise.reject(reason), undefined]);
                const all = Promise.all([slow, 7, slow]);
                const race = Promise.race([slow, 4, Promise.reject("loser")]);
                const failed = Promise.all([Promise.reject(reason), Promise.reject("other")]);
                expect(await all).toEqual([3, 7, 3]);
                expect(await race).toBe(4);
                const results = await settled;
                expect(results).toStrictEqual([
                    {status:"fulfilled", value:3}, {status:"rejected", reason},
                    {status:"fulfilled", value:undefined}
                ]);
                expect(results[1].reason).toBe(reason);
                await expect(failed).rejects.toBe(reason);
                await expect(Promise.race([Promise.reject(reason), 1])).rejects.toBe(reason);
                expect(await Promise.all(new Set([1, 2]))).toEqual([1, 2]);
                expect(await Promise.allSettled([])).toEqual([]);
                await expect(Promise.all(null)).rejects.toThrow();
            });
            test("microtasks", async () => {
                const log = [];
                Promise.all([1]).then(() => log.push("all"));
                Promise.all([]).then(() => log.push("empty"));
                queueMicrotask(() => log.push("job"));
                await 0;
                expect(log).toEqual(["empty", "job"]);
                await 0;
                expect(log).toEqual(["empty", "job", "all"]);
            });
        """, 2)

    def test_pending_mock_parallel_helpers_and_repair(self):
        source = """
            test("gate", async () => {
                const log = [];
                let release;
                const gate = new Promise(resolve => { release = resolve; });
                const obj = {n: 10, read: vi.fn(async function(x) {
                    log.push(x);
                    const a = await gate;
                    log.push(x + a);
                    await 0;
                    log.push(x + this.n);
                    return x * 2;
                })};
                const p = obj.read(1), q = obj.read(2);
                expect(log).toEqual([1, 2]);
                expect(obj.read.mock.results[0].value).toBe(p);
                expect(obj.read.mock.results[1].value).toBe(q);
                expect(p).not.toBe(q);
                const assertion = expect(p).resolves.toBe(2);
                release(5);
                queueMicrotask(() => log.push(20));
                await assertion;
                expect(await Promise.all([q, p])).toEqual([4, 2]);
                expect(log).toEqual([1, 2, 6, 7, 20, 11, 12]);
            });
            test("parallel", async () => {
                async function twice(x) {
                    await Promise.resolve();
                    return x * 2;
                }
                const values = [1, 2].map(async n => (await twice(n)) + 1);
                expect(await Promise.all(values)).toEqual([3, 5]);
            });
        """
        self.check(source, 2)
        errors = self.check(source.replace("return x * 2", "return x * 3"), 0, 2)
        self.assertIn("gate", errors[0])
        self.assertIn("parallel", errors[1])
        self.check(source, 2)

    def test_rejections_adoption_and_cleanup(self):
        self.check("""
            test("identity", async () => {
                const reason = new Error("expected");
                const events = [];
                const f = vi.fn().mockImplementationOnce(async () => {
                    try { await Promise.reject(reason); }
                    catch (e) { await 0; throw e; }
                    finally { await 0; events.push("cleanup"); }
                });
                const result = f();
                expect(events).toEqual([]);
                await expect(result).rejects.toBe(reason);
                expect(events).toEqual(["cleanup"]);
                expect(f.mock.results[0].type).toBe("return");
                expect(f.mock.results[0].value).toBe(result);
                const recovered = result.catch(async e => { await 0; return e; });
                expect(await recovered).toBe(reason);
                const cleaned = result.finally(async () => { await 0; events.push("done"); });
                await expect(cleaned).rejects.toBe(reason);
                expect(events).toEqual(["cleanup", "done"]);
                await expect(Promise.resolve(1).finally(() => Promise.reject(reason))).rejects.toBe(reason);
            });
            test("first resolution wins", async () => {
                let release;
                const p = new Promise(r => { release = r; });
                const wrapped = new Promise((ok, fail) => {
                    ok(p); fail("ignored"); throw "ignored too";
                });
                const f = async () => p;
                const adopted = f();
                expect(adopted).not.toBe(p);
                release(7);
                expect(await Promise.all([wrapped, adopted])).toEqual([7, 7]);
                const cycle = Promise.resolve().then(() => cycle);
                await expect(cycle).rejects.toThrow();
                async function fail() { throw new Error(await Promise.resolve("message")); }
                await expect(fail()).rejects.toThrow("message");
            });
        """, 2)

    def test_callbacks_returning_promises_without_async_syntax(self):
        self.check("""
            test("returned", () => Promise.all([1, Promise.resolve(2)])
                .then(values => expect(values).toEqual([1, 2])));
            test("throw in handler", () => Promise.resolve(7)
                .then(n => expect(n).toBe(8)));
            test("rejected", () => Promise.race([Promise.reject("reason"), 1]));
        """, 1, 2)
        errors = self.check("""
            test("unhandled", () => { Promise.reject("unobserved"); });
            test("clean", () => Promise.all([]));
        """, 1, 1, compare=False)
        self.assertIn("unobserved", errors[0])

    def test_loop_bindings_and_operands_survive_suspension(self):
        self.check("""
            test("loop", async () => {
                async function work(items) {
                    const log = [];
                    for (const n of items) {
                        if (n === 0) continue;
                        if (n === 5) break;
                        log.push(await Promise.resolve(n));
                    }
                    const reads = [];
                    for (let i = 0; i < 2; i++) { await 0; reads.push(() => i); }
                    while (log.length < 3) { log.push(await 9); }
                    return [log, reads.map(f => f())];
                }
                expect(await work([1, 0, 2, 5, 4])).toEqual([[1, 2, 9], [0, 1]]);
            });
            test("only once", async () => {
                let calls = 0;
                const obj = {n: 2, read(x) { return this.n + x; }};
                function pick() { calls++; return obj; }
                async function work() {
                    pick().n += await 1;
                    return obj.read(await 3);
                }
                const value = work();
                expect(calls).toBe(1);
                obj.n = 4;
                expect(await value).toBe(6);
                expect(calls).toBe(1);
                async function list() { return [await 1, ...await Promise.resolve([2, 3])]; }
                expect(await list()).toEqual([1, 2, 3]);
            });
        """, 2)

    def test_context_is_captured_at_subscription(self):
        self.check("""
            import { AsyncLocalStorage } from "node:async_hooks";
            test("stores", async () => {
                const store = new AsyncLocalStorage();
                const log = [];
                let release;
                const gate = new Promise(resolve => { release = resolve; });
                async function read() {
                    await gate;
                    queueMicrotask(() => log.push(store.getStore()));
                    await 0;
                    return store.getStore();
                }
                const a = store.run(1, read);
                const b = store.run(2, read);
                const c = store.run(3, () => gate.then(() => store.getStore()));
                store.run(9, () => release(4));
                expect(await Promise.all([a, b, c])).toEqual([1, 2, 3]);
                expect(log).toEqual([1, 2]);
                expect(store.getStore()).toBeUndefined();
            });
            test("timer", async () => {
                const store = new AsyncLocalStorage();
                const slow = store.run(7, () => new Promise(resolve => {
                    setTimeout(() => resolve(store.getStore()), 1);
                }));
                expect(await Promise.race([slow, 1])).toBe(1);
                expect(await slow).toBe(7);
                let handled = false;
                const p = Promise.reject("observed in the same turn");
                queueMicrotask(() => p.catch(() => { handled = true; }));
                await new Promise(resolve => setTimeout(resolve, 1));
                expect(handled).toBe(true);
            });
        """, 2)

    def test_unhandled_jobs_and_capability_errors_are_final(self):
        # Vitest reports detached helper failures at file level and can
        # consume mock rejections internally. BloodJS checks both at the
        # owning callback and fails a dead wait without a timeout.
        errors = self.check("""
            test("mock", async () => {
                vi.fn(async () => { await 0; throw Error("lost mock"); })();
            });
            test("helper", async () => {
                async function fail() { await 0; throw Error("lost helper"); }
                fail();
            });
            test("all", async () => { Promise.all([Promise.reject("lost aggregate")]); });
            test("matcher", async () => { expect(Promise.resolve(1)).resolves.toBe(2); });
            test("callback", async () => {
                queueMicrotask(() => { throw Error("separate job"); });
                try { await 0; } catch {}
            });
            test("empty", async () => { await Promise.race([]); });
            test("unsupported", async () => {
                async function fail() { await 0; missingHost(); }
                try { await Promise.allSettled([fail()]); } catch {}
            });
            test("budget", async () => {
                try { await Promise.all(Array.from({length: 4097}, (_, i) => i)); } catch {}
            });
            test("unsettled", async () => { await new Promise(() => {}); });
            test("depth", async () => {
                async function recur() { return recur(false && await 0); }
                try { await recur(); } catch {}
            });
            test("late", async () => {
                const p = Promise.reject("late handler");
                await new Promise(resolve => setTimeout(resolve, 1));
                await p.catch(() => 1);
            });
            test("clean", async () => expect(await Promise.all([1])).toEqual([1]));
        """, 1, 11, compare=False)
        for error, part in zip(errors, ["lost mock", "lost helper", "lost aggregate", "toBe",
                                        "separate job", "did not settle", "missingHost",
                                        "Too many pending", "did not settle",
                                        "Too many pending", "late handler"]):
            self.assertIn(part, error)


if __name__ == "__main__":
    unittest.main()
