"""Global TransformStream in standalone BloodJS, with isolated Node controls."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")
VITEST = 'import {test, expect} from "vitest";\n'


class TransformStream(unittest.TestCase):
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

    def compare(self, source):
        path = self.write("web.test.mjs", """
            import {test} from "node:test";
            import assert from "node:assert/strict";
            test("transform", async () => {
        """ + source + "});")
        self.check(path, passed=1)
        if NODE:
            self.cli(NODE, path)

    def test_node_module_shares_the_global_constructor(self):
        path = self.write("web.test.mjs", """
            import {test} from "node:test";
            import assert from "node:assert/strict";
            import web, {TransformStream as Pipe} from "node:stream/web";
            import bare from "stream/web";
            test("constructor identity and actual transfer", async () => {
                assert.equal(bare, web);
                assert.equal(Pipe, TransformStream);
                assert.equal(web.TransformStream, Pipe);
                const stream = new Pipe();
                const reader = stream.readable.getReader(), writer = stream.writable.getWriter();
                const read = reader.read();
                await writer.write(42);
                assert.equal((await read).value, 42);
                await writer.close();
                assert.equal((await reader.read()).done, true);
            });
        """)
        self.check(path, passed=1)
        if NODE:
            self.cli(NODE, path)

    def test_subclasses_preserve_identity_and_stream_state(self):
        self.compare("""
            class Scale extends TransformStream {
                ready = !this.readable.locked;
                constructor(scale) {
                    super({transform(x, c) { c.enqueue(x * scale); }});
                }
                reader() { return this.readable.getReader(); }
            }
            class Derived extends Scale {}
            const s = new Derived(3);
            assert.equal(s instanceof Scale, true);
            assert.equal(s instanceof Derived, true);
            assert.equal(s instanceof TransformStream, true);
            assert.equal(s.constructor, Derived);
            assert.equal(s.ready, true);
            const r = s.reader();
            const w = s.writable.getWriter();
            const read = r.read();
            await w.write(7);
            assert.equal((await read).value, 21);
            await w.close();
            assert.equal((await r.read()).done, true);
        """)

    def test_global_identity_and_locks(self):
        self.compare("""
            assert.equal(typeof TransformStream, "function");
            assert.equal(globalThis.TransformStream, TransformStream);
            assert.equal("TransformStream" in globalThis, true);
            assert.throws(() => TransformStream());
            const s = new TransformStream();
            assert.equal(s instanceof TransformStream, true);
            assert.equal(s.constructor, TransformStream);
            assert.equal(s.readable.locked, false);
            const r = s.readable.getReader();
            const w = s.writable.getWriter();
            assert.equal(s.readable.locked, true);
            assert.equal(s.writable.locked, true);
            assert.throws(() => s.readable.getReader());
            assert.throws(() => s.writable.getWriter());
            const obj = {key:42};
            const read = r.read();
            assert.equal(read instanceof Promise, true);
            await w.write(obj);
            assert.equal((await read).value, obj);
            r.releaseLock();
            w.releaseLock();
            assert.equal(s.readable.locked, false);
            assert.equal(s.writable.locked, false);
            const next = s.readable.getReader();
            await s.writable.close();
            await next.closed;
            assert.deepEqual(await next.read(), {done:true, value:undefined});
        """)

    def test_backpressure_and_ready(self):
        self.compare("""
            const s = new TransformStream();
            const r = s.readable.getReader();
            const w = s.writable.getWriter();
            const ready = w.ready;
            await ready;
            let resolved = false;
            const write = w.write("one").then(() => { resolved = true; });
            assert.equal(w.desiredSize, 0);
            assert.notEqual(w.ready, ready);
            await Promise.resolve();
            await Promise.resolve();
            assert.equal(resolved, false);
            assert.deepEqual(await r.read(), {done:false, value:"one"});
            await write;
            await w.ready;
            assert.equal(w.desiredSize, 1);
            assert.equal(resolved, true);
            await w.close();
            await r.closed;
            await w.closed;
            assert.equal(w.desiredSize, 0);
        """)

    def test_fifo_start_transform_and_flush(self):
        self.compare("""
            const log = [];
            const transformer = {
                start(c) { log.push(c.desiredSize); c.enqueue("start"); log.push(c.desiredSize); },
                async transform(x, c) {
                    assert.equal(this, transformer);
                    log.push("start"+x);
                    await Promise.resolve();
                    c.enqueue("a"+x);
                    c.enqueue("b"+x);
                    log.push("end"+x);
                },
                async flush(c) { await Promise.resolve(); log.push("flush"); c.enqueue("last"); }
            };
            const s = new TransformStream(transformer);
            const w = s.writable.getWriter();
            const r = s.readable.getReader();
            const a = w.write("1");
            const b = w.write("2");
            assert.equal(w.desiredSize, -1);
            const close = w.close();
            const result = [];
            for (let i=0; i<6; i++) result.push((await r.read()).value);
            await close;
            await a;
            await b;
            await r.closed;
            await w.closed;
            assert.deepEqual(result, ["start","a1","b1","a2","b2","last"]);
            assert.deepEqual(log, [0,-1,"start1","end1","start2","end2","flush"]);
            assert.equal((await r.read()).done, true);
        """)

    def test_buffering_strategy_and_filtered_output(self):
        self.compare("""
            const s = new TransformStream({
                transform(n, c) { if (n > 0) c.enqueue(n*2); },
                flush(c) { c.enqueue(99); }
            }, {highWaterMark:3}, {highWaterMark:2});
            const w = s.writable.getWriter();
            const r = s.readable.getReader();
            assert.equal(w.desiredSize, 3);
            await w.write(0);
            await w.write(1);
            await w.write(2);
            await w.close();
            assert.equal((await r.read()).value, 2);
            assert.equal((await r.read()).value, 4);
            assert.equal((await r.read()).value, 99);
            await r.closed;
            assert.equal((await r.read()).done, true);
        """)

    def test_script_jobs_without_test_framework(self):
        path = self.write("script.mjs", """
            const s = new TransformStream({
                async transform(x, c) { await Promise.resolve(); c.enqueue(x+1); },
                flush(c) { c.enqueue(10); }
            });
            const w = s.writable.getWriter();
            const r = s.readable.getReader();
            const log = [];
            w.write(1).then(() => log.push("write"));
            r.read().then(x => log.push(x));
            r.read().then(x => log.push(x));
            w.close().then(() => log.push("closed"));
            r.read().then(x => log.push(x));
            w.closed.then(() => console.log(JSON.stringify(log)));
        """)
        actual = json.loads(self.cli(BIN, path))
        self.assertEqual(actual, [{"value": 2, "done": False}, "write",
                                  {"value": 10, "done": False}, {"done": True}, "closed"])
        if NODE:
            self.assertEqual(actual, json.loads(self.cli(NODE, path)))

    def test_then_adopts_the_next_stream_operation(self):
        self.compare("""
            const s = new TransformStream();
            const r = s.readable.getReader();
            const w = s.writable.getWriter();
            const chunk = {payload: 42};
            const written = w.write(chunk);
            const end = r.read().then(result => {
                assert.equal(result.value, chunk);
                return w.close();
            }).then(() => r.read());
            assert.equal((await end).done, true);
            await written;
        """)

    def test_rejection_identity_and_queued_operations(self):
        path = self.write("rejection.test.ts", VITEST + """
            test("async throw", async () => {
                const cause = new Error("broken");
                const s = new TransformStream({
                    async transform(x, c) { await Promise.resolve(); throw cause; }
                });
                const w = s.writable.getWriter();
                const r = s.readable.getReader();
                const read = r.read();
                const a = w.write(1);
                const b = w.write(2);
                const close = w.close();
                await expect(a).rejects.toBe(cause);
                await expect(b).rejects.toBe(cause);
                await expect(close).rejects.toBe(cause);
                await expect(read).rejects.toBe(cause);
                await expect(r.closed).rejects.toBe(cause);
                await expect(w.closed).rejects.toBe(cause);
                await expect(w.ready).rejects.toBe(cause);
                await expect(r.read()).rejects.toBe(cause);
                await expect(w.write(3)).rejects.toBe(cause);
            });
            test("controller.error", async () => {
                const s = new TransformStream({transform(x, c) { c.error(x); }});
                const w = s.writable.getWriter();
                const r = s.readable.getReader();
                const read = r.read();
                const obj = {reason: "stop"};
                await w.write(obj);
                await expect(read).rejects.toBe(obj);
                await expect(w.close()).rejects.toBe(obj);
                expect(w.desiredSize).toBe(null);
            });
            test("flush rejection", async () => {
                const error = new Error("bad flush");
                const s = new TransformStream({flush() { return Promise.reject(error); }});
                const read = s.readable.getReader().read();
                await expect(s.writable.getWriter().close()).rejects.toBe(error);
                await expect(read).rejects.toBe(error);
            });
            test("start rejection", async () => {
                const s = new TransformStream({start() { return Promise.reject("oops"); }});
                const w = s.writable.getWriter();
                await expect(w.write(1)).rejects.toBe("oops");
                await expect(s.readable.getReader().read()).rejects.toBe("oops");
            });
        """)
        self.check(path, passed=4)

    def test_cancel_abort_and_release(self):
        path = self.write("cancel.test.ts", VITEST + """
            test("cancel", async () => {
                const s = new TransformStream();
                const w = s.writable.getWriter();
                const write = w.write(2);
                await s.readable.cancel("cancelled");
                await expect(write).rejects.toBe("cancelled");
                await expect(w.closed).rejects.toBe("cancelled");
            });
            test("abort", async () => {
                const s = new TransformStream();
                const r = s.readable.getReader();
                const read = r.read();
                await s.writable.abort("aborted");
                await expect(read).rejects.toBe("aborted");
                await expect(r.closed).rejects.toBe("aborted");
            });
            test("release", async () => {
                const s = new TransformStream();
                const r = s.readable.getReader();
                const read = r.read();
                r.releaseLock();
                await expect(read).rejects.toThrow();
                await expect(r.read()).rejects.toThrow();
                const w = s.writable.getWriter();
                await expect(s.writable.close()).rejects.toThrow();
                await w.close();
                await expect(w.write(1)).rejects.toThrow();
                await expect(w.close()).rejects.toThrow();
            });
            test("terminate", async () => {
                const s = new TransformStream({ transform(x, c) { c.terminate(); } });
                const r = s.readable.getReader();
                const w = s.writable.getWriter();
                const read = r.read();
                await w.write("end");
                expect((await read).done).toBe(true);
                await expect(w.closed).rejects.toThrow();
            });
        """)
        self.check(path, passed=4)

    def test_abort_and_cancel_reaction_order(self):
        for action, expected in [
            ("w.abort", ["write", "reader", "abort", "writer"]),
            ("r.cancel", ["reader", "cancel", "write", "writer"]),
        ]:
            with self.subTest(action=action):
                path = self.write("stop.mjs", """
                    const log = [];
                    const s = new TransformStream();
                    const r = s.readable.getReader();
                    const w = s.writable.getWriter();
                    r.closed.then(() => log.push("reader"), () => log.push("reader"));
                    w.closed.catch(() => log.push("writer"));
                    w.write("queued").catch(() => log.push("write"));
                    ACTION("stop").then(() => log.push("METHOD"));
                    w.closed.catch(() => console.log(JSON.stringify(log)));
                """.replace("ACTION", action).replace("METHOD", action.split(".")[1]))
                actual = json.loads(self.cli(BIN, path))
                self.assertEqual(actual, expected)
                if NODE:
                    self.assertEqual(actual, json.loads(self.cli(NODE, path)))

    def test_active_write_and_queued_write_can_have_different_errors(self):
        self.compare("""
            const s = new TransformStream({
                async transform(x, c) {
                    c.error("stream");
                    await Promise.resolve();
                    throw "callback";
                }
            });
            const w = s.writable.getWriter();
            const r = s.readable.getReader();
            const first = w.write("one").catch(e => e);
            const next = w.write("two").catch(e => e);
            const read = r.read().catch(e => e);
            assert.equal(await first, "callback");
            assert.equal(await next, "stream");
            assert.equal(await read, "stream");
            assert.equal(await w.closed.catch(e => e), "stream");
        """)

    def test_synchronous_constructor_failures_and_late_enqueue(self):
        self.compare("""
            assert.throws(() => new TransformStream(null));
            assert.throws(() => new TransformStream({transform: 1}));
            assert.throws(() => new TransformStream({}, {highWaterMark: -1}));
            assert.throws(() => new TransformStream({start() { throw new Error("start"); }}));
            let controller;
            const s = new TransformStream({start(c) { controller = c; }});
            await s.writable.close();
            assert.throws(() => controller.enqueue("too late"));
            assert.equal((await s.readable.getReader().read()).done, true);
        """)

    def test_shared_module_locks_and_parallel_file_isolation(self):
        files = [self.write(f"stream{i}.test.ts", VITEST + """
            const s = new TransformStream({transform(n, c) { c.enqueue(n * FACTOR); }});
            const w = s.writable.getWriter();
            const r = s.readable.getReader();
            test("write", async () => {
                const read = r.read();
                await w.write(5);
                expect((await read).value).toBe(5 * FACTOR);
            });
            test("close", async () => {
                await w.close();
                await w.closed;
                await r.closed;
                expect((await r.read()).done).toBe(true);
            });
        """.replace("FACTOR", str(i+2))) for i in range(2)]
        for serial in [False, True]:
            self.check(*files, passed=4, serial=serial)

    def test_failures_and_repair(self):
        source = VITEST + """
            test("wrong value", async () => {
                const s = new TransformStream({transform(n, c) { c.enqueue(n * 2); }});
                const read = s.readable.getReader().read();
                await s.writable.getWriter().write(3);
                expect((await read).value).toBe(7);
            });
            test("flush", async () => {
                const s = new TransformStream({flush() { throw new Error("flush failed"); }});
                await s.writable.close();
            });
            test("uncaught", () => {
                const s = new TransformStream({flush() { throw new Error("detached"); }});
                s.writable.close();
            });
        """
        path = self.write("fault.test.ts", source)
        self.check(path, passed=0, errors=["expected 6", "flush failed", "detached"])
        self.write(path.name, source.replace("7", "6").replace('throw new Error("flush failed");', '')
                   .replace('throw new Error("detached");', ''))
        self.check(path, passed=3)

    def test_recursive_start_and_bounded_request_queues(self):
        path = self.write("bounded.test.ts", VITEST + """
            test("start", () => {
                function again() { new TransformStream({start:again}); }
                again();
            });
            test("getter", () => {
                function again() { new TransformStream({get start() { again(); }}); }
                again();
            });
            test("read limit", () => {
                const r = new TransformStream().readable.getReader();
                for (let i=0; i<4097; i++) r.read();
            });
            test("write limit", () => {
                const w = new TransformStream().writable.getWriter();
                for (let i=0; i<4097; i++) w.write(i);
            });
        """)
        self.check(path, passed=0, errors=["Too many pending timers", "recursion limit",
                                          "pending read limit", "queue limit"])

    def test_no_fake_progress_or_swallowed_capability_errors(self):
        path = self.write("limits.test.ts", VITEST + """
            test("no reader", async () => {
                const s = new TransformStream();
                await s.writable.getWriter().write(1);
            });
            test("unknown strategy", () => {
                try { new TransformStream({}, {}, {size() { return 1; }}); } catch (e) {}
            });
            test("limit", () => {
                try {
                    new TransformStream({start(c) { for (let i=0; i<4097; i++) c.enqueue(i); }});
                } catch (e) {}
            });
            test("unsupported host", async () => {
                const s = new TransformStream({transform(x, c) { unavailableHost(); }});
                s.readable.getReader().read();
                try { await s.writable.getWriter().write(3); } catch (e) {}
            });
        """)
        self.check(path, passed=0, errors=["did not settle", "queuing strategy", "queue limit", "unavailableHost"])
