"""Native node:stream and node:stream/promises, with Node as the reference."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_events_native, test_runtime
else:
    import test_events_native
    import test_runtime

HEADER = r"""
const stream = require("node:stream");
const { pipeline, finished } = require("node:stream/promises");
const { once } = require("node:events");
const { Readable, Writable, Duplex, Transform, PassThrough } = stream;
const watch = (s, log) => {
  for (const type of ["pipe", "unpipe", "pause", "resume", "end", "prefinish", "finish", "drain", "close", "error"])
    s.on(type, (value) => log(type, type === "error" ? value : ""));
  return s;
};
const sink = (log, options) => watch(new Writable({
  write(chunk, encoding, done) { log("write", chunk, encoding); done(); }, ...options }), log);
const collect = (out, options) => new Writable({
  write(chunk, _, done) { out.push(String(chunk)); done(); }, ...options });
"""

SERVICE = r"""
import { EventEmitter } from "node:events";
import { Readable, Transform, Writable } from "node:stream";
import { pipeline } from "node:stream/promises";

export class MemoryStorage {
  files = new Map<string, string>();
  async put(key: string, body: Iterable<string> | Readable) {
    const parts: string[] = [];
    await pipeline(body, new Writable({
      objectMode: true,
      write(chunk, _encoding, done) { parts.push(String(chunk)); done(); },
    }));
    this.files.set(key, parts.join(""));
  }
  get(key: string) {
    const text = this.files.get(key);
    if (text === undefined) throw new Error("Not found: " + key);
    return Readable.from([text.slice(0, 3), text.slice(3)]);
  }
}
export const dotStuff = () => new Transform({
  transform(chunk, _encoding, done) { done(null, String(chunk).replace(/^\./gm, "..")); },
});
export class Pool extends EventEmitter {
  idle = 0;
  release(error?: Error) {
    if (error) this.emit("error", error);
    else { this.idle++; this.emit("release", this.idle); }
  }
}
export async function lines(output: Readable) {
  const result: string[] = [];
  let rest = "";
  output.setEncoding("utf8");
  for await (const chunk of output) {
    const parts = (rest + chunk).split("\n");
    rest = parts.pop()!;
    result.push(...parts);
  }
  if (rest) result.push(rest);
  return result;
}
"""

SERVICE_TEST = r"""
import { expect, test, vi } from "vitest";
import { once } from "node:events";
import { PassThrough, Readable } from "node:stream";
import { MemoryStorage, Pool, dotStuff, lines } from "./service";

test("storage", async () => {
  const storage = new MemoryStorage();
  await storage.put("a", Readable.from(["hello ", "world"]));
  expect((await storage.get("a").toArray()).join("")).toBe("hello world");
  const broken = Readable.from((function* () { yield "x"; throw new Error("read failed"); })());
  await expect(storage.put("b", broken)).rejects.toThrow("read failed");
  expect(storage.files.has("b")).toBe(false);
});
test("mail", async () => {
  const message = dotStuff();
  message.end("Hi\n.\n");
  expect(String(await message.toArray())).toBe("Hi\n..\n");
});
test("pool", async () => {
  const pool = new Pool(), released = vi.fn();
  pool.on("release", released);
  const wait = once(pool, "release");
  pool.release();
  expect(await wait).toEqual([1]);
  expect(released).toHaveBeenCalledTimes(1);
  expect(() => pool.release(new Error("connection lost"))).toThrow("connection lost");
});
test("tool output", async () => {
  const child = Object.assign(new Pool(), { stdout: new PassThrough() });
  const output = lines(child.stdout);
  const bytes = Buffer.from("één\ntwo\nend");
  // Split the first character over two reads.
  child.stdout.write(bytes.subarray(0, 1));
  await new Promise((done) => setTimeout(done, 1));
  child.stdout.end(bytes.subarray(1));
  expect(await output).toEqual(["één", "two", "end"]);
});
"""


class NativeStream(test_events_native.NodeComparison):
    def compare_streams(self, scenarios):
        self.compare(HEADER + scenarios)

    def test_imports(self):
        self.check(
            """
            import { expect, test } from "vitest";
            import Stream, { Readable, Writable, Duplex, Transform, PassThrough, promises } from "node:stream";
            import bare from "stream";
            import * as api from "node:stream/promises";
            import { EventEmitter } from "node:events";
            test("constructors", () => {
              expect(bare).toBe(Stream);
              expect(require("node:stream").Readable).toBe(Readable);
              expect(require("stream/promises")).toBe(promises);
              expect(api.pipeline).toBe(promises.pipeline);
              expect(api.finished).toBe(promises.finished);
              const both = new Duplex();
              for (const type of [Readable, Writable, Duplex, Stream, EventEmitter])
                expect(both).toBeInstanceOf(type);
              expect(new Readable() instanceof Writable).toBe(false);
              expect(PassThrough()).toBeInstanceOf(Transform);
            });
            """,
            passed=1,
        )

    def test_readable_matches_node(self):
        self.compare_streams(r"""
const scenarios = {
  async flowing(log) {
    const r = watch(new Readable({ read() {} }), log);
    r.on("data", (chunk) => log("data", chunk));
    r.push("a"); r.push("b"); r.push(null);
    log("sync", r.readableFlowing);
    await once(r, "close");
    log(r.readableEnded, r.destroyed, r.readable);
  },
  async paused(log) {
    const r = new Readable({ highWaterMark: 4, read() {} });
    log(r.push("hello"), r.push("world"), r.read(3), r.readableLength, r.read(100));
    r.push(null);
    log(r.read(7), r.read());
    await once(r.on("end", () => log("end")), "close");
  },
  async decoding(log) {
    const text = Buffer.from("a€😀é");
    for (const encoding of ["utf8", "hex", "base64", "base64url", "latin1", "ascii", "utf16le"]) {
      const r = new Readable({ encoding, read() {} });
      for (const byte of text) r.push(Buffer.from([byte]));
      r.push(Buffer.from([0xe2, 0x82]));
      r.push(null);
      let all = "";
      for await (const part of r) all += part;
      log(r.readableEncoding, all);
    }
  },
  async objects(log) {
    const r = new Readable({ objectMode: true, read() {} });
    for (const value of [{ a: 1 }, "", 0, false, null]) r.push(value);
    log(r.readableHighWaterMark, r.readableLength, await r.toArray());
  },
  async from(log) {
    for (const source of [[1, "a"], "text", Buffer.from("raw"), new Set([1, 2]),
      (function* () { yield 1; yield Promise.resolve(2); })(), (async function* () { yield 3; })()])
      log(await Readable.from(source).toArray());
    const bytes = Readable.from(["ab", "cd"], { objectMode: false });
    log(bytes.readableObjectMode, await bytes.toArray());
    for (const bad of [null, 3, {}]) try { Readable.from(bad); } catch (error) { log(error); }
    await Readable.from([1, null]).toArray().catch((error) => log(error));
  },
  async fromCleanup(log) {
    for (const reason of [undefined, Error("cancelled")]) {
      const r = watch(Readable.from((async function* () {
        try { yield 1; yield 2; yield 3; } catch (error) { log("caught", error); throw error; }
        finally { log("cleaned up"); }
      })()), log);
      await once(r, "readable");
      r.destroy(reason);
      await sleep();
    }
  },
  async iteration(log) {
    const r = watch(Readable.from([1, 2, 3]), log);
    for await (const value of r) { log(value); break; }
    log(r.destroyed);
    const kept = Readable.from([1, 2, 3]);
    for await (const value of kept.iterator({ destroyOnReturn: false })) break;
    log(kept.destroyed, await kept.toArray());
    for (const reason of [Error("mid"), undefined]) {
      const broken = new Readable({ read() {} });
      setTimeout(() => broken.destroy(reason));
      try { for await (const _ of broken); } catch (error) { log(error); }
    }
  },
  async errors(log) {
    for (const act of [(r) => { r.push(null); r.push("late"); }, (r) => r.push(5),
      (r) => r.destroy(Error("chosen")), (r) => { r._read = () => { throw Error("in read"); }; r.resume(); }]) {
      const r = watch(new Readable({ read() {} }), log);
      act(r);
      log("returned");
      await sleep();
      log(r.destroyed, r.errored, r.readableAborted);
    }
    const bare = watch(new Readable(), log);
    bare.resume();
    await sleep();
  },
  async modes(log) {
    const r = new Readable({ read() {} });
    const listener = (chunk) => log("data", chunk);
    r.on("data", listener);
    r.push("a");
    await sleep();
    r.pause();
    r.push("b");
    await sleep();
    log(r.isPaused(), r.readableLength);
    r.unshift("first ");
    r.resume();
    await sleep();
    r.off("data", listener);
    r.on("readable", () => log("readable", r.read()));
    r.push("c");
    await sleep();
  },
};
""")

    def test_writable_matches_node(self):
        self.compare_streams(r"""
const scenarios = {
  async basic(log) {
    const w = sink(log);
    log(w.write("a", (error) => log("a done", error)), w.write("ff", "hex"));
    w.end("c", (error) => log("end done", error));
    log(w.writable, w.writableEnded, w.writableFinished);
    await once(w, "close");
    log(w.writableFinished, w.destroyed);
  },
  async backpressure(log) {
    const w = sink(log, { highWaterMark: 3, write(chunk, _, done) { log(String(chunk)); setTimeout(done); } });
    log(w.write("ab"), w.write("cd"), w.writableNeedDrain, w.writableLength);
    await once(w, "drain");
    w.end("z");
    await once(w, "close");
  },
  async corked(log) {
    const w = sink(log, { writev(chunks, done) { log("writev", chunks.map((c) => String(c.chunk))); done(); } });
    w.cork();
    w.write("a", () => log("a")); w.write("b", () => log("b"));
    log(w.writableCorked, w.writableLength);
    w.uncork();
    w.write("c");
    w.end();
    await once(w, "close");
  },
  async failures(log) {
    for (const delay of [false, true]) {
      const w = sink(log, { write(_, __, done) { delay ? setTimeout(done, 1, Error("disk")) : done(Error("disk")); } });
      w.write("a", (error) => log("first", error));
      w.write("b", (error) => log("second", error));
      w.end((error) => log("end", error));
      await sleep(4);
      log(w.errored, w.writable, w.writableAborted);
    }
    const thrower = sink(log, { write() { throw Error("sync"); } });
    try { thrower.write("a"); } catch (error) { log("caught", error); }
    const twice = sink(log, { write(_, __, done) { done(); done(); } });
    twice.write("a");
    await sleep();
  },
  async misuse(log) {
    const w = sink(log);
    for (const value of [null, undefined, 3, {}]) try { w.write(value); } catch (error) { log(error); }
    try { w.write("a", "bogus"); } catch (error) { log(error); }
    try { new Writable({ highWaterMark: -1 }); } catch (error) { log(error); }
    w.end();
    log(w.write("late", (error) => log("callback", error)));
    await sleep();
    w.end((error) => log("again", error));
    await sleep();
    const readOnly = sink(log);
    readOnly.pipe(new PassThrough());
    await sleep();
  },
  async final(log) {
    const w = sink(log, { final(done) { log("final"); setTimeout(done); } });
    w.end("a", () => log("end done"));
    await once(w, "close");
    sink(log, { final(done) { done(Error("flush failed")); } }).end((error) => log(error));
    await sleep();
  },
  async lifecycle(log) {
    const w = sink(log, {
      construct(done) { log("construct"); setTimeout(done); },
      destroy(error, done) { log("destroy", error); setTimeout(() => done(error)); },
    });
    w.write("a");
    log("queued");
    w.end();
    await once(w, "close");
  },
  async destroyed(log) {
    const w = sink(log, { write() {} });
    w.write("a", (error) => log("a", error));
    w.write("b", (error) => log("b", error));
    w.destroy(Error("gone"), (error) => log("destroy", error));
    w.destroy(Error("ignored"));
    await sleep();
    log(w.write("c", (error) => log("c", error)));
    await sleep();
  },
};
""")

    def test_connected_streams_match_node(self):
        self.compare_streams(r"""
const scenarios = {
  async pipe(log) {
    // Node versions differ in how often a full target pauses its source.
    const steady = (type, ...rest) => /drain|pause|resume/.test(type) || log(type, ...rest);
    let n = 0;
    const r = new Readable({ highWaterMark: 1, read() { this.push(n++ < 4 ? "c" + n : null); } });
    const w = sink(steady, { highWaterMark: 2, write(chunk, _, done) { log(String(chunk)); setTimeout(done); } });
    log(r.pipe(w) === w);
    await once(w, "close");
  },
  async unpipe(log) {
    const r = new Readable({ read() {} }), w = sink(log);
    r.pipe(w, { end: false });
    r.push("a");
    await sleep();
    r.unpipe(w);
    r.push("b");
    await sleep();
    log(r.readableFlowing, r.readableLength, w.writableEnded, w.listenerCount("error"));
  },
  async fanOut(log) {
    const a = [], b = [];
    const slow = collect(a, { objectMode: true, highWaterMark: 1, write(v, _, done) { a.push(v); setTimeout(done); } });
    const r = Readable.from([1, 2, 3]);
    r.pipe(slow);
    r.pipe(collect(b, { objectMode: true }));
    await once(slow, "finish");
    log(a, b);
  },
  async pipeErrors(log) {
    const r = new Readable({ read() {} });
    r.pipe(sink(log, { write(_, __, done) { done(Error("target")); } }));
    r.push("a");
    await sleep();
    log(r.destroyed, r.readableFlowing);
  },
  async transform(log) {
    const t = watch(new Transform({
      transform(chunk, encoding, done) { log(chunk, encoding); this.push("<"); done(null, String(chunk).toUpperCase()); },
      flush(done) { done(null, "!"); },
    }), log);
    t.write("a");
    t.end("b");
    log((await t.toArray()).join(""));
    const counted = new Transform({ readableObjectMode: true, transform(chunk, _, done) { done(null, { size: chunk.length }); } });
    counted.end("abc");
    log(await counted.toArray());
    const bad = watch(new Transform({ transform(_, __, done) { done(Error("parse")); } }), log);
    bad.write("x", (error) => log("callback", error));
    await sleep();
  },
  async passThrough(log) {
    const p = watch(new PassThrough({ highWaterMark: 2 }), log);
    log(p.write("a"), p.write("bc"), p.write("d"));
    log(p.readableLength, p.writableLength);
    p.end();
    log(String(Buffer.from((await p.toArray()).flatMap((c) => [...c]))));
  },
  async duplex(log) {
    const d = watch(new Duplex({ read() { this.push("in"); this.push(null); }, write(c, _, done) { log("out", c); done(); } }), log);
    d.on("data", (chunk) => log("data", chunk));
    await sleep();
    log(d.readable, d.writable, d.destroyed);
    d.end("x");
    await once(d, "close");
    const [client, server] = stream.duplexPair();
    server.on("data", (chunk) => server.write("re: " + chunk));
    client.write("ping");
    log(String((await once(client, "data"))[0]));
  },
  async subclasses(log) {
    class Numbers extends Readable {
      n = 0;
      _read() { this.push(this.n++ < 2 ? "n" + this.n : null); }
    }
    function Legacy() { Writable.call(this); this.seen = []; }
    Object.setPrototypeOf(Legacy.prototype, Writable.prototype);
    Legacy.prototype._write = function (chunk, _, done) { this.seen.push(String(chunk)); done(); };
    const w = new Legacy();
    await pipeline(new Numbers(), w);
    log(w.seen);
  },
};
""")

    def test_pipeline_and_finished_match_node(self):
        self.compare_streams(r"""
const attempt = (log, promise) => promise.then((value) => log("resolved", value), (error) => log("rejected", error));
const scenarios = {
  async success(log) {
    const out = [];
    await attempt(log, pipeline(Readable.from(["a", "b"]), new PassThrough({ objectMode: true }),
      async function* (source) { for await (const v of source) yield v + v; }, collect(out)));
    log(out);
    await attempt(log, pipeline(["a", "b"], async (source) => { let s = ""; for await (const v of source) s += v; return s; }));
    stream.pipeline(Readable.from(["c"]), collect(out), (error) => log("callback", error, out));
    await sleep(3);
  },
  async sourceFails(log) {
    const parts = [new Readable({ read() { this.destroy(Error("source")); } }), new PassThrough(), collect([])];
    await attempt(log, pipeline(...parts));
    await sleep();
    log(parts.map((s) => s.destroyed));
  },
  async middleFails(log) {
    const parts = [Readable.from(["a"]), new Transform({ transform(_, __, done) { done(Error("middle")); } }), collect([])];
    await attempt(log, pipeline(...parts));
    await sleep();
    log(parts.map((s) => s.destroyed));
  },
  async targetFails(log) {
    await attempt(log, pipeline(Readable.from(["a"]), collect([], { write(_, __, done) { done(Error("target")); } })));
    await attempt(log, pipeline(Readable.from(["a"]), collect([], { final(done) { done(Error("final")); } })));
    // The consumer's own error must win over the abort it causes upstream.
    const slow = new Readable({ objectMode: true, read() {} });
    slow.push(1);
    await attempt(log, pipeline(slow, new PassThrough({ objectMode: true }),
      async (source) => { for await (const _ of source) throw Error("consumer"); }));
  },
  async cutShort(log) {
    const r = new Readable({ read() {} }), w = collect([]);
    const done = pipeline(r, w);
    w.destroy();
    await attempt(log, done);
    log(r.destroyed);
  },
  async aborted(log) {
    const controller = new AbortController();
    const r = new Readable({ read() {} }), w = collect([]);
    const done = pipeline(r, w, { signal: controller.signal });
    controller.abort(Error("too slow"));
    await attempt(log, done);
    log(r.destroyed, w.destroyed);
    const owned = watch(new Readable({ signal: controller.signal, read() {} }), log);
    await sleep();
  },
  async destroyedTarget(log) {
    const w = new PassThrough();
    w.destroy();
    await attempt(log, pipeline(Readable.from(["a"]), w));
  },
  async keepOpen(log) {
    const out = [], w = collect(out);
    await pipeline(["a"], w, { end: false });
    log(out, w.writableEnded);
    await pipeline(["b"], w);
    log(out, w.writableEnded);
  },
  async finished(log) {
    const w = collect([]);
    await Promise.all([attempt(log, finished(w)), w.end("a")]);
    for (const reason of [Error("broken"), undefined]) {
      const r = new Readable({ read() {} });
      const done = attempt(log, finished(r));
      r.destroy(reason);
      await done;
      await attempt(log, finished(r));
    }
    const p = new PassThrough();
    stream.finished(p, { readable: false }, (error) => log("written", error));
    const stop = stream.finished(p, () => log("never"));
    stop();
    p.end();
    await sleep();
    log(p.destroyed);
  },
  invalid(log) {
    for (const run of [() => stream.pipeline(new PassThrough(), new PassThrough()), () => stream.pipeline(new PassThrough(), () => {}),
      () => stream.finished({}, () => {}), () => stream.finished(new PassThrough()), () => stream.addAbortSignal(1, new PassThrough())])
      try { log("accepted", run()); } catch (error) { log(error); }
  },
  async web(log) {
    const source = new ReadableStream({ start(c) { c.enqueue(new Uint8Array([65, 66])); c.close(); } });
    log(await Readable.fromWeb(source).toArray());
    const reader = Readable.toWeb(Readable.from([1, 2])).getReader();
    log(await reader.read(), await reader.read(), await reader.read());
  },
};
""")

    def test_duplex_stays_writable_after_iteration(self):
        self.check(
            """
            import { expect, test } from "vitest";
            import { Duplex } from "node:stream";
            test("half open", async () => {
              const written = [];
              const socket = new Duplex({
                read() { this.push("request"); this.push(null); },
                write(chunk, _, done) { written.push(String(chunk)); done(); },
              });
              for await (const chunk of socket) socket.write("re: " + chunk);
              expect(socket.destroyed).toBe(false);
              socket.end("bye");
              await new Promise((done) => socket.on("close", done));
              expect(written).toEqual(["re: request", "bye"]);
            });
            """,
            passed=1,
        )

    def test_deferred_events_run_after_promise_jobs(self):
        self.compare_streams(r"""
const scenarios = {
  async fromPromiseJob(log) {
    await null;
    new Readable({ read() {} }).on("close", () => log("close")).destroy();
    let job = Promise.resolve();
    for (let i = 0; i < 20; i++) job = job.then(() => i === 19 && log("jobs"));
    await sleep();
  },
  async fromTimer(log) {
    setTimeout(() => {
      new Readable({ read() {} }).on("close", () => log("close")).destroy();
      Promise.resolve().then(() => log("job"));
    });
    await sleep(3);
  },
};
""")

    def test_unsupported_features_are_explicit(self):
        errors = self.check(
            """
            import { test } from "vitest";
            import stream, { Duplex, PassThrough, Readable, Writable } from "node:stream";
            test("helpers", () => { Readable.from([1]).map((x) => x); });
            test("compose", () => { stream.compose(new PassThrough()); });
            test("duplex", () => { Duplex.from([]); });
            test("web writer", () => { Writable.toWeb(new PassThrough()); });
            test("web pipeline", async () => {
              await stream.promises.pipeline(["a"], new WritableStream());
            });
            """,
            failed=5,
        )
        for error in errors:
            self.assertIn("is unsupported by the native runtime", error)

    def test_uncaught_errors_and_stalls_fail(self):
        for body, message in (
            ('new PassThrough().destroy(Error("disk full")); await sleep();', "Error: disk full"),
            ('new PassThrough().emit("error", Error("direct"));', "Error: direct"),
            ('await once(new PassThrough(), "data");', "Promise did not settle"),
        ):
            with self.subTest(message), TemporaryDirectory() as root:
                Path(root, "case.test.ts").write_text(
                    """
                    import { test } from "vitest";
                    import { once } from "node:events";
                    import { PassThrough } from "node:stream";
                    const sleep = () => new Promise((done) => setTimeout(done, 1));
                    test("uncaught", async () => { TEST_BODY });
                    """.replace("TEST_BODY", body)
                )
                report = self.native(root)
                self.assertEqual((report["passed"], report["failed"]), (0, 1), report)
                self.assertIn(message, report["errors"][0])

    def test_services_break_and_repair(self):
        # The same session covers the module loader that reruns use.
        edits = (
            ("mail", '"..")', '".")'),
            ("pool", "this.idle++; ", ""),
            ("tool output", 'output.setEncoding("utf8");', ""),
            ("storage", "text.slice(3)]", "text.slice(4)]"),
        )
        with TemporaryDirectory() as root:
            service = Path(root, "service.ts")
            service.write_text(SERVICE)
            Path(root, "service.test.ts").write_text(SERVICE_TEST)
            report = self.native(root)
            self.assertEqual((report["passed"], report["failed"]), (4, 0), report)
            proc = subprocess.Popen(
                [test_runtime.BIN, "--native", "--json", "--stdin"],
                cwd=root,
                env={**os.environ, "PATH": ""},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )

            def rerun(source):
                service.write_text(source)
                print(file=proc.stdin, flush=True)
                row = json.loads(proc.stdout.readline())
                self.assertEqual(row["engine"], "blood", row)
                return row

            try:
                self.assertEqual(rerun(SERVICE)["passed"], 4)
                for name, old, new in edits:
                    with self.subTest(broken=name):
                        self.assertEqual(SERVICE.count(old), 1)
                        broken = SERVICE.replace(old, new)
                        single = rerun(broken)
                        self.assertEqual((single["passed"], single["failed"]), (3, 1), single)
                        self.assertIn(f" > {name}: ", single["errors"][0])
                        self.assertEqual(self.native(root)["failed"], 1)
                        fixed = rerun(SERVICE)
                        self.assertEqual((fixed["passed"], fixed["failed"]), (4, 0), fixed)
            finally:
                proc.stdin.close()
                proc.wait(timeout=10)
                proc.stdout.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
