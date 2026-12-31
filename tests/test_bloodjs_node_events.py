"""Offline EventEmitter behavior in standalone BloodJS, with Node controls."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")

IMPORTS = """
import EventEmitter, {EventEmitter as Named, listenerCount} from "node:events";
import Bare from "events";
import * as events from "events";
import assert from "node:assert/strict";
"""


class NodeEvents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected):
        path = self.write("events.mjs", IMPORTS + source)
        actual = json.loads(self.cli(BIN, path))
        self.assertEqual(actual, expected)
        if NODE:
            self.assertEqual(actual, json.loads(self.cli(NODE, path)))

    def test_unbound_servers_preserve_listener_and_constructor_identity(self):
        self.compare("""
            import http, {createServer} from "node:http";
            import {Server} from "http";
            import https from "node:https";
            import net from "node:net";
            const log = [];
            const secure = https.createServer();
            assert.equal(secure instanceof https.Server, true);
            assert.equal(secure instanceof Server, false);
            assert.equal(secure instanceof net.Server, true);
            assert.equal(secure.address(), null);
            const server = createServer((req, res) => log.push(req.url, res));
            const socket = new net.Server();
            log.push(server instanceof Server, server instanceof net.Server,
                     server instanceof EventEmitter, socket instanceof Server,
                     http.createServer === createServer, server.listening,
                     server.address(), server.listenerCount("request"));
            server.emit("request", {url: "/example"}, 201);
            server.once("close", () => log.push("close"));
            server.close(err => { log.push(err.code); console.log(JSON.stringify(log)); });
            log.push("after");
        """, [True, True, True, False, True, False, None, 1, "/example", 201,
              "after", "close", "ERR_SERVER_NOT_RUNNING"])
        entry = self.write("listen.mjs", """
            import {createServer} from "node:http";
            try { createServer().listen(0); } catch (e) {}
        """)
        self.assertIn("Listening sockets are unsupported",
                      self.cli_error(entry))

    def cli_error(self, entry):
        result = subprocess.run([BIN, entry], cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 1, result)
        return result.stderr

    def check(self, *files, passed, errors=(), serial=False):
        flags = ["--serial"] if serial else []
        report = json.loads(self.cli(BIN, "--test", "--json", *flags, *files,
                                     status=int(bool(errors))))
        self.assertEqual((report["engine"], report["files"], report["passed"],
                          report["failed"], report["skipped"]),
                         ("bloodjs", len(files), passed, len(errors), 0), report)
        self.assertEqual(len(report["errors"]), len(errors), report)
        for expected, actual in zip(errors, report["errors"]):
            self.assertIn(expected, actual)

    def test_import_identity_order_receiver_and_mutation(self):
        self.compare("""
            assert.equal(EventEmitter, Named);
            assert.equal(Bare, Named);
            assert.equal(events.EventEmitter, EventEmitter);
            assert.equal(Bare.EventEmitter, Named);
            const e = new events.EventEmitter();
            assert.equal(e instanceof EventEmitter, true);
            assert.equal(e.constructor, Named);
            assert.equal(e.on, e.addListener);
            assert.equal(e.off, e.removeListener);
            assert.equal("emit" in e, true);
            assert.equal(e.emit("missing"), false);
            const log = [];
            const later = n => log.push("later" + n);
            function first(n, marker) {
                assert.equal(this, e);
                assert.equal(marker, log);
                log.push("first" + n);
                this.off("x", later).on("x", m => log.push("added" + m));
            }
            assert.equal(e.on("x", first).addListener("x", later), e);
            assert.equal(e.emit("x", 1, log), true);
            assert.equal(e.emit("x", 2, log), true);
            assert.equal(e.removeListener("x", first), e);
            assert.equal(listenerCount(e, "x"), 2);
            assert.equal(EventEmitter.listenerCount(e, "x"), 2);
            assert.equal(new Bare().listenerCount("x"), 0);
            console.log(JSON.stringify(log));
        """, ["first1", "later1", "first2", "added2"])

    def test_subclasses_and_transpiled_inheritance(self):
        self.compare("""
            class Base extends EventEmitter {
                #value = 7;
                constructor(label) { super(); this.label = label; }
                send() { return super.emit("data", this.#value); }
            }
            class Derived extends Base {}
            const log = [];
            const a = new Derived("class");
            const b = new Derived("other");
            assert.equal(a instanceof EventEmitter, true);
            assert.equal(a instanceof Derived, true);
            assert.equal(Object.getPrototypeOf(Base.prototype), EventEmitter.prototype);
            assert.equal(Object.getPrototypeOf(Base), EventEmitter);
            assert.equal(a.constructor, Derived);
            a.once("data", function (v) { log.push([this.label, v]); });
            assert.equal(b.send(), false);
            assert.equal(a.send(), true);
            assert.equal(a.send(), false);

            function Legacy(label) { EventEmitter.call(this); this.label = label; }
            Legacy.prototype = Object.create(EventEmitter.prototype);
            Legacy.prototype.constructor = Legacy;
            Legacy.prototype.send = function (v) { return this.emit("data", v); };
            const old = new Legacy("legacy");
            assert.equal(old instanceof Legacy, true);
            assert.equal(old instanceof EventEmitter, true);
            old.on("data", function (v) { log.push([this.label, v]); });
            old.send(42);

            function Applied(...args) { return Bare.apply(this, args) || this; }
            Applied.prototype = Object.create(Bare.prototype);
            const applied = new Applied();
            assert.equal(applied instanceof Bare, true);
            applied.on("data", v => log.push(["apply", v]));
            applied.emit("data", 3);
            console.log(JSON.stringify(log));
        """, [["class", 7], ["legacy", 42], ["apply", 3]])

    def test_nested_once_duplicate_removal_and_symbols(self):
        self.compare("""
            const e = new EventEmitter();
            const log = [];
            const key = Symbol("x");
            e.on(key, n => {
                log.push(n);
                if (n === 1) e.emit(key, 2);
            });
            assert.equal(e.once(key, function(n) {
                assert.equal(this, e);
                log.push("once" + n);
                assert.equal(e.listenerCount(key), 1);
                e.emit(key, 3);
            }), e);
            assert.equal(e.emit(Symbol("x")), false);
            e.emit(key, 1);
            const same = () => log.push("same");
            e.on("x", same).once("x", same);
            assert.equal(e.listenerCount("x", same), 2);
            e.removeListener("x", same);
            e.emit("x");
            e.emit("x");
            e.off("x", same);
            assert.equal(e.emit("x"), false);
            e.on("__proto__", () => e.off("__proto__", same)).once("__proto__", same);
            e.emit("__proto__");
            assert.equal(e.listenerCount("__proto__", same), 0);
            console.log(JSON.stringify(log));
        """, [1, 2, "once2", 3, "same", "same", "same"])

    def test_meta_events_and_once_removed_before_throw(self):
        self.compare("""
            const e = new EventEmitter();
            const log = [];
            const problem = new Error("stop");
            function crash() { log.push("throw"); throw problem; }
            e.on("newListener", (name, fn) => {
                if (name === "x") log.push(["add", fn === crash, e.listenerCount(name)]);
            });
            e.on("removeListener", (name, fn) => {
                if (name === "x") {
                    // Node 24 exposes the wrapper in this case. Newer Node
                    // versions may report its original listener directly.
                    const original = fn.listener ?? fn;
                    log.push(["remove", original === crash, e.listenerCount(name)]);
                }
            });
            e.once("x", crash).on("x", () => log.push("tail"));
            try { e.emit("x"); } catch (err) { log.push(err === problem); }
            e.emit("x");
            console.log(JSON.stringify(log));
        """, [["add", True, 0], ["add", False, 1], ["remove", True, 1], "throw", True, "tail"])

    def test_node_24_once_wrapper_identity(self):
        path = self.write("wrapper.mjs", IMPORTS + """
            const e = new Named();
            let removed;
            const onRemove = (name, fn) => { removed = fn; };
            let calls = 0;
            function once() { calls++; }
            e.on("removeListener", onRemove);
            e.once("x", once);
            e.emit("x");
            assert.equal(removed, once);
            e.once("x", once).on("x", () => {});
            e.emit("x");
            assert.notEqual(removed, once);
            assert.equal(removed.listener, once);
            assert.equal(removed(), undefined);
            assert.equal(calls, 2);
        """)
        self.cli(BIN, path)
        if NODE and self.cli(NODE, "--version").startswith("v24."):
            self.cli(NODE, path)

    def test_waiting_for_an_event(self):
        self.compare("""
            const {once} = events, log = [];
            const later = work => setTimeout(work, 1);
            const inner = new EventEmitter();
            const wrapper = { on: (...a) => inner.on(...a), once: (...a) => inner.once(...a) };
            later(() => inner.emit("exit", 3));
            log.push(await once(wrapper, "exit"));
            const e = new EventEmitter();
            later(() => e.emit("error", new Error("bad")));
            log.push(await once(e, "exit").catch(x => x.message), e.listenerCount("exit"), e.listenerCount("error"));
            const c = new AbortController();
            later(() => c.abort());
            log.push(await once(e, "exit", { signal: c.signal }).catch(x => x.name), e.listenerCount("exit"), e.listenerCount("error"));
            const t = new EventTarget();
            later(() => t.dispatchEvent(new Event("go")));
            log.push((await once(t, "go"))[0].type);
            console.log(JSON.stringify(log));
        """, [[3], "bad", 0, 0, "AbortError", 0, 0, "go"])

    def test_errors_are_catchable_and_keep_identity(self):
        self.compare("""
            const e = new EventEmitter();
            const log = [];
            const failure = new TypeError("broken");
            try { e.emit("error", failure); } catch (err) { log.push(err === failure); }
            e.once("error", err => log.push(err === failure));
            assert.equal(e.emit("error", failure), true);
            try { e.emit("error", "bad"); }
            catch (err) { log.push([err.name, err.code, err.context, err.message]); }
            try { e.on("x", 123); } catch (err) { log.push([err.name, err.code]); }
            try { e.removeListener("x", null); } catch (err) { log.push(err.code); }
            console.log(JSON.stringify(log));
        """, [True, True, ["Error", "ERR_UNHANDLED_ERROR", "bad", "Unhandled error. ('bad')"],
              ["TypeError", "ERR_INVALID_ARG_TYPE"], "ERR_INVALID_ARG_TYPE"])

    def test_vitest_dependency_failure_and_repair(self):
        entry = self.write("order.test.ts", """
            import {test, expect} from "vitest";
            import {dispatch} from "./dispatch";
            test("callback order", () => expect(dispatch()).toBe("head,tail"));
            test("control", () => expect(1 + 1).toBe(2));
        """)
        for marker in ("tail", "wrong", "tail"):
            self.write("dispatch.ts", """
                import {EventEmitter} from "events";
                export function dispatch() {
                    const e = new EventEmitter();
                    const log = [];
                    e.on("data", () => log.push("head"));
                    e.once("data", () => log.push("%s"));
                    e.emit("data");
                    return log.join(",");
                }
            """ % marker)
            if marker == "wrong":
                self.check(entry, passed=1, errors=("head,wrong",))
            else:
                self.check(entry, passed=2)

    def test_listeners_survive_callbacks_but_not_files(self):
        self.write("bus.ts", """
            import {EventEmitter} from "node:events";
            export const bus = new EventEmitter();
        """)
        source = """
            import {test, expect} from "vitest";
            import {bus} from "./bus";
            test("register", () => {
                expect(bus.listenerCount("data")).toBe(0);
                const secret = "local";
                bus.on("data", function (value) { this.seen = secret + value; });
            });
            test("invoke", () => {
                expect(bus.emit("data", 42)).toBe(true);
                expect(bus.seen).toBe("local42");
            });
        """
        files = [self.write(f"bus{i}.test.ts", source) for i in range(2)]
        for serial in (True, False):
            with self.subTest(serial=serial):
                self.check(*files, passed=4, serial=serial)

    def test_vitest_failures_do_not_disappear(self):
        entry = self.write("errors.test.ts", """
            import {test, expect} from "vitest";
            import EventEmitter from "node:events";
            test("unhandled", () => new EventEmitter().emit("error", new Error("lost event")));
            test("listener", () => {
                const bus = new EventEmitter();
                bus.on("x", () => { throw new Error("failed callback"); });
                bus.emit("x");
            });
            test("invalid options", () => {
                expect(() => new EventEmitter({captureRejections: 1})).toThrow("must be of type boolean");
            });
            test("no recursion bypass", () => {
                const bus = new EventEmitter();
                bus.on("x", () => bus.emit("x"));
                bus.emit("x");
            });
            test("control", () => expect(new EventEmitter().emit("x")).toBe(false));
        """)
        self.check(entry, passed=2, errors=("lost event", "failed callback", "recursion limit"))
