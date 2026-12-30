"""Wave 4 Workstream C: node:timers, node:timers/promises, node:util/types,
node:net.Socket, node:worker_threads.markAsUncloneable, and dynamic import('node:...')."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class NodeTimersNetSuite(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        proc = subprocess.run(
            args, cwd=self.root, env=env, text=True, capture_output=True, timeout=20, check=False
        )
        self.assertEqual(proc.returncode, status, f"cmd={args}\nstdout={proc.stdout}\nstderr={proc.stderr}")
        return proc

    def compare_script(self, source, name="probe.mjs", expected=None):
        path = self.write(name, source)
        blood_out = json.loads(self.cli(ROOT / "bloodjs", path).stdout)
        if NODE:
            node_out = json.loads(self.cli(NODE, path).stdout)
            self.assertEqual(blood_out, node_out, f"mismatch for {name}:\nblood={blood_out}\nnode={node_out}")
        if expected is not None:
            self.assertEqual(blood_out, expected)
        return blood_out

    def run_vitest(self, source, passed=1, failed=0, error=None):
        path = self.write("case.test.mjs", 'import { test, expect, vi } from "vitest";\n' + source)
        proc = self.cli(ROOT / "bloodjs", "--test", "--serial", "--json", path, status=int(failed > 0))
        report = json.loads(proc.stdout)
        self.assertEqual(
            [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
            ["bloodjs", 1, passed, failed, 0],
            report,
        )
        if error:
            self.assertTrue(any(error in e for e in report["errors"]), report["errors"])
        return report

    def test_timers_esm_and_cjs_identity_and_callbacks(self):
        self.write("timers_cjs.cjs", """
            const t1 = require("node:timers");
            const t2 = require("timers");
            const tp1 = require("node:timers/promises");
            const tp2 = require("timers/promises");
            module.exports = {
                sameTimers: t1 === t2,
                samePromises: tp1 === tp2,
                nestedPromises: t1.promises === tp1,
                keys: [
                    typeof t1.setTimeout, typeof t1.clearTimeout,
                    typeof t1.setInterval, typeof t1.clearInterval,
                    typeof t1.setImmediate, typeof t1.clearImmediate,
                    typeof tp1.setTimeout, typeof tp1.setImmediate,
                    typeof tp1.scheduler.wait,
                ],
            };
        """)
        self.compare_script("""
            import timers, { setTimeout, clearTimeout, setInterval, clearInterval, setImmediate, clearImmediate, promises } from "node:timers";
            import bareTimers from "timers";
            import * as starTimers from "node:timers";
            import cjs from "./timers_cjs.cjs";
            import { createRequire } from "node:module";
            const req = createRequire(import.meta.url);

            const out = {
                sameDefault: timers === bareTimers,
                sameStar: starTimers.default === timers,
                sameReq: req("node:timers") === timers,
                samePromises: promises === req("timers/promises"),
                cjs,
                events: [],
            };

            const cancelled = setTimeout(() => { out.events.push("BAD"); }, 5);
            out.hasRefBefore = cancelled.hasRef();
            out.unrefChain = cancelled.unref() === cancelled;
            out.hasRefAfterUnref = cancelled.hasRef();
            out.refChain = cancelled.ref() === cancelled;
            out.hasRefAfterRef = cancelled.hasRef();
            out.isNum = typeof cancelled.valueOf === "function" && typeof cancelled.toString === "function";
            clearTimeout(cancelled);

            const cancelledImm = setImmediate(() => { out.events.push("BAD_IMM"); });
            clearImmediate(cancelledImm);

            let ticks = 0;
            const iv = setInterval((tag) => {
                ticks += 1;
                out.events.push(tag + ticks);
                if (ticks === 2) clearInterval(iv);
            }, 5, "iv");

            setImmediate((v) => { out.events.push(v); }, "imm");
            setTimeout((a, b) => {
                out.events.push(a + b);
                setTimeout(() => {
                    console.log(JSON.stringify(out));
                }, 25);
            }, 2, "to", "1");
        """)
        # Legacy active/enroll/unenroll exports are provided for older callers
        # (removed from Node 24).
        legacy = self.write("timers_legacy.mjs", """
            import timers, { active, enroll, unenroll } from "node:timers";
            const item = {};
            enroll(item, 150);
            const enrolled = item._idleTimeout;
            active(item);
            unenroll(item);
            console.log(JSON.stringify([typeof timers.active, typeof timers.enroll, typeof timers.unenroll, enrolled, item._idleTimeout]));
        """)
        self.assertEqual(json.loads(self.cli(ROOT / "bloodjs", legacy).stdout), ["function", "function", "function", 150, -1])

    def test_timers_fake_timers_in_vitest(self):
        self.run_vitest("""
            import { setTimeout, clearTimeout, setInterval, clearInterval } from "node:timers";
            test("fake timers", () => {
                vi.useFakeTimers();
                const events = [];
                const h1 = setTimeout(() => events.push("t10"), 10);
                const h2 = setTimeout(() => events.push("bad"), 15);
                clearTimeout(h2);
                const iv = setInterval(() => {
                    events.push("iv");
                    if (events.filter(x => x === "iv").length === 2) clearInterval(iv);
                }, 10);
                expect(h1.hasRef()).toBe(true);
                expect(h1.unref()).toBe(h1);
                expect(h1.hasRef()).toBe(false);
                vi.advanceTimersByTime(5);
                expect(events).toEqual([]);
                vi.advanceTimersByTime(25);
                expect(events).toEqual(["t10", "iv", "iv"]);
                vi.useRealTimers();
            });
        """)

    def test_timers_promises_values_and_abort_signal(self):
        self.compare_script("""
            import tp, { setTimeout, setImmediate, scheduler } from "node:timers/promises";
            import { setTimeout as cbTimeout } from "node:timers";
            import bareTp from "timers/promises";
            import * as starTp from "node:timers/promises";

            async function main() {
                const out = {
                    same: tp === bareTp && starTp.default === tp,
                    val: await setTimeout(5, "hello"),
                    imm: await setImmediate("world"),
                    wait: await scheduler.wait(5),
                };

                const c1 = new AbortController();
                const r1 = new Error("pre-boom");
                c1.abort(r1);
                try {
                    await setTimeout(50, "x", { signal: c1.signal });
                    out.preAbort = "no-throw";
                } catch (e) {
                    out.preAbort = [e.name, e.code, e.message, e.cause === r1];
                }

                const c2 = new AbortController();
                const r2 = new TypeError("mid-boom");
                cbTimeout(() => c2.abort(r2), 5);
                try {
                    await setTimeout(100, "x", { signal: c2.signal });
                    out.midAbort = "no-throw";
                } catch (e) {
                    out.midAbort = [e.name, e.code, e.message, e.cause === r2];
                }

                const c3 = new AbortController();
                c3.abort();
                try {
                    await scheduler.wait(50, { signal: c3.signal });
                    out.schedAbort = "no-throw";
                } catch (e) {
                    out.schedAbort = [e.name, e.code, e.message, e.cause?.name];
                }

                console.log(JSON.stringify(out));
            }
            main();
        """)

    def test_timers_promises_in_vitest_and_fake_timers(self):
        self.run_vitest("""
            import { setTimeout, setImmediate, scheduler } from "node:timers/promises";
            test("real promises", async () => {
                expect(await setTimeout(5, 42)).toBe(42);
                expect(await setImmediate("ok")).toBe("ok");
                expect(await scheduler.wait(5)).toBe(undefined);
            });
            test("fake promises", async () => {
                vi.useFakeTimers();
                let done = false;
                const p = setTimeout(20, "done").then(v => { done = true; return v; });
                await vi.advanceTimersByTimeAsync(10);
                expect(done).toBe(false);
                await vi.advanceTimersByTimeAsync(15);
                expect(done).toBe(true);
                expect(await p).toBe("done");
                vi.useRealTimers();
            });
            test("abort pre and mid", async () => {
                const c = new AbortController();
                c.abort(new Error("stop"));
                let caught = null;
                try { await setTimeout(10, "x", { signal: c.signal }); } catch (e) { caught = e; }
                expect(caught.name).toBe("AbortError");
                expect(caught.code).toBe("ABORT_ERR");
                expect(caught.cause.message).toBe("stop");
            });
        """, passed=3)

    def test_util_types_esm_star_named_and_dynamic(self):
        self.compare_script("""
            import types, {
                isUint8Array, isArrayBuffer, isTypedArray, isArrayBufferView, isDataView,
                isDate, isRegExp, isMap, isSet, isPromise, isNativeError, isProxy,
                isWeakMap, isWeakSet, isBigInt64Array, isBigUint64Array, isFloat32Array,
                isFloat64Array, isInt8Array, isInt16Array, isInt32Array, isUint16Array,
                isUint32Array, isUint8ClampedArray, isAnyArrayBuffer, isSharedArrayBuffer,
                isAsyncFunction, isGeneratorFunction, isGeneratorObject,
                isModuleNamespaceObject, isBoxedPrimitive, isCryptoKey,
            } from "node:util/types";
            import * as bareStar from "util/types";
            import util from "node:util";

            async function main() {
                const dyn = await import("node:util/types");
                function* genFn() { yield 1; }
                async function asyncFn() {}
                const proxy = new Proxy({}, {});
                const ab = new ArrayBuffer(8);
                const out = {
                    sameDefault: types === util.types && bareStar.default === types && dyn.default === types,
                    ns: isModuleNamespaceObject(bareStar) && isModuleNamespaceObject(dyn),
                    checks: [
                        isUint8Array(new Uint8Array(2)),
                        isUint8Array(new Int8Array(2)),
                        isArrayBuffer(ab),
                        isAnyArrayBuffer(ab),
                        isSharedArrayBuffer(ab),
                        isTypedArray(new Int32Array(2)),
                        isTypedArray(new DataView(ab)),
                        isArrayBufferView(new DataView(ab)),
                        isDataView(new DataView(ab)),
                        isInt8Array(new Int8Array(1)),
                        isUint8ClampedArray(new Uint8ClampedArray(1)),
                        isInt16Array(new Int16Array(1)),
                        isUint16Array(new Uint16Array(1)),
                        isInt32Array(new Int32Array(1)),
                        isUint32Array(new Uint32Array(1)),
                        isFloat32Array(new Float32Array(1)),
                        isFloat64Array(new Float64Array(1)),
                        isBigInt64Array(new BigInt64Array(1)),
                        isBigUint64Array(new BigUint64Array(1)),
                        isDate(new Date(0)),
                        isRegExp(/abc/),
                        isMap(new Map()),
                        isSet(new Set()),
                        isWeakMap(new WeakMap()),
                        isWeakSet(new WeakSet()),
                        isPromise(Promise.resolve(1)),
                        isNativeError(new TypeError("x")),
                        isProxy(proxy),
                        isProxy({}),
                        isAsyncFunction(asyncFn),
                        isGeneratorFunction(genFn),
                        isGeneratorObject(genFn()),
                        isBoxedPrimitive(42),
                        isCryptoKey({}),
                        dyn.isProxy(proxy),
                        dyn.isInt32Array(new Int32Array(1)),
                        bareStar.isFloat64Array(new Float64Array(1)),
                    ],
                };
                console.log(JSON.stringify(out));
            }
            main();
        """)

    def test_net_socket_and_auto_select_and_offline_rejection(self):
        self.write("net_cjs.cjs", """
            const net = require("node:net");
            const bare = require("net");
            module.exports = {
                sameSocket: net.Socket === bare.Socket,
                streamAlias: net.Socket === net.Stream,
                autoSelect: net.getDefaultAutoSelectFamily(),
                autoTimeout: net.getDefaultAutoSelectFamilyAttemptTimeout(),
                ip4: net.isIP("127.0.0.1"),
                ip6: net.isIP("::1"),
                serverType: typeof net.Server,
                createServerType: typeof net.createServer,
                connectType: typeof net.connect,
                createConnType: typeof net.createConnection,
            };
        """)
        self.compare_script("""
            import net, { Socket, Stream, connect, createConnection, getDefaultAutoSelectFamily, setDefaultAutoSelectFamily, getDefaultAutoSelectFamilyAttemptTimeout, setDefaultAutoSelectFamilyAttemptTimeout, isIP } from "node:net";
            import cjs from "./net_cjs.cjs";

            const s = new Socket();
            const sHalf = new Socket({ allowHalfOpen: true });
            const log = [];
            s.on("custom", (v) => log.push("on:" + v));
            s.once("onceEv", (v) => log.push("once:" + v));
            s.emit("custom", 1);
            s.emit("onceEv", 2);
            s.emit("onceEv", 3);
            s.on("close", (hadErr) => log.push("close:" + hadErr));
            const chained = s.setTimeout(1000) === s && s.setNoDelay(true) === s &&
                s.setKeepAlive(true, 100) === s && s.ref() === s && s.unref() === s;
            const wrote = s.write("hi");
            s.end(() => log.push("ended"));
            const wroteAfterEnd = s.destroyed;
            s.destroy();
            const wroteAfterDestroy = s.write("nope");

            const badAuto = (() => {
                try { setDefaultAutoSelectFamily("x"); return false; } catch (e) { return e.name + ":" + e.code; }
            })();
            const badTimeout = (() => {
                try { setDefaultAutoSelectFamilyAttemptTimeout("x"); return false; } catch (e) { return e.name + ":" + e.code; }
            })();
            setDefaultAutoSelectFamily(false);
            setDefaultAutoSelectFamilyAttemptTimeout(5);
            const updated = [getDefaultAutoSelectFamily(), getDefaultAutoSelectFamilyAttemptTimeout()];
            setDefaultAutoSelectFamilyAttemptTimeout(500);
            updated.push(getDefaultAutoSelectFamilyAttemptTimeout());

            console.log(JSON.stringify({
                cjs,
                same: Socket === Stream && net.Socket === Socket && net.connect === connect && net.createConnection === createConnection,
                inst: s instanceof Socket && s instanceof Stream,
                props: [
                    sHalf.allowHalfOpen,
                    sHalf.connecting,
                    sHalf.destroyed,
                    sHalf.writable,
                    sHalf.readable,
                    sHalf.pending,
                    sHalf.readyState,
                    sHalf.remoteAddress ?? null,
                    sHalf.localAddress ?? null,
                    sHalf.bytesRead,
                    sHalf.bytesWritten,
                    sHalf.bufferSize ?? null,
                    Object.keys(sHalf.address()).length,
                ],
                chained,
                wrote,
                wroteAfterEnd,
                wroteAfterDestroy,
                destroyedNow: s.destroyed,
                writableNow: s.writable,
                readableNow: s.readable,
                log,
                badAuto,
                badTimeout,
                updated,
                ip: isIP("192.0.2.1"),
            }));
        """)

        for attempt in [
            'import net from "node:net"; try { net.connect(80, "example.invalid"); } catch (e) {}',
            'import net from "node:net"; try { net.createConnection({ port: 80 }); } catch (e) {}',
            'import { Socket } from "node:net"; const s = new Socket(); try { s.connect(80, "example.invalid"); } catch (e) {}',
        ]:
            script = self.write("offline_net.mjs", attempt)
            proc = self.cli(ROOT / "bloodjs", script, status=1)
            self.assertIn("offline", proc.stderr.lower())

        self.run_vitest("""
            import { Socket } from "node:net";
            test("deferred close and end callback", async () => {
                const s = new Socket();
                const events = [];
                await new Promise((resolve) => {
                    s.on("close", (hadErr) => { events.push("close:" + hadErr); resolve(); });
                    s.end(() => events.push("ended"));
                    s.destroy();
                });
                expect(events).toEqual(["ended", "close:false"]);
            });
        """)

    def test_worker_threads_mark_as_uncloneable_and_worker_blocked(self):
        self.write("wt.cjs", 'module.exports = require("node:worker_threads");')
        self.compare_script("""
            import wt, { markAsUncloneable } from "node:worker_threads";
            import cjs from "./wt.cjs";
            const obj = { a: 1 };
            console.log(JSON.stringify({
                same: wt.markAsUncloneable === markAsUncloneable && cjs.markAsUncloneable === markAsUncloneable,
                prim: markAsUncloneable(42) === undefined,
                nil: markAsUncloneable(null) === undefined,
                obj: markAsUncloneable(obj) === undefined,
                objIntact: obj.a,
            }));
        """)
        denied = self.write("worker_denied.mjs", 'import { Worker } from "node:worker_threads"; try { new Worker("x"); } catch (e) {}')
        proc = self.cli(ROOT / "bloodjs", denied, status=1)
        self.assertIn("unsupported in the offline", proc.stderr)

    def test_dynamic_import_node_modules_and_blocked_modules(self):
        self.compare_script("""
            async function main() {
                const ah = await import("node:async_hooks");
                const tm = await import("node:timers");
                const tp = await import("node:timers/promises");
                const ut = await import("node:util/types");
                const net = await import("node:net");
                const pth = await import("node:path");
                const cr = await import("node:crypto");
                const wt = await import("node:worker_threads");
                const ev = await import("node:events");
                const pr = await import("node:process");

                const als = new ah.AsyncLocalStorage();
                const val = als.run({ id: 7 }, () => als.getStore().id);
                const delayed = await tp.setTimeout(2, "dyn-ok");
                console.log(JSON.stringify({
                    alsVal: val,
                    hasAsyncResource: typeof ah.AsyncResource === "function",
                    timersOk: typeof tm.setTimeout === "function" && tm.promises === tp.default,
                    delayed,
                    utNs: ut.isModuleNamespaceObject(ut),
                    utDate: ut.isDate(new Date(0)),
                    netSocket: typeof net.Socket === "function" && net.isIP("127.0.0.1") === 4,
                    pathJoin: pth.join("a", "b"),
                    cryptoUuid: cr.randomUUID().length,
                    wtUncloneable: typeof wt.markAsUncloneable === "function",
                    evCtor: typeof ev.EventEmitter === "function",
                    procVer: typeof pr.version === "string",
                }));
            }
            main();
        """)

        self.run_vitest("""
            test("dynamic import node:async_hooks in vitest", async () => {
                const { AsyncLocalStorage } = await import("node:async_hooks");
                const store = new AsyncLocalStorage();
                expect(store.run(99, () => store.getStore())).toBe(99);
                const tp = await import("node:timers/promises");
                expect(await tp.setTimeout(2, "v")).toBe("v");
            });
        """)

        for blocked_src, expected in [
            ('test("cluster", async () => { await import("node:cluster"); });', "Dynamic import requires a static import"),
            ('test("cp", async () => { const cp = await import("node:child_process"); cp.fork("hi", [], {execArgv: ["--require", "x"]}); });', "unsupported in BloodJS"),
        ]:
            self.run_vitest(blocked_src, passed=0, failed=1, error=expected)

        for blocked_src, expected in [
            ('require("child_process").execSync("exit 3");', "command failed: exit 3"),
            ('require("node:child_process").fork("hi", [], {execArgv: ["--require", "x"]});', "unsupported in bloodjs"),
            ('require("cluster");', "unsupported"),
        ]:
            script = self.write("blocked.cjs", blocked_src)
            proc = self.cli(ROOT / "bloodjs", script, status=1)
            self.assertIn(expected.lower(), proc.stderr.lower(), f"src={blocked_src}\nstderr={proc.stderr}")


if __name__ == "__main__":
    unittest.main()
