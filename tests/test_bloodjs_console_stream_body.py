"""Differential tests for node:console, builtin descriptors, err.stack, and streaming bodies."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
BLOODTEST = Path(__file__).resolve().parents[1] / "bloodtest"
NODE = shutil.which("node")


class ConsoleStreamBody(unittest.TestCase):
    def execute(self, binary, filename, files, *flags, status=0):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, content in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            result = subprocess.run(
                [binary, *flags, filename], cwd=tmp, text=True, capture_output=True,
                env={"PATH": "", "HOME": tmp}, timeout=15,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code, filename="case.mjs", extra_files=None):
        files = {filename: code}
        if extra_files:
            files.update(extra_files)
        ref = self.execute(NODE, filename, files)
        actual = self.execute(BIN, filename, files)
        self.assertEqual(actual.stdout, ref.stdout, f"stdout mismatch\n--- ACTUAL ---\n{actual.stdout}\n--- NODE ---\n{ref.stdout}")
        self.assertEqual(actual.stderr, ref.stderr)

    def test_node_console_esm_and_formatting(self):
        self.compare(r"""
            import consoleMod, { Console, log as modLog } from "node:console";
            import { Writable } from "node:stream";
            console.log(typeof Console, typeof consoleMod.log, typeof consoleMod.table, typeof modLog);
            const out = [];
            const err = [];
            const makeSink = (target) => new Writable({
                write(chunk, _enc, cb) { target.push(chunk.toString()); cb(); },
            });
            const c = new Console({ stdout: makeSink(out), stderr: makeSink(err), colorMode: false, groupIndentation: 2 });
            c.log("hi %s %d %i %f %%", "world", 42, "7px", 3.5);
            c.info("info", 1, true);
            c.debug("dbg");
            c.warn("warn %s", "msg");
            c.error("err %j", { a: 1 });
            c.assert(true, "should not print");
            c.assert(false, "bad %s", "value");
            c.count("k");
            c.count("k");
            c.countReset("k");
            c.count("k");
            c.group("grp");
            c.log("inside");
            c.groupEnd();
            c.log("outside");
            c.clear();
            const { log: detachedLog } = c;
            detachedLog("detached");
            console.log("OUT:" + JSON.stringify(out));
            console.log("ERR:" + JSON.stringify(err));
        """)

    def test_node_console_positional_and_table_with_passthrough(self):
        self.compare(r"""
            import { Console } from "node:console";
            import { PassThrough, Writable } from "node:stream";
            const out = [];
            const err = [];
            const makeSink = (target) => new Writable({
                write(s, _enc, cb) { target.push(s.toString()); cb(); },
            });
            const cPos = new Console(makeSink(out), makeSink(err));
            cPos.log("pos-out");
            cPos.warn("pos-err");
            console.log(JSON.stringify(out), JSON.stringify(err));

            const stream = new PassThrough();
            let buf = "";
            stream.on("data", (chunk) => { buf += chunk.toString(); });
            stream.on("end", () => {
                console.log("HAS_INDEX:", buf.includes("(index)"));
                console.log("HAS_HEADERS:", buf.includes("a") && buf.includes("b"));
                console.log("HAS_ROWS:", buf.includes("'x'") && buf.includes("'y'") && buf.includes("1") && buf.includes("2"));
            });
            const tblConsole = new Console({ stdout: stream, colorMode: false });
            tblConsole.table([{ a: 1, b: "x" }, { a: 2, b: "y" }]);
            stream.end();
        """)

    def test_node_console_cjs_require(self):
        self.compare(r"""
            const cMod = require("node:console");
            const cModBare = require("console");
            const { Writable } = require("node:stream");
            const out = [];
            const sink = new Writable({
                write(s, _enc, cb) { out.push(s.toString()); cb(); },
            });
            const inst = new cMod.Console({ stdout: sink, colorMode: false });
            inst.table([{ method: "GET", path: "/ok" }]);
            inst.dir({ nested: { n: 3 } });
            console.log(typeof cMod.Console, typeof cModBare.Console, out.length, out[0].includes("/ok"), out[1].includes("nested"));
        """, filename="case.cjs")

    def test_node_console_errors_and_ignore_errors(self):
        self.compare(r"""
            import { Console } from "node:console";
            let badCtor = "";
            try { new Console({}); } catch (e) { badCtor = e.name; }
            let thrownWrite = false;
            const cIgnore = new Console({
                stdout: {
                    write() { throw new Error("boom"); },
                    on() { return this; },
                    once() { return this; },
                    removeListener() { return this; },
                },
                ignoreErrors: true,
            });
            cIgnore.log("ignored");
            const cStrict = new Console({
                stdout: {
                    write() { throw new Error("boom"); },
                    on() { return this; },
                    once() { return this; },
                    removeListener() { return this; },
                },
                ignoreErrors: false,
            });
            try { cStrict.log("strict"); } catch (e) { thrownWrite = e.message === "boom"; }
            console.log(badCtor, thrownWrite);
        """)

    def test_builtin_property_descriptors(self):
        self.compare(r"""
            const show = (obj, key) => {
                const d = Object.getOwnPropertyDescriptor(obj, key);
                if (!d) return "undefined";
                const valType = (key === "prototype")
                    ? (d.value !== undefined && d.value !== null ? "present" : "missing")
                    : typeof d.value;
                return JSON.stringify({
                    t: valType,
                    v: (typeof d.value === "string" || typeof d.value === "number" || typeof d.value === "boolean") ? d.value : undefined,
                    w: d.writable,
                    e: d.enumerable,
                    c: d.configurable,
                });
            };
            for (const [obj, key] of [
                [Error, "name"],
                [Error, "length"],
                [Error, "prototype"],
                [Error, "stackTraceLimit"],
                [Error, "doesNotExist"],
                [TypeError, "name"],
                [TypeError, "length"],
                [TypeError, "prototype"],
                [Object, "name"],
                [Object, "length"],
                [Object, "prototype"],
                [Object, "getOwnPropertyDescriptor"],
                [Function, "name"],
                [Function, "length"],
                [Function, "prototype"],
                [Array, "name"],
                [Array, "length"],
                [Array, "prototype"],
                [Buffer, "name"],
                [Buffer, "length"],
                [Buffer, "prototype"],
                [RegExp, "name"],
                [RegExp, "length"],
                [RegExp, "prototype"],
                [Promise, "name"],
                [Promise, "length"],
                [Promise, "prototype"],
                [Symbol, "name"],
                [Symbol, "length"],
                [Symbol, "prototype"],
                [String, "name"],
                [String, "length"],
                [String, "prototype"],
                [Number, "name"],
                [Number, "length"],
                [Number, "MAX_SAFE_INTEGER"],
                [Date, "name"],
                [Date, "length"],
                [Map, "name"],
                [Map, "length"],
                [Set, "name"],
                [Set, "length"],
                [Uint8Array, "BYTES_PER_ELEMENT"],
                [Uint8Array.prototype, "BYTES_PER_ELEMENT"],
                [Function.prototype, "call"],
                [Function.prototype, "apply"],
                [Function.prototype, "bind"],
                [Array.prototype, "indexOf"],
                [TypeError.prototype, "name"],
                [TypeError.prototype, "message"],
                [String.prototype, "normalize"],
            ]) {
                console.log(key, show(obj, key));
            }
            console.log("reflect:", Object.getOwnPropertyDescriptor(Error, "name").value === Reflect.getOwnPropertyDescriptor(Error, "name").value);
            const descs = Object.getOwnPropertyDescriptors(TypeError);
            console.log("descs:", descs.name.value, descs.length.value, descs.prototype.value !== undefined);
        """)

    def test_error_stack_property(self):
        self.compare(r"""
            for (const C of [Error, TypeError, RangeError, SyntaxError, ReferenceError]) {
                const e = new C("boom");
                console.log(typeof e.stack, e.stack.startsWith(C.name + ": boom"));
            }
            const empty = new Error();
            console.log(typeof empty.stack, empty.stack.startsWith("Error"));
        """)

    def test_streaming_response_and_request_bodies(self):
        self.compare(r"""
            async function main() {
                const enc = new TextEncoder();
                const makeStream = (parts) => new ReadableStream({
                    async pull(controller) {
                        if (parts.length === 0) { controller.close(); return; }
                        controller.enqueue(parts.shift());
                    },
                });

                // 1. Streaming Response text/json/bytes/arrayBuffer
                const s1 = makeStream([enc.encode("hel"), enc.encode("lo")]);
                const r1 = new Response(s1);
                console.log("same-stream:", r1.body === s1, r1.headers.get("content-type"), r1.bodyUsed);
                const t1 = await r1.text();
                console.log("text:", t1, r1.bodyUsed);

                const rJson = new Response(makeStream([enc.encode('{"a":'), enc.encode('42}')]));
                const j1 = await rJson.json();
                console.log("json:", JSON.stringify(j1));

                const rBytes = new Response(makeStream([enc.encode("ABC"), enc.encode("DE")]));
                const bytes = await rBytes.bytes();
                console.log("bytes:", bytes.length, bytes[0], bytes[4]);

                const rBuf = new Response(makeStream([new Uint8Array([9, 1, 2, 3]).subarray(1, 3)]));
                const ab = await rBuf.arrayBuffer();
                console.log("ab:", ab.byteLength, new Uint8Array(ab)[0], new Uint8Array(ab)[1]);

                const rEmpty = new Response(new ReadableStream({ start(c) { c.close(); } }));
                const emptyText = await rEmpty.text();
                console.log("empty:", JSON.stringify(emptyText));

                // 2. Byte-backed Response.body + clone independence
                const r2 = new Response("cloned");
                const r2Clone = r2.clone();
                console.log("byte-body:", r2.body instanceof ReadableStream, r2.body.locked, r2.bodyUsed);
                const reader = r2.body.getReader();
                console.log("locked-after-getReader:", r2.body.locked);
                let lockedErr = "";
                try { await r2.text(); } catch (e) { lockedErr = e.name; }
                console.log("locked-read-err:", lockedErr);
                const c1 = await reader.read();
                const c2 = await reader.read();
                console.log("byte-chunks:", c1.done, new TextDecoder().decode(c1.value), c2.done);
                const cloneText = await r2Clone.text();
                console.log("clone-ok:", cloneText);

                // 3. Streaming Request
                const rs = makeStream([enc.encode("req-"), enc.encode("body")]);
                const req = new Request("https://example.test/upload", { method: "POST", body: rs, duplex: "half" });
                console.log("req-same:", req.body === rs, req.headers.get("content-type"));
                const reqText = await req.text();
                console.log("req-text:", reqText, req.bodyUsed);

                const reqByte = new Request("https://example.test/post", { method: "POST", body: "ping" });
                console.log("req-byte-stream:", reqByte.body instanceof ReadableStream);
                const reqReader = reqByte.body.getReader();
                const rc = await reqReader.read();
                console.log("req-byte-val:", new TextDecoder().decode(rc.value));

                // 4. Rejections
                let badChunk = "";
                try {
                    await new Response(new ReadableStream({ start(c) { c.enqueue("not-bytes"); c.close(); } })).text();
                } catch (e) { badChunk = e.name; }
                let doubleRead = "";
                try { await r1.text(); } catch (e) { doubleRead = e.name; }
                let lockedCtor = "";
                const sLocked = new ReadableStream({ start() {} });
                sLocked.getReader();
                try { new Response(sLocked); } catch (e) { lockedCtor = e.name; }
                let badJson = "";
                try { await new Response(makeStream([enc.encode("{")])).json(); } catch (e) { badJson = e.name; }
                console.log("errs:", badChunk, doubleRead, lockedCtor, badJson);
            }
            main();
        """)

    def test_bloodtest_runner_integration(self):
        if not BLOODTEST.exists():
            self.skipTest("bloodtest binary not built in this worktree")
        code = r"""
            import { test } from "node:test";
            import assert from "node:assert/strict";
            import { Console } from "node:console";
            test("console, descriptors, stack, and streaming Response", async () => {
                const lines = [];
                const c = new Console({ stdout: { write(s) { lines.push(String(s)); return true; } }, colorMode: false });
                c.table([{ k: "v" }]);
                assert.ok(lines[0].includes("(index)") && lines[0].includes("'v'"));
                assert.equal(Object.getOwnPropertyDescriptor(Error, "name").value, "Error");
                assert.equal(Object.getOwnPropertyDescriptor(Error, "missing"), undefined);
                const e = new TypeError("oops");
                assert.ok(e.stack.startsWith("TypeError: oops"));
                const enc = new TextEncoder();
                const s = new ReadableStream({ start(ctrl) { ctrl.enqueue(enc.encode('{"ok":true}')); ctrl.close(); } });
                const r = new Response(s);
                assert.equal(r.body, s);
                assert.deepEqual(await r.json(), { ok: true });
            });
        """
        result = self.execute(BLOODTEST, "suite.test.mjs", {"suite.test.mjs": code}, "--blood", "--json")
        report = json.loads(result.stdout)
        self.assertEqual([report["engine"], report["passed"], report["failed"]], ["bloodjs", 1, 0])


if __name__ == "__main__":
    unittest.main()
