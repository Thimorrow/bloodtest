"""Offline standalone events and cancellation against the pinned Node runtime."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class WebEvents(unittest.TestCase):
    def execute(self, binary, code, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.test.mjs"
            path.write_text(code)
            result = subprocess.run(
                [binary, *flags, path.name], cwd=tmp, text=True, capture_output=True,
                env={"PATH": "", "HOME": tmp}, timeout=15,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code, lines):
        reference = self.execute(NODE, code)
        self.assertEqual(len(reference.stdout.splitlines()), lines, reference)
        self.assertEqual(self.execute(BIN, code).stdout, reference.stdout)

    def test_event_state_and_cancelation(self):
        self.compare("""
            const t = new EventTarget();
            const e = new Event("run", {bubbles:true, cancelable:true, composed:true});
            console.log(t instanceof EventTarget, e instanceof Event, e.type, e.bubbles,
                        e.cancelable, e.composed, e.isTrusted, e.timeStamp >= 0);
            console.log(e.target, e.currentTarget, e.srcElement, e.eventPhase === Event.NONE,
                        e.composedPath().length, e.defaultPrevented, e.returnValue);
            t.addEventListener("run", function (ev) {
                ev.preventDefault();
                console.log(this === t, ev === e, ev.target === t, ev.currentTarget === t,
                            ev.srcElement === t, ev.eventPhase === Event.AT_TARGET,
                            ev.composedPath()[0] === t, ev.defaultPrevented);
            }, {passive:true});
            t.addEventListener("run", ev => { ev.stopPropagation(); ev.preventDefault(); });
            t.addEventListener("run", ev => console.log(ev.cancelBubble, ev.returnValue));
            console.log(t.dispatchEvent(e), e.defaultPrevented, e.target === t, e.currentTarget,
                        e.eventPhase, e.composedPath().length);
            const plain = new Event("plain");
            plain.preventDefault();
            console.log(t.dispatchEvent(plain), plain.defaultPrevented, plain.target === t);
            const canceled = new Event("empty", {cancelable:true});
            canceled.returnValue = false;
            console.log(t.dispatchEvent(canceled), canceled.returnValue);
        """, 7)

    def test_live_list_once_identity_and_reentry(self):
        self.compare("""
            const t = new EventTarget();
            const log = [];
            function later(e) { log.push(e.type); }
            const observer = {handleEvent(e) { log.push(this === observer); }};
            t.addEventListener("go", function first(e) {
                log.push("first");
                t.removeEventListener("go", later);
                t.dispatchEvent(new Event("go"));
                log.push("back");
            }, {once:true});
            t.addEventListener("go", later);
            t.addEventListener("go", observer);
            t.addEventListener("go", observer, {once:true});
            t.dispatchEvent(new Event("go"));
            t.dispatchEvent(new Event("go"));
            console.log(JSON.stringify(log));
            t.removeEventListener("go", observer);
            t.addEventListener("go", later, {capture:true});
            t.addEventListener("go", later);
            t.removeEventListener("go", later, {capture:true});
            t.dispatchEvent(new Event("go"));
            console.log(JSON.stringify(log));
            t.addEventListener("stop", e => {
                try { t.dispatchEvent(e); } catch (error) { console.log(error.name, error.code); }
                e.stopImmediatePropagation();
                log.push(e.cancelBubble);
            });
            t.addEventListener("stop", () => log.push("unreachable"));
            t.dispatchEvent(new Event("stop"));
            console.log(JSON.stringify(log));
            t.addEventListener("add", () => t.addEventListener("add", later));
            t.addEventListener("add", () => log.push("middle"));
            t.dispatchEvent(new Event("add"));
            console.log(JSON.stringify(log));
        """, 5)

    def test_abort_order_reason_and_signal_removal(self):
        self.compare("""
            const c = new AbortController();
            const s = c.signal;
            const reason = {why:"finished"};
            const t = new EventTarget();
            const log = [];
            console.log(c instanceof AbortController, s === c.signal, s instanceof AbortSignal,
                        s instanceof EventTarget, s.aborted, s.reason, s.onabort, s.throwIfAborted());
            function run(e) { log.push(e.type); }
            t.addEventListener("work", run, {signal:s});
            t.dispatchEvent(new Event("work"));
            s.onabort = () => log.push("replaced");
            s.addEventListener("abort", e => {
                log.push("listener");
                t.dispatchEvent(new Event("work"));
                c.abort("ignored");
                console.log(e.type, e.target === s, e.currentTarget === s, e.isTrusted,
                            e.cancelable, s.aborted, s.reason === reason);
            });
            s.onabort = function (e) { log.push(this === s && e.target === s); };
            c.abort(reason);
            c.abort();
            t.addEventListener("work", run, {signal:s});
            t.dispatchEvent(new Event("work"));
            s.addEventListener("abort", () => log.push("late"));
            try { s.throwIfAborted(); } catch (e) { console.log(e === reason, e.why); }
            console.log(JSON.stringify(log), s.reason === reason);
            t.addEventListener("work", run);
            t.dispatchEvent(new Event("work"));
            console.log(JSON.stringify(log));
        """, 5)

    def test_abort_during_dispatch_and_slot_reuse(self):
        self.compare("""
            const t = new EventTarget();
            const c = new AbortController();
            const seen = [];
            function work() { seen.push("work"); }
            t.addEventListener("x", () => { seen.push("first"); c.abort(); }, {once:true});
            t.addEventListener("x", work, {signal:c.signal});
            t.addEventListener("x", () => seen.push("last"));
            t.dispatchEvent(new Event("x"));
            console.log(JSON.stringify(seen));
            for (let i=0; i<1500; i++) {
                t.addEventListener("x", work);
                t.removeEventListener("x", work);
            }
            t.addEventListener("x", work);
            t.dispatchEvent(new Event("x"));
            console.log(JSON.stringify(seen));
        """, 2)

    def test_default_and_falsy_reasons(self):
        self.compare("""
            const c = new globalThis.AbortController();
            c.abort(undefined);
            const s = c.signal;
            console.log(s.reason.name, s.reason.message, s.reason.code,
                        s.reason instanceof Error, s.reason instanceof DOMException,
                        s.reason.constructor === DOMException, String(s.reason));
            try { s.throwIfAborted(); } catch (e) { console.log(e === s.reason); }
            for (const reason of [null, false, 0, "", new Error("custom")]) {
                const signal = AbortSignal.abort(reason);
                try { signal.throwIfAborted(); } catch (e) {
                    console.log(signal.aborted, signal.reason === reason, e === reason);
                }
            }
            const separate = AbortSignal.abort();
            console.log(separate.reason.name, separate.reason !== s.reason);
        """, 8)

    def test_validation(self):
        calls = [
            'new Event()', 'new Event("x", 1)', 'new AbortSignal()', 't.dispatchEvent()',
            't.dispatchEvent({type:"x"})', 't.removeEventListener("x")', 't.addEventListener()',
            't.addEventListener("x", 1)', 't.removeEventListener("x", "bad")',
            't.addEventListener("x", fn, {signal:1})', 't.addEventListener("x", fn, 42)',
            'Event("x")', 'EventTarget()', 'AbortController()', 'AbortSignal()',
            'c.signal.aborted = true', 'c.signal.reason = 123', 'c.signal = null',
            'ev.defaultPrevented = true', 'ev.type = "y"',
        ]
        self.compare("""
            const c = new AbortController();
            const t = new EventTarget();
            const ev = new Event("x");
            function fn() {}
            function check(run) {
                try { run(); } catch (e) { console.log(e.name, e.code); return; }
                throw new Error("expected exception");
            }
        """ + "\n".join(f"check(() => {{ {call}; }});" for call in calls), len(calls))

    def test_retained_listener_and_failure_repair(self):
        for fault in (True, False):
            code = """
                import test from "node:test";
                import assert from "node:assert/strict";
                const c = new AbortController();
                const target = new EventTarget();
                const log = [];
                test("register", () => {
                    const local = {message:"from closure"};
                    target.addEventListener("x", () => log.push(local.message), {signal:c.signal});
                });
                test("dispatch", () => {
                    target.dispatchEvent(new Event("x"));
                    c.abort({value:123});
                    target.dispatchEvent(new Event("x"));
                    assert.deepStrictEqual(log, ["from closure"]);
                });
                test("reason", () => {
                    assert.equal(c.signal.reason.value, EXPECTED, "wrong abort reason");
                });
            """.replace("EXPECTED", "124" if fault else "123")
            node = self.execute(NODE, code, "--test", status=int(fault))
            actual = self.execute(BIN, code, "--test", "--json", status=int(fault))
            report = json.loads(actual.stdout)
            self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                             ["bloodjs", 3 - int(fault), int(fault), 0])
            if fault:
                self.assertIn("wrong abort reason", node.stdout + node.stderr)
                self.assertIn("wrong abort reason", actual.stdout)

    def test_uncaught_listener_failure_and_repair(self):
        for fault in (True, False):
            code = """
                const t = new EventTarget();
                t.addEventListener("x", () => { if (FAULT) throw new Error("listener failure"); });
                try { t.dispatchEvent(new Event("x")); } catch (e) {}
            """.replace("FAULT", "true" if fault else "false")
            for binary in (NODE, BIN):
                result = self.execute(binary, code, status=int(fault))
                if fault:
                    self.assertIn("listener failure", result.stderr)

    def test_bounded_registrations_and_dispatch(self):
        for code, error in [
            ('for (let i=0; i<1025; i++) t.addEventListener("x", () => {});', "listener limit"),
            ('t.addEventListener("x", () => t.dispatchEvent(new Event("x")));'
             't.dispatchEvent(new Event("x"));', "Maximum call stack size exceeded"),
        ]:
            # Only a recursion error may be caught, so any other limit must not reach the catch block.
            rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in error else ""
            result = self.execute(BIN, 'const t = new EventTarget(); try {' + code + '} catch (e) {' + rethrow + '}', status=1)
            self.assertIn(error, result.stderr)


if __name__ == "__main__":
    unittest.main()
