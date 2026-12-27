"""Offline legacy Stream inheritance and pipe controls for the standalone CLIs."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = [ROOT / "bloodjs", ROOT / "bloodrun"]
NODE = shutil.which("node")
IMPORTS = """
import Stream, {Stream as Named, Duplex, Transform, Writable, PassThrough} from "node:stream";
import EventEmitter from "events";
"""


class NodeStream(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.write("case.mjs", IMPORTS + source)
        self.cli(TOOLS[0], "--check", "case.mjs")
        for tool in TOOLS + ([NODE] if NODE else []):
            with self.subTest(tool=tool):
                result = self.cli(tool, "case.mjs")
                self.assertEqual(result.stdout, expected, result)

    def test_import_identity_and_inheritance(self):
        self.compare("""
            import Bare from "stream";
            import * as ns from "node:stream";
            import * as bare from "stream";
            console.log(Stream === Named, Stream.Stream === Named, ns.default === Bare,
                        bare.Stream === Named, Stream.name, Stream.length);
            console.log(Stream.EventEmitter === EventEmitter, Object.getPrototypeOf(Stream) === EventEmitter,
                        Object.getPrototypeOf(Stream.prototype) === EventEmitter.prototype,
                        Object.getPrototypeOf(Writable) === Stream, Stream.prototype.on === EventEmitter.prototype.on);
            console.log(Stream.Writable === Writable, Stream.Duplex === Duplex,
                        Stream.Transform === Transform, Stream.PassThrough === PassThrough);
            for (const C of [Stream, Writable, Duplex, Transform, PassThrough]) {
                const s = new C();
                console.log(s.constructor === C, s instanceof EventEmitter, s instanceof Named, C.Stream === Stream);
            }
            const s = new Stream({});
            console.log(s.readable, s.writable, typeof s.write, typeof s.end, typeof s.pipe);
            Stream.Transform = null;
            console.log(Bare.Transform, ns.Transform === Transform, bare.Transform === Transform);
        """, "true true true true Stream 1\ntrue true true true true\n" + "true true true true\n" * 6
             + "undefined undefined undefined undefined function\nnull true true\n")

    def test_commonjs_and_transpiled_receivers(self):
        self.write("legacy.cjs", """
            const S = require("node:stream");
            const {Stream, PassThrough} = require("stream");
            const EE = require("node:events");
            function Relay() { S.call(this); }
            Relay.prototype = Object.create(Stream.prototype);
            Relay.prototype.constructor = Relay;
            class Out extends Stream { send(data) { return super.emit("data", data); } }
            module.exports = {S, Stream, PassThrough, EE, Relay, Out};
        """)
        self.compare("""
            import lib from "./legacy.cjs";
            console.log(lib.S === Stream, lib.Stream === Named, lib.EE === EventEmitter, lib.PassThrough === PassThrough);
            const s = new lib.Relay();
            const t = new lib.Out();
            console.log(s instanceof Stream, s instanceof EventEmitter, t instanceof Stream);
            s.once("chunk", function (v) { console.log(this === s, v); });
            t.on("data", s.emit.bind(s, "chunk"));
            console.log(t.send(7), t.send(8));
            const other = Object.create(Stream.prototype);
            Stream.apply(other, []);
            other.on("x", x => console.log(x));
            Stream.prototype.emit.apply(other, ["x", "applied"]);
        """, "true true true true\ntrue true true\ntrue 7\ntrue true\napplied\n")

    def test_listener_order_forwarding_and_isolation(self):
        self.compare("""
            class Adapter extends Stream {
                constructor(input) {
                    super();
                    input.on("data", this.emit.bind(this, "payload"));
                    input.once("end", () => super.emit("end"));
                }
            }
            const input = new EventEmitter();
            const s = new Adapter(input);
            const other = new Adapter(new EventEmitter());
            function first(item, n) { console.log("first", this === s, item === value, n); }
            const value = {id: 4};
            s.on("payload", (x, n) => console.log("last", x.id, n));
            s.prependOnceListener("payload", first);
            console.log(s.listeners("payload")[0] === first, other.listenerCount("payload"), Stream.listenerCount(s, "payload"));
            input.emit("data", value, 1);
            input.emit("data", value, 2);
            const cb = () => console.log("done");
            s.on("end", cb).on("extra", cb).off("end", cb).once("end", cb);
            console.log(s.eventNames().join(","));
            input.emit("end");
            input.emit("end");
            console.log(s.eventNames().join(","));
        """, "true 0 2\nfirst true true 1\nlast 4 1\nlast 4 2\npayload,extra,end\ndone\npayload,extra\n")

    def test_pipe_backpressure_and_cleanup(self):
        self.compare("""
            class Source extends Stream {
                readable = true;
                pause() { console.log("pause"); }
                resume() { console.log("resume"); }
            }
            class Sink extends Stream {
                writable = true;
                write(obj) { console.log("write", this === dst, obj === item); return false; }
                end() { console.log("end"); src.emit("close"); }
                destroy() { console.log("destroy"); }
            }
            const src = new Source();
            const dst = new Sink();
            const item = {};
            dst.on("pipe", function (from) { console.log("pipe", from === src, this === dst); });
            console.log(Stream.prototype.pipe.call(src, dst) === dst);
            console.log(src.emit("data", item));
            dst.emit("drain");
            src.readable = false;
            dst.emit("drain");
            dst.writable = false;
            src.emit("data", item);
            src.emit("end");
            console.log(src.emit("close"), src.emit("data", item), dst.emit("drain"), src.eventNames().length);
            console.log(dst.eventNames().join(","));
        """, "pipe true true\ntrue\nwrite true true\npause\ntrue\nresume\nend\nfalse false false 0\npipe\n")

    def test_pipe_fanout_close_and_keep_open(self):
        self.compare("""
            class Sink extends Stream {
                constructor(label) { super(); this.label = label; this.writable = true; }
                write(chunk) { console.log(this.label, chunk); }
                end() { console.log("end", this.label); }
                destroy() { console.log("destroy", this.label); }
            }
            const s = new Stream();
            const a = s.pipe(new Sink("a"));
            const b = s.pipe(new Sink("b"), {end:false});
            const c = s.pipe(new Sink("c"));
            s.emit("data", 1);
            a.emit("close");
            console.log(s.listenerCount("data"), a.listenerCount("drain"));
            s.emit("data", 2);
            s.emit("close");
            s.emit("end");
            console.log(s.listenerCount("data"), b.listenerCount("error"), c.listenerCount("drain"));
            s.pipe(b, {end:false});
            s.emit("end");
            console.log(s.emit("data", 3));
        """, "a 1\nb 1\nc 1\n2 0\nb 2\nc 2\ndestroy c\n0 0 0\nfalse\n")

    def test_pipe_error_order_and_exception_identity(self):
        self.compare("""
            for (const endpoint of ["source", "dest"]) {
                const s = new Stream();
                const d = new Stream();
                const owner = endpoint === "source" ? s : d;
                const err = new Error(endpoint);
                owner.once("error", function(e) {
                    console.log(e === err, this === owner, s.listenerCount("data"), d.listenerCount("drain"));
                });
                s.pipe(d);
                owner.emit("error", err);
                s.pipe(d);
                try { owner.emit("error", err); }
                catch (e) { console.log(e === err, e.message, s.emit("data", 1), d.emit("drain")); }
            }
        """, "true true 0 0\ntrue source false false\ntrue true 0 0\ntrue dest false false\n")

    def test_chain_to_pass_through_and_writable_callbacks(self):
        self.compare("""
            const s = new Stream();
            const middle = new PassThrough();
            const sink = new Writable({
                write(chunk, enc, cb) { console.log("got", chunk.toString(), enc); cb(); },
                final(cb) { console.log("final"); cb(); }
            });
            sink.once("finish", () => console.log("finished", sink.writableFinished));
            sink.once("close", () => console.log("closed", sink.closed));
            console.log(s.pipe(middle).pipe(sink) === sink);
            s.emit("data", "one");
            s.emit("data", "two");
            s.emit("end");
            console.log("done", middle.writableEnded);
        """, "true\ngot one buffer\ngot two buffer\ndone true\nfinal\nfinished true\nclosed true\n")

    def test_unhandled_errors_bad_destinations_and_cycles(self):
        for source, message in (
            ('const s = new Stream(); s.pipe(new Stream()); s.emit("error", new Error("pipe-fault"));', "pipe-fault"),
            ('const d = new Stream(); new Stream().pipe(d); d.emit("error", new Error("sink-fault"));', "sink-fault"),
            ('new Stream().pipe({});', "not callable"),
            ('new Stream({captureRejections:true});', "Unsupported EventEmitter options"),
            ("""
                const s = new Stream();
                const d = new Stream();
                d.writable = true;
                d.write = chunk => s.emit("data", chunk);
                s.pipe(d);
                s.emit("data", 42);
            """, "recursion limit"),
        ):
            self.write("bad.mjs", IMPORTS + source + 'console.log("unexpected");')
            for tool in TOOLS:
                with self.subTest(tool=tool, message=message):
                    result = self.cli(tool, "bad.mjs", status=1)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_lazy_commonjs_finish_failure_and_repair(self):
        self.write("send.cjs", """
            module.exports = function send(done) {
                const S = require("node:stream");
                const src = new S();
                const sink = new S.Writable({write(chunk, enc, cb) { cb(); }});
                sink.once("finish", done);
                src.pipe(sink);
                src.emit("data", "hello");
                src.emit("end");
            };
        """)
        source = """
            import send from "./send.cjs";
            import {test} from "node:test";
            test("finish", () => {
                send(() => { console.log("finished"); });
            });
        """
        for fault in (False, True, False):
            self.write("case.test.mjs", source.replace('console.log("finished")', 'throw new Error("finish-fault")')
                       if fault else source)
            for tool in TOOLS:
                with self.subTest(tool=tool, fault=fault):
                    result = self.cli(tool, "--test", "--json", "case.test.mjs", status=int(fault))
                    report = json.loads(result.stdout)
                    self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                                     ("bloodjs", int(not fault), int(fault), 0), report)
                    if fault:
                        self.assertIn("finish-fault", report["errors"][0])
                    else:
                        self.assertIn("finished", report["logs"][0])

    def test_three_file_forwarding_failure_and_repair(self):
        source = """
            import Stream from "node:stream";
            export class Relay extends Stream {
                constructor(source: Stream) {
                    super();
                    source.on("data", (chunk: string) => this.emit("data", chunk.toUpperCase()));
                    source.once("end", this.emit.bind(this, "end"));
                }
            }
        """
        files = []
        for i, word in enumerate(["first", "second", "third"]):
            files.append(f"relay{i}.test.ts")
            self.write(files[-1], """
                import {test, expect} from "vitest";
                import {Stream, Writable} from "stream";
                import {Relay} from "./relay";
                test("forward", () => {
                    const source = new Stream();
                    const out = [];
                    const sink = new Writable({write(chunk, enc, done) { out.push(chunk.toString()); done(); }});
                    const relay = new Relay(source);
                    expect(relay.pipe(sink)).toBe(sink);
                    source.emit("data", "WORD");
                    source.emit("end");
                    expect(sink.writableEnded).toBe(true);
                    expect(out).toEqual(["EXPECTED"]);
                    expect(relay.listenerCount("data")).toBe(0);
                });
            """.replace("WORD", word).replace("EXPECTED", word.upper()))
        for fault in (False, True, False):
            self.write("relay.ts", source.replace("toUpperCase", "toLowerCase") if fault else source)
            for tool in TOOLS:
                for flags in ([], ["--serial"]):
                    with self.subTest(tool=tool, fault=fault, flags=flags):
                        result = self.cli(tool, "--test", "--json", *flags, *files, status=int(fault))
                        report = json.loads(result.stdout)
                        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                         ["bloodjs", 3, 0 if fault else 3, 3 if fault else 0, 0], report)
                        self.assertEqual(len(report["errors"]), 3 if fault else 0, report)
                        for error in report["errors"]:
                            self.assertIn("toEqual", error)
