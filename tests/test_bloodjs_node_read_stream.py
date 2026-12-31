"""Read-only, bounded standalone fs.ReadStream tests with local Node controls."""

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
import fs, {ReadStream, createReadStream} from "node:fs";
import * as other from "fs";
import {Stream} from "node:stream";
import {EventEmitter} from "events";
"""


class NodeReadStream(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.write("simple", "abcdefghi")
        self.write("data", "aé漢🌊xBC")

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, body, expected):
        self.write("case.mjs", IMPORTS + body)
        self.cli(TOOLS[0], "--check", "case.mjs")
        for tool in TOOLS + ([NODE] if NODE else []):
            with self.subTest(tool=tool):
                result = self.cli(tool, "case.mjs")
                self.assertEqual(result.stdout, expected, result)
                self.assertEqual(result.stderr, "")

    def test_import_identity_subclass_and_utf8_boundaries(self):
        self.compare("""
            import bare, {ReadStream as Named} from "fs";
            class Child extends ReadStream {
                constructor(path, opts) { super(path, opts); this.label = 42; }
                describe() { return this.path + ":" + this.label; }
            }
            const s = new Child("data", {highWaterMark:2, encoding:"utf8", flags:"r"});
            console.log(s instanceof Child, s instanceof ReadStream, s instanceof EventEmitter, s instanceof Stream,
                        fs.ReadStream === ReadStream, other.ReadStream === ReadStream, bare.ReadStream === Named);
            console.log(s.path, s.flags, s.start, s.end, s.readableHighWaterMark, s.readableEncoding,
                        s.bytesRead, s.pending, s.fd === null, s.readable, s.readableFlowing, s.autoClose);
            s.once("open", fd => console.log("open", typeof fd, s.fd === fd, s.pending));
            s.on("ready", () => console.log("ready", s.describe()));
            s.on("data", function(chunk) { console.log("data", this === s, chunk, s.bytesRead); });
            s.on("end", () => console.log("end", s.readableEnded, s.destroyed, s.closed, s.bytesRead));
            s.on("close", () => console.log("close", s.readableEnded, s.destroyed, s.closed, s.bytesRead, s.fd === null));
        """, "true true true true true true true\ndata r undefined Infinity 2 utf8 0 true true true null true\n"
             "open number true false\nready data:42\ndata true a 2\ndata true é 4\ndata true 漢 6\n"
             "data true 🌊 10\ndata true xB 12\ndata true C 13\nend true false false 13\nclose true true true 13 true\n")

    def test_factory_inclusive_range_and_readable(self):
        self.compare("""
            const s = fs.createReadStream("data", {start:1, end:5, highWaterMark:2});
            console.log(s instanceof ReadStream, s.constructor === ReadStream, ReadStream.name, ReadStream.length,
                        fs.createReadStream === other.createReadStream, s.start, s.end, s.pos);
            s.on("readable", () => {
                let c;
                console.log("readable", s.readableLength, s.bytesRead, s.pos);
                while ((c = s.read()) !== null) console.log(c.toString("hex"), c.length, Buffer.isBuffer(c));
            });
            s.on("end", () => console.log("end"));
            s.on("close", () => console.log("close", s.read()));
        """, "true true ReadStream 2 true 1 5 1\nreadable 2 2 3\nc3a9 2 true\nreadable 2 4 5\ne6bc 2 true\n"
             "readable 1 5 6\na2 1 true\nreadable 0 5 6\nend\nclose null\n")

    def test_sized_reads_across_chunks(self):
        self.compare("""
            const s = createReadStream("simple", {highWaterMark:2, end:7});
            console.log(s.read(0));
            s.on("readable", () => {
                let c;
                while ((c = s.read(3)) !== null) console.log(c.toString());
            });
            s.once("close", () => console.log(s.bytesRead, s.readableEnded));
        """, "null\nabc\ndef\ngh\n8 true\n")

    def test_pause_resume_and_destroy_prevent_extra_chunks(self):
        self.compare("""
            const s = ReadStream("simple", {highWaterMark:2});
            s.on("resume", () => console.log("resume"));
            s.on("pause", () => console.log("pause"));
            s.on("data", x => {
                console.log(x.toString(), s.bytesRead);
                if (s.bytesRead === 2) { s.pause(); console.log(s.isPaused()); s.resume(); }
                if (s.bytesRead === 6) { s.destroy(); s.destroy(); }
            });
            s.on("end", () => console.log("unexpected end"));
            s.on("close", () => console.log("close", s.readableEnded, s.bytesRead, s.closed, s.destroyed));
        """, "resume\nab 2\npause\ntrue\nresume\ncd 4\nef 6\nclose false 6 true true\n")

    def test_close_before_open_reports_premature_close(self):
        self.compare("""
            const s = new fs.ReadStream("simple");
            for (const event of ["open", "ready", "data", "end", "close"]) s.on(event, () => console.log(event));
            s.close(function (err) { console.log(this === s, err.code, s.bytesRead); });
            console.log(s.destroyed, s.closed);
        """, "true false\nopen\nready\nclose\ntrue ERR_STREAM_PREMATURE_CLOSE 0\n")

    def test_pipe_into_writable(self):
        self.compare("""
            import {Writable} from "stream";
            const sink = new Writable({
                write(chunk, enc, done) { console.log("write", chunk.toString(), enc); done(); }
            });
            sink.on("finish", () => console.log("finish"));
            const s = createReadStream("simple", {highWaterMark:3});
            s.on("close", () => console.log("closed", s.bytesRead));
            console.log(s.pipe(sink) === sink);
        """, "true\nwrite abc buffer\nwrite def buffer\nwrite ghi buffer\nfinish\nclosed 9\n")

    def test_set_encoding_file_url_and_eof(self):
        self.compare("""
            const path = new URL("./data", import.meta.url);
            const s = new ReadStream(path, {highWaterMark:1, start:1, end:5});
            console.log(s.setEncoding("utf-8") === s, s.readableEncoding);
            s.on("data", x => console.log(typeof x, x));
            s.on("close", () => {
                const empty = createReadStream(path, {start:999});
                empty.on("data", () => console.log("unexpected data"));
                empty.on("end", () => console.log(empty.bytesRead, empty.readableEnded));
            });
        """, "true utf8\nstring é\nstring 漢\n0 true\n")

    def test_missing_and_explicit_error_identity(self):
        self.compare("""
            const s = new ReadStream("missing");
            s.on("error", err => console.log(err.code, err.path, err.syscall, s.closed, s.destroyed, s.errored === err));
            s.on("close", () => {
                console.log("close", s.readableEnded, s.bytesRead, s.pending);
                const e = new Error("cancel");
                const r = createReadStream("simple");
                r.on("error", err => console.log(err === e, r.errored === err));
                r.on("close", () => console.log("cancelled", r.readableEnded, r.bytesRead));
                r.destroy(e);
            });
        """, "ENOENT missing open true true true\nclose false 0 true\ntrue true\ncancelled false 0\n")

    def test_range_validation(self):
        self.compare("""
            for (const opts of [{start:-1}, {end:1.5}, {start:3,end:2}, {highWaterMark:-1}]) {
                try { new ReadStream("simple", opts); }
                catch (e) { console.log(e.name, e.code); }
            }
        """, "RangeError ERR_OUT_OF_RANGE\n" * 3 + "TypeError ERR_INVALID_ARG_VALUE\n")

    def test_immutable_input_and_private_chunks(self):
        self.write("case.mjs", IMPORTS + """
            const s = createReadStream("simple", {start:1,end:4,highWaterMark:2});
            s.path = "missing";
            s.flags = "w";
            s.start = 0;
            s.on("data", chunk => {
                console.log(chunk.toString(), chunk.buffer.byteLength);
                chunk[0] = 0;
            });
            s.on("end", () => console.log(s.bytesRead));
        """)
        for tool in TOOLS:
            self.assertEqual(self.cli(tool, "case.mjs").stdout, "bc 2\nde 2\n4\n")
        self.assertEqual((self.root / "simple").read_bytes(), b"abcdefghi")
        self.assertFalse((self.root / "missing").exists())

    def test_unsupported_options_temp_namespace_and_limits(self):
        with open(self.root / "large", "wb") as large:
            large.truncate(268435457)
        for call, reason in (
            ('createReadStream("simple",{flags:"w"})', "option 'flags'"),
            ('new ReadStream("simple",{flags:"r+"})', "option 'flags'"),
            ('new ReadStream("simple",{fd:3})', "option 'fd'"),
            ('createReadStream("simple",{fs:{}})', "option 'fs'"),
            ('createReadStream("simple",{autoClose:false})', "option 'autoClose'"),
            ('createReadStream("simple",{encoding:"hex"})', "option 'encoding'"),
            (f'new ReadStream({json.dumps(str(self.root / "absent" / "virtual"))})', "ENOENT"),
            ('createReadStream("large",{start:1,end:2}).on("error",()=>{})', "256 MiB maximum"),
            ('new ReadStream("missing")', "ENOENT"),
            ('createReadStream("simple").on("data",()=>{throw new Error("listener-fault")})', "listener-fault"),
        ):
            self.write("bad.mjs", IMPORTS + 'try { ' + call + '; } catch (e) { console.log("caught"); }')
            for tool in TOOLS:
                with self.subTest(tool=tool, call=call):
                    result = self.cli(tool, "bad.mjs", status=1)
                    self.assertIn(reason, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual((self.root / "simple").read_bytes(), b"abcdefghi")

    def test_typed_shared_reader_failure_and_repair(self):
        self.write("reader.ts", """
            import {ReadStream} from "node:fs";
            export class Reader extends ReadStream {
                constructor(file: string) { super(file, {start:1, end:6, highWaterMark:2}); }
                collect() {
                    return new Promise((resolve, reject) => {
                        let text = "";
                        this.on("data", chunk => { text += chunk.toString(); });
                        this.on("error", reject);
                        this.once("close", () => resolve(text));
                    });
                }
            }
        """)
        files = ["one.test.ts", "two.test.ts"]
        for file in files:
            self.write(file, """
                import {test, expect} from "vitest";
                import {Reader} from "./reader";
                import fs from "fs";
                test("read bytes", async () => {
                    const stream = new Reader("input");
                    expect(stream instanceof fs.ReadStream).toBe(true);
                    const text = await stream.collect();
                    expect(stream.bytesRead).toBe(6);
                    expect(stream.closed).toBe(true);
                    expect(text).toBe("ABCDEF");
                });
            """)
        for fault in (False, True, False):
            self.write("input", "!ABCXEF!" if fault else "!ABCDEF!")
            for tool in TOOLS:
                for flags in ([], ["--serial"]):
                    with self.subTest(tool=tool, fault=fault, flags=flags):
                        proc = self.cli(tool, "--test", "--json", *flags, *files, status=int(fault))
                        report = json.loads(proc.stdout)
                        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                         ["bloodjs", 2, 0 if fault else 2, 2 if fault else 0, 0], report)
                        self.assertEqual(len(report["errors"]), 2 if fault else 0)
                        for error in report["errors"]:
                            self.assertIn("ABCXEF", error)
                            self.assertIn("ABCDEF", error)

    def test_named_only_node_test_callback_failures_are_reported(self):
        self.write("events.test.mjs", """
            import {test} from "node:test";
            import {ReadStream} from "node:fs";
            test("callback", () => {
                const r = new ReadStream("simple");
                r.on("data", () => { throw new Error("read-fault"); });
            });
            test("independent", () => {
                new ReadStream("data").on("end", () => console.log("drained")).resume();
            });
        """)
        for tool in TOOLS:
            report = json.loads(self.cli(tool, "--test", "--json", "events.test.mjs", status=1).stdout)
            self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 1, 1, 1, 0], report)
            self.assertIn("read-fault", report["errors"][0])
            self.assertTrue(report["logs"][0].endswith(" > drained"))

    def test_legacy_constructor_call_and_apply(self):
        self.compare("""
            function Source(file) { ReadStream.call(this, file, "utf8"); }
            Source.prototype = Object.create(ReadStream.prototype);
            Source.prototype.constructor = Source;
            const source = new Source("simple");
            console.log(source instanceof Source, source instanceof ReadStream);
            source.on("data", chunk => console.log(typeof chunk, chunk));
            source.on("close", () => {
                const other = Object.create(ReadStream.prototype);
                ReadStream.apply(other, ["simple", {start:2, end:3}]);
                other.on("data", chunk => console.log(Buffer.isBuffer(chunk), chunk.toString()));
            });
        """, "true true\nstring abcdefghi\ntrue cd\n")

    def test_exact_file_limit_and_independent_chunk_buffers(self):
        (self.root / "limit").write_bytes(bytes(2097152))
        self.compare("""
            const s = createReadStream("limit");
            let size = 0;
            let chunks = 0;
            s.on("data", chunk => {
                if (chunk[0] !== 0 || !Buffer.isBuffer(chunk)) throw new Error("invalid binary chunk");
                chunk[0] = 123;
                size += chunk.length;
                chunks++;
            });
            s.on("end", () => console.log(chunks, size, s.bytesRead));
        """, "32 2097152 2097152\n")
        self.assertEqual((self.root / "limit").read_bytes(), bytes(2097152))
