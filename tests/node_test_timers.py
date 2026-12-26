"""Timer aliases use the VM queue, including under node:test mocks."""

import unittest

from node_test_context import IMPORTS, NodeContract


class NodeTimers(NodeContract):
    def test_module_aliases_handles_and_promises(self):
        self.compare("""
          import timers from "node:timers";
          import alias from "timers";
          import promises from "node:timers/promises";
          import short from "timers/promises";
          test("aliases", () => {
            assert.equal(timers, alias);
            assert.equal(timers.promises, promises);
            assert.equal(promises, short);
            assert.equal(timers.setTimeout, setTimeout);
          });
          test("cancel", async t => {
            const handle = timers.setTimeout(() => assert.fail("not cleared"), 50);
            assert.equal(handle.hasRef(), true);
            assert.equal(handle.unref().hasRef(), false);
            assert.equal(handle.ref().hasRef(), true);
            timers.clearTimeout(+handle);
            const immediate = setImmediate(() => assert.fail("not cleared"));
            clearImmediate(immediate);
            const value = await new Promise(resolve => {
              const timer = timers.setTimeout(function(a, b) {
                assert.equal(this, timer);
                resolve(a + b);
              }, 2, 4, 5);
              timer.refresh();
            });
            assert.equal(value, 9);
            assert.equal(await promises.setImmediate("now"), "now");
            assert.equal(await short.setTimeout(1, 23), 23);
            await promises.scheduler.wait(1);
            await promises.scheduler.yield();
          });
          test("unref", () => {
            setTimeout(() => assert.fail("kept process alive"), 30000).unref();
          });
        """, 3)

    def test_abort_and_async_iterator(self):
        self.compare("""
          import {setTimeout as delay, setInterval as repeat} from "timers/promises";
          test("abort", async t => {
            const ac = new AbortController();
            const sleep = delay(500, "value", { signal: ac.signal });
            ac.abort("reason");
            const aborted = e => e.name === 'AbortError' && e.code === 'ABORT_ERR'
              && e.cause === 'reason';
            await t.assert.rejects(sleep, aborted);
            await t.assert.rejects(delay(10, "", {signal: ac.signal}), aborted);
            await t.assert.rejects(delay(1, 1, {signal: {}}), {code:"ERR_INVALID_ARG_TYPE"});
          });
          test("iterator", async t => {
            const ac = new AbortController();
            const ticks = repeat(2, 50, {signal:ac.signal});
            assert.deepStrictEqual(await ticks.next(), { value:50, done:false });
            ac.abort();
            await assert.rejects(ticks.next(), {code:"ABORT_ERR"});
            const values = [];
            for await (const x of repeat(1, 9)) {
              values.push(x);
              if (values.length === 2) break;
            }
            t.assert.deepStrictEqual(values, [9,9]);
          });
        """, 2)

    def test_module_clock_and_globals_agree(self):
        self.compare("""
          import timers from "node:timers";
          import promised from "node:timers/promises";
          test("mock clock", async t => {
            const calls = [];
            t.mock.timers.enable({now: 10});
            timers.setTimeout(item => calls.push([item, Date.now()]), 2, "module");
            setTimeout(item => calls.push([item, Date.now()]), 4, "global");
            const immediate = promised.setImmediate("right away");
            const sleep = timers.promises.setTimeout(6, "later");
            const interval = promised.setInterval(5, 42);
            const tick = interval.next();
            t.mock.timers.tick(6);
            assert.equal(await immediate, "right away");
            assert.equal(await sleep, "later");
            assert.deepStrictEqual(await tick, {value:42, done:false});
            await interval.return();
            t.assert.deepEqual(calls, [["module",16],["global",16]]);
          });
        """, 1)
        for args in (("--stdin",), ("--stdin", "--hot")):
            reports = self.native(*args, self.file, stdin="\n\n")
            self.assertEqual([r["passed"] for r in reports], [1, 1])

    def test_async_failures_remain_attributed_and_run_cleanup(self):
        self.file.write_text(IMPORTS + """
          test("first", t => {
            t.plan(1, {wait:true});
            setTimeout(() => t.assert.ok(true), 2);
          });
          test("wait", t => {
            t.plan(1, {wait:true});
            setTimeout(() => t.assert.ok(false, "bad value"), 2).unref();
          });
          test("error", (t, done) => {
            t.after(() => console.log("cleaned"));
            setImmediate(() => { throw Error("callback failure"); });
          });
          test("last", () => {});
        """)
        report = self.compare(None, 2, 2)
        self.assertIn("wait: AssertionError [ERR_ASSERTION]: bad value", report["errors"][0])
        self.assertIn("error: Error: callback failure", report["errors"][1])
        self.assertEqual([s.partition(" > ")[2] for s in report["logs"]], ["cleaned"])


if __name__ == "__main__":
    unittest.main()
