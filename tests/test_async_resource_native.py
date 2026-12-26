"""Explicit async resources and context restoration across native jobs."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeResource(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_scopes_and_bound_receivers_against_node(self):
        source = """
          const hooks = require("node:async_hooks");
          const {AsyncResource, AsyncLocalStorage, executionAsyncId, triggerAsyncId,
                 executionAsyncResource} = hooks;
          function results() {
            const out = [];
            const store = new AsyncLocalStorage({defaultValue:"outside"});
            const record = {value:1};
            const before = executionAsyncId(), prior = executionAsyncResource();
            class Job extends AsyncResource {}
            const job = store.run(record, () => new Job("queued"));
            record.value = 42;
            out.push(hooks === require("async_hooks"), job instanceof AsyncResource,
                     job.asyncId() !== before, job.triggerAsyncId() === before);
            function action(x,y) {
              out.push([this.label, x, y, store.getStore().value, executionAsyncResource() === job,
                        executionAsyncId() === job.asyncId(), triggerAsyncId() === before]);
              const child = new AsyncResource("child");
              out.push(child.triggerAsyncId() === job.asyncId());
              try {
                child.runInAsyncScope(() => {
                  out.push(executionAsyncResource() === child, executionAsyncId() === child.asyncId());
                  throw Error("inner");
                });
              } catch (e) { out.push(e.message); }
              out.push(executionAsyncResource() === job);
              return x + y;
            }
            const dynamic = job.bind(action);
            const fixed = job.bind(action, {label:"fixed"});
            out.push(dynamic.length, fixed.length);
            store.run("caller", () => {
              out.push(dynamic.call({label:"dynamic"}, 4, 5));
              out.push(fixed.call({label:"ignored"}, 6, 8));
              out.push(job.runInAsyncScope(action, {label:"direct"}, 9, 10));
              try { job.runInAsyncScope(() => { throw Error("outer"); }); }
              catch (e) { out.push(e.message); }
              out.push(store.getStore(), executionAsyncId() === before, executionAsyncResource() === prior);
            });
            out.push(job.emitDestroy() === job, dynamic.call({label:"again"}, 1, 2));
            out.push(store.getStore(), executionAsyncId() === before, executionAsyncResource() === prior);
            return out;
          }
        """
        lines = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("resource scope", () => expect(results()).toEqual('
            + json.dumps(json.loads(lines)) + "));",
            passed=1,
        )

    def test_pending_promises_rejection_and_interleaved_jobs(self):
        self.check(
            """
            import {AsyncLocalStorage, AsyncResource, executionAsyncId, triggerAsyncId}
              from "node:async_hooks";
            test("restore caller as soon as the callback returns", async () => {
              const store = new AsyncLocalStorage();
              const create = value => store.run(value, () => new AsyncResource("queued"));
              const one = create(1), two = create(2);
              expect(one.asyncId()).not.toBe(two.asyncId());
              await store.run("other", async () => {
                const results = [];
                async function task(expected, fail) {
                  expect(store.getStore()).toBe(expected);
                  await 0;
                  results.push(store.getStore());
                  if (fail) throw Error("job " + expected);
                  return store.getStore();
                }
                const a = one.runInAsyncScope(task, undefined, 1, true);
                expect(store.getStore()).toBe("other");
                const b = two.runInAsyncScope(task, undefined, 2, false);
                expect(store.getStore()).toBe("other");
                await expect(a).rejects.toThrow("job 1");
                expect(await b).toBe(2);
                expect(results).toEqual([1, 2]);
                expect(store.getStore()).toBe("other");
                await new Promise((ok, fail) => one.runInAsyncScope(() => {
                  setTimeout(() => {
                    try {
                      expect(triggerAsyncId()).toBe(one.asyncId());
                      expect(executionAsyncId()).not.toBe(one.asyncId());
                      expect(store.getStore()).toBe(1);
                      ok();
                    } catch (error) { fail(error); }
                  }, 0);
                }));
                expect(store.getStore()).toBe("other");
              });
              expect(store.getStore()).toBeUndefined();
            });
            """,
            passed=1,
        )

    def test_static_binding_and_validation(self):
        self.check(
            """
            const {AsyncResource: R, AsyncLocalStorage: S} = require("async_hooks");
            test("static binding and options", () => {
              const store = new S();
              const bound = store.run("captured", () => R.bind(function(x) {
                return [this.id, x, store.getStore()];
              }, "work", {id: 7}));
              expect(bound.length).toBe(1);
              expect(store.run("now", () => bound(3))).toEqual([7,3,"captured"]);
              expect(new R("r", 0).triggerAsyncId()).toBe(0);
              expect(new R("r", {triggerAsyncId:-1}).triggerAsyncId()).toBe(-1);
              for (const n of [-2, 0.5, "12", NaN, Number.MAX_SAFE_INTEGER+1])
                expect(() => new R("invalid", {triggerAsyncId:n})).toThrow(RangeError);
              expect(() => new R(1)).toThrow(TypeError);
              expect(() => new R("bad callback").bind(1)).toThrow(TypeError);
            });
            """,
            passed=1,
        )

    def test_uncaught_failure_in_a_bound_job_stays_a_failure(self):
        errors = self.check(
            """
            const {AsyncResource} = require("node:async_hooks");
            test("bound error", () => {
              const work = new AsyncResource("work");
              return work.runInAsyncScope(async () => { await 0; throw Error("delayed failure"); });
            });
            """,
            failed=1,
        )
        self.assertIn("delayed failure", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
