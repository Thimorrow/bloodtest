"""Differential tests for node:zlib stream classes and ES6 subclassing."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

ALL_CLASSES = [
    "Gzip", "Gunzip", "Deflate", "Inflate",
    "DeflateRaw", "InflateRaw", "Unzip",
    "BrotliCompress", "BrotliDecompress",
    "ZstdCompress", "ZstdDecompress",
]


class ZlibClassesSubclass(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "zlib-classes.test.mjs"

    def run_js(self, code, tool="bloodjs", *args, status=0):
        self.entry.write_text(code)
        run = subprocess.run(
            [ROOT / tool if tool in ("bloodjs", "bloodrun") else tool, *args, self.entry],
            cwd=self.entry.parent,
            env={**os.environ, "PATH": ""},
            timeout=15,
            capture_output=True,
            text=True,
        )
        self.assertEqual(run.returncode, status, f"{tool} failed:\nstdout={run.stdout}\nstderr={run.stderr}")
        return run

    def compare(self, code):
        outputs = {}
        for tool in ("bloodjs", "bloodrun", *([NODE] if NODE else [])):
            with self.subTest(tool=tool):
                outputs[tool] = self.run_js(code, tool).stdout
        if NODE:
            self.assertEqual(outputs["bloodjs"], outputs[NODE])
            self.assertEqual(outputs["bloodrun"], outputs[NODE])
        else:
            self.assertEqual(outputs["bloodjs"], outputs["bloodrun"])
        return json.loads(outputs["bloodjs"])

    def test_all_eleven_classes_exposed_with_node24_metadata(self):
        names = json.dumps(ALL_CLASSES)
        code = f"""
            import z from "node:zlib";
            import bare from "zlib";
            import * as ns from "node:zlib";
            import {{ createRequire }} from "node:module";
            const require = createRequire(import.meta.url);
            const cjs = require("zlib");
            const names = {names};
            const rows = names.map(name => {{
                const C = z[name];
                const d = Object.getOwnPropertyDescriptor(z, name);
                return [
                    name,
                    typeof C,
                    C.name,
                    C.length,
                    C === bare[name],
                    C === ns[name],
                    C === cjs[name],
                    d.enumerable,
                    d.writable,
                    d.configurable,
                ];
            }});
            console.log(JSON.stringify(rows));
        """
        rows = self.compare(code)
        self.assertEqual(len(rows), 11)
        for name, typ, cname, length, eq_bare, eq_ns, eq_cjs, enum_, writ, cfg in rows:
            self.assertEqual(
                (name, typ, cname, length, eq_bare, eq_ns, eq_cjs, enum_, writ, cfg),
                (name, "function", name, 1, True, True, True, True, True, True),
            )

    def test_direct_construction_instanceof_and_factories(self):
        names = json.dumps(ALL_CLASSES)
        code = f"""
            import z from "node:zlib";
            import {{ Transform, Duplex, Readable, Writable, Stream }} from "node:stream";
            import {{ EventEmitter }} from "node:events";
            const names = {names};
            const rows = names.map(name => {{
                const C = z[name];
                const inst = new C();
                const other = z[name === "Gzip" ? "DeflateRaw" : "Gzip"];
                const row = [
                    name,
                    inst instanceof C,
                    inst instanceof other,
                    inst instanceof Transform,
                    inst instanceof Duplex,
                    inst instanceof Readable,
                    inst instanceof Writable,
                    inst instanceof Stream,
                    inst instanceof EventEmitter,
                    inst.constructor === C,
                ];
                inst.destroy();
                return row;
            }});
            const f = z.createDeflateRaw();
            const g = z.createGzip();
            rows.push([
                "factory",
                f instanceof z.DeflateRaw,
                f instanceof z.Gzip,
                f instanceof Transform,
                f instanceof Duplex,
                f instanceof Readable,
                f instanceof Writable,
                f instanceof Stream,
                f instanceof EventEmitter,
                f.constructor === z.DeflateRaw,
            ]);
            f.destroy();
            g.destroy();
            console.log(JSON.stringify(rows));
        """
        rows = self.compare(code)
        for row in rows:
            self.assertEqual(row[1:], [True, False, True, True, True, True, True, True, True], row)

    def test_zstd_classes_require_new(self):
        code = """
            import z from "node:zlib";
            const out = [];
            for (const name of ["ZstdCompress", "ZstdDecompress"]) {
                try {
                    const s = z[name]();
                    s.destroy();
                    out.push("missed");
                } catch (e) {
                    out.push(e.name);
                }
            }
            console.log(JSON.stringify(out));
        """
        self.assertEqual(self.compare(code), ["TypeError", "TypeError"])

    def test_all_eleven_codecs_roundtrip_via_new(self):
        code = """
            import z from "node:zlib";
            function pipePair(enc, dec, parts) {
                return new Promise((resolve, reject) => {
                    const out = [];
                    enc.on("error", reject);
                    dec.on("error", reject);
                    dec.on("data", c => out.push(c));
                    dec.on("end", () => resolve(Buffer.concat(out).toString("utf8")));
                    enc.pipe(dec);
                    for (let i = 0; i < parts.length - 1; i++) enc.write(parts[i]);
                    enc.end(parts[parts.length - 1]);
                });
            }
            async function main() {
                const payload = ["hello ", Buffer.from("zlib "), "classes 🦊"];
                const results = await Promise.all([
                    pipePair(new z.Gzip({ level: 1 }), new z.Gunzip(), payload),
                    pipePair(new z.Deflate(), new z.Inflate(), payload),
                    pipePair(new z.DeflateRaw(), new z.InflateRaw(), payload),
                    pipePair(new z.Gzip(), new z.Unzip(), payload),
                    pipePair(new z.Deflate(), new z.Unzip(), payload),
                    pipePair(new z.BrotliCompress(), new z.BrotliDecompress(), payload),
                    pipePair(new z.ZstdCompress(), new z.ZstdDecompress(), payload),
                ]);
                console.log(JSON.stringify(results));
            }
            main();
        """
        self.assertEqual(self.compare(code), ["hello zlib classes 🦊"] * 7)

    def test_deflate_crc32_stream_subclass(self):
        code = """
            import { createRequire } from "node:module";
            import { Transform, Duplex, Readable, Writable, Stream } from "node:stream";
            import { EventEmitter } from "node:events";
            const require = createRequire(import.meta.url);
            const { DeflateRaw, inflateRawSync } = require("zlib");

            function crc32Update(crc, buf) {
                let c = (crc ^ 0xffffffff) >>> 0;
                for (let i = 0; i < buf.length; i++) {
                    c ^= buf[i];
                    for (let k = 0; k < 8; k++) {
                        c = (c & 1) ? ((c >>> 1) ^ 0xedb88320) : (c >>> 1);
                    }
                }
                return (c ^ 0xffffffff) >>> 0;
            }

            class DeflateCRC32Stream extends DeflateRaw {
                constructor(options) {
                    super(options);
                    this.rawSize = 0;
                    this.compressedSize = 0;
                    this.crc = 0;
                    this.pushes = 0;
                    this.writes = 0;
                }
                push(chunk, encoding) {
                    this.pushes += 1;
                    if (chunk) {
                        this.compressedSize += chunk.length;
                    }
                    return super.push(chunk, encoding);
                }
                write(chunk, encoding, cb) {
                    this.writes += 1;
                    if (chunk) {
                        const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, encoding);
                        this.rawSize += buf.length;
                        this.crc = crc32Update(this.crc, buf);
                    }
                    return super.write(chunk, encoding, cb);
                }
                digestHex() {
                    return this.crc.toString(16).padStart(8, "0");
                }
            }

            async function main() {
                const s = new DeflateCRC32Stream({ level: 6 });
                const chunks = [];
                const done = new Promise((resolve, reject) => {
                    s.on("error", reject);
                    s.on("data", c => chunks.push(c));
                    s.on("end", () => resolve());
                });
                s.write("alpha ");
                s.write(Buffer.from("beta "));
                s.end("gamma");
                await done;
                const compressed = Buffer.concat(chunks);
                const inflated = inflateRawSync(compressed).toString("utf8");
                console.log(JSON.stringify({
                    inflated,
                    rawSize: s.rawSize,
                    compressedMatch: s.compressedSize === compressed.length && compressed.length > 0,
                    writes: s.writes,
                    sawPush: s.pushes > 0,
                    crc: s.digestHex(),
                    proto: [
                        s instanceof DeflateCRC32Stream,
                        s instanceof DeflateRaw,
                        s instanceof Transform,
                        s instanceof Duplex,
                        s instanceof Readable,
                        s instanceof Writable,
                        s instanceof Stream,
                        s instanceof EventEmitter,
                    ],
                }));
            }
            main();
        """
        result = self.compare(code)
        self.assertEqual(result["inflated"], "alpha beta gamma")
        self.assertEqual(result["rawSize"], len("alpha beta "))
        self.assertTrue(result["compressedMatch"])
        self.assertTrue(result["sawPush"])
        self.assertEqual(result["proto"], [True] * 8)

    def test_subclass_super_methods_and_implicit_ctor(self):
        code = """
            import z from "node:zlib";
            class BareDeflate extends z.Deflate {
                tag = "bare";
            }
            class WrappedGunzip extends z.Gunzip {
                constructor(opts) {
                    super(opts);
                    this.seen = [];
                }
                on(ev, fn) {
                    if (this.seen) this.seen.push("on:" + ev);
                    return super.on(ev, fn);
                }
                emit(ev, ...args) {
                    if (this.seen) this.seen.push("emit:" + ev);
                    return super.emit(ev, ...args);
                }
                write(chunk, enc, cb) {
                    if (this.seen) this.seen.push("write");
                    return super.write(chunk, enc, cb);
                }
                end(chunk, enc, cb) {
                    if (this.seen) this.seen.push("end");
                    return super.end(chunk, enc, cb);
                }
                flush(kind, cb) {
                    if (this.seen) this.seen.push("flush");
                    return super.flush(kind, cb);
                }
                pipe(dest) {
                    if (this.seen) this.seen.push("pipe");
                    return super.pipe(dest);
                }
            }

            async function main() {
                const bare = new BareDeflate();
                const bareOut = [];
                const bareDone = new Promise((resolve, reject) => {
                    bare.on("error", reject);
                    bare.on("data", c => bareOut.push(c));
                    bare.on("end", () => resolve());
                });
                bare.end("implicit");
                await bareDone;

                const gz = z.gzipSync("wrapped payload");
                const dec = new WrappedGunzip();
                const decOut = [];
                const decDone = new Promise((resolve, reject) => {
                    dec.on("error", reject);
                    dec.on("data", c => decOut.push(c));
                    dec.on("end", () => resolve());
                });
                dec.emit("custom", 7);
                dec.write(gz.subarray(0, 6));
                await new Promise(resolve => dec.flush(resolve));
                dec.end(gz.subarray(6));
                await decDone;

                console.log(JSON.stringify({
                    bareTag: bare.tag,
                    bareText: z.inflateSync(Buffer.concat(bareOut)).toString("utf8"),
                    bareInstance: bare instanceof BareDeflate && bare instanceof z.Deflate,
                    decText: Buffer.concat(decOut).toString("utf8"),
                    hasCustomEmit: dec.seen.includes("emit:custom"),
                    hasWrite: dec.seen.includes("write"),
                    hasFlush: dec.seen.includes("flush"),
                    hasEnd: dec.seen.includes("end"),
                    hasOnData: dec.seen.includes("on:data"),
                }));
            }
            main();
        """
        result = self.compare(code)
        self.assertEqual(result["bareTag"], "bare")
        self.assertEqual(result["bareText"], "implicit")
        self.assertTrue(result["bareInstance"])
        self.assertEqual(result["decText"], "wrapped payload")
        self.assertTrue(result["hasCustomEmit"])
        self.assertTrue(result["hasWrite"])
        self.assertTrue(result["hasFlush"])
        self.assertTrue(result["hasEnd"])
        self.assertTrue(result["hasOnData"])

    def test_subclass_pipe_lifecycle_and_errors(self):
        code = """
            import z from "node:zlib";
            class SubEnc extends z.BrotliCompress {
                constructor(opts) { super(opts); this.count = 0; }
                push(chunk, enc) {
                    if (chunk) this.count += chunk.length;
                    return super.push(chunk, enc);
                }
            }
            class SubDec extends z.BrotliDecompress {
                constructor(opts) { super(opts); this.count = 0; }
                push(chunk, enc) {
                    if (chunk) this.count += chunk.length;
                    return super.push(chunk, enc);
                }
            }
            async function main() {
                const enc = new SubEnc();
                const dec = new SubDec();
                const before = [enc.destroyed, enc.closed, enc.readable, enc.writable, enc.readableEnded, enc.writableEnded, enc.writableFinished];
                const parts = [];
                const done = new Promise((resolve, reject) => {
                    enc.on("error", reject);
                    dec.on("error", reject);
                    dec.on("data", c => parts.push(c));
                    dec.on("end", () => resolve());
                });
                enc.pipe(dec);
                enc.end("brotli subclass pipe!");
                await done;
                await new Promise(resolve => queueMicrotask(() => queueMicrotask(resolve)));
                const after = [enc.destroyed, enc.closed, enc.readable, enc.writable, enc.readableEnded, enc.writableEnded, enc.writableFinished];

                const closer = new z.DeflateRaw();
                const closeOrder = [];
                await new Promise(resolve => {
                    closer.on("close", () => closeOrder.push(["event", closer.closed, closer.destroyed]));
                    closer.close(() => { closeOrder.push(["cb", closer.closed, closer.destroyed]); resolve(); });
                });

                const bad = new z.InflateRaw();
                const errCode = await new Promise(resolve => {
                    bad.on("error", e => resolve(e.code));
                    bad.end(Buffer.from([0xff, 0xff, 0xff]));
                });

                const late = new z.DeflateRaw();
                const lateErr = await new Promise(resolve => {
                    late.on("error", e => resolve(e.code));
                    late.end("ok");
                    late.write("after");
                });

                console.log(JSON.stringify({
                    text: Buffer.concat(parts).toString("utf8"),
                    encPos: enc.count > 0,
                    decCount: dec.count,
                    before,
                    after,
                    closeOrder,
                    errCode,
                    lateErr,
                }));
            }
            main();
        """
        result = self.compare(code)
        self.assertEqual(result["text"], "brotli subclass pipe!")
        self.assertTrue(result["encPos"])
        self.assertEqual(result["decCount"], len("brotli subclass pipe!"))
        self.assertEqual(result["before"], [False, False, True, True, False, False, False])
        self.assertEqual(result["after"], [True, True, False, False, True, True, True])
        self.assertEqual(result["closeOrder"], [["event", True, True], ["cb", True, True]])
        self.assertEqual(result["errCode"], "Z_DATA_ERROR")
        self.assertEqual(result["lateErr"], "ERR_STREAM_WRITE_AFTER_END")

    def test_reset_and_invalid_options(self):
        code = """
            import z from "node:zlib";
            async function main() {
                const s = new z.DeflateRaw();
                s.reset();
                const chunks = [];
                const done = new Promise((resolve, reject) => {
                    s.on("error", reject);
                    s.on("data", c => chunks.push(c));
                    s.on("end", () => resolve());
                });
                s.end("after reset");
                await done;

                let rangeCode = "";
                try {
                    new z.DeflateRaw({ level: 42 });
                } catch (e) {
                    rangeCode = e.code;
                }
                console.log(JSON.stringify({
                    text: z.inflateRawSync(Buffer.concat(chunks)).toString("utf8"),
                    rangeCode,
                }));
            }
            main();
        """
        result = self.compare(code)
        self.assertEqual(result["text"], "after reset")
        self.assertEqual(result["rangeCode"], "ERR_OUT_OF_RANGE")

    def test_failure_propagates_in_test_runner(self):
        code = """
            import test from "node:test";
            import assert from "node:assert/strict";
            import z from "node:zlib";
            class Sub extends z.DeflateRaw {
                constructor(opts) { super(opts); this.count = 0; }
                push(chunk, enc) { if (chunk) this.count += chunk.length; return super.push(chunk, enc); }
            }
            test("must fail", async () => {
                const s = new Sub();
                const chunks = [];
                await new Promise((resolve, reject) => {
                    s.on("error", reject);
                    s.on("data", c => chunks.push(c));
                    s.on("end", resolve);
                    s.end("abc");
                });
                assert.equal(s.count, 99999);
            });
        """
        run = self.run_js(code, "bloodjs", "--test", "--json", status=1)
        report = json.loads(run.stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1))
        self.assertIn("must fail", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
