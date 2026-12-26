"""Native node:events, with Node as the reference. Run after building the CLI."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_runtime
else:
    import test_runtime

# Each scenario returns what it logged. Errors keep their name, code and message.
TRACE = r"""
const show = (v) =>
  v instanceof Error ? { error: v.name, code: v.code, message: v.message, cause: show(v.cause) }
  : v instanceof Uint8Array ? { bytes: [...v] }
  : v === undefined ? "undefined"
  : typeof v === "symbol" ? String(v)
  : typeof v === "function" ? "function"
  : Array.isArray(v) ? v.map(show) : v;
const sleep = (ms = 1) => new Promise((done) => setTimeout(done, ms));
async function traces(scenarios) {
  const result = {};
  for (const [name, run] of Object.entries(scenarios)) {
    const lines = (result[name] = []);
    try { await run((...args) => lines.push(args.map(show))); }
    catch (error) { lines.push(["threw", show(error)]); }
  }
  return JSON.stringify(result);
}
"""


class NodeComparison(unittest.TestCase):
    """Run a table of scenarios in Node and in the CLI, without a PATH."""

    maxDiff = None
    check = test_runtime.NativeRuntime.check

    def native(self, root, *args):
        proc = subprocess.run(
            [test_runtime.BIN, "--native", "--json", *args],
            cwd=root,
            env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertTrue(proc.stdout, proc)
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "blood", report)
        self.assertEqual(proc.returncode, int(report["failed"] > 0), proc)
        return report

    def compare(self, scenarios):
        source = TRACE + scenarios
        node = subprocess.run(
            ["node", "-"],
            input=source + "\ntraces(scenarios).then((text) => console.log(text));",
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(node.returncode, 0, node.stderr)
        with TemporaryDirectory() as root:
            Path(root, "case.test.js").write_text(
                'import { test as run } from "vitest";\n'
                + source
                + '\nrun("traces", async () => console.log(await traces(scenarios)));'
            )
            report = self.native(root)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)
        actual = json.loads(report["logs"][-1].partition(" > ")[2])
        expected = json.loads(node.stdout)
        self.assertEqual(list(actual), list(expected))
        for name, lines in expected.items():
            self.assertGreater(len(lines), 0, name)
            with self.subTest(scenario=name):
                self.assertEqual(actual[name], lines)


class NativeEvents(NodeComparison):
    def test_inheritance_ticks_and_context(self):
        self.check("""
            import { EventEmitter } from "node:events";
            import { inherits } from "node:util";
            import { AsyncLocalStorage } from "async_hooks";
            import { nextTick } from "process";
            function Emitter() { EventEmitter.call(this); }
            Emitter.prototype.send = function(x) { this.emit("data", x); };
            inherits(Emitter, EventEmitter);
            test("inheritance and scheduling", async () => {
              const emitter = new Emitter(), entries = [], store = new AsyncLocalStorage();
              expect(Emitter.super_).toBe(EventEmitter);
              expect(emitter).toBeInstanceOf(EventEmitter);
              expect(() => process.nextTick(null)).toThrow(TypeError);
              expect(require("node:process")).toBe(process);
              await new Promise(done => {
                emitter.once("data", value => entries.push(value, store.getStore()));
                setTimeout(() => {
                  store.run("scope", () => nextTick(x => emitter.send(x), 42));
                  Promise.resolve().then(() => entries.push(2));
                  nextTick(() => nextTick(() => entries.push(1)));
                  setTimeout(done, 1);
                }, 1);
              });
              expect(entries).toEqual([42, "scope", 1, 2]);
              expect(store.getStore()).toBeUndefined();
            });
        """, passed=1)

    def test_imports(self):
        self.check(
            """
            import { expect, test } from "vitest";
            import EventEmitter, { EventEmitter as Named, once } from "node:events";
            import Bare from "events";
            import * as events from "node:events";
            class Jobs extends EventEmitter {}
            test("one constructor", () => {
              expect(Named).toBe(EventEmitter);
              expect(Bare).toBe(EventEmitter);
              expect(events.default).toBe(EventEmitter);
              expect(require("events")).toBe(EventEmitter);
              expect(require("node:events").EventEmitter).toBe(EventEmitter);
              expect(EventEmitter.once).toBe(once);
              expect(new Jobs()).toBeInstanceOf(Named);
            });
            """,
            passed=1,
        )

    def test_emitters_match_node(self):
        self.compare(r"""
const EventEmitter = require("node:events");
const scenarios = {
  order(log) {
    const e = new EventEmitter();
    const second = () => log("second");
    e.on("x", function (...args) {
      log("first", this === e, args);
      e.off("x", second);
      e.on("x", () => log("added"));
    });
    e.on("x", second);
    e.prependListener("x", () => log("prepended"));
    log(e.emit("x", 1, undefined), e.emit("missing"));
    e.emit("x");
  },
  once(log) {
    const e = new EventEmitter();
    e.once("x", (v) => { log("once", v); e.emit("x", "nested"); });
    e.on("x", (v) => log("on", v));
    e.prependOnceListener("x", () => log("first"));
    log(e.listenerCount("x"), e.rawListeners("x").map((f) => typeof f.listener));
    e.emit("x", 1);
    e.emit("x", 2);
    log(e.listenerCount("x"));
  },
  metaEvents(log) {
    const e = new EventEmitter(), f = () => {};
    e.on("newListener", (type, fn) => log("new", type, fn === f, e.listenerCount(type)));
    e.on("removeListener", (type, fn) => log("removed", type, fn === f, e.listenerCount(type)));
    e.on("a", f).once("b", f);
    e.emit("b");
    e.off("a", f).off("a", f);
    e.on("c", f).removeAllListeners("c");
    e.on("d", f).removeAllListeners();
    log(e.eventNames());
  },
  errors(log) {
    const cause = new TypeError("kept");
    for (const value of [cause, "text", undefined, null, 5, { a: 1, b: ["x"] }])
      try { new EventEmitter().emit("error", value); }
      catch (error) { log(error, error === cause, error.context); }
    const e = new EventEmitter();
    e.on(EventEmitter.errorMonitor, (error) => log("monitor", error));
    try { e.emit("error", Error("unhandled")); } catch (error) { log("threw", error); }
    e.on("error", (error) => log("handled", error));
    log(e.emit("error", Error("seen")));
  },
  listenerThrows(log) {
    const e = new EventEmitter();
    e.on("x", () => { throw Error("stop"); });
    e.on("x", () => log("never"));
    try { e.emit("x"); } catch (error) { log(error); }
  },
  legacyInheritance(log) {
    function Old() { EventEmitter.call(this); this.own = 1; }
    Object.setPrototypeOf(Old.prototype, EventEmitter.prototype);
    const a = new Old(), b = new Old();
    a.on("x", () => log("a only"));
    log(b.emit("x"), a.emit("x"), a instanceof EventEmitter, Object.keys(a));
    function NoCall() {}
    NoCall.prototype = Object.create(EventEmitter.prototype);
    const c = new NoCall();
    c.on("x", () => log("lazy table"));
    log(c.emit("x"), new NoCall().emit("x"));
    function Shared() { EventEmitter.call(this); }
    Shared.prototype = new EventEmitter();
    new Shared().on("x", () => {});
    log(new Shared().listenerCount("x"));
  },
  inspection(log) {
    const e = new EventEmitter(), f = () => {}, s = Symbol("s");
    e.on("a", f).once("a", f).on(s, f).on("__proto__", f);
    log(e.eventNames(), e.listenerCount("a"), e.listenerCount("a", f), e.emit("toString"));
    log(e.listeners("a").map((x) => x === f), e.rawListeners("a").map((x) => x === f));
    log(EventEmitter.listenerCount(e, "a"), EventEmitter.getEventListeners(e, "a").length);
    EventEmitter.setMaxListeners(3, e);
    log(e.getMaxListeners(), EventEmitter.getMaxListeners(e), EventEmitter.defaultMaxListeners);
    log(EventEmitter.captureRejectionSymbol, EventEmitter.errorMonitor);
  },
  invalid(log) {
    const e = new EventEmitter();
    for (const run of [() => e.on("x"), () => e.once("x", {}), () => e.off("x", null),
      () => e.prependListener("x", "fn"), () => e.setMaxListeners(-1), () => e.setMaxListeners("1"),
      () => { EventEmitter.defaultMaxListeners = -1; }, () => new EventEmitter({ captureRejections: 1 })])
      try { log("accepted", run()); } catch (error) { log(error); }
  },
  async capturedRejections(log) {
    const e = new EventEmitter({ captureRejections: true });
    e.on("x", async () => { throw Error("async"); });
    e.on("error", (error) => log(error));
    e.emit("x");
    log("emit returned");
    await sleep();
    e[EventEmitter.captureRejectionSymbol] = (error, type, ...args) => log("custom", error, type, args);
    e.emit("x", 7);
    await sleep();
  },
  async oncePromise(log) {
    const e = new EventEmitter();
    setTimeout(() => e.emit("x", 1, 2));
    log(await EventEmitter.once(e, "x"));
    setTimeout(() => e.emit("error", Error("failed")));
    await EventEmitter.once(e, "x").catch((error) => log(error));
    setTimeout(() => e.emit("error", Error("wanted")));
    log(await EventEmitter.once(e, "error"), e.eventNames());
    const controller = new AbortController();
    const waiting = EventEmitter.once(e, "x", { signal: controller.signal });
    controller.abort(Error("reason"));
    await waiting.catch((error) => log(error));
    await EventEmitter.once(e, "x", { signal: controller.signal }).catch((error) => log(error));
    log(e.eventNames());
  },
  async iterator(log) {
    const e = new EventEmitter();
    const values = EventEmitter.on(e, "x", { close: ["end"] });
    e.emit("x", 1);
    setTimeout(() => { e.emit("x", 2, 3); e.emit("end"); });
    for await (const args of values) log(args);
    const failing = EventEmitter.on(e, "x");
    e.emit("x", "buffered");
    e.emit("error", Error("after"));
    log(await failing.next());
    await failing.next().catch((error) => log(error));
    log(await failing.next(), e.eventNames());
    setTimeout(() => e.emit("x"));
    for await (const args of EventEmitter.on(e, "x")) break;
    log(e.eventNames());
  },
};
""")

    def test_leak_warning_and_file_isolation(self):
        with TemporaryDirectory() as root:
            for name in ("a", "b"):
                Path(root, f"{name}.test.js").write_text(
                    """
                    import { expect, test } from "vitest";
                    import EventEmitter from "node:events";
                    test("limit", () => {
                      expect(EventEmitter.defaultMaxListeners).toBe(10);
                      EventEmitter.defaultMaxListeners = 1;
                      const e = new EventEmitter();
                      for (let i = 0; i < 3; i++) e.on("x", () => {});
                      expect(e.listenerCount("x")).toBe(3);
                    });
                    """
                )
            report = self.native(root)
        self.assertEqual((report["passed"], report["failed"]), (2, 0), report)
        self.assertEqual(len(report["logs"]), 2, report)
        for line in report["logs"]:
            self.assertIn("MaxListenersExceededWarning", line)
            self.assertIn("2 x listeners added to [EventEmitter]", line)

    def test_failures_propagate(self):
        errors = self.check(
            """
            import { expect, test } from "vitest";
            import EventEmitter, { EventEmitterAsyncResource, once } from "node:events";
            test("no listener", () => { new EventEmitter().emit("error", Error("lost")); });
            test("wrong count", () => {
              const e = new EventEmitter(); let calls = 0;
              e.once("x", () => calls++); e.emit("x"); e.emit("x");
              expect(calls).toBe(2);
            });
            test("rejected wait", async () => {
              const e = new EventEmitter();
              setTimeout(() => e.emit("error", Error("offline")));
              await once(e, "ready");
            });
            test("unsupported", () => { new EventEmitterAsyncResource(); });
            test("healthy", () => {});
            """,
            passed=1,
            failed=4,
        )
        for text, error in zip(
            ("lost", "expected 1 toBe 2", "offline", "EventEmitterAsyncResource is unsupported"),
            errors,
        ):
            self.assertIn(text, error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
