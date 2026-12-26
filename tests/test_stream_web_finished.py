"""Observe web stream completion without taking the reader or writer lock."""

import json
import os
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_events_native, test_runtime
else:
    import test_events_native
    import test_runtime


class NativeWebStreamFinished(test_events_native.NodeComparison):
    def test_completion_and_inspection_match_node(self):
        self.compare(r"""
const stream = require("node:stream");
const {finished} = require("node:stream/promises");
const {ReadableStream, WritableStream, TransformStream} = require("node:stream/web");
function state(s) {
  return [s.locked, stream.isReadable(s), stream.isWritable(s),
          stream.isErrored(s), stream.Readable.isDisturbed(s)];
}
const scenarios = {
  async buffered(log) {
    const r = new ReadableStream({start(c) {c.enqueue("first"); c.enqueue("second"); c.close()}});
    const done = finished(r, {cleanup:true});
    const calls = [];
    stream.finished(r, function(...args) { calls.push([this === r, args.length, args[0]]) });
    log(state(r), calls.length);
    const reader = r.getReader();
    log((await reader.read()).value, state(r), calls.length);
    log((await reader.read()).value);
    await done;
    await sleep();
    log(state(r), calls);
    reader.releaseLock();
    await finished(r);
    log(state(r));
  },
  async bytes(log) {
    const r = new ReadableStream({type:"bytes", start(c) {
      c.enqueue(Uint8Array.of(3, 5, 8));
      c.close();
    }});
    const reader = r.getReader({mode:"byob"});
    const done = finished(r);
    log(state(r));
    log((await reader.read(new Uint8Array(8))).value);
    await done;
    log(state(r));
    reader.releaseLock();
  },
  async writable(log) {
    const w = new WritableStream({write(chunk) {log("write", chunk)}});
    const writer = w.getWriter();
    const done = finished(w);
    log(state(w));
    await writer.write("data");
    await writer.close();
    await done;
    log(state(w));
    writer.releaseLock();
    await finished(w);
    log(state(w));
  },
  async failed(log) {
    for (const Kind of [ReadableStream, WritableStream]) {
      let controller;
      const s = new Kind({start(c) {controller = c}});
      const fault = new Error("failed");
      const done = finished(s);
      controller.error(fault);
      try { await done; } catch (e) {log("pending", e === fault, state(s));}
      try { await finished(s); } catch (e) {log("late", e === fault, state(s));}
    }
  },
  async cancelled(log) {
    const r = new ReadableStream();
    const done = finished(r);
    await r.cancel("cancelled");
    await done;
    log(state(r));
    const w = new WritableStream();
    const reason = new Error("write aborted");
    const stopped = finished(w).catch(e => e);
    await w.abort(reason);
    log(await stopped === reason, state(w));
  },
  async signal(log) {
    for (const early of [false, true]) {
      const ac = new AbortController();
      const r = new ReadableStream();
      if (early) ac.abort("early");
      const waiting = finished(r, {signal:ac.signal});
      const other = finished(r);
      if (!early) ac.abort("late");
      try { await waiting; } catch (e) { log(e.name, e.code, e.cause, state(r)); }
      await r.cancel();
      await other;
      log(state(r));
    }
  },
  async transform(log) {
    const pair = new TransformStream();
    const done = Promise.all([finished(pair.writable), finished(pair.readable)]);
    const writer = pair.writable.getWriter();
    const reader = pair.readable.getReader();
    const written = writer.write("hello");
    log(await reader.read());
    await written;
    await writer.close();
    await done;
    log(state(pair.readable), state(pair.writable));
  },
};
""")

    def test_abort_cleanup_and_invalid_inputs(self):
        self.check(
            r"""
            import {finished} from "node:stream";
            import {finished as wait} from "node:stream/promises";
            test("unsubscribing one observer leaves all data and other observers intact", async () => {
              let control;
              const s = new ReadableStream({start(c) {control = c}});
              const calls = [];
              const stop = finished(s, () => calls.push("removed"));
              const done = wait(s);
              stop(); stop();
              expect(s.locked).toBe(false);
              control.enqueue(42);
              control.close();
              expect((await s.getReader().read()).value).toBe(42);
              await done;
              await new Promise(resolve => setTimeout(resolve, 1));
              expect(calls).toEqual([]);
            });
            test("invalid values do not impersonate a web stream", async () => {
              for (const bad of [{getReader(){}}, {getWriter(){}}, new TransformStream(), null]) {
                expect(() => finished(bad, () => {})).toThrow(TypeError);
                await expect(wait(bad)).rejects.toThrow(TypeError);
              }
              await expect(wait(new ReadableStream(), {cleanup:"yes"})).rejects.toThrow(TypeError);
            });
            """,
            passed=2,
        )

    def test_context_is_captured_at_observation(self):
        self.compare(r"""
const {AsyncLocalStorage} = require("node:async_hooks");
const {finished} = require("node:stream");
const scenarios = {
  async context(log) {
    const store = new AsyncLocalStorage();
    let control;
    const r = new ReadableStream({start(c) {control = c}});
    const observe = id => new Promise(resolve => store.run(id, () =>
      finished(r, () => {log(id, store.getStore()); resolve()})));
    const listeners = [observe("one"), observe("two")];
    store.run("producer", () => control.close());
    await Promise.all(listeners);
    log("outside", store.getStore());
  }
};
""")

    def test_repeated_hot_callbacks_follow_the_active_timer_queue(self):
        with TemporaryDirectory() as root:
            Path(root, "repeat.test.js").write_text("""
              import {finished} from "node:stream";
              globalThis.observe ??= finished;
              test("hot web stream", async () => {
                const r = new ReadableStream({start(c) {c.enqueue("ok"); c.close()}});
                const done = new Promise((resolve, reject) =>
                  globalThis.observe(r, e => e ? reject(e) : resolve()));
                expect((await r.getReader().read()).value).toBe("ok");
                await done;
              });
            """)
            proc = sp.run(
                [test_runtime.BIN, "--native", "--hot", "--stdin", "--json"],
                cwd=root, input="\n" * 4, text=True, capture_output=True, timeout=15,
                env={**os.environ, "PATH": ""}, check=False,
            )
        self.assertEqual(proc.returncode, 0, proc)
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(rows), 4, rows)
        for row in rows:
            self.assertEqual((row["engine"], row["passed"], row["failed"], row["skipped"]),
                             ("blood", 1, 0, 0), row)

    def test_uncaught_failure_does_not_pass(self):
        errors = self.check(
            """
            import {finished} from "node:stream/promises";
            test("failing web stream", async () => {
              await finished(new ReadableStream({start(c) {c.error(Error("broken source"))}}));
            });
            """,
            failed=1,
        )
        self.assertIn("broken source", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
