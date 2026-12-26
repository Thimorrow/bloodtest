"""Diagnostics subscribers, async context and tracing in the native VM."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class DiagnosticsChannel(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def compare(self, body):
        source = """
          const dc = require("node:diagnostics_channel");
          async function results() {
        """ + body + "\n}\n"
        ref = subprocess.check_output(
            ["node", "-e", source + "results().then(data => console.log(JSON.stringify(data)))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("diagnostics", async () => expect(await results()).toEqual('
            + json.dumps(json.loads(ref)) + "));",
            passed=1,
        )

    def test_channels_and_subscription_changes(self):
        self.compare("""
          const registry = require("diagnostics_channel");
          const key = Symbol("one");
          const ch = dc.channel(key);
          const out = [registry === dc, ch instanceof dc.Channel, dc.channel(key) === ch,
                       dc.channel(Symbol("one")) !== ch, ch.hasSubscribers, dc.hasSubscribers(key)];
          function last(data, name) { out.push(["last", data, name === key]); }
          function first(data, name) {
            out.push(["first", data, name === key]);
            ch.unsubscribe(first);
            ch.subscribe(last);
          }
          function second(data) { out.push(["second", data]); }
          dc.subscribe(key, first);
          ch.subscribe(second);
          ch.subscribe(second);
          out.push(ch.hasSubscribers, dc.hasSubscribers(key));
          ch.publish(1);
          out.push(ch.unsubscribe(second));
          ch.publish(2);
          out.push(dc.unsubscribe(key, second), ch.unsubscribe(last), ch.unsubscribe(last),
                   dc.hasSubscribers(key), dc.unsubscribe("no listener", last));
          const direct = new dc.Channel("custom");
          out.push(direct === dc.channel("custom"));
          return out;
        """)

    def test_nested_stores_are_restored_after_return_and_throw(self):
        self.compare("""
          const {AsyncLocalStorage} = require("node:async_hooks");
          const a = new AsyncLocalStorage(), b = new AsyncLocalStorage();
          const c = dc.channel("scope"), out = [];
          const log = label => out.push([label, a.getStore() ?? null, b.getStore() ?? null]);
          c.bindStore(a, x => { log("transform-a"); return x.value; });
          c.bindStore(b, x => { log("transform-b"); return x.value + 1; });
          out.push(c.hasSubscribers);
          function subscriber() { log("listener"); }
          c.subscribe(subscriber);
          c.publish({value:1});
          const result = await c.runStores({value:2}, async function(x) {
            log("before");
            await Promise.resolve();
            log("after");
            return this.value + x;
          }, {value:5}, 6);
          out.push(result);
          log("parent");
          try { c.runStores({value:4}, () => { throw Error("failed"); }); }
          catch (error) { out.push(error.message); }
          log("restored");
          out.push(c.unsubscribe(subscriber), c.unbindStore(a), c.unbindStore(a),
                   c.unbindStore(b), c.hasSubscribers);
          return out;
        """)

    def test_trace_order_results_and_failures(self):
        self.compare("""
          const t = dc.tracingChannel("task");
          const out = [t.start === dc.channel("tracing:task:start"), t.hasSubscribers];
          const untouched = {};
          out.push(t.tracePromise(() => 5, untouched), Object.keys(untouched));
          const listeners = {};
          for (const k of ["start", "end", "asyncStart", "asyncEnd", "error"])
            listeners[k] = (ctx, name) => out.push([name, ctx.id, ctx.result ?? null,
                                                   ctx.error?.message ?? null]);
          t.subscribe(listeners);
          out.push(t.hasSubscribers);
          function add(n) { return this.value + n; }
          out.push(t.traceSync(add, {id:1}, {value:4}, 3));
          try { t.traceSync(() => { throw Error("sync"); }, {id:2}); }
          catch (e) { out.push(e.message); }
          out.push(await t.tracePromise(add, {id:3}, {value:6}, 4));
          try { await t.tracePromise(() => Promise.reject(Error("reject")), {id:4}); }
          catch (e) { out.push(e.message); }
          let done;
          out.push(t.traceCallback((v, cb) => { done = cb; return v; }, -1, {id:5},
            null, 8, function(err, value) { out.push([this.label, err, value]); }));
          done.call({label:"receiver"}, null, "result");
          t.traceCallback((cb, v) => cb(Error("callback"), v), 0, {id:6},
            null, err => out.push(err.message), 12);
          const other = dc.tracingChannel(t);
          out.push(other.start === t.start, other.unsubscribe(listeners),
                   t.hasSubscribers, t.unsubscribe(listeners));
          return out;
        """)

    def test_reject_invalid_subscriptions_and_callbacks(self):
        self.check(
            """
            import {channel, tracingChannel} from "diagnostics_channel";
            test("validate the active listener path", () => {
              const t = tracingChannel("validated");
              t.start.subscribe(() => {});
              for (const action of [() => channel(null), () => channel("x").subscribe(false),
                   () => tracingChannel(3), () => t.traceCallback(() => {}, 0, {}, null, 1)]) {
                try { action(); throw Error("not rejected"); }
                catch (e) { expect(e.code).toBe("ERR_INVALID_ARG_TYPE"); }
              }
            });
            """,
            passed=1,
        )

    def test_subscriber_exceptions_cannot_be_swallowed_by_the_publisher(self):
        errors = self.check(
            """
            const dc = require("node:diagnostics_channel");
            test("listener failure", () => {
              const topic = dc.channel("progress");
              const seen = [];
              topic.subscribe(() => { throw Error("subscriber failed"); });
              topic.subscribe(value => seen.push(value));
              try { topic.publish("done"); } catch {}
              expect(seen).toEqual(["done"]);
            });
            """,
            failed=1,
        )
        self.assertIn("subscriber failed", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
