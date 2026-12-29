"""Differential tests vs Node for Wave 10.2 builtin statics, hasInstance, queues, CustomEvent, mock.bind, timers, console.group*, and builtin defineProperty."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
RUN = ROOT / "bloodrun"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")


class UndiciWebStreamsFinishTests(unittest.TestCase):
    def execute(self, binary, code, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.test.mjs"
            path.write_text(code, encoding="utf-8")
            result = subprocess.run(
                [binary, *flags, path.name],
                cwd=tmp,
                text=True,
                capture_output=True,
                env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1", "TZ": "UTC"},
                timeout=20,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code):
        if not NODE:
            self.skipTest("node is required for differential tests")
        expected = self.execute(NODE, code).stdout
        for binary in (BIN, RUN):
            with self.subTest(binary=binary.name):
                actual = self.execute(binary, code).stdout
                self.assertEqual(actual, expected)

    def test_builtin_subclass_static_property_reads(self):
        self.compare("""
            class WebSocket extends EventTarget {}
            class CloseEvent extends Event {}
            class MyDOMEx extends DOMException {}
            class MyAbortSignal extends AbortSignal {}
            class MyReadable extends ReadableStream {}
            class MyWritable extends WritableStream {}

            console.log(
                EventTarget.CONNECTING,
                WebSocket.CONNECTING,
                WebSocket.OPEN,
                Event.NONE,
                Event.CAPTURING_PHASE,
                Event.AT_TARGET,
                Event.BUBBLING_PHASE,
                Event.UNKNOWN_CONST,
                CloseEvent.NONE,
                CloseEvent.BUBBLING_PHASE,
                CloseEvent.UNKNOWN_CONST,
                DOMException.INDEX_SIZE_ERR,
                DOMException.ABORT_ERR,
                DOMException.TIMEOUT_ERR,
                DOMException.DATA_CLONE_ERR,
                DOMException.UNKNOWN_CONST,
                MyDOMEx.ABORT_ERR,
                MyDOMEx.NETWORK_ERR,
                MyDOMEx.UNKNOWN_CONST,
                typeof MyAbortSignal.abort,
                typeof MyAbortSignal.timeout,
                typeof MyAbortSignal.any,
                MyAbortSignal.UNKNOWN_CONST,
                MyReadable.UNKNOWN_CONST,
                MyWritable.UNKNOWN_CONST,
                typeof WebSocket.bind,
                typeof WebSocket.call,
                typeof WebSocket.apply,
                WebSocket.name,
                CloseEvent.name,
                MyDOMEx.name,
            );
        """)

    def test_unknown_non_web_builtin_property_still_rejected(self):
        res = self.execute(BIN, 'JSON.unknownMethod("1");', status=1)
        self.assertIn("Unsupported builtin property 'unknownMethod' on JSON", res.stderr)

    def test_function_prototype_has_instance(self):
        self.compare("""
            class WS extends EventTarget {}
            class SubWS extends WS {}
            class Box {}
            function Custom(x) { this.x = x; }

            const hi = Function.prototype[Symbol.hasInstance];
            const desc = Object.getOwnPropertyDescriptor(Function.prototype, Symbol.hasInstance);
            const isInst = Function.call.bind(hi);

            console.log(
                typeof hi,
                hi.name,
                hi.length,
                desc.writable,
                desc.enumerable,
                desc.configurable,
                hi.call(Event, new Event("x")),
                hi.call(Event, {}),
                hi.call(Event, null),
                hi.call(null, {}),
                hi.call(123, {}),
                hi.call(Object, {}),
                hi.call(Object, Object.create(null)),
                hi.call(Object, 1),
                hi.call(Function, () => {}),
                hi.call(Array, []),
                hi.call(Error, new TypeError("x")),
                hi.call(TypeError, new Error("x")),
                hi.call(WS, new SubWS()),
                hi.call(SubWS, new WS()),
                hi.call(EventTarget, new WS()),
                hi.call(Custom, new Custom(1)),
                hi.call(Box, new Box()),
                hi.call({ prototype: Object.prototype }, {}),
                hi.apply(WS, [new SubWS()]),
                hi.bind(WS)(new SubWS()),
                isInst(WS, new WS()),
                isInst(Event, new Event("ping")),
            );
            try {
                hi.call(() => {}, {});
                console.log("NO_THROW");
            } catch (e) {
                console.log("THREW", e.name);
            }
        """)

    def test_queuing_strategy_metadata_and_size(self):
        if not NODE:
            self.skipTest("node is required for differential tests")
        expected = self.execute(NODE, """
            const BL = globalThis.ByteLengthQueuingStrategy;
            const CT = globalThis.CountQueuingStrategy;
            const bl = new BL({ highWaterMark: 1 });
            const ct = new CT({ highWaterMark: 1 });
            console.log(
                typeof BL,
                BL.name,
                BL.length,
                BL.prototype[Symbol.toStringTag],
                typeof CT,
                CT.name,
                CT.length,
                CT.prototype[Symbol.toStringTag],
                bl.size.name,
                bl.size.length,
                bl.size(new Uint8Array(5)),
                bl.size(new ArrayBuffer(9)),
                bl.size(new DataView(new ArrayBuffer(7))),
                bl.size({ byteLength: 13 }),
                bl.size({}),
                ct.size.name,
                ct.size.length,
                ct.size(),
                ct.size(null),
                ct.size("abc"),
            );
            for (const fn of [
                () => bl.size(null),
                () => bl.size(undefined),
                () => BL({ highWaterMark: 1 }),
                () => CT({ highWaterMark: 1 }),
            ]) {
                try {
                    fn();
                    console.log("NO_THROW");
                } catch (e) {
                    console.log("THREW", e.name);
                }
            }
        """).stdout
        blood_code = """
            const BL = globalThis.ByteLengthQueuingStrategy;
            const CT = globalThis.CountQueuingStrategy;
            const blSize = BL.prototype.size;
            const ctSize = CT.prototype.size;
            console.log(
                typeof BL,
                BL.name,
                BL.length,
                BL.prototype[Symbol.toStringTag],
                typeof CT,
                CT.name,
                CT.length,
                CT.prototype[Symbol.toStringTag],
                blSize.name,
                blSize.length,
                blSize(new Uint8Array(5)),
                blSize(new ArrayBuffer(9)),
                blSize(new DataView(new ArrayBuffer(7))),
                blSize({ byteLength: 13 }),
                blSize({}),
                ctSize.name,
                ctSize.length,
                ctSize(),
                ctSize(null),
                ctSize("abc"),
            );
            for (const fn of [
                () => blSize(null),
                () => blSize(undefined),
                () => BL({ highWaterMark: 1 }),
                () => CT({ highWaterMark: 1 }),
            ]) {
                try {
                    fn();
                    console.log("NO_THROW");
                } catch (e) {
                    console.log("THREW", e.name);
                }
            }
        """
        for binary in (BIN, RUN):
            with self.subTest(binary=binary.name):
                actual = self.execute(binary, blood_code).stdout
                self.assertEqual(actual, expected)

    def test_custom_event_global_and_subclass(self):
        self.compare("""
            const CE = globalThis.CustomEvent;
            console.log(typeof CE, CE.name, CE.length, typeof CE.prototype);

            class MyCustomEvent extends CE {
                constructor(type, init) {
                    super(type, init);
                    this.extra = "ok";
                }
            }
            const a = new MyCustomEvent("ping");
            const b = new MyCustomEvent("ping", { detail: undefined });
            const c = new MyCustomEvent("ping", { detail: 0 });
            const d = new MyCustomEvent("ping", { detail: false });
            const e = new MyCustomEvent("ping", { detail: "" });
            const f = new MyCustomEvent("ping", { detail: { n: 42 }, bubbles: true, cancelable: true, composed: true });
            const seen = [];
            const target = new EventTarget();
            target.addEventListener("ping", (ev) => {
                seen.push(ev.type, ev.detail.n, ev.bubbles, ev.cancelable, ev.composed, ev.extra);
                ev.preventDefault();
            });
            const ret = target.dispatchEvent(f);
            console.log(
                a.detail,
                b.detail,
                c.detail,
                d.detail,
                e.detail,
                f.detail.n,
                f instanceof MyCustomEvent,
                f instanceof CE,
                f instanceof Event,
                ret,
                f.defaultPrevented,
                seen.join(","),
            );
            try {
                CE("ping");
                console.log("NO_THROW");
            } catch (err) {
                console.log("THREW", err.name);
            }
        """)

    def test_console_group_methods_non_vitest(self):
        if not NODE:
            self.skipTest("node is required for differential tests")
        code = """
            console.log(
                typeof console.group,
                typeof console.groupCollapsed,
                typeof console.groupEnd,
                console.group("g1"),
                console.groupCollapsed("g2", 123),
                console.group(),
                console.groupEnd(),
            );
        """
        expected = [line.strip() for line in self.execute(NODE, code).stdout.splitlines()]
        for binary in (BIN, RUN):
            with self.subTest(binary=binary.name):
                actual = [line.strip() for line in self.execute(binary, code).stdout.splitlines()]
                self.assertEqual(actual, expected)

    def test_builtin_define_property(self):
        self.compare("""
            Object.defineProperty(Event.prototype, "customTag", {
                value: "ev-tag",
                writable: false,
                enumerable: true,
                configurable: true,
            });
            Object.defineProperties(EventTarget, {
                CUSTOM_STATE: { value: 7, writable: true, enumerable: false, configurable: true },
                computedState: { get() { return 99; }, enumerable: false, configurable: true },
            });
            const okReflect = Reflect.defineProperty(Promise.prototype, "reflectProp", {
                value: 123,
                writable: true,
                enumerable: false,
                configurable: true,
            });
            const badReflect = Reflect.defineProperty(Math, "PI", { value: 4 });
            const badHasInst = Reflect.defineProperty(Function.prototype, Symbol.hasInstance, { value: () => false });

            const d1 = Object.getOwnPropertyDescriptor(Event.prototype, "customTag");
            const d2 = Object.getOwnPropertyDescriptor(EventTarget, "CUSTOM_STATE");
            const d3 = Object.getOwnPropertyDescriptor(EventTarget, "computedState");
            const d4 = Object.getOwnPropertyDescriptor(Promise.prototype, "reflectProp");

            const sym = Symbol("meta");
            Object.defineProperty(Array.prototype, sym, { value: "arr-sym", configurable: true });
            const syms = Object.getOwnPropertySymbols(Array.prototype);

            console.log(
                Event.prototype.customTag,
                d1.value, d1.writable, d1.enumerable, d1.configurable,
                EventTarget.CUSTOM_STATE,
                d2.value, d2.writable, d2.enumerable, d2.configurable,
                EventTarget.computedState,
                typeof d3.get, d3.configurable,
                okReflect,
                Promise.prototype.reflectProp,
                d4.value,
                badReflect,
                badHasInst,
                Math.PI > 3.14 && Math.PI < 3.15,
                syms.includes(sym),
                Object.getOwnPropertyDescriptor(Array.prototype, sym).value,
            );
            try {
                Object.defineProperty(Math, "PI", { value: 4 });
                console.log("NO_THROW");
            } catch (err) {
                console.log("THREW", err.name);
            }
            const descs = Object.getOwnPropertyDescriptors(EventTarget);
            console.log(descs.CUSTOM_STATE.value, typeof descs.computedState.get, descs.name.value);
        """)

    def test_vitest_mock_bind_call_apply_and_globalthis_timers(self):
        code = """
        import { expect, it, vi } from "vitest";

        it("supports mock bind, call, and apply", () => {
            const m = vi.fn(function(a, b) { return (this?.base ?? 0) + a + b; });
            const bound = m.bind({ base: 10 }, 2);
            expect(bound(3)).toBe(15);
            const chained = bound.bind({ base: 99 }, 4);
            expect(chained()).toBe(16);
            expect(m.call({ base: 20 }, 1, 2)).toBe(23);
            expect(m.apply({ base: 30 }, [4, 5])).toBe(39);
            expect(m).toHaveBeenCalledTimes(4);
            expect(m).toHaveBeenNthCalledWith(1, 2, 3);
            expect(m).toHaveBeenNthCalledWith(2, 2, 4);
            expect(m).toHaveBeenNthCalledWith(3, 1, 2);
            expect(m).toHaveBeenNthCalledWith(4, 4, 5);
        });

        it("exposes globalThis timers matching bare globals", async () => {
            expect(typeof globalThis.setTimeout).toBe("function");
            expect(typeof globalThis.clearTimeout).toBe("function");
            expect(typeof globalThis.setInterval).toBe("function");
            expect(typeof globalThis.clearInterval).toBe("function");
            expect(typeof globalThis.queueMicrotask).toBe("function");
            expect(globalThis.setTimeout).toBe(setTimeout);
            expect(globalThis.clearTimeout).toBe(clearTimeout);
            expect(globalThis.setInterval).toBe(setInterval);
            expect(globalThis.clearInterval).toBe(clearInterval);
            expect(globalThis.queueMicrotask).toBe(queueMicrotask);

            const order = [];
            globalThis.queueMicrotask(() => order.push("micro"));
            const cancelled = globalThis.setTimeout(() => order.push("cancelled"), 5);
            globalThis.clearTimeout(cancelled);
            await new Promise((resolve) => {
                const orig = globalThis.setTimeout;
                orig(() => {
                    order.push("timer");
                    resolve();
                }, 0);
            });
            expect(order).toEqual(["micro", "timer"]);
        });
        """
        for binary, flag in ((BIN, "--test"), (BLOODTEST, "--blood")):
            with self.subTest(binary=binary.name):
                res = self.execute(binary, code, flag, "--json")
                report = json.loads(res.stdout)
                self.assertEqual(
                    [report[k] for k in ("engine", "passed", "failed", "skipped")],
                    ["bloodjs", 2, 0, 0],
                    report,
                )
        bad = self.execute(
            BIN,
            'import { it, vi } from "vitest"; it("bad", () => { vi.fn().mock.bind; });',
            "--test",
            "--json",
            status=1,
        )
        self.assertIn("Unsupported mock state 'bind'", bad.stdout)


if __name__ == "__main__":
    unittest.main()
