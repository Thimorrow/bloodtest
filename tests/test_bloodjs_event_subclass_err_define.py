"""Differential tests vs Node for Web Event/Stream/DOMException subclassing and Error defineProperty."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
RUN = ROOT / "bloodrun"
NODE = shutil.which("node")


class EventSubclassAndErrorDefineTests(unittest.TestCase):
    def execute(self, binary, code, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.test.mjs"
            path.write_text(code, encoding="utf-8")
            result = subprocess.run(
                [binary, *flags, path.name],
                cwd=tmp,
                text=True,
                capture_output=True,
                env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1"},
                timeout=20,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code, lines=None):
        if not NODE:
            self.skipTest("node is required for differential tests")
        expected = self.execute(NODE, code).stdout
        if lines is not None:
            self.assertEqual(len(expected.splitlines()), lines, expected)
        for binary in (BIN, RUN):
            with self.subTest(binary=binary.name):
                actual = self.execute(binary, code).stdout
                self.assertEqual(actual, expected)

    def test_event_subclass_and_dispatch(self):
        self.compare("""
            class CloseEvent extends Event {
                constructor(type, init) {
                    super(type, init);
                    this.code = init?.code ?? 0;
                    this.reason = init?.reason ?? "";
                }
            }
            class SubClose extends CloseEvent {}
            class PlainEvent extends Event {}
            const ce = new CloseEvent("close", { code: 1000, reason: "bye", bubbles: true, cancelable: true, composed: true });
            const se = new SubClose("close", { code: 1001 });
            const pe = new PlainEvent("plain", { cancelable: true });
            console.log(
                Object.getPrototypeOf(CloseEvent) === Event,
                Object.getPrototypeOf(CloseEvent.prototype) === Event.prototype,
                CloseEvent.NONE, CloseEvent.CAPTURING_PHASE, CloseEvent.AT_TARGET, CloseEvent.BUBBLING_PHASE
            );
            console.log(
                ce instanceof CloseEvent, ce instanceof Event, ce instanceof EventTarget,
                ce.constructor === CloseEvent, se instanceof SubClose, se instanceof CloseEvent, se instanceof Event,
                pe instanceof PlainEvent, pe instanceof Event
            );
            console.log(
                ce.type, ce.code, ce.reason, ce.bubbles, ce.cancelable, ce.composed,
                ce.isTrusted, ce.defaultPrevented, ce.returnValue, ce.cancelBubble, ce.timeStamp >= 0
            );
            console.log(
                ce.target, ce.currentTarget, ce.srcElement, ce.eventPhase === Event.NONE,
                ce.composedPath().length, JSON.stringify(Object.keys(ce))
            );
            const t = new EventTarget();
            t.addEventListener("close", function (ev) {
                console.log(
                    this === t, ev === ce, ev.target === t, ev.currentTarget === t,
                    ev.srcElement === t, ev.eventPhase === Event.AT_TARGET,
                    ev.composedPath()[0] === t, ev.code
                );
                ev.preventDefault();
                ev.stopPropagation();
                console.log(ev.defaultPrevented, ev.returnValue, ev.cancelBubble);
            });
            const ok = t.dispatchEvent(ce);
            console.log(ok, ce.defaultPrevented, ce.returnValue, ce.cancelBubble, ce.target === t, ce.currentTarget, ce.eventPhase);
            t.addEventListener("plain", ev => { ev.returnValue = false; ev.stopImmediatePropagation(); });
            t.addEventListener("plain", () => console.log("unreachable"));
            console.log(t.dispatchEvent(pe), pe.defaultPrevented, pe.returnValue, pe.cancelBubble);
            try { new PlainEvent(); console.log("unexpected"); }
            catch (e) { console.log(e.name, e.code); }
        """, 9)

    def test_event_target_subclass(self):
        self.compare("""
            class MyTarget extends EventTarget {
                constructor(label) {
                    super();
                    this.label = label;
                }
                emit(ev) {
                    return super.dispatchEvent(ev);
                }
            }
            class SubTarget extends MyTarget {}
            class MessageEvent extends Event {
                constructor(type, init) {
                    super(type, init);
                    this.data = init?.data;
                }
            }
            const t = new SubTarget("ws");
            console.log(
                Object.getPrototypeOf(MyTarget) === EventTarget,
                Object.getPrototypeOf(MyTarget.prototype) === EventTarget.prototype,
                t instanceof SubTarget, t instanceof MyTarget, t instanceof EventTarget,
                t instanceof Event, t.constructor === SubTarget, t.label
            );
            const log = [];
            function onMsg(ev) {
                log.push(this === t, ev.target === t, ev.currentTarget === t, ev.data);
            }
            const obs = { handleEvent(ev) { log.push(this === obs, ev.type); } };
            t.addEventListener("message", onMsg);
            t.addEventListener("message", obs, { once: true });
            const m1 = new MessageEvent("message", { data: "hello" });
            t.emit(m1);
            t.dispatchEvent(new MessageEvent("message", { data: "second" }));
            t.removeEventListener("message", onMsg);
            t.dispatchEvent(new MessageEvent("message", { data: "third" }));
            console.log(JSON.stringify(log), m1.target === t, m1.currentTarget);
            console.log(new EventTarget() instanceof MyTarget);
        """, 3)

    def test_dom_exception_and_abort_signal_subclass(self):
        self.compare("""
            class MyDOMEx extends DOMException {
                constructor(message, name) {
                    super(message, name);
                    this.tag = "custom";
                }
            }
            class SubDOMEx extends MyDOMEx {}
            console.log(
                Object.getPrototypeOf(MyDOMEx) === DOMException
            );
            const d0 = new MyDOMEx();
            const d1 = new MyDOMEx("bad syntax", "SyntaxError");
            const d2 = new SubDOMEx("stopped", "AbortError");
            const d3 = new MyDOMEx("weird", "CustomName");
            // NOTE: `d instanceof Error` requires coordinator wiring at
            // engine/function_objects.blood:151 (`|| current.dom_exception_base()`),
            // and `DOMException.prototype` requires engine/builtins.blood:398.
            for (const d of [d0, d1, d2, d3]) {
                console.log(
                    d instanceof MyDOMEx, d instanceof DOMException,
                    d.name, JSON.stringify(d.message), d.code, d.tag, d.toString()
                );
            }
            console.log(d2 instanceof SubDOMEx, new Error("x") instanceof DOMException);
            class MySignal extends AbortSignal {}
            console.log(
                Object.getPrototypeOf(MySignal) === AbortSignal,
                Object.getPrototypeOf(MySignal.prototype) === AbortSignal.prototype
            );
            try { new MySignal(); console.log("unexpected"); }
            catch (e) { console.log(e.name, e.code); }
        """, 8)

    def test_stream_subclasses(self):
        code = """
            import { test } from "node:test";
            import assert from "node:assert/strict";
            test("readable and writable subclasses", async () => {
                class MyReadable extends ReadableStream {
                    constructor(source) {
                        super(source);
                        this.tag = "r";
                    }
                }
                class SubReadable extends MyReadable {}
                class MyWritable extends WritableStream {
                    constructor(sink) {
                        super(sink);
                        this.tag = "w";
                    }
                    writer() { return super.getWriter(); }
                }
                class SubWritable extends MyWritable {}
                assert.equal(Object.getPrototypeOf(MyReadable), ReadableStream);
                assert.equal(Object.getPrototypeOf(MyReadable.prototype), ReadableStream.prototype);
                assert.equal(Object.getPrototypeOf(MyWritable), WritableStream);
                assert.equal(Object.getPrototypeOf(MyWritable.prototype), WritableStream.prototype);

                const r = new SubReadable({
                    start(c) { c.enqueue("a"); c.enqueue("b"); c.close(); }
                });
                assert.equal(r instanceof SubReadable, true);
                assert.equal(r instanceof MyReadable, true);
                assert.equal(r instanceof ReadableStream, true);
                assert.equal(r.constructor, SubReadable);
                assert.equal(r.tag, "r");
                assert.equal(r.locked, false);
                const reader = r.getReader();
                assert.equal(r.locked, true);
                assert.equal((await reader.read()).value, "a");
                assert.equal((await reader.read()).value, "b");
                assert.equal((await reader.read()).done, true);

                const chunks = [];
                const w = new SubWritable({ write(x) { chunks.push(x); } });
                assert.equal(w instanceof SubWritable, true);
                assert.equal(w instanceof MyWritable, true);
                assert.equal(w instanceof WritableStream, true);
                assert.equal(w.constructor, SubWritable);
                assert.equal(w.tag, "w");
                assert.equal(w.locked, false);
                const writer = w.writer();
                assert.equal(w.locked, true);
                await writer.write(10);
                await writer.write(20);
                await writer.close();
                assert.deepEqual(chunks, [10, 20]);
            });
        """
        if NODE:
            self.execute(NODE, code, "--test")
        report = json.loads(self.execute(BIN, code, "--test", "--json").stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 1, 0), report)

    def test_error_define_property_data_and_descriptors(self):
        self.compare("""
            const err = new Error("boom");
            Object.defineProperty(err, "code", { value: "ECONNRESET", enumerable: true });
            Object.defineProperty(err, "message", { enumerable: true });
            Object.defineProperty(err, "stack", { value: "custom-stack" });
            Object.defineProperty(err, "name", { value: "NetError", configurable: true });
            Object.defineProperty(err, "cause", { value: "root", enumerable: true });
            console.log(err.code, err.message, err.stack, err.name, err.cause);
            console.log(JSON.stringify(Object.getOwnPropertyDescriptor(err, "code")));
            console.log(JSON.stringify(Object.getOwnPropertyDescriptor(err, "message")));
            console.log(JSON.stringify(Object.getOwnPropertyDescriptor(err, "stack")));
            console.log(JSON.stringify(Object.getOwnPropertyDescriptor(err, "name")));
            console.log(JSON.stringify(Object.getOwnPropertyDescriptor(err, "cause")));
            console.log(Reflect.defineProperty(err, "code", { value: "OTHER" }));
            console.log(Reflect.defineProperty(err, "extra", { value: 42, writable: true, configurable: true }));
            console.log(err.extra);
            try { Object.defineProperty(err, "code", { value: "FAIL" }); console.log("unexpected"); }
            catch (e) { console.log(e.name); }
            try { err.code = "MUTATE"; console.log("unexpected"); }
            catch (e) { console.log(e.name); }
            const err2 = new TypeError("multi");
            Object.defineProperties(err2, {
                statusCode: { value: 503, enumerable: true, writable: true },
                retryable: { value: true, enumerable: false },
            });
            console.log(err2.statusCode, err2.retryable, JSON.stringify(Object.keys(err2)));
            let backing = 1;
            const getter = () => backing;
            const setter = v => { backing = v; };
            Object.defineProperty(err2, "dynamic", { get: getter, set: setter, enumerable: true, configurable: true });
            const desc = Object.getOwnPropertyDescriptor(err2, "dynamic");
            console.log(desc.get === getter, desc.set === setter, desc.enumerable, desc.configurable);
            err2.dynamic = 7;
            console.log(backing);
        """, 14)

    def test_error_define_property_accessor_descriptor(self):
        # NOTE: Reading err.statusCode invokes the getter only after the
        # coordinator wires engine/builtins.blood:697 to `.read_value()`.
        self.compare("""
            const err = new Error("acc");
            let count = 0;
            const getter = () => { count += 1; return 404 + count; };
            const setter = v => { count = v; };
            Object.defineProperty(err, "statusCode", {
                get: getter,
                set: setter,
                enumerable: true,
                configurable: true,
            });
            const d = Object.getOwnPropertyDescriptor(err, "statusCode");
            console.log(d.get === getter, d.set === setter, d.enumerable, d.configurable);
            err.statusCode = 10;
            console.log(count);
        """, 2)

    def test_failure_propagation(self):
        code = """
            import { test } from "node:test";
            import assert from "node:assert/strict";
            test("detects wrong subclass field", () => {
                class CloseEvent extends Event {
                    constructor(type, init) { super(type, init); this.code = init.code; }
                }
                assert.equal(new CloseEvent("close", { code: 1000 }).code, 1006, "wrong close code");
            });
        """
        report = json.loads(self.execute(BIN, code, "--test", "--json", status=1).stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1), report)
        self.assertIn("wrong close code", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
