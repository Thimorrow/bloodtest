"""AsyncLocalStorage and the monotonic clock in the compiled JavaScriptCore CLI."""

import unittest

if __package__:
    from . import test_mocks
else:
    import test_mocks


class NativeAsyncHooks(unittest.TestCase):
    execute = test_mocks.NativeMocks.execute
    check = test_mocks.NativeMocks.check

    def test_context_survives_fake_timers_and_file_reads(self):
        self.check("""
            import { AsyncLocalStorage } from "node:async_hooks";
            import { stat } from "node:fs/promises";
            import { test, vi, expect } from "vitest";
            test("registered rather than ticking context", async () => {
                const store = new AsyncLocalStorage(), results = [];
                vi.useFakeTimers();
                for (const id of [1, 2]) store.run(id, () => {
                    setTimeout(async () => {
                        const info = await stat(".");
                        results.push([store.getStore(), info.isDirectory()]);
                    }, 10);
                });
                await store.run(9, () => vi.advanceTimersByTimeAsync(10));
                expect(results).toEqual([[1, true], [2, true]]);
                expect(store.getStore()).toBeUndefined();
                vi.useRealTimers();
            });
        """, passed=1)

    def test_scopes_and_captured_callbacks(self):
        self.check(
            """
            import hooks, { AsyncLocalStorage as ALS } from "node:async_hooks";
            import { it, expect } from "vitest";
            const a = new ALS(), b = new ALS({defaultValue: "outside"});
            it("capture both stores by reference", async () => {
              expect(require("async_hooks")).toBe(hooks);
              const store = { value: 1 };
              const receiver = {
                async read(x, y) {
                  await 0;
                  return [this.tag, x, y, a.getStore(), b.getStore()];
                },
                tag: "receiver",
              };
              const [bound, snapshot] = a.run(store, (x, y) =>
                b.run(x + y, () => [ALS.bind(receiver.read), ALS.snapshot()]), 2, 3);
              store.value++;
              expect(bound.length).toBe(2);
              expect(a.getStore()).toBeUndefined();
              expect(b.getStore()).toBe("outside");
              await a.run("unrelated", async () => {
                const seen = await bound.call(receiver, 3, 4);
                expect(seen).toEqual(["receiver", 3, 4, { value: 2 }, 5]);
                expect(seen[3]).toBe(store);
                expect(await snapshot(async n => {
                  await 0;
                  return a.getStore().value + b.getStore() + n;
                }, 7)).toBe(14);
                expect(a.getStore()).toBe("unrelated");
                expect(b.getStore()).toBe("outside");
              });
              expect(a.getStore()).toBeUndefined();
            });
            it("nested exits, exceptions and undefined stores", () => {
              const err = Error("sentinel");
              a.run("outer", () => b.run(undefined, () => {
                expect(b.getStore()).toBeUndefined();
                expect(b.exit(n => [a.getStore(), b.getStore(), n], 3))
                  .toEqual(["outer", "outside", 3]);
                expect(() => a.exit(() => { throw err })).toThrow("sentinel");
                expect(() => a.run(null, () => { throw err })).toThrow("sentinel");
                expect(a.getStore()).toBe("outer");
                expect(b.getStore()).toBeUndefined();
              }));
              expect(a.getStore()).toBeUndefined();
              expect(() => ALS.bind(1)).toThrow(TypeError);
              expect(() => a.run(1, null)).toThrow(TypeError);
              expect(() => a.exit(null)).toThrow(TypeError);
            });
            """,
            passed=2,
        )

    def test_interleaved_import_graph_and_hot_reuse(self):
        files = {
            "store.ts": """
              import { AsyncLocalStorage } from "async_hooks";
              export const storage = new AsyncLocalStorage<string>();
            """,
            "helper.ts": """
              export async function readAfter(p: Promise<void>, read: () => string) {
                await p;
                await Promise.resolve();
                return read();
              }
            """,
            "context.test.ts": """
              import { storage } from "./store";
              import { readAfter } from "./helper";
              import { test, expect, beforeEach, afterEach } from "vitest";
              const read = () => storage.getStore();
              beforeEach(async () => { await 0; expect(read()).toBeUndefined() });
              afterEach(() => expect(read()).toBeUndefined());
              test("register on the same promise and resolve elsewhere", async () => {
                let release;
                const gate = storage.run("creator", () => new Promise(ok => release = ok));
                const jobs = ["a", "b", "c"].map(key => storage.run(key, async () => {
                  const first = readAfter(gate, read);
                  const second = gate.then(read);
                  const absent = storage.exit(async () => { await gate; return read() });
                  await gate;
                  expect(read()).toBe(key);
                  expect(await absent).toBeUndefined();
                  expect(await first).toBe(key);
                  expect(await second).toBe(key);
                  return read();
                }));
                expect(read()).toBeUndefined();
                const outside = jobs[0].then(read);
                storage.run("resolver", release);
                expect(await Promise.all(jobs)).toEqual(["a", "b", "c"]);
                expect(await outside).toBeUndefined();
                expect(read()).toBeUndefined();
              });
              test("subsequent test", () => expect(read()).toBeUndefined());
            """,
        }
        for args in [(), ("--stdin",), ("--stdin", "--hot")]:
            with self.subTest(args=args):
                proc, reports = self.execute(files, *args, runs=3 if args else None)
                self.assertEqual(proc.returncode, 0, proc)
                for report in reports:
                    self.assertEqual((report["passed"], report["failed"]), (2, 0), report)

    def test_rejections_microtasks_and_real_timers(self):
        self.check(
            """
            const { AsyncLocalStorage } = require("node:async_hooks");
            const s = new AsyncLocalStorage();
            test("reject, catch, finally", async () => {
              const error = Error("reason");
              const p = s.run(42, async () => {
                try {
                  await s.run("reject", async () => { await 0; throw error });
                } catch (e) {
                  expect(e).toBe(error);
                  expect(s.getStore()).toBe(42);
                }
                return Promise.reject(error).catch(e => {
                  expect(s.getStore()).toBe(42);
                  throw e;
                }).finally(() => expect(s.getStore()).toBe(42));
              });
              expect(s.getStore()).toBeUndefined();
              await expect(p).rejects.toBe(error);
              expect(s.getStore()).toBeUndefined();
            });
            test("real timer, interval and queued microtask", async () => {
              const job = n => s.run(n, () => new Promise(resolve => {
                setTimeout(arg => {
                  const seen = [arg, s.getStore()];
                  const id = setInterval(() => {
                    clearInterval(id);
                    seen.push(s.getStore());
                    queueMicrotask(() => resolve([...seen, s.getStore()]));
                  }, 1);
                }, 1, n);
              }));
              expect(await Promise.all([job(1), job(2)]))
                .toEqual([[1, 1, 1, 1], [2, 2, 2, 2]]);
              expect(s.getStore()).toBeUndefined();
            });
            """,
            passed=2,
        )

    def test_failures_propagate_and_do_not_contaminate_the_next_test(self):
        errors = self.check(
            """
            import { AsyncLocalStorage } from "node:async_hooks";
            const s = new AsyncLocalStorage();
            test("mutant", () => s.run("actual", async () => {
              await Promise.resolve();
              expect(s.getStore()).toBe("mutated");
            }));
            test("reject", () => s.run(1, async () => { await 0; throw Error("rejected") }));
            test("ignored", () => s.run(2, () => {
              expect(Promise.resolve(2)).resolves.toBe(8);
            }));
            test("still clean", () => expect(s.getStore()).toBeUndefined());
            """,
            passed=1,
            failed=3,
        )
        self.assertIn("mutated", errors[0])
        self.assertIn("rejected", errors[1])
        self.assertIn("toBe", errors[2])

    def test_thenable_jobs_capture_resolution_context(self):
        self.check("""
            import {AsyncLocalStorage} from "node:async_hooks";
            const s = new AsyncLocalStorage();
            class Query {
              constructor(n) { this.n = n; }
              then(ok) { ok([this.n, s.getStore()]); }
            }
            test("deferred then uses its receiver and original frame", async () => {
              let ran = false;
              const lazy = Object.freeze({then(ok) { ran = true; ok(s.getStore()); }});
              const left = s.run("a", () => Promise.resolve(lazy));
              const right = s.run("b", () => s.run("inner", () => Promise.resolve(lazy)));
              expect(ran).toBe(false);
              expect(await Promise.all([left, right])).toEqual(["a", "inner"]);
              await s.run("query", async () => {
                expect(await new Query(42)).toEqual([42, "query"]);
                expect(await {then(resolve) { resolve(s.getStore()); }}).toBe("query");
              });
              expect(s.getStore()).toBeUndefined();
            });
            test("throws, rejections, identity and one getter read", async () => {
              const error = Error("rejected");
              const native = Promise.resolve(7);
              let reads = 0;
              const data = {get then() { reads++; return undefined; }};
              await s.run(1, async () => {
                expect(Promise.resolve(native)).toBe(native);
                expect(await Promise.resolve(data)).toBe(data);
                expect(reads).toBe(1);
                await expect(Promise.resolve({then() { throw error; }})).rejects.toBe(error);
                await expect(Promise.resolve({then(ok, fail) { fail(s.getStore()); }})).rejects.toBe(1);
              });
            });
        """, passed=2)

    def test_unknown_jobs_and_unsupported_apis_fail(self):
        errors = self.check(
            """
            const hooks = require("async_hooks");
            const s = new hooks.AsyncLocalStorage();
            test("native await", () => s.run(1, Function("s",
              "return (async () => { await 0; return s.getStore() })()"), s));
            test("unsupported hooks", () => hooks.createHook({}));
            test("async generator", async function* () { throw Error("not executed") });
            test("unsupported perf API", () => require("perf_hooks").createSlidingWindowHistogram());
            """,
            failed=4,
        )
        self.assertIn("untracked JavaScriptCore job", errors[0])
        self.assertIn("createHook", errors[1])
        self.assertIn("Generator callbacks are unsupported", errors[2])
        self.assertIn("createSlidingWindowHistogram", errors[3])

    def test_detached_rejection_fails_the_file(self):
        errors = self.check(
            """
            const {AsyncLocalStorage} = require("node:async_hooks");
            const s = new AsyncLocalStorage();
            test("detached", () => {
              s.run(1, async () => { await 0; throw Error("detached failure") });
            });
            """,
            failed=1,
        )
        self.assertIn("Unhandled promise rejection", errors[0])

    def test_lazy_host_import_and_computed_require(self):
        self.check(
            """
            test("dynamic import", async () => {
              const {AsyncLocalStorage} = await import("node:async_hooks");
              const s = new AsyncLocalStorage();
              await s.run("nested", async () => {
                const {performance} = await import("perf_hooks");
                expect(performance).toBe(globalThis.performance);
                expect(s.getStore()).toBe("nested");
              });
              expect(s.getStore()).toBeUndefined();
            });
            """,
            passed=1,
        )
        errors = self.check(
            """
            test("unknown import graph", () => {
              const name = ["async", "hooks"].join("_");
              require(name);
            });
            """,
            failed=1,
        )
        self.assertIn("requires a literal import or require", errors[0])

    def test_isolated_files_do_not_change_each_others_promise_behavior(self):
        files = {
            "shared.js": "export async function read(f) { await 0; return f() }",
            "context.test.js": """
              import {read} from "./shared";
              import {AsyncLocalStorage} from "async_hooks";
              const s = new AsyncLocalStorage();
              globalThis.context = s;
              test("lowered", async () => {
                expect(await s.run(1, () => read(() => s.getStore()))).toBe(1);
              });
            """,
        }
        for i in range(4):
            files[f"plain{i}.test.js"] = """
              import {read} from "./shared";
              test("native await", () => {
                expect(read.constructor.name).toBe("AsyncFunction");
                expect(globalThis.context).toBeUndefined();
              });
            """
        proc, [report] = self.execute(files)
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual((report["passed"], report["failed"]), (5, 0), report)

    def test_performance_identity_and_monotonic_clock(self):
        self.check(
            """
            import { performance as perf } from "node:perf_hooks";
            test("clock survives changes to Date.now", async () => {
              expect(require("perf_hooks").performance).toBe(perf);
              expect(globalThis.performance).toBe(perf);
              const origin = perf.timeOrigin;
              const start = perf.now();
              const real = Date.now;
              expect(start >= 0).toBe(true);
              expect(Math.abs(origin + start - real()) < 1000).toBe(true);
              try {
                Date.now = () => -1000;
                await new Promise(resolve => setTimeout(resolve, 2));
                expect(perf.now() > start).toBe(true);
                expect(perf.timeOrigin).toBe(origin);
              } finally {
                Date.now = real;
              }
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main()
