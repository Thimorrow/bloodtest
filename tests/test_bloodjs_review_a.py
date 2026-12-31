"""Node APIs, streams, files, processes, threads, addons and WebAssembly:
regressions found in review. A local Node answers the same scripts."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))
BLOODTEST = os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest"))
NODE = shutil.which("node")
BUN = shutil.which("bun")
CC = shutil.which("cc")
LINK = ["-bundle", "-undefined", "dynamic_lookup"] if sys.platform == "darwin" else ["-shared", "-fPIC", "-pthread"]
HEADER = 'import assert from "node:assert/strict";\n'


class Runner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def run_in(self, folder, *args, **extra):
        env = {"HOME": str(folder), "PATH": "/usr/bin:/bin", "TMPDIR": str(folder), "BLOODTEST_NO_CACHE": "1", **extra}
        return subprocess.run(args, cwd=folder, env=env, capture_output=True, text=True, timeout=60)

    # Each program starts in an empty folder of its own.
    def script(self, source, stdout="ok\n", stderr="", status=0, test=False, node=True, seconds=60):
        for tool in [NODE, BLOODJS] if node and NODE else [BLOODJS]:
            with self.subTest(tool=Path(tool).name):
                folder = Path(tempfile.mkdtemp(dir=self.root))
                file = folder / ("case.test.mjs" if test else "case.mjs")
                file.write_text(HEADER + source, encoding="utf-8")
                started = time.monotonic()
                proc = self.run_in(folder, tool, *(["--test"] if test else []), file)
                self.assertLess(time.monotonic() - started, seconds)
                self.assertEqual(proc.returncode, status, proc)
                if status:
                    self.assertIn(stderr, proc.stderr)
                elif not test:
                    self.assertEqual(proc.stdout, stdout, proc)


class Threads(Runner):
    """Ports, workers, shared memory and structured clones."""

    def test_failed_transfer_keeps_the_port(self):
        self.script('''
            import { MessageChannel, receiveMessageOnPort } from "node:worker_threads";
            const { port1, port2 } = new MessageChannel(), memory = new WebAssembly.Memory({ initial: 1 });
            assert.throws(() => structuredClone(null, { transfer: [port1, memory.buffer] }));
            port1.postMessage("kept");
            assert.deepEqual(receiveMessageOnPort(port2), { message: "kept" });
            console.log("ok");
        ''')

    def test_transferred_graph_is_read_once(self):
        self.script('''
            import { MessageChannel, receiveMessageOnPort } from "node:worker_threads";
            const { port1, port2 } = new MessageChannel();
            let reads = 0;
            const copy = structuredClone({ port: port1, get value() { return ++reads === 1 ? 1 : () => {}; } }, { transfer: [port1] });
            assert.deepEqual([reads, copy.value], [1, 1]);
            copy.port.postMessage("moved");
            assert.deepEqual(receiveMessageOnPort(port2), { message: "moved" });
            const other = new MessageChannel();
            assert.throws(() => structuredClone({ port: other.port1, bad() {} }, { transfer: [other.port1] }), { name: "DataCloneError" });
            other.port1.postMessage("kept"); assert.deepEqual(receiveMessageOnPort(other.port2), { message: "kept" });
            console.log("ok");
        ''')

    def test_getter_changes_the_cloned_collection(self):
        self.script('''
            const map = new Map();
            map.set("key", { get value() { map.clear(); return 1; } }); map.set("next", 2);
            assert.deepEqual([...structuredClone(map)], [["key", { value: 1 }], ["next", 2]]);
            const set = new Set(); set.add({ get value() { set.clear(); return 1; } }); set.add(3);
            assert.deepEqual([...structuredClone(set)], [{ value: 1 }, 3]);
            const list = [{ get value() { list.length = 1; return 1; } }, 4];
            assert.deepEqual(structuredClone(list).length, 2);
            console.log("ok");
        ''')

    def test_inherited_error_cause_is_not_cloned(self):
        self.script('''
            const error = new Error("x"); Object.setPrototypeOf(error, Object.assign(Object.create(Error.prototype), { cause: () => {} }));
            assert.equal(Object.hasOwn(structuredClone(error), "cause"), false);
            assert.equal(structuredClone(new Error("x", { cause: 3 })).cause, 3);
            assert.equal(Object.hasOwn(structuredClone(new Error("x", { cause: undefined })), "cause"), true);
            console.log("ok");
        ''')

    def test_boxed_primitives_keep_their_identity(self):
        self.script('''
            const b = new Number(1), c = structuredClone([b, b, new String("q")]);
            assert.equal(c[0], c[1]); assert.equal(c[0].valueOf(), 1); assert.equal(c[2].length, 1);
            console.log("ok");
        ''')

    def test_handler_replaced_during_dispatch(self):
        self.script('''
            import { MessageChannel } from "node:worker_threads";
            for (const next of ["new", null]) {
              const { port1, port2 } = new MessageChannel(), log = [];
              port2.on("message", () => { log.push("on"); port2.onmessage = next && (() => log.push(next)); });
              port2.onmessage = () => log.push("old");
              port1.postMessage(1); await new Promise(done => setTimeout(done, 20));
              assert.deepEqual(log, next ? ["on", "new"] : ["on"]); port1.close();
            }
            console.log("ok");
        ''')
        self.script('''
            import { Worker } from "node:worker_threads";
            for (const next of ["'new'", "null"]) {
              const worker = new Worker(`const { parentPort } = require("node:worker_threads"), log = [];
                parentPort.on("message", () => { log.push("on"); const next = ${next}; parentPort.onmessage = next && (() => log.push(next)); });
                parentPort.onmessage = () => log.push("old");
                setTimeout(() => { parentPort.postMessage(log); parentPort.close(); }, 300);`, { eval: true });
              worker.postMessage(1);
              const got = await new Promise((done, fail) => worker.on("message", done).on("error", fail));
              assert.deepEqual(got, next === "null" ? ["on"] : ["on", "new"]);
            }
            console.log("ok");
        ''')

    def test_worker_event_target(self):
        self.script('''
            import { Worker } from "node:worker_threads";
            const worker = new Worker(`const { parentPort } = require("node:worker_threads");
              parentPort.onmessage = event => { event.target.postMessage([event.target === parentPort, event.currentTarget === parentPort, event.data]); parentPort.close(); };`, { eval: true });
            worker.postMessage(3);
            assert.deepEqual(await new Promise((done, fail) => worker.on("message", done).on("error", fail)), [true, true, 3]);
            console.log("ok");
        ''')

    def test_closed_port_sends_nothing(self):
        self.script('''
            import { Worker } from "node:worker_threads";
            const worker = new Worker(`const { parentPort } = require("node:worker_threads"); parentPort.postMessage("early"); parentPort.close(); parentPort.postMessage("late");`, { eval: true });
            const got = []; worker.on("message", m => got.push(m)); await new Promise(done => worker.on("exit", done));
            assert.deepEqual(got, ["early"]);
            console.log("ok");
        ''')

    def test_broadcast_channel_prototype(self):
        self.script('''
            assert.equal(typeof BroadcastChannel.prototype.postMessage, "function");
            const real = BroadcastChannel.prototype.postMessage, calls = [];
            BroadcastChannel.prototype.postMessage = function (m) { calls.push(m); };
            const c = new BroadcastChannel("x"); c.postMessage(1); c.close();
            BroadcastChannel.prototype.postMessage = real;
            assert.deepEqual(calls, [1]); assert.equal(Object.getPrototypeOf(c), BroadcastChannel.prototype); assert.ok(c instanceof BroadcastChannel);
            console.log("ok");
        ''')

    def test_shared_change_behind_a_local_one(self):
        self.script('''
            import { Worker } from "node:worker_threads"; import { existsSync } from "node:fs";
            // The one change of y takes a place in the list of the last 512 changes.
            const nap = new Int32Array(new SharedArrayBuffer(4));
            for (const count of [510, 511, 512]) {
              const [flag, x, y, z] = [1, 1, 1, 1].map(() => new Int32Array(new SharedArrayBuffer(8)));
              const worker = new Worker(`const { workerData: [flag, x, z, count], parentPort } = require("node:worker_threads");
                parentPort.postMessage("up"); Atomics.wait(flag, 0, 0);
                x[0] = 7; Atomics.load(x, 0);
                for (let i = 0; i < count; i++) Atomics.store(z, 0, i + 1);
                require("node:fs").writeFileSync("done" + count, ""); setTimeout(() => {}, 200);`, { eval: true, workerData: [flag, x, z, count] });
              await new Promise(done => worker.once("message", done));
              worker.postMessage(y);
              Atomics.store(flag, 0, 1); Atomics.notify(flag, 0);
              y[0] = 5;
              for (let i = 0; i < 400 && !existsSync("done" + count); i++) Atomics.wait(nap, 0, 0, 25);
              Atomics.load(y, 0);
              assert.equal(Atomics.load(x, 0), 7, String(count));
              await worker.terminate();
            }
            console.log("ok");
        ''')

    def test_serialized_date_and_box_ignore_overrides(self):
        self.script('''
            import v8 from "node:v8";
            const d = new Date(5); d.getTime = () => 17; assert.equal(v8.deserialize(v8.serialize(d)).getTime(), 5);
            const n = new Number(5); n.valueOf = () => 17; assert.equal(v8.deserialize(v8.serialize(n)).valueOf(), 5);
            console.log("ok");
        ''')

    def test_cloned_map_keeps_its_values(self):
        self.script('''
            const map = new Map([["first", 1], [Object.defineProperty({}, "0", { get() { return "wrong"; }, enumerable: true }), 2]]);
            assert.deepEqual([...structuredClone(map)], [["first", 1], [{ 0: "wrong" }, 2]]);
            console.log("ok");
        ''')

    def test_error_copies_only_its_own_data(self):
        self.script('''
            import v8 from "node:v8"; import { MessageChannel, receiveMessageOnPort } from "node:worker_threads";
            const send = value => { const { port1, port2 } = new MessageChannel(); port1.postMessage(value); const { message } = receiveMessageOnPort(port2); port1.close(); return message; };
            for (const copy of [structuredClone, value => v8.deserialize(v8.serialize(value)), send]) {
              for (const name of ["cause", "message"]) {
                const plain = new Error("x"); plain.stack;
                const error = Object.defineProperty(plain, name, { get() { throw new Error("read"); } });
                assert.equal(Object.hasOwn(copy(error), name), false, name);
              }
              const empty = copy(Object.defineProperty(new Error("x"), "cause", { value: undefined }));
              assert.ok(Object.hasOwn(empty, "cause")); assert.equal(empty.cause, undefined);
            }
            console.log("ok");
        ''')

    def test_serialized_map_without_a_value(self):
        self.script('''
            import v8 from "node:v8";
            const read = bytes => v8.deserialize(Buffer.from(bytes));
            assert.deepEqual(read([255, 15, 59, 73, 2, 73, 4, 58, 2]), new Map([[1, 2]]));
            assert.throws(() => read([255, 15, 59, 73, 2, 58, 1]), Error);
            console.log("ok");
        ''')

    def test_serialized_proxy(self):
        self.script('''
            import v8 from "node:v8";
            for (const target of [[7], new Uint8Array(3), new Date(5), {}]) {
              assert.throws(() => v8.serialize(new Proxy(target, {})), /could not be cloned/); assert.throws(() => v8.serialize({ x: new Proxy(target, {}) }), /could not be cloned/);
            }
            console.log("ok");
        ''')

    def test_failed_wait_leaves_no_waiter(self):
        file = self.root / "case.test.mjs"
        file.write_text('''
            import { test } from "node:test"; import assert from "node:assert"; import { Worker } from "node:worker_threads";
            const cell = new Int32Array(new SharedArrayBuffer(256)); let last = -1;
            test("limit", async () => {
              const worker = new Worker("", { eval: true, workerData: cell });
              await new Promise(done => worker.on("exit", done));
              for (let i = 0; i < 4080; i++) setTimeout(() => {}, 100000);
              for (let i = 0; i < 40; i++) { last = i; Atomics.waitAsync(cell, i, 0); }
            });
            test("slot", () => { assert.ok(last > 0); assert.equal(Atomics.notify(cell, last, 1), 0); });
        ''', encoding="utf-8")
        proc = self.run_in(self.root, BLOODJS, "--test", file)
        self.assertIn("Too many pending timers", proc.stdout + proc.stderr)
        self.assertIn("1 passed, 1 failed", proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 1)


class Streams(Runner):
    """Streams, events, readline, sockets and HTTP."""

    def test_iterator_after_the_end(self):
        self.script('''
            import { Readable } from "node:stream";
            const r = new Readable({ autoDestroy: false, read() {} });
            r.push("a"); r.push(null);
            r.resume();
            await new Promise(done => r.on("end", done));
            assert.equal(r.destroyed, false);
            assert.deepEqual(await r[Symbol.asyncIterator]().next(), { value: undefined, done: true });
            console.log("ok");
        ''')

    def test_decoded_length_and_partial_reads(self):
        self.script('''
            import { Readable } from "node:stream";
            const r = new Readable({ read() {} });
            r.setEncoding("utf8");
            r.push(Buffer.from("éx"));
            assert.equal(r.readableLength, 2);
            assert.equal(r.read(1), "é"); assert.equal(r.readableLength, 1);
            assert.equal(r.read(1), "x"); assert.equal(r.readableLength, 0);
            r.push(Buffer.from([0xe2, 0x82])); assert.equal(r.readableLength, 0);
            r.push(Buffer.from([0xac])); assert.equal(r.readableLength, 1);
            assert.equal(r.read(), "€");
            const late = new Readable({ read() {} });
            late.push(Buffer.from("aé")); late.push(Buffer.from("ü"));
            assert.equal(late.readableLength, 5);
            late.setEncoding("utf8");
            assert.equal(late.readableLength, 3);
            assert.equal(late.read(2), "aé"); assert.equal(late.read(), "ü");
            const all = new Readable({ read() {} });
            all.setEncoding("utf8"); all.push("ab"); all.push("cd"); assert.equal(all.read(3), "abc"); assert.equal(all.read(), "d");
            console.log("ok");
        ''')

    def test_decoder_ends_with_the_stream(self):
        self.script(r'''
            import { Readable } from "node:stream";
            const r = new Readable({ read() {} }); r.setEncoding("base64"); r.push(Buffer.from("a")); r.push(null);
            const parts = []; for await (const part of r) parts.push(part);
            assert.equal(parts.join(""), "YQ==");
            const q = new Readable({ read() {} }); q.setEncoding("utf8"); q.push(Buffer.from([0x61, 0xe2, 0x82])); q.push(null);
            const text = []; q.on("readable", () => { for (let c; (c = q.read()) !== null;) text.push(c); });
            await new Promise(done => q.on("end", done)); assert.equal(text.join(""), "a\ufffd");
            for (const bytes of [[0x61, 0xe2], [0xe2]]) {
                const late = new Readable({ read() {} }); late.push(Buffer.from(bytes)); late.push(null); late.setEncoding("utf8");
                let text = ""; for await (const part of late) text += part; assert.equal(text, Buffer.from(bytes).toString());
            }
            const f = new Readable({ read() {} }); f.setEncoding("utf8"); f.push(Buffer.from([0x61, 0xe2])); f.push(null);
            let flow = ""; f.on("data", d => flow += d); await new Promise(done => f.on("end", done)); assert.equal(flow, "a\ufffd");
            console.log("ok");
        ''')

    def test_pipeline_leaves_no_abort_listener(self):
        self.script('''
            import { PassThrough } from "node:stream"; import { pipeline } from "node:stream/promises"; import { getEventListeners } from "node:events";
            const own = new AbortController();
            for (const bad of [false, true]) {
              const a = new PassThrough(), b = new PassThrough(); b.resume();
              const done = pipeline(a, b, { signal: own.signal });
              if (bad) a.destroy(new Error("no")); else a.end("x");
              await done.catch(error => assert.equal(error.message, "no"));
            }
            assert.equal(getEventListeners(own.signal, "abort").length, 0);
            console.log("ok");
        ''')

    def test_pipeline_waits_for_cleanup(self):
        self.script('''
            import { Writable, PassThrough, Readable } from "node:stream"; import { pipeline } from "node:stream/promises";
            const sink = new Writable({ write(c, e, done) { done(); }, destroy(error, done) { setTimeout(() => done(new Error("cleanup failed")), 5); } });
            await assert.rejects(pipeline(new PassThrough().end("x"), sink), { message: "cleanup failed" });
            const order = [], slow = new Writable({ write(c, e, done) { done(); }, destroy(error, done) { setTimeout(() => { order.push("closed"); done(); }, 5); } });
            await pipeline(new PassThrough().end("x"), slow); order.push("done");
            assert.deepEqual(order, ["closed", "done"]);
            const open = new Writable({ write(c, e, done) { done(); }, autoDestroy: false });
            await pipeline(new PassThrough().end("x"), open);
            const kept = new PassThrough(); kept.resume();
            await pipeline(new PassThrough().end("x"), kept, { end: false }); assert.equal(kept.writableEnded, false);
            console.log("ok");
        ''')

    def test_rejections_of_error_listeners(self):
        self.script('''
            import { EventEmitter } from "node:events";
            const e = new EventEmitter({ captureRejections: true }), seen = [];
            e.on("error", async error => { seen.push(error.message); if (seen.length < 5) throw new Error("late " + seen.length); });
            e.on("go", async () => { throw new Error("first"); });
            e.emit("go");
            await new Promise(done => setTimeout(done, 20));
            console.log("bad", seen);
        ''', status=1, stderr='late 1', node=False)

    def test_throwing_then_reaches_the_error_listener(self):
        self.script('''
            import { EventEmitter } from "node:events";
            const e = new EventEmitter({ captureRejections: true }), seen = [];
            e.on("error", error => seen.push(error.message));
            e.on("go", () => ({ get then() { throw new Error("getter"); } }));
            e.on("go", () => ({ then() { throw new Error("call"); } }));
            e.on("go", () => { seen.push("later"); });
            assert.equal(e.emit("go"), true);
            await new Promise(done => setTimeout(done, 5));
            assert.deepEqual(seen, ["getter", "call", "later"]);
            console.log("ok");
        ''')

    def test_readline_reads_a_file_stream(self):
        self.script(r'''
            import { writeFileSync, createReadStream } from "node:fs"; import * as rl from "node:readline"; import * as rp from "node:readline/promises";
            writeFileSync("in.txt", "one\ntwo\r\nthree é");
            const lines = []; for await (const line of rl.createInterface({ input: createReadStream("in.txt") })) lines.push(line);
            const again = []; for await (const line of rp.createInterface({ input: createReadStream("in.txt"), crlfDelay: Infinity })) again.push(line);
            const events = await new Promise(done => { const got = []; rl.createInterface({ input: createReadStream("in.txt") }).on("line", l => got.push(l)).on("close", () => done(got)); });
            for (const got of [lines, again, events]) assert.deepEqual(got, ["one", "two", "three é"]);
            console.log("ok");
        ''')

    def test_readline_iterates_after_its_first_read(self):
        self.script(r'''
            import { PassThrough } from "node:stream"; import { createInterface } from "node:readline";
            const input = new PassThrough(), lines = createInterface({ input });
            await new Promise(done => setTimeout(done, 10));
            const got = [];
            const reading = (async () => { for await (const line of lines) got.push(line); })();
            input.write("one\ntw"); await new Promise(done => setTimeout(done, 5)); input.end("o\nthree");
            await reading; assert.deepEqual(got, ["one", "two", "three"]);
            console.log("ok");
        ''')

    def test_http_backpressure(self):
        self.script('''
            import http from "node:http";
            import { test } from "node:test";
            test("x", async () => {
            const big = Buffer.alloc(1 << 20, 97);
            let size = 0, drains = 0;
            const pump = async out => { for (let i = 0; i < 8; i++) if (!out.write(big)) { await new Promise(done => out.once("drain", done)); drains++; } out.end(); };
            const server = http.createServer(async (request, response) => { for await (const part of request) size += part.length; await pump(response); });
            await new Promise(done => server.listen(0, "127.0.0.1", done));
            const answer = await new Promise((done, fail) => { const call = http.request({ port: server.address().port, host: "127.0.0.1", method: "POST" }, done); call.on("error", fail); pump(call); });
            let back = 0; for await (const part of answer) back += part.length;
            server.close();
            assert.deepEqual([size, back, drains > 1], [8 << 20, 8 << 20, true]);
            });
        ''', test=True)

    def test_socket_timeout_rearms(self):
        self.script('''
            import net from "node:net";
            import { test } from "node:test";
            test("x", async () => {
            const server = net.createServer(socket => { socket.on("data", () => {}); });
            await new Promise(done => server.listen(0, "127.0.0.1", done));
            const socket = net.connect(server.address().port, "127.0.0.1"); let hits = 0;
            socket.setTimeout(40); socket.on("timeout", () => { hits++; });
            await new Promise(done => setTimeout(done, 200)); assert.equal(hits, 1);
            socket.write("x"); await new Promise(done => setTimeout(done, 200)); assert.equal(hits, 2);
            socket.setTimeout(0); socket.write("x"); await new Promise(done => setTimeout(done, 100)); assert.equal(hits, 2);
            socket.destroy(); server.close();
            });
        ''', test=True)

    def test_fetch_checks_the_content_length(self):
        self.script('''
            import http from "node:http";
            import { test } from "node:test";
            test("x", async () => {
            const server = http.createServer((request, response) => { let n = 0; request.on("data", d => n += d.length).on("end", () => response.end(`${n} ${request.headers["content-length"]}`)); });
            await new Promise(done => server.listen(0, "127.0.0.1", done));
            const url = `http://127.0.0.1:${server.address().port}/`;
            assert.equal(await (await fetch(url, { method: "POST", body: "x", headers: { "content-length": "1" } })).text(), "1 1");
            await assert.rejects(fetch(url, { method: "POST", body: "xy", headers: { "content-length": "1" } }), error => error.cause.code === "UND_ERR_REQ_CONTENT_LENGTH_MISMATCH");
            server.close(); server.closeAllConnections();
            });
        ''', test=True, node=False)

    def test_plan_waits_for_a_socket(self):
        self.script('''
            import test from "node:test"; import net from "node:net"; import { spawnSync } from "node:child_process";
            // Only a foreign process can still answer, and an unrelated timer ends after
            // the plan.
            test("plan", async t => {
              t.plan(1, { wait: 2000 });
              const timer = setTimeout(() => {}, 4000);
              const server = net.createServer(socket => {
                t.assert.ok(true); clearTimeout(timer); socket.destroy(); server.close();
              });
              await new Promise(done => server.listen(0, "127.0.0.1", done));
              const connect = `(sleep 0.3; echo x > /dev/tcp/127.0.0.1/${server.address().port}) &`;
              spawnSync("bash", ["-c", connect], { stdio: "ignore" });
            });
        ''', test=True)

    def test_destroyed_during_final(self):
        self.script('''
            import { Duplex, Transform } from "node:stream";
            const run = async (Class, name, method) => {
              const log = [], s = new Class({ ...(Class === Transform ? {} : { read() {} }), [Class === Transform ? "transform" : "write"](chunk, encoding, done) { done(); }, [name]: method });
              s.on("finish", () => log.push("finish")).on("error", error => log.push(error.message));
              s.end(error => log.push("end " + error?.message)); await new Promise(done => s.on("close", done));
              return [...log, s.writableFinished].join();
            };
            for (const [Class, name] of [[Duplex, "final"], [Transform, "final"], [Transform, "flush"]]) {
              assert.equal(await run(Class, name, function (done) { this.destroy(new Error("cut")); done(); }), "cut,end cut,false", name);
            }
            // Completed before the destruction, so the stream did finish.
            assert.match(await run(Duplex, "final", function (done) { done(); this.destroy(); }), /finish/);
            console.log("ok");
        ''')

    def test_pipeline_of_streams_that_are_over(self):
        self.script('''
            import { PassThrough, Writable } from "node:stream"; import { pipeline } from "node:stream/promises";
            const closed = async (stream, error) => { stream.on("error", () => {}); const done = new Promise(done => stream.once("close", done)); stream.destroy(error); await done; return stream; };
            const full = () => { const stream = new PassThrough(); stream.end("x"); return stream; };
            const code = promise => Promise.race([promise.then(() => "done", error => error.code ?? error.message), new Promise(done => setTimeout(done, 1000, "stuck"))]);
            assert.equal(await code(pipeline(await closed(new PassThrough()), new PassThrough())), "ERR_STREAM_PREMATURE_CLOSE");
            assert.equal(await code(pipeline(await closed(new PassThrough(), new Error("why")), new PassThrough())), "why");
            assert.equal(await code(pipeline(full(), await closed(new PassThrough()))), "ERR_STREAM_UNABLE_TO_PIPE");
            const sink = new Writable({ write(chunk, encoding, done) { done(); } }); sink.end(); await new Promise(done => sink.once("close", done));
            assert.equal(await code(pipeline(full(), sink)), "ERR_STREAM_UNABLE_TO_PIPE");
            console.log("ok");
        ''')

    def test_abort_while_on_registers(self):
        self.script('''
            import { on, EventEmitter } from "node:events";
            for (const which of ["item", "error"]) {
              const abort = new AbortController(), emitter = new EventEmitter();
              emitter.on("newListener", name => { if (name === which) abort.abort(); });
              await assert.rejects(on(emitter, "item", { signal: abort.signal }).next(), { name: "AbortError" });
              assert.deepEqual([emitter.listenerCount("item"), emitter.listenerCount("error")], [0, 0]);
            }
            console.log("ok");
        ''')

    def test_file_shrinks_while_it_is_streamed(self):
        self.script('''
            import fs from "node:fs"; import { execFileSync } from "node:child_process";
            const fill = size => execFileSync("/bin/sh", ["-c", `head -c ${size} /dev/zero > big`]);
            for (const encoding of [undefined, "utf8"]) {
              fill(2200000);
              const size = encoding ? 100 : 2150000, log = [], stream = fs.createReadStream("big", { encoding });
              stream.on("open", () => fill(size));
              let count = 0; stream.on("data", chunk => { count += chunk.length; });
              for (const name of ["end", "error"]) stream.on(name, () => log.push(name));
              await new Promise(done => stream.on("close", done));
              assert.deepEqual([log, count, stream.bytesRead], [["end"], size, size]);
            }
            console.log("ok");
        ''')

    def test_readline_crlf_delay(self):
        self.script(r'''
            import readline from "node:readline"; import { PassThrough } from "node:stream";
            const lines = async (options, wait) => {
              const input = new PassThrough(), got = [], rl = readline.createInterface({ input, ...options });
              rl.on("line", line => got.push(line)); const closed = new Promise(done => rl.on("close", done));
              input.write("a\r"); await new Promise(done => setTimeout(done, wait)); input.end("\nb\r\n"); await closed;
              return got.join();
            };
            assert.equal(await lines({}, 200), "a,,b"); assert.equal(await lines({}, 0), "a,b");
            assert.equal(await lines({ crlfDelay: Infinity }, 200), "a,b");
            console.log("ok");
        ''')

    def test_parent_context_during_its_subtest(self):
        self.script('''
            import { test } from "node:test";
            test("parent", async t => {
              t.plan(2);
              const fired = new Promise(done => setTimeout(() => { t.assert.ok(true); done(); }, 2));
              await t.test("child", async child => { await child.test("grandchild", async () => { await fired; }); });
            });
        ''', test=True)


class Processes(Runner):
    """Child processes and what a script prints."""

    def test_piped_child_output(self):
        self.script('''
            import { spawn } from "node:child_process";
            const child = spawn("echo", ["y"]);
            child.stdout.pipe(process.stdout);
            child.on("close", () => console.log("ok"));
        ''', stdout='y\nok\n')

    def test_inherited_output_keeps_split_characters(self):
        self.script(r'''
            import { spawn } from "node:child_process";
            await new Promise(done => spawn("/bin/sh", ["-c", "printf 'one\\n\\342\\202'; sleep 0.3; printf '\\254\\n'"], { stdio: ["ignore", "inherit", "ignore"] }).on("close", done));
            console.log("ok");
        ''', stdout='one\n€\nok\n')

    def test_output_may_end_within_a_character(self):
        self.script("process.stdout.write(Buffer.from([0x61, 0xe2]));", "a\ufffd", node=False)

    def test_inherited_output_is_charged(self):
        self.script('''
            import { spawnSync } from "node:child_process";
            // The limit applies while the line is still open.
            spawnSync("/bin/sh", ["-c", "head -c 60000000 /dev/zero; sleep 10"], { stdio: "inherit", maxBuffer: Infinity });
            console.log("bad");
        ''', status=1, stderr='allocation limit', node=False, seconds=6)

    def test_streamed_output_is_charged(self):
        self.script('''
            import { spawn } from "node:child_process";
            let n = 0;
            spawn("head", ["-c", "60000000", "/dev/zero"]).stdout.on("data", d => { n += d.length; });
        ''', status=1, stderr='allocation limit', node=False)

    def test_exit_code_chosen_after_a_crash(self):
        self.script('''
            import { fork } from "node:child_process"; import { writeFileSync } from "node:fs";
            writeFileSync("child.cjs", `process.on("exit", () => process.exit(7)); throw new Error("original");`);
            const child = fork("./child.cjs", { silent: true });
            const status = await new Promise(done => child.on("close", (code, signal) => done(code)));
            assert.equal(status, 7);
            console.log("ok");
        ''')

    def test_more_than_a_hundred_slots(self):
        self.script(r'''
            import { spawn } from "node:child_process";
            // Other shells only redirect to descriptors with one digit.
            const child = spawn("/bin/bash", ["-c", "echo hi >&101 || echo bad >&2"], { stdio: [...Array(101).fill("ignore"), "pipe"] });
            let got = ""; child.stdio[101].on("data", d => { got += d; });
            await new Promise(done => child.on("close", done));
            assert.equal(got, "hi\n");
            console.log("ok");
        ''', node=False)


class Files(Runner):
    """fs, its watchers and descriptors."""

    def test_close_after_a_failed_bound_read(self):
        self.script('''
            import fs from "node:fs";
            const b = process.binding("fs"), closed = [];
            b.open = (path, flags, mode, request) => { setImmediate(() => request.oncomplete(null, 77)); };
            b.fstat = () => Array(18).fill(1);
            b.read = () => { throw Object.assign(new Error("EIO"), { code: "EIO" }); };
            b.close = fd => { closed.push(fd); };
            const error = await new Promise(done => fs.readFile("a.txt", done));
            assert.deepEqual([error?.code, closed], ["EIO", [77]]);
            console.log("ok");
        ''', node=False)

    def test_unreferenced_watchers(self):
        self.script('''
            import fs from "node:fs";
            fs.mkdirSync("d"); fs.watch("d", { persistent: false }, () => {});
            fs.watch("d", () => {}).unref();
            console.log("ok");
        ''')

    def test_watched_directory_disappears(self):
        self.script('''
            import fs from "node:fs";
            fs.mkdirSync("d");
            const watcher = fs.watch("d"), seen = [];
            watcher.on("change", (...args) => seen.push(args));
            await new Promise(done => setTimeout(done, 100)); fs.rmdirSync("d"); await new Promise(done => setTimeout(done, 400));
            watcher.close(); assert.ok(seen.some(([, name]) => name === "d"));
            console.log("ok");
        ''')

    def test_copy_applies_the_mode(self):
        self.script('''
            import fs from "node:fs";
            fs.writeFileSync("run", "x"); fs.chmodSync("run", 0o755); fs.writeFileSync("old", "y"); fs.chmodSync("old", 0o644);
            fs.copyFileSync("run", "old"); fs.copyFileSync("run", "new"); fs.writeFileSync("tree", "z"); fs.cpSync("run", "tree");
            for (const name of ["old", "new", "tree"]) assert.equal(fs.statSync(name).mode & 0o777, 0o755, name);
            console.log("ok");
        ''')

    def test_exclusive_copy_onto_a_link(self):
        self.script('''
            import fs from "node:fs";
            fs.writeFileSync("a", "x"); fs.symlinkSync("absent", "link");
            assert.throws(() => fs.copyFileSync("a", "link", fs.constants.COPYFILE_EXCL), { code: "EEXIST" });
            assert.equal(fs.existsSync("absent"), false);
            fs.copyFileSync("a", "link"); assert.equal(fs.readFileSync("absent", "utf8"), "x");
            console.log("ok");
        ''')

    def test_copy_refuses_before_it_changes_anything(self):
        self.script('''
            import fs from "node:fs";
            fs.mkdirSync("src"); fs.writeFileSync("src/a", "1");
            assert.throws(() => fs.cpSync("src", "src/new/deep", { recursive: true }), { code: "ERR_FS_CP_EINVAL" });
            assert.throws(() => fs.cpSync("missing", "made/by/copy", { recursive: true }), { code: "ENOENT" });
            assert.throws(() => fs.cpSync("src", "made/by/copy"), { code: "ERR_FS_EISDIR" });
            assert.deepEqual([fs.readdirSync("src"), fs.existsSync("made")], [["a"], false]);
            fs.cpSync("src", "made/by/copy", { recursive: true }); assert.equal(fs.readFileSync("made/by/copy/a", "utf8"), "1");
            console.log("ok");
        ''')

    def test_exclusive_open_of_a_link(self):
        self.script('''
            import fs from "node:fs";
            fs.symlinkSync("absent", "link");
            for (const flag of ["wx", "ax", "wx+", "ax+", fs.constants.O_CREAT | fs.constants.O_EXCL | fs.constants.O_WRONLY]) assert.throws(() => fs.openSync("link", flag), { code: "EEXIST" });
            const out = fs.createWriteStream("link", { flags: "wx" }); assert.equal((await new Promise(done => out.on("error", done))).code, "EEXIST");
            assert.throws(() => fs.writeFileSync("link", "x", { flag: "wx" }), { code: "EEXIST" });
            assert.throws(() => fs.appendFileSync("link", "x", { flag: "ax" }), { code: "EEXIST" });
            await assert.rejects(fs.promises.writeFile("link", "x", { flag: "wx" }), { code: "EEXIST" });
            assert.equal(fs.existsSync("absent"), false);
            fs.writeFileSync("link", "x", { flag: "w" }); assert.equal(fs.readFileSync("absent", "utf8"), "x");
            console.log("ok");
        ''')

    def test_glob_reports_a_file_once(self):
        self.script('''
            import fs from "node:fs"; import { sep } from "node:path";
            fs.writeFileSync("a.txt", ""); fs.writeFileSync("b.txt", "");
            const got = fs.globSync(["a.txt", "./a.txt", process.cwd() + "/b.txt"]);
            assert.deepEqual(got.map(String).sort(), ["a.txt", process.cwd() + "/b.txt"].sort());
            const ents = fs.globSync(["a.txt", "./a.txt", process.cwd() + "/b.txt"], { withFileTypes: true });
            assert.deepEqual(ents.map(e => e.name).sort(), ["a.txt", "b.txt"]);
            console.log("ok");
        ''')

    def test_path_that_demands_a_directory(self):
        self.script('''
            import fs from "node:fs";
            fs.writeFileSync("src", "new"); fs.mkdirSync("d");
            const reset = () => { fs.writeFileSync("f", "old"); for (const n of ["link", "via"]) fs.rmSync(n, { force: true }); fs.symlinkSync("f", "link"); fs.symlinkSync("f/.", "via"); };
            const code = action => { try { action(); return "done"; } catch (error) { return error.code; } };
            for (const path of ["f/.", "f/", "f/./", "link/.", "via"]) {
              reset();
              assert.deepEqual([code(() => fs.copyFileSync("src", path)), code(() => fs.writeFileSync(path, "new")), code(() => fs.appendFileSync(path, "new"))], Array(3).fill(path === "f/" && process.platform === "linux" ? "EISDIR" : "ENOTDIR"), path);
              assert.equal(fs.readFileSync("f", "utf8"), "old", path);
            }
            for (const path of ["f/.", "f/"]) assert.equal(code(() => fs.renameSync("src", path)), "ENOTDIR", path);
            for (const path of ["f/child", "f/child/", "f/./child"]) assert.equal(code(() => fs.writeFileSync(path, "x")), "ENOTDIR", path);
            assert.equal(code(() => fs.writeFileSync("none/.", "x")), "ENOENT"); assert.equal(fs.existsSync("none"), false);
            assert.equal(code(() => fs.chmodSync("d/.", 0o755)), "done");
            console.log("ok");
        ''')

    def test_append_ignores_the_position_in_its_limit(self):
        # Linux appends in spite of the position.
        file = self.root / "full"
        file.touch()
        os.truncate(file, 256 << 20)
        source = 'import fs from "node:fs"; const fd = fs.openSync("full", "a"); fs.writeSync(fd, Buffer.from("x"), 0, 1, 0);'
        (self.root / "case.mjs").write_text(source, encoding="utf-8")
        proc = self.run_in(self.root, BLOODJS, "case.mjs")
        self.assertIn("256 MiB", proc.stderr)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(file.stat().st_size, 256 << 20)


class Modules(Runner):
    """util, crypto, WebAssembly, fetch and Buffer."""

    def test_buffer_write_after_a_transfer(self):
        self.script('''
            for (const [method, value] of [["writeDoubleLE", 1], ["writeFloatBE", 1]]) {
              const b = Buffer.from(new ArrayBuffer(8));
              assert.throws(() => b[method]({ valueOf() { b.buffer.transfer(); return value; } }, 0), undefined, method);
            }
            console.log("ok");
        ''')

    def test_namespace_exports(self):
        self.script('''
            import * as util from "node:util"; import * as dns from "node:dns"; import * as dnsp from "node:dns/promises";
            assert.equal(typeof util.styleText, "function");
            for (const m of [dns, dnsp]) for (const name of ["getDefaultResultOrder", "setDefaultResultOrder"]) assert.equal(typeof m[name], "function");
            for (const name of ["getSystemErrorMap", "parseArgs", "stripVTControlCharacters", "styleText"]) assert.ok(Object.keys(util).includes(name), name);
            console.log("ok");
        ''')

    def test_sha384_is_listed(self):
        self.script('''
            import { getHashes } from "node:crypto";
            assert.ok(getHashes().includes("sha384"));
            console.log("ok");
        ''')

    def test_inspect_leaves_error_getters_alone(self):
        self.script(r'''
            import { inspect } from "node:util";
            let runs = 0;
            const show = fields => { const error = new Error("x"); error.stack = "Error: x\n    at y"; Object.defineProperties(error, fields); return inspect(error); };
            const get = () => { runs++; throw new Error("no"); }, set = () => {};
            assert.equal(show({ detail: { enumerable: true, get }, both: { enumerable: true, get, set }, only: { enumerable: true, set } }), "Error: x\n    at y {\n  detail: [Getter],\n  both: [Getter/Setter],\n  only: [Setter]\n}");
            assert.equal(show({ cause: { enumerable: true, get } }), "Error: x\n    at y {\n  cause: [Getter]\n}");
            assert.equal(show({ cause: { get } }), "Error: x\n    at y {\n  [cause]: [Getter]\n}");
            assert.equal(show({ errors: { get } }), "Error: x\n    at y");
            assert.equal(show({ errors: { value: [1] } }), "Error: x\n    at y {\n  [errors]: [ 1 ]\n}");
            console.log("ok");
        ''')

    def test_unknown_negated_option(self):
        self.script('''
            import { parseArgs } from "node:util";
            assert.throws(() => parseArgs({ args: ["--unknown"], options: { "": { type: "boolean" } } }), { code: "ERR_PARSE_ARGS_UNKNOWN_OPTION" });
            assert.throws(() => parseArgs({ args: ["--unknown"], allowNegative: true, options: { "": { type: "boolean" } } }), { code: "ERR_PARSE_ARGS_UNKNOWN_OPTION" });
            assert.deepEqual({ ...parseArgs({ args: ["--no-a"], allowNegative: true, options: { a: { type: "boolean" } } }).values }, { a: false });
            console.log("ok");
        ''')

    def test_nested_styles_reopen(self):
        self.script(r'''
            import { styleText } from "node:util";
            const o = { validateStream: false };
            assert.equal(styleText("red", "a" + styleText("blue", "b", o) + "c", o), "\u001b[31ma\u001b[34mb\u001b[31mc\u001b[39m");
            console.log("ok");
        ''')

    def test_request_from_a_url_subclass(self):
        self.script('''
            class U extends URL { toString() { return "https://override.test/"; } }
            assert.equal(new Request(new U("https://original.test/")).url, "https://override.test/");
            class R extends Request {} assert.equal(new Request(new R("https://a.test/")).url, "https://a.test/");
            console.log("ok");
        ''')

    def test_json_of_a_response_subclass(self):
        self.script('''
            class R extends Response { x = 1; }
            assert.equal(await Response.json(new R()).text(), '{"x":1}'); assert.equal(await Response.json(new Response()).text(), "{}");
            console.log("ok");
        ''')

    def test_webassembly_receivers_have_a_kind(self):
        self.script('''
            const W = WebAssembly, m = new W.Memory({ initial: 0 }); Object.setPrototypeOf(m, W.Table.prototype);
            assert.throws(() => m.length, TypeError);
            const t = new W.Table({ initial: 1, element: "externref" }); Object.setPrototypeOf(t, W.Global.prototype); assert.throws(() => t.value, TypeError);
            Object.setPrototypeOf(t, null); assert.equal(Reflect.get(W.Table.prototype, "length", t), 1);
            console.log("ok");
        ''')

    def test_webassembly_imports_any_value(self):
        self.script('''
            const section = (id, bytes) => [id, bytes.length, ...bytes];
            // (import "m" "g" (global $g KIND)) (export "g" (global $g))
            const load = (kind, g) => new WebAssembly.Instance(new WebAssembly.Module(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0,
              ...section(2, [1, 1, 109, 1, 103, 3, kind, 0]), ...section(7, [1, 1, 103, 3, 0])])), { m: { g } }).exports.g.value;
            for (const value of [[], [0], [5, "x"], new Uint8Array(2)]) assert.equal(load(0x6f, value), value);
            for (const value of [[], [0], {}]) assert.throws(() => load(0x70, value), WebAssembly.LinkError);
            console.log("ok");
        ''')

    def test_webassembly_global_without_a_function(self):
        self.script('''
            assert.throws(() => new WebAssembly.Global({ value: "anyfunc" }, undefined), TypeError);
            assert.equal(new WebAssembly.Global({ value: "anyfunc" }).value, null);
            console.log("ok");
        ''')

    def test_webassembly_table_ignores_shared(self):
        self.script('''
            assert.equal(new WebAssembly.Table({ element: "externref", initial: 2, shared: true }).length, 2);
            assert.throws(() => new WebAssembly.Memory({ initial: 1, shared: true }), TypeError);
            console.log("ok");
        ''')

    def test_webassembly_sizes_reject_bigint(self):
        self.script('''
            const { Memory, Table } = WebAssembly, table = new Table({ element: "externref", initial: 3 });
            for (const value of [1n, { valueOf: () => 1n }]) {
              for (const make of [() => new Memory({ initial: value }), () => new Memory({ initial: 0, maximum: value }), () => new Table({ element: "externref", initial: value }),
                () => table.get(value), () => table.set(value, 1), () => table.grow(value), () => new Memory({ initial: 1, maximum: 5 }).grow(value)]) assert.throws(make, TypeError);
            }
            assert.equal(new Memory({ initial: "1" }).buffer.byteLength, 65536);
            console.log("ok");
        ''')

    def test_wide_characters_and_lone_surrogates_in_urls(self):
        self.script(r'''
            assert.equal(Response.redirect("https://example.org/\u6f22?q=\u6f22").headers.get("location"), "https://example.org/%E6%BC%A2?q=%E6%BC%A2");
            // A lone surrogate becomes U+FFFD.
            const lone = "\ud800", url = new URL("https://example.org/" + lone); url.search = lone;
            assert.equal(url.href, "https://example.org/%EF%BF%BD?%EF%BF%BD"); assert.equal(new URL("/" + lone, "https://example.org").pathname, "/%EF%BF%BD");
            assert.equal(new Request("https://example.org/" + lone).url, "https://example.org/%EF%BF%BD");
            for (const init of ["a=" + lone, [["a", lone]], { a: lone }]) assert.equal(new URLSearchParams(init).toString(), "a=%EF%BF%BD");
            console.log("ok");
        ''')

    def test_computed_import_has_names(self):
        self.script('''
            for (const name of ["assert", "node:assert", "path/win32"]) {
              const names = Object.keys(await import(name)), sample = name === "path/win32" ? ["join", "sep"] : ["equal", "deepStrictEqual", "AssertionError", "strict"];
              for (const key of [...sample, "default"]) assert.ok(names.includes(key), `${name} ${key}`);
            }
            const { equal } = await import(["node:ass", "ert"].join("")); assert.throws(() => equal(1, 2), { code: "ERR_ASSERTION" });
            console.log("ok");
        ''')

    def test_assert_accepts_constructor_functions(self):
        self.script('''
            function Old(text) { this.message = text; } Old.prototype = Object.create(Error.prototype);
            assert.throws(() => { throw new Old("x"); }, Old);
            assert.throws(() => { throw new Old("x"); }, function (error) { return error.message === "x"; });
            assert.throws(() => assert.throws(() => { throw new Error("x"); }, Old));
            await assert.rejects(Promise.reject(new Old("x")), Old);
            console.log("ok");
        ''')


# The modules of the test below, as text.
# (module
#   (func (export "func") (result i32) (local funcref) (ref.is_null (local.get 0)))
#   (func (export "extern") (param i32) (result externref) (local i64 externref) (local.get 2)))
LOCALS = "AGFzbQEAAAABCgJgAAF/YAF/AW8DAwIAAQcRAgRmdW5jAAAGZXh0ZXJuAAEKEgIHAQFwIADRCwgCAX4BbyACCw=="
# (module
#   (import "" "value" (global $value externref))
#   (table (export "table") 1 externref)
#   (elem $kept externref (global.get 0))
#   (func (export "init") (table.init $kept (i32.const 0) (i32.const 0) (i32.const 1)))
#   (func (export "touch") (param externref)))
TABLE = "AGFzbQEAAAABCAJgAABgAW8AAgsBAAV2YWx1ZQNvAAMDAgABBAQBbwABBxgDBXRhYmxlAQAEaW5pdAAABXRvdWNoAAEJBwEFbwEjAAsKEQIMAEEAQQBBAfwMAAALAgAL"
# (module
#   (import "" "value" (global $value externref))
#   (import "" "fill" (func $fill))
#   (import "" "sink" (func $sink (param externref)))
#   (func $start (local externref)
#     (local.set 0 (global.get $value)) (call $fill) (call $sink (local.get 0)))
#   (start $start))
START = "AGFzbQEAAAABCAJgAABgAW8AAhsDAAV2YWx1ZQNvAAAEZmlsbAAAAARzaW5rAAEDAgEACAECChABDgEBbyMAIQAQACAAEAEL"


class WebAssemblyReferences(Runner):
    def test_references_survive_a_sweep(self):
        self.script('''
            const load = (text, imports) => new WebAssembly.Instance(new WebAssembly.Module(Buffer.from(text, "base64")), { "": imports }).exports;
            const locals = load("LOCALS");
            assert.deepEqual([locals.func(), locals.extern(1)], [1, null]);
            const mark = { mark: 1 }, noise = load("TABLE", { value: null });
            // Many forgotten references make the engine renumber the others.
            const fill = count => { for (let i = 0; i < count; i++) noise.touch({ i }); };
            fill(3000);
            const held = load("TABLE", { value: mark });
            fill(9000); held.init();
            assert.equal(held.table.get(0), mark);
            fill(3000);
            let seen;
            load("START", { value: mark, fill: () => fill(9000), sink: value => { seen = value; } });
            assert.equal(seen, mark);
            console.log("ok");
        '''.replace("LOCALS", LOCALS).replace("TABLE", TABLE).replace("START", START))


class BunHasher(Runner):
    def test_hasher_without_its_algorithm_property(self):
        file = self.root / "case.test.ts"
        file.write_text('''
            import { test, expect } from "bun:test";
            test("hasher", () => {
              const hasher = new Bun.CryptoHasher("sha256");
              delete (hasher as any).algorithm;
              Bun.CryptoHasher.prototype.update.call(hasher, "a");
              const copy = hasher.copy(), first = hasher.digest("hex");
              hasher.update("a");
              expect([hasher.digest("hex"), copy.digest("hex")]).toEqual([first, first]);
              expect(hasher).toBeInstanceOf(Bun.CryptoHasher);
            });
        ''', encoding="utf-8")
        for command in [[BLOODTEST, "--blood", file.name], *([[BUN, "test", "./" + file.name]] if BUN else [])]:
            proc = self.run_in(self.root, *command)
            self.assertEqual(proc.returncode, 0, proc)


# The few declarations that both addons need, for machines without Node's headers.
DECLARATIONS = """
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>
typedef struct env *napi_env; typedef struct value *napi_value; typedef struct info *napi_callback_info; typedef struct tsfn *napi_threadsafe_function;
typedef napi_value (*napi_callback)(napi_env, napi_callback_info);
typedef void (*napi_finalize)(napi_env, void *, void *);
typedef void (*napi_call_js)(napi_env, napi_value, void *, void *);
int napi_get_cb_info(napi_env, napi_callback_info, size_t *, napi_value *, napi_value *, void **);
int napi_get_value_double(napi_env, napi_value, double *);
int napi_get_typedarray_info(napi_env, napi_value, int *, size_t *, void **, napi_value *, size_t *);
int napi_get_dataview_info(napi_env, napi_value, size_t *, void **, napi_value *, size_t *);
int napi_get_buffer_info(napi_env, napi_value, void **, size_t *);
int napi_get_arraybuffer_info(napi_env, napi_value, void **, size_t *);
int napi_create_double(napi_env, double, napi_value *);
int napi_create_array(napi_env, napi_value *);
int napi_set_element(napi_env, napi_value, uint32_t, napi_value);
int napi_create_function(napi_env, const char *, size_t, napi_callback, void *, napi_value *);
int napi_create_string_utf8(napi_env, const char *, size_t, napi_value *);
int napi_create_threadsafe_function(napi_env, napi_value, napi_value, napi_value, size_t, size_t, void *, napi_finalize, void *, napi_call_js, napi_threadsafe_function *);
int napi_unref_threadsafe_function(napi_env, napi_threadsafe_function);
int napi_call_threadsafe_function(napi_threadsafe_function, void *, int);
int napi_release_threadsafe_function(napi_threadsafe_function, int);
"""

# look(view, store, kind) answers [status, type, length, offset, distance of
# the data from the start of the store, size of the store].
VIEWS = """
static napi_value look(napi_env env, napi_callback_info info) {
  size_t count = 3, length = 0, offset = 0, whole = 0;
  napi_value args[3], own, out, item;
  int type = -1;
  void *data = NULL, *base = NULL;
  double kind;
  napi_get_cb_info(env, info, &count, args, NULL, NULL);
  napi_get_value_double(env, args[2], &kind);
  int status = kind == 0 ? napi_get_typedarray_info(env, args[0], &type, &length, &data, &own, &offset)
    : kind == 1 ? napi_get_dataview_info(env, args[0], &length, &data, &own, &offset) : napi_get_buffer_info(env, args[0], &data, &length);
  napi_get_arraybuffer_info(env, args[1], &base, &whole);
  double list[] = {status, type, length, offset, data ? (double)((char *)data - (char *)base) : -1, whole};
  napi_create_array(env, &out);
  for (uint32_t i = 0; i < 6; i++) { napi_create_double(env, list[i], &item); napi_set_element(env, out, i, item); }
  return out;
}
__attribute__((visibility("default"))) napi_value napi_register_module_v1(napi_env env, napi_value exports) {
  napi_create_function(env, "look", 4, look, NULL, &exports);
  return exports;
}
"""

# Threads that still call while the program ends. Each accepted call has to
# arrive before the function is finalized.
THREADS = r"""
enum { COUNT = 16 };
static struct own { napi_threadsafe_function call; pthread_t thread; long accepted, seen; } all[COUNT];
static int done, lost;
static void *produce(void *data) {
  struct own *own = data;
  while (!napi_call_threadsafe_function(own->call, own, 1)) { own->accepted++; usleep(1000); }
  return NULL;
}
static void arrive(napi_env env, napi_value function, void *context, void *data) { ((struct own *)data)->seen++; }
static void finish(napi_env env, void *data, void *hint) {
  struct own *own = data;
  pthread_join(own->thread, NULL);
  lost += own->accepted != own->seen;
  if (++done == COUNT) { printf("lost %d\n", lost); fflush(stdout); }
}
__attribute__((visibility("default"))) napi_value napi_register_module_v1(napi_env env, napi_value exports) {
  napi_value name;
  napi_create_string_utf8(env, "calls", 5, &name);
  for (int i = 0; i < COUNT; i++) {
    napi_create_threadsafe_function(env, NULL, NULL, name, 4, 1, all + i, finish, NULL, arrive, &all[i].call);
    napi_unref_threadsafe_function(env, all[i].call);
  }
  for (int i = 0; i < COUNT; i++) pthread_create(&all[i].thread, NULL, produce, all + i);
  return exports;
}
"""

# A thread lets go of each aborted function about when its finalizer runs.
LAST_SHARE = r"""
enum { COUNT = 2000 };
static napi_threadsafe_function all[COUNT];
static int done;
static void *let_go(void *data) {
  for (int i = 0; i < COUNT; i++) {
    while (__atomic_load_n(&done, __ATOMIC_ACQUIRE) < i) {}
    for (volatile int wait = i % 100 * 200; wait > 0; wait--) {}
    napi_call_threadsafe_function(all[i], NULL, 0);
  }
  return NULL;
}
static void finish(napi_env env, void *data, void *hint) {
  if (data != &done) _exit(3);
  if (__atomic_add_fetch(&done, 1, __ATOMIC_RELEASE) == COUNT) { printf("done\n"); fflush(stdout); }
}
static napi_value start(napi_env env, napi_callback_info info) {
  size_t count = 1;
  napi_value function, name;
  pthread_t thread;
  napi_get_cb_info(env, info, &count, &function, NULL, NULL);
  napi_create_string_utf8(env, "share", 5, &name);
  for (int i = 0; i < COUNT; i++) {
    napi_create_threadsafe_function(env, function, NULL, name, 0, 2, &done, finish, NULL, NULL, &all[i]);
    napi_release_threadsafe_function(all[i], 1);
  }
  pthread_create(&thread, NULL, let_go, NULL);
  pthread_detach(thread);
  return NULL;
}
__attribute__((visibility("default"))) napi_value napi_register_module_v1(napi_env env, napi_value exports) {
  napi_create_function(env, "start", 5, start, NULL, &exports);
  return exports;
}
"""


@unittest.skipUnless(CC, "needs a C compiler")
class Addons(Runner):
    def build(self, source):
        (self.root / "addon.c").write_text(DECLARATIONS + source, encoding="utf-8")
        subprocess.run([CC, "-O1", *LINK, "-o", self.root / "addon.node", self.root / "addon.c"], check=True)

    def test_views_cannot_lie_about_their_memory(self):
        self.build(VIEWS)
        (self.root / "case.cjs").write_text('''
            const look = require("./addon.node"), store = new ArrayBuffer(16);
            const lie = view => {
              const claims = { byteLength: 64, length: 64, byteOffset: 4096, buffer: new ArrayBuffer(1), [Symbol.toStringTag]: "Float64Array" };
              for (const key of Reflect.ownKeys(claims)) Object.defineProperty(view, key, { value: claims[key] });
              return view;
            };
            const show = (...args) => console.log(look(...args).join());
            show(lie(new Uint8Array(store, 4, 4)), store, 0);
            show(lie(new Int16Array(store, 8, 2)), store, 0);
            show(lie(new DataView(store, 2, 6)), store, 1);
            show(lie(Buffer.from(store, 3, 5)), store, 2);
            show(Object.setPrototypeOf(new Uint8Array(store, 1, 2), null), store, 0);
            console.log(look(lie({}), store, 0)[0]);
        ''', encoding="utf-8")
        for tool in [BLOODJS, *([NODE] if NODE else [])]:
            proc = self.run_in(self.root, tool, "case.cjs")
            self.assertEqual(proc.stdout, "0,1,4,4,4,16\n0,3,2,8,8,16\n0,-1,6,2,2,16\n0,-1,5,0,3,16\n0,1,2,1,1,16\n1\n", proc)
            self.assertEqual(proc.returncode, 0)

    def test_calls_of_other_threads_during_the_shutdown(self):
        self.build(THREADS)
        (self.root / "case.cjs").write_text('require("./addon.node"); setTimeout(() => {}, 20);', encoding="utf-8")
        for _ in range(5):
            proc = self.run_in(self.root, BLOODJS, "case.cjs")
            self.assertEqual((proc.returncode, proc.stdout), (0, "lost 0\n"), proc)

    def test_last_share_ends_during_the_finalizer(self):
        self.build(LAST_SHARE)
        (self.root / "case.cjs").write_text('require("./addon.node")(() => {});', encoding="utf-8")
        for _ in range(3):
            proc = self.run_in(self.root, BLOODJS, "case.cjs", MallocScribble="1", MALLOC_PERTURB_="85")
            self.assertEqual((proc.returncode, proc.stdout), (0, "done\n"), proc)


class BunMode(Runner):
    def both(self, source, module="bun:test"):
        file = self.root / "case.test.ts"
        file.write_text(f'import {{ test, expect }} from "{module}";\n' + source, encoding="utf-8")
        commands = [[BLOODTEST, "--blood", file.name]]
        if BUN and module == "bun:test":
            commands.append([BUN, "test", "./" + file.name])
        for command in commands:
            proc = self.run_in(self.root, *command)
            self.assertEqual(proc.returncode, 0, proc)

    def test_cleared_handler_loses_its_place(self):
        self.both("""
            test("order", () => {
              const channel = new BroadcastChannel("order"), abort = new AbortController(), log: string[] = [];
              for (const [target, name] of [[channel, "message"], [abort.signal, "abort"]] as any) {
                target["on" + name] = () => log.push("old"); target["on" + name] = null;
                target.addEventListener(name, () => log.push("listener")); target["on" + name] = () => log.push("new");
              }
              channel.dispatchEvent(new MessageEvent("message")); channel.close(); abort.abort();
              expect(log).toEqual(["listener", "new", "listener", "new"]);
            });
        """)

    def test_redirect_keeps_its_status_text(self):
        self.both("""
            test("redirect", () => {
              const moved = Response.redirect("/relative", { status: 301, statusText: "Moved" });
              expect([moved.status, moved.statusText, moved.headers.get("location")]).toEqual([301, "Moved", "/relative"]);
              expect(Response.redirect("https://example.org/\u6f22").headers.get("location")).toBe("https://example.org/%E6%BC%A2");
            });
        """)

    def test_copied_key_is_charged(self):
        (self.root / "case.test.ts").write_text("""
            import { test } from "bun:test";
            test("copies", () => { const hasher = new Bun.CryptoHasher("sha256", Buffer.alloc(4 << 20)), kept: any[] = []; for (let i = 0; i < 200; i++) kept.push(hasher.copy()); });
        """, encoding="utf-8")
        proc = self.run_in(self.root, BLOODTEST, "--blood", "case.test.ts")
        self.assertNotEqual(proc.returncode, 0, proc)
        self.assertIn("limit exceeded", proc.stdout + proc.stderr)

    def test_strict_equality_separates_buffers_from_byte_arrays(self):
        # Bun treats them as equal, Vitest compares the types.
        for module, strict in [("bun:test", "expect"), ("vitest", "expect.not")]:
            with self.subTest(module=module):
                self.both("""
                    test("types", () => {
                      const buffer = Buffer.from([1]), bytes = new Uint8Array([1]);
                      for (const [a, b] of [[buffer, bytes], [{ x: buffer }, { x: bytes }], [[buffer], [bytes]]] as any) { STRICT.toStrictEqual(b); expect(a).toEqual(b); }
                      expect({ x: buffer }).toStrictEqual({ x: Buffer.from([1]) });
                    });
                """.replace("STRICT", "expect(a)" + strict[6:]), module)


if __name__ == "__main__":
    unittest.main()
