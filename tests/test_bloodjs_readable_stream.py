"""Standalone default ReadableStream behavior, with Node as the oracle."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
IMPORTS = """
import test from "node:test";
import assert from "node:assert/strict";
"""


class ReadableStream(unittest.TestCase):
    def test_subclass_preserves_methods_and_reader_state(self):
        self.suite("""
            import {ReadableStream as Base} from 'node:stream/web';
            class Source extends Base {
                initial = this.locked;
                constructor(value) {
                    super({start(c) { c.enqueue(value); c.close(); }});
                }
                open() { return super.getReader(); }
            }
            class Child extends Source {}
            test("subclass", async () => {
                const stream = new Child(23);
                assert.equal(stream instanceof Child, true);
                assert.equal(stream instanceof Base, true);
                assert.equal(stream.constructor, Child);
                assert.equal(stream.initial, false);
                const reader = stream.open();
                assert.equal(stream.locked, true);
                assert.equal((await reader.read()).value, 23);
                assert.equal((await reader.read()).done, true);
                reader.releaseLock();
                assert.equal(stream.locked, false);
            });
        """)

    def execute(self, tool, source, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "stream.test.mjs"
            path.write_text(source)
            result = subprocess.run(
                [tool, *flags, path.name], cwd=tmp, text=True, capture_output=True, timeout=15,
                env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1"},
            )
            self.assertEqual(result.returncode, status, result)
            return result.stdout

    def compare(self, code):
        expected = self.execute(NODE, code)
        self.assertTrue(expected)
        self.assertEqual(self.execute(ROOT / "bloodjs", code), expected)

    def suite(self, code, error="", node=True):
        failed = int(bool(error))
        code = IMPORTS + code
        if node:
            output = self.execute(NODE, code, "--test", status=failed)
            if error:
                self.assertIn(error, output)
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, error=error):
                report = json.loads(self.execute(ROOT / binary, code, mode, "--json", status=failed))
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 1 - failed, failed, 0], report)
                if error:
                    self.assertIn(error, report["errors"][0])

    def test_microtasks_and_pull_serialization(self):
        self.compare("""
            import {ReadableStream as Stream} from "node:stream/web";
            import {ReadableStream as Other} from "stream/web";
            console.log(Stream === Other, Stream === globalThis.ReadableStream);
            let active = 0, count = 0, controller;
            const source = {
                async start(c) {
                    controller = c;
                    console.log("start", this === source, c.desiredSize);
                    await Promise.resolve();
                    console.log("started");
                },
                async pull(c) {
                    active++;
                    console.log("pull", this === source, c === controller, active, c.desiredSize);
                    await Promise.resolve();
                    c.enqueue(++count);
                    if (count === 2) c.close();
                    active--;
                }
            };
            const s = new Stream(source);
            const r = s.getReader();
            r.closed.then(() => console.log("closed", controller.desiredSize));
            for (let i=0; i<3; i++) r.read().then(x => console.log(x.done, x.value));
            Promise.resolve().then(() => console.log("tick"));
            console.log("sync", s instanceof Other, s.locked, r.closed === r.closed);
        """)

    def test_refill_and_cancellation_order(self):
        self.compare("""
            let count = 0;
            const source = {
                pull(c) { console.log("pull", c.desiredSize); c.enqueue(++count); },
                cancel(why) { console.log("stop", why, this === source); return 42; }
            };
            const s = new ReadableStream(source, {highWaterMark:2});
            const r = s.getReader();
            Promise.resolve().then(() => console.log("one")).then(() => r.read()).then(x => {
                console.log("read", x.value);
                r.closed.then(() => console.log("closed"));
                r.cancel("why").then(v => console.log("cancelled", v));
                Promise.resolve().then(() => console.log("tick"));
            });
        """)

    def test_start_throw_pull_failure_and_controller_error(self):
        self.compare("""
            const err = new Error("producer");
            try { new ReadableStream({ start() { throw err; } }); }
            catch (e) { console.log("sync", e === err); }
            for (const source of [
                { start() { return Promise.reject(err); } },
                { pull() { throw err; } },
                { async pull(c) { await Promise.resolve(); throw err; } },
                { start(c) { c.enqueue("discard"); c.error(err); console.log(c.desiredSize); } }
            ]) {
                const r = new ReadableStream(source).getReader();
                r.closed.catch(e => console.log("closed", e === err));
                r.read().catch(e => console.log("read", e === err));
                r.read().catch(e => console.log("second", e === err));
            }
        """)

    def test_cancel_pending_and_source_rejection(self):
        self.suite("""
            test("cancel", async () => {
                const why = {reason:"stop"};
                const failure = new Error("cannot dispose");
                let seen, count = 0;
                const src = { async cancel(reason) {
                    seen = this === src && reason === why;
                    count++;
                    await Promise.resolve();
                    throw failure;
                }};
                const s = new ReadableStream(src);
                const r = s.getReader();
                const pending = r.read();
                const result = r.cancel(why);
                assert.equal(seen, true);
                assert.deepEqual(await pending, {done:true, value:undefined});
                await r.closed;
                let caught;
                try { await result; } catch (e) { caught = e; }
                assert.equal(caught, failure);
                assert.equal(await r.cancel("again"), undefined);
                assert.equal(count, 1);
                assert.equal(s.locked, true);
                r.releaseLock();
                assert.equal(s.locked, false);
            });
        """)

    def test_release_pending_reacquire_and_receiver_checks(self):
        self.suite("""
            test("lock", async () => {
                let controller;
                const s = new ReadableStream({start(c) { controller = c; }});
                const a = s.getReader();
                assert.equal(a.constructor.name, "ReadableStreamDefaultReader");
                assert.equal(controller.constructor.name, "ReadableStreamDefaultController");
                assert.throws(() => { s.locked = false; });
                assert.throws(() => { a.closed = false; });
                assert.throws(() => { controller.desiredSize = 99; });
                const closed = a.closed;
                const pending = a.read();
                assert.throws(() => s.getReader());
                const get = s.getReader;
                assert.throws(() => get());
                const detached = a.read;
                const wrong = detached();
                const locked = s.cancel("forbidden");
                a.releaseLock();
                a.releaseLock();
                assert.equal(a.closed, closed);
                const b = s.getReader();
                let errors = 0;
                for (const rejected of [wrong, locked, closed, pending, a.read(), a.cancel()]) {
                    try { await rejected; } catch (e) { if (e.name === "TypeError") errors++; }
                }
                assert.equal(errors, 6);
                const chunk = {bytes: new Uint8Array([42])};
                controller.enqueue(chunk);
                controller.close();
                assert.throws(() => controller.enqueue("late"));
                const packet = await b.read();
                assert.equal(packet.value, chunk);
                assert.equal(packet.done, false);
                const done = b.closed;
                await done;
                b.releaseLock();
                assert.equal(done === b.closed, false);
                assert.equal(s.locked, false);
            });
        """)

    def test_backpressure_and_module_scope_reader(self):
        self.suite("""
            import {ReadableStream as RS} from "stream/web";
            let pulls = 0;
            const stream = new RS({pull(c) {
                c.enqueue(++pulls);
                if (pulls === 2) c.close();
            }}, {highWaterMark:0});
            const reader = stream.getReader();
            test("demand", async () => {
                assert.equal(pulls, 0);
                assert.equal((await reader.read()).value, 1);
                await Promise.resolve();
                assert.equal(pulls, 1);
                assert.equal((await reader.read()).value, 2);
                await reader.closed;
                assert.equal((await reader.read()).done, true);
            });
        """)

    def test_queued_fault_and_repair(self):
        for chunk in ("ok", "bad", "ok"):
            self.suite("""
                test("frames", async () => {
                    let controller;
                    const s = new ReadableStream({start(c) {
                        controller = c;
                        c.enqueue("header");
                        c.enqueue("CHUNK");
                        c.close();
                    }});
                    assert.equal(controller.desiredSize, -1);
                    const r = s.getReader();
                    assert.equal((await r.read()).value, "header");
                    assert.equal((await r.read()).value, "ok", "wrong frame");
                    assert.equal((await r.read()).done, true);
                    await r.closed;
                });
            """.replace("CHUNK", chunk), "wrong frame" if chunk == "bad" else "")

    def test_unsupported_and_bounds_are_fatal(self):
        for body, message in [
            ('new ReadableStream({type:"bytes"})', "BYOB"),
            ('new ReadableStream().getReader({mode:"byob"})', "BYOB"),
            ('new Response(new ReadableStream()).clone()', "Cloning a streaming Response body is unsupported"),
            ('new ReadableStream({}, {size() {return 1}})', "custom size"),
            ('new ReadableStream({}, {highWaterMark:4097})', "highWaterMark limit"),
            ('new ReadableStream({start(c){for(let i=0;i<4097;i++)c.enqueue(i)}})', "queue limit"),
            ('const r=new ReadableStream().getReader(); for(let i=0;i<4097;i++)r.read()', "pending read limit"),
        ]:
            self.suite('test("fatal", () => { try { ' + body + '; } catch (e) {} });', message, node=False)


if __name__ == "__main__":
    unittest.main()
