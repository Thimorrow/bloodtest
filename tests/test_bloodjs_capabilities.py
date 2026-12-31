"""Offline cross-runtime probes for byte codecs, streams, timers and virtual metadata."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TOOLS = (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood"))
PRELUDE = """
import test from "node:test";
import assert from "node:assert/strict";
import {Buffer} from "node:buffer";
"""


class Capabilities(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "probe.test.mjs"

    def run_script(self, tool, source, *args, status=0):
        self.file.write_text(source, encoding="utf-8")
        result = subprocess.run(
            [tool, *args, self.file.name], cwd=self.root, timeout=20, umask=0o022,
            capture_output=True, text=True,
            env={"PATH": "", "HOME": str(self.root), "TMPDIR": str(self.root),
                 "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(result.returncode, status, result)
        return result.stdout

    def suite(self, source, error="", node=True):
        failed = int(bool(error))
        source = PRELUDE + source
        if NODE and node:
            text = self.run_script(NODE, source, "--test", status=failed)
            if error:
                self.assertIn(error, text)
        for tool, mode in TOOLS:
            with self.subTest(tool=tool, error=error):
                report = json.loads(self.run_script(ROOT / tool, source, mode, "--json", status=failed))
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 1 - failed, failed, 0], report)
                if error:
                    self.assertIn(error, report["errors"][0])

    def test_string_decoder_and_buffer_bindings(self):
        (self.root / "bindings.cjs").write_text("""
            module.exports = {
              bare: require("string_decoder").StringDecoder,
              full: require("node:string_decoder").StringDecoder,
              constants: require("node:buffer").constants,
              short: require("buffer").constants
            };
        """)
        self.suite("""
            import {StringDecoder} from "node:string_decoder";
            import * as buffer from "node:buffer";
            import {constants} from "buffer";
            import api from "./bindings.cjs";
            test("incremental", () => {
                assert.equal(StringDecoder, api.bare);
                assert.equal(StringDecoder, api.full);
                assert.equal(constants, buffer.constants);
                assert.equal(api.constants, constants);
                assert.equal(api.short, constants);
                assert.ok(constants.MAX_LENGTH >= 4294967296);
                assert.equal(constants.MAX_STRING_LENGTH, 536870888);
                const d = new StringDecoder();
                assert.equal(d.encoding, "utf8");
                assert.ok(d instanceof StringDecoder);
                assert.equal(d.write(Buffer.from([240,159])), "");
                assert.equal(d.write(new Uint8Array([152,128,226])), "😀");
                assert.equal(d.end(), "�");
                assert.equal(d.end(Buffer.from("again")), "again");
                const u = new StringDecoder("ucs-2");
                assert.equal(u.encoding, "utf16le");
                assert.equal(u.write(Buffer.from([61,216])), "");
                assert.equal(u.end(Buffer.from([0,222,1])), "😀");
                assert.throws(() => new StringDecoder("unknown"));
                assert.throws(() => d.write(null));
                for (const name of ["base64","base64url","ascii","hex","latin1","binary","utf8"]) {
                    const bytes = Buffer.from([251,255,1,65,194,163,1]);
                    const decoder = new StringDecoder(name);
                    let out = "";
                    for (let i=0; i<bytes.length; i++) out += decoder.write(bytes.subarray(i,i+1));
                    assert.equal(out + decoder.end(), bytes.toString(name));
                }
            });
        """)

    def test_codecs_and_error_callbacks(self):
        self.suite("""
            import z, {constants, brotliCompress, brotliDecompress} from "node:zlib";
            import {brotliCompressSync} from "zlib";
            test("zlib callbacks", async () => {
                assert.equal(constants, z.constants);
                assert.equal(constants.Z_FINISH, 4);
                assert.equal(constants.BROTLI_PARAM_QUALITY, 1);
                const text = "synthetic 🦊 ".repeat(100);
                const bytes = brotliCompressSync(text);
                assert.ok(Buffer.isBuffer(bytes));
                assert.ok(bytes.length < Buffer.byteLength(text));
                assert.equal(z.brotliDecompressSync(bytes).toString(), text);
                assert.equal(z.brotliDecompressSync(brotliCompressSync("")).length, 0);
                assert.throws(() => z.brotliDecompressSync(bytes, {maxOutputLength: 4}));
                assert.throws(() => z.createGzip({level: 10}));
                assert.throws(() => z.createBrotliCompress({params:{99:1}}));
                assert.throws(() => z.createBrotliCompress({params:{1:"bad"}}));
                assert.throws(() => z.inflateSync(Buffer.from("bad")));
                let sync = true;
                const promise = new Promise((resolve,reject) => {
                    brotliCompress(text, (e,b) => {
                        assert.equal(sync, false);
                        assert.equal(e, null);
                        brotliDecompress(b, (err,out) => {
                            if (err) reject(err);
                            else resolve(out.toString());
                        });
                    });
                });
                sync = false;
                assert.equal(await promise, text);
                const failure = await new Promise(resolve => {
                    brotliDecompress(Buffer.from([255]), e => resolve(e instanceof Error));
                });
                assert.equal(failure, true);
            });
        """)

    def test_stream_codecs(self):
        for encoder, decoder in (("Gzip", "Gunzip"), ("Deflate", "Inflate"),
                                 ("DeflateRaw", "InflateRaw"), ("BrotliCompress", "BrotliDecompress")):
            with self.subTest(encoder=encoder):
                self.suite("""
                    import z from "node:zlib";
                    test("transform pipe", async () => {
                        const src = z.createENCODER();
                        const dst = z.createDECODER();
                        const parts = [];
                        const done = new Promise((resolve,reject) => {
                            src.on("error", reject);
                            dst.once("error", reject);
                            dst.on("data", chunk => parts.push(chunk));
                            dst.on("end", () => resolve(Buffer.concat(parts).toString()));
                        });
                        assert.equal(src.pipe(dst), dst);
                        assert.equal(src.write("alpha "), true);
                        src.write(Buffer.from("🦊"));
                        src.end(" omega");
                        assert.equal(await done, "alpha 🦊 omega");
                    });
                """.replace("ENCODER", encoder).replace("DECODER", decoder))

    @unittest.skipUnless(NODE, "Node required for cross-decoding")
    def test_binary_wire_formats(self):
        for compress, decompress in (("gzip", "gunzip"), ("deflate", "inflate"),
                                     ("deflateRaw", "inflateRaw"), ("brotliCompress", "brotliDecompress")):
            with self.subTest(codec=compress):
                script = """
                    import {Buffer} from "node:buffer";
                    import z from "node:zlib";
                    const input = Buffer.from("00ff010002fe" + "414243".repeat(900) + "f0", "hex");
                    console.log(z.COMPRESSSync(input).toString("hex"));
                """.replace("COMPRESS", compress)
                baseline = self.run_script(NODE, script).strip()
                for binary in ("bloodjs", "bloodrun"):
                    actual = self.run_script(ROOT / binary, script).strip()
                    verify = """
                        import z from "node:zlib";
                        import {Buffer} from "node:buffer";
                        console.log(z.DECODESync(Buffer.from("DATA","hex")).toString("hex"));
                    """.replace("DECODE", decompress)
                    self.assertEqual(self.run_script(NODE, verify.replace("DATA", actual)).strip(),
                                     "00ff010002fe" + "414243" * 900 + "f0")
                self.suite("""
                    import z from "node:zlib";
                    test("consume Node stream", () => {
                        const output = z.DECODESync(Buffer.from("DATA","hex"));
                        assert.equal(output.toString("hex"), "00ff010002fe" + "414243".repeat(900) + "f0");
                    });
                """.replace("DECODE", decompress).replace("DATA", baseline))

    @unittest.skipUnless(NODE, "Node required for cross-decoding")
    def test_brotli_windows_and_lengths(self):
        encode = """
            import z from "node:zlib";
            const data = "example".repeat(360);
            for (let bits=10; bits<=24; bits++) {
                const bytes = z.brotliCompressSync(data,{params:{1: 5, 2: bits}});
                console.log(bytes.toString("hex"));
            }
            for (const size of [17,22,38,70,102,134,198,326,582,1094,2118,65536,65538]) {
                console.log(z.brotliCompressSync("x".repeat(size+2)).toString("hex"));
            }
        """
        for binary in ("bloodjs", "bloodrun"):
            frames = self.run_script(ROOT / binary, encode).splitlines()
            self.assertEqual(len(frames), 28)
            verify = """
                import z from "node:zlib";
                import assert from "node:assert/strict";
                const frames = FRAMES;
                const sizes = [17,22,38,70,102,134,198,326,582,1094,2118,65536,65538];
                for (let i=0; i<frames.length; i++) {
                    const expected = i<15 ? "example".repeat(360) : "x".repeat(sizes[i-15]+2);
                    assert.equal(z.brotliDecompressSync(Buffer.from(frames[i],"hex")).toString(), expected);
                }
            """
            self.run_script(NODE, verify.replace("FRAMES", json.dumps(frames)))

    def test_writable_and_pipe(self):
        self.suite("""
            import {WritableStream as WS, WritableStreamDefaultWriter, WritableStreamDefaultController,
                    TransformStream as TS} from "node:stream/web";
            test("queue, backpressure, release, pipe", async () => {
                assert.equal(WS, globalThis.WritableStream);
                const log = [];
                let controller;
                const sink = {
                    start(c) { controller = c; },
                    async write(x,c) {
                        assert.equal(this, sink);
                        assert.equal(c, controller);
                        log.push("begin" + x);
                        await Promise.resolve();
                        log.push("end" + x);
                    },
                    close() { log.push("done"); }
                };
                const s = new WS(sink, {highWaterMark: 3, size(x) { return x.length; }});
                assert.ok(controller instanceof WritableStreamDefaultController);
                assert.equal(controller.signal.aborted, false);
                const w = s.getWriter();
                assert.ok(w instanceof WritableStreamDefaultWriter);
                assert.equal(s.locked, true);
                assert.throws(() => s.getWriter());
                const a = w.write("xy");
                const b = w.write("z");
                assert.equal(w.desiredSize, 0);
                await w.ready;
                await a;
                await b;
                assert.equal(w.desiredSize, 3);
                await w.close();
                await w.closed;
                w.releaseLock();
                assert.equal(s.locked, false);
                assert.throws(() => w.desiredSize);
                assert.deepEqual(log, ["beginxy","endxy","beginz","endz","done"]);
                const input = new ReadableStream({start(c) { c.enqueue(2); c.enqueue(4); c.close(); }});
                const transform = new TS({transform(x,c) { c.enqueue(x*2); }, flush(c) { c.enqueue(9); }});
                const out = [];
                const dest = new WS({write(v) { out.push(v); },close() { out.push("closed"); }});
                await input.pipeThrough(transform).pipeTo(dest);
                assert.deepEqual(out, [4,8,9,"closed"]);
                assert.equal(dest.locked, false);
                assert.equal(input.locked, false);
            });
        """)

    def test_stream_errors(self):
        self.suite("""
            test("abort and failure propagation", async () => {
                let controller, reason;
                const w = new WritableStream({
                    start(c) { controller = c; },
                    abort(r) { reason = r; }
                }).getWriter();
                const error = new Error("stop");
                const closed = w.closed.catch(e => e);
                await w.abort(error);
                assert.equal(await closed, error);
                assert.equal(reason, error);
                assert.equal(controller.signal.reason, error);
                assert.equal(w.desiredSize, null);
                const dst = new WritableStream({write() { throw error; }});
                const src = new ReadableStream({start(c) { c.enqueue(1); }, cancel(e) { reason = e; }});
                reason = null;
                assert.equal(await src.pipeTo(dst).catch(e => e), error);
                assert.equal(reason, error);
                assert.equal(src.locked, false);
                assert.equal(dst.locked, false);
                const controlled = new WritableStream({start(c) { controller = c; }});
                const writer = controlled.getWriter();
                controller.error(error);
                assert.equal(await writer.closed.catch(e => e), error);
                assert.equal(await writer.write(2).catch(e => e), error);
            });
        """)

    def test_transform_backpressure_and_cancel(self):
        self.suite("""
            test("transform demand and cancellation", async () => {
                let transformed = false, cancelled;
                const t = new TransformStream({
                    transform(x,c) { transformed = true; c.enqueue(x); },
                    cancel(r) { cancelled = r; }
                });
                const w = t.writable.getWriter();
                const r = t.readable.getReader();
                const write = w.write("item");
                await Promise.resolve();
                await Promise.resolve();
                assert.equal(transformed, false);
                const chunk = await r.read();
                assert.equal(chunk.value, "item");
                await write;
                assert.equal(transformed, true);
                const reason = new Error("cancel");
                const failed = w.closed.catch(e => e);
                await r.cancel(reason);
                assert.equal(await failed, reason);
                assert.equal(cancelled, reason);
                const a = new AbortController();
                const source = new ReadableStream({cancel(e) { cancelled = e; }});
                let aborted;
                const sink = new WritableStream({abort(e) { aborted = e; }});
                const done = source.pipeTo(sink,{signal:a.signal}).catch(e => e);
                a.abort("stop");
                assert.equal(await done, "stop");
                assert.equal(aborted, "stop");
                assert.equal(cancelled, "stop");
                assert.equal(source.locked, false);
                assert.equal(sink.locked, false);
            });
        """)

    def test_stream_error_and_partial_output(self):
        self.suite("""
            import z from "node:zlib";
            test("partial output, errors and pipe cleanup", async () => {
                const gzip = z.createGzip();
                const first = new Promise((resolve,reject) => {
                    gzip.once("data", chunk => resolve(chunk.length));
                    gzip.on("error", reject);
                });
                gzip.write("synthetic");
                assert.ok((await first) > 0);
                gzip.end();
                const bad = z.createGunzip();
                const failure = new Promise(resolve => {
                    bad.once("error", err => resolve(err.code));
                });
                bad.end(Buffer.from("invalid"));
                assert.equal(await failure,"Z_DATA_ERROR");
            });
        """)

    def test_abort_timeout_and_any(self):
        self.suite("""
            test("abort reasons and listeners", async () => {
                const a = new AbortController();
                const b = new AbortController();
                const s = AbortSignal.any([a.signal,b.signal,a.signal]);
                let count = 0;
                s.addEventListener("abort", () => count++);
                const token = {label: "one"};
                b.abort(token);
                a.abort("two");
                assert.equal(count, 1);
                assert.equal(s.reason, token);
                assert.equal(AbortSignal.any([s,a.signal]).reason, token);
                assert.equal(AbortSignal.any([]).aborted, false);
                assert.throws(() => AbortSignal.any([a.signal,{}]));
                assert.throws(() => AbortSignal.timeout(-1));
                assert.throws(() => AbortSignal.timeout("1"));
                const timeout = AbortSignal.timeout(2);
                const combined = AbortSignal.any([timeout]);
                assert.equal(timeout.aborted, false);
                // Node's timeout is unreferenced. Keep the Node test alive.
                if (typeof setTimeout === "function") setTimeout(() => {}, 15);
                await new Promise(resolve => combined.addEventListener("abort", () => resolve()));
                assert.equal(combined.reason, timeout.reason);
                assert.ok(timeout.reason instanceof DOMException);
                assert.equal(timeout.reason.name, "TimeoutError");
                assert.equal(timeout.reason.code, 23);
            });
        """)

    def test_readline_questions_and_async_lines(self):
        self.suite(r"""
            import {Readable, Writable} from "node:stream";
            import {createInterface} from "node:readline/promises";
            import promises from "readline/promises";
            import {stdin} from "node:process";
            test("answers from a finite stream", async () => {
                assert.equal(promises.createInterface, createInterface);
                assert.equal(stdin, process.stdin);
                assert.equal(stdin.isTTY === true, false);
                assert.equal(stdin.fd, 0);
                let prompt = "";
                const output = new Writable({ write(chunk, _, next) {
                    prompt += chunk.toString();
                    next();
                }});
                const reader = createInterface({
                    input: Readable.from(["te", "st\r\n"]), output, terminal:false,
                });
                const answer = reader.question("name? ");
                assert.equal(answer instanceof Promise, true);
                assert.equal(await answer, "test");
                assert.equal(prompt, "name? ");
                reader.close();
                reader.close();
                let error;
                try { await reader.question("after?"); } catch (e) { error = e; }
                assert.equal(error.code, "ERR_USE_AFTER_CLOSE");
                const lines = [];
                const multi = createInterface({input: Readable.from(["first\ns", "econd\r", "\n\nla", "st"])});
                for await (const line of multi) lines.push(line);
                assert.deepEqual(lines, ["first", "second", "", "last"]);
            });
        """)

    def test_virtual_creation_modes(self):
        self.suite("""
            import fs from "node:fs";
            import * as fsp from "node:fs/promises";
            import {tmpdir} from "node:os";
            test("creation modes and existing paths", async () => {
                const dir = fs.mkdtempSync(tmpdir()+"/modes-");
                const sub = dir+"/store", nested = sub+"/data";
                const bits = path => fs.statSync(path).mode & 0o777;
                await fsp.mkdir(nested, {recursive:true, mode:0o700});
                assert.equal(bits(sub), 0o700);
                assert.equal(bits(nested), 0o700);
                fs.mkdirSync(nested, {recursive:true, mode:0o755});
                assert.equal(bits(nested), 0o700);
                fs.mkdirSync(dir+"/other", "710");
                assert.equal(bits(dir+"/other"), 0o710);
                const f = nested+"/note";
                await fsp.writeFile(f, "a", {mode:0o600, encoding:"utf8"});
                assert.equal(bits(f), 0o600);
                fs.writeFileSync(f, "b", {mode:0o777});
                await fsp.appendFile(f, "c", {mode:"644"});
                assert.equal(fs.readFileSync(f,"utf8"), "bc");
                assert.equal(bits(f), 0o600);
                fs.appendFileSync(f+"2", "d", {mode:"640"});
                assert.equal(bits(f+"2"), 0o640);
                fs.writeFileSync(f+"3", "x", {mode:0});
                assert.equal(bits(f+"3"), 0);
                assert.throws(() => fs.writeFileSync(f,"edited",{mode:"888"}));
                assert.throws(() => fs.mkdirSync(dir+"/bad",{mode:-1}));
                assert.equal(fs.existsSync(dir+"/bad"), false);
                assert.equal(fs.readFileSync(f,"utf8"), "bc");
                fs.rmSync(dir,{recursive:true});
            });
        """)

    def test_virtual_creation_mask(self):
        self.suite("""
            import fs from "node:fs";
            import {tmpdir} from "node:os";
            test("creation mask", () => {
                const dir = fs.mkdtempSync(tmpdir()+"/mask-");
                fs.mkdirSync(dir+"/new", 0o777);
                assert.equal(fs.statSync(dir+"/new").mode & 0o777, 0o755);
                fs.writeFileSync(dir+"/file","data",{mode:"666"});
                assert.equal(fs.statSync(dir+"/file").mode & 0o777, 0o644);
                const fd = fs.openSync(dir+"/via-fd", "w", 0o666);
                assert.equal(fs.fstatSync(fd).mode & 0o777, 0o644);
                fs.closeSync(fd);
                fs.rmSync(dir,{recursive:true});
            });
        """, node=False)

    def test_virtual_metadata(self):
        self.suite("""
            import fs from "node:fs";
            import * as fsp from "node:fs/promises";
            import {tmpdir} from "node:os";
            test("link and target metadata", async () => {
                const dir = fs.mkdtempSync(tmpdir()+"/meta-");
                const file = dir + "/data", link = dir + "/alias";
                fs.writeFileSync(file, "body");
                fs.chmodSync(file,"640");
                fs.chownSync(file,-1,-1);
                fs.symlinkSync("data",link);
                assert.equal(fs.readlinkSync(link),"data");
                assert.equal(fs.readlinkSync(link,"buffer").toString(),"data");
                assert.equal(fs.lstatSync(link).isSymbolicLink(),true);
                assert.equal(fs.statSync(link).isFile(),true);
                assert.equal(fs.statSync(link).mode & 511,416);
                assert.equal(fs.readFileSync(link,"utf8"),"body");
                fs.utimesSync(link,100,200);
                fs.lutimesSync(link,300,400);
                assert.equal(fs.statSync(file).mtimeMs,200000);
                assert.equal(fs.lstatSync(link).mtimeMs,400000);
                await fsp.chmod(link,384);
                await fsp.chown(file,-1,-1);
                await fsp.utimes(file,new Date(1000),new Date(2000));
                await fsp.lutimes(link,3,4);
                assert.equal(fs.statSync(file).atimeMs,1000);
                assert.equal(fs.statSync(file).mode & 511,384);
                assert.equal(fs.lstatSync(link).atimeMs,3000);
                await fsp.symlink("alias",dir+"/chain");
                assert.equal(await fsp.readlink(dir+"/chain"),"alias");
                assert.equal(fs.readFileSync(dir+"/chain","utf8"),"body");
                let sync = true;
                const read = new Promise((resolve,reject) => {
                    fs.readlink(link,(err,value) => {
                        assert.equal(sync,false);
                        if (err) reject(err); else resolve(value);
                    });
                });
                sync = false;
                assert.equal(await read,"data");
                fs.unlinkSync(link);
                assert.equal(fs.existsSync(file),true);
                assert.equal(fs.existsSync(dir+"/chain"),false);
                fs.rmSync(dir,{recursive:true});
            });
        """)

    def test_callback_metadata(self):
        self.suite("""
            import fs from "node:fs";
            import {tmpdir} from "node:os";
            test("callbacks and synchronous argument errors", async () => {
                const dir = fs.mkdtempSync(tmpdir()+"/callback-");
                const file = dir + "/data", link = dir + "/link";
                fs.writeFileSync(file, "body");
                assert.throws(() => fs.chmod(file, "9", () => {}));
                assert.throws(() => fs.chown(file, -2, 0, () => {}));
                assert.throws(() => fs.symlink("data", link, "bad", () => {}));
                assert.throws(() => fs.readlink(link, "bad", () => {}));
                const missing = await new Promise(resolve => fs.readlink(link,e => resolve(e.code)));
                assert.equal(missing,"ENOENT");
                const cb = (resolve,reject) => e => { if (e) reject(e); else resolve(); };
                await new Promise((resolve,reject) => fs.symlink("data",link,cb(resolve,reject)));
                await new Promise((resolve,reject) => fs.chmod(link,384,cb(resolve,reject)));
                await new Promise((resolve,reject) => fs.chown(link,-1,-1,cb(resolve,reject)));
                await new Promise((resolve,reject) => fs.utimes(link,1,2,cb(resolve,reject)));
                await new Promise((resolve,reject) => fs.lutimes(link,3,4,cb(resolve,reject)));
                assert.equal(fs.readlinkSync(link,{encoding:"hex"}),"64617461");
                assert.equal(fs.statSync(file).mode & 511,384);
                assert.equal(fs.statSync(file).mtimeMs,2000);
                assert.equal(fs.lstatSync(link).mtimeMs,4000);
                fs.rmSync(dir,{recursive:true});
            });
        """)

    def test_sandbox_and_loop(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        probe = Path(outside.name).resolve() / "host"
        probe.write_text("unchanged")
        before = probe.stat()
        self.suite("""
            import fs from "node:fs";
            import {tmpdir} from "node:os";
            const host = HOST;
            test("roots only", async () => {
                const link = tmpdir()+"/escape";
                fs.symlinkSync(host,link);
                for (const path of [host,link]) {
                    assert.throws(() => fs.writeFileSync(path,"x"),{code:"EACCES"});
                    assert.throws(() => fs.chmodSync(path,0),{code:"EACCES"});
                    assert.throws(() => fs.chownSync(path,1,2),{code:"EACCES"});
                    assert.throws(() => fs.utimesSync(path,10,20),{code:"EACCES"});
                }
                assert.throws(() => fs.symlinkSync("x",host+"-link"),{code:"EACCES"});
                assert.throws(() => fs.readlinkSync(host),{code:"EINVAL"});
                fs.unlinkSync(link);
                fs.writeFileSync(tmpdir()+"/file","x");
                const {uid,gid} = fs.statSync(tmpdir()+"/file");
                fs.chownSync(tmpdir()+"/file",uid,gid);
                assert.equal(fs.statSync(tmpdir()+"/file").uid,uid);
                fs.symlinkSync("escape",link);
                const code = await fs.promises.stat(link).catch(e => e.code);
                assert.equal(code,"ELOOP");
            });
        """.replace("HOST", json.dumps(str(probe))), node=False)
        after = probe.stat()
        self.assertEqual([p.name for p in probe.parent.iterdir()], ["host"])
        self.assertEqual(probe.read_text(), "unchanged")
        self.assertEqual((after.st_mode, after.st_mtime_ns, after.st_uid, after.st_gid),
                         (before.st_mode, before.st_mtime_ns, before.st_uid, before.st_gid))

    def test_failure_then_repair(self):
        fixture = """
            import z from "node:zlib";
            test("downstream assertion", async () => {
                const stream = new ReadableStream({start(c) { c.enqueue("actual"); c.close(); }});
                await stream.pipeTo(new WritableStream({write(x) {
                    const output = z.brotliDecompressSync(z.brotliCompressSync(x));
                    assert.equal(output.toString(), "wrong", "deliberate codec mismatch");
                }}));
            });
        """
        self.suite(fixture, "deliberate codec mismatch")
        self.suite(fixture.replace('"wrong"', '"actual"'))
