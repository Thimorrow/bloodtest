"""Standalone WriteStream jobs, compared with Node in a private temp directory."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")
IMPORTS = """
import fs from "node:fs";
import {createWriteStream} from "fs";
import {tmpdir} from "node:os";
import {EventEmitter} from "node:events";
const dir = fs.mkdtempSync(tmpdir() + "/writer-");
const path = dir + "/out";
const log = [];
"""


class NodeWriteStream(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The folder above the project belongs to the test as well.
        self.root = Path(tmp.name).resolve() / "project"
        self.root.mkdir()

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=15,
                              env={"PATH": "", "HOME": str(self.root), "TMPDIR": str(self.root)})
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected):
        path = self.write("writer.mjs", IMPORTS + source)
        before = set(self.root.iterdir())
        actual = json.loads(self.cli(BIN, path))
        self.assertEqual(actual, expected)
        self.assertEqual(set(self.root.iterdir()), before)
        if NODE:
            self.assertEqual(actual, json.loads(self.cli(NODE, path)))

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

    def test_callback_pipeline_returns_destination_and_propagates_errors(self):
        self.compare("""
            import Stream, {pipeline, Readable} from "node:stream";
            const dest = createWriteStream(path, {highWaterMark:1});
            const out = pipeline(Readable.from(["ab", "é"]), dest, function(err, result) {
                log.push(err === undefined, result === undefined, arguments.length,
                         dest.closed, fs.readFileSync(path, "utf8"));
                Stream.pipeline([["bad"], createWriteStream(dir + "/missing/out")], e => {
                    log.push(e.code);
                    console.log(JSON.stringify(log));
                });
            });
            log.push(dest === out, pipeline === Stream.pipeline);
        """, [True, True, True, True, 2, True, "abé", "ENOENT"])

    def test_pipeline_backpressure_close_and_rejection(self):
        source = IMPORTS + """
            import {Readable} from "node:stream";
            import streams, {pipeline} from "node:stream/promises";
            import {test} from "node:test";
            import assert from "node:assert/strict";
            test("pipe", async () => {
                assert.equal(streams.pipeline, pipeline);
                const out = createWriteStream(path, {highWaterMark:1});
                const input = Readable.from(["a", Promise.resolve("é"), new Uint8Array([99])]);
                const result = await pipeline(input, out);
                assert.equal(result, undefined);
                assert.equal(out.closed, true);
                assert.equal(out.bytesWritten, 4);
                assert.equal(input.readableEnded, true);
                assert.equal(fs.readFileSync(path, "utf8"), "aéc");
                const err = new Error("source failed");
                const dest = createWriteStream(path);
                let caught;
                try { await pipeline(Readable.from([Promise.reject(err)]), dest); }
                catch (e) { caught = e; }
                assert.equal(caught, err);
                assert.equal(dest.destroyed, true);
                let missing;
                try { await pipeline(["ok"], createWriteStream(dir + "/missing/out")); }
                catch (e) { missing = e; }
                assert.equal(missing.code, "ENOENT");
            });
        """
        path = self.write("pipeline.test.mjs", source)
        if NODE:
            self.cli(NODE, path)
        self.check(path, passed=1)
        self.write(path.name, source.replace("aéc", "wrong"))
        self.check(path, passed=0, errors=["pipe"])
        self.write(path.name, source)
        self.check(path, passed=1, serial=True)

    def test_lifecycle_and_utf8_bytes(self):
        self.compare("""
            fs.writeFileSync(path, "old contents");
            const s = fs.createWriteStream(path, {encoding:"utf8", highWaterMark:4});
            log.push(s instanceof EventEmitter, s.pending, s.writable, s.bytesWritten);
            s.once("open", function(fd) {
                log.push(["open", this === s, typeof fd, s.fd === fd, s.pending]);
            });
            s.on("ready", () => log.push("ready"));
            s.on("drain", () => log.push("unexpected drain"));
            s.on("prefinish", () => log.push("prefinish"));
            s.on("finish", () => log.push(["finish", s.writableFinished, s.closed,
                                           s.bytesWritten, fs.readFileSync(path,"utf8")]));
            s.on("close", () => {
                log.push(["close", s.closed, s.destroyed, s.fd]);
                console.log(JSON.stringify(log));
            });
            log.push(s.write("hé", "utf-8", err => log.push(["one", err, s.bytesWritten])));
            log.push(s.write(Buffer.from("ll"), err => log.push(["two", err])));
            log.push(s.writableNeedDrain, s.end("o", err => log.push(["end", err,
                     s.writableFinished])) === s, s.writable, s.writableEnded, s.writableLength);
        """, [True, True, True, 0, True, False, True, True, False, True, 6,
              ["open", True, "number", True, False], "ready", ["one", None, 6],
              ["two", None], "prefinish", ["end", None, True],
              ["finish", True, False, 6, "héllo"], ["close", True, True, None]])

    def test_append_backpressure_and_reentrant_end(self):
        self.compare("""
            fs.writeFileSync(path, "prefix-");
            const s = createWriteStream(path, {flags:"a", highWaterMark:2});
            s.once("drain", () => {
                log.push(["drain", s.writableNeedDrain, s.writableLength, s.bytesWritten]);
                s.end("!", err => log.push(["ended", err]));
            });
            s.on("finish", () => log.push("finish"));
            s.on("close", () => {
                log.push(s.bytesWritten, fs.readFileSync(path, "utf8"));
                console.log(JSON.stringify(log));
            });
            log.push(s.write(new Uint8Array([97,98]), err => log.push(["written", err])));
            log.push(s.writableNeedDrain);
        """, [False, True, ["drain", False, 0, 2], ["written", None],
              ["ended", None], "finish", 3, "prefix-ab!"])

    def test_empty_close_and_close_callback(self):
        self.compare("""
            const s = createWriteStream(path, {flags:"ax"});
            s.on("finish", () => log.push(["finish", s.bytesWritten]));
            s.on("close", () => log.push(["close", fs.readFileSync(path, "utf8")]));
            s.close(() => console.log(JSON.stringify(log)));
        """, [["finish", 0], ["close", ""]])

    def test_open_errors_reach_every_callback_and_never_finish(self):
        for target, code in [('dir + "/missing/out"', "ENOENT"), ("dir", "EISDIR"),
                             ("path", "EEXIST")]:
            with self.subTest(code=code):
                self.compare("""
                    fs.writeFileSync(path, "original");
                    const target = TARGET;
                    const s = createWriteStream(target, {flags:FLAGS});
                    let first;
                    s.once("error", err => log.push(["error", err === first, err.syscall,
                                                    err.path === target, s.errored === err]));
                    s.on("finish", () => log.push("unexpected finish"));
                    s.once("close", () => {
                        log.push(["close", s.closed, s.destroyed, s.bytesWritten,
                                  fs.readFileSync(path, "utf8")]);
                        console.log(JSON.stringify(log));
                    });
                    s.write("a", err => { first = err; log.push(err.code, s.closed); });
                    s.write("b", err => log.push(err === first));
                    s.end("c", err => log.push(err === first));
                    log.push("sync");
                """.replace("TARGET", target).replace("FLAGS", '"wx"' if code == "EEXIST" else '"w"'),
                             ["sync", code, True, True, True, ["error", True, "open", True, True],
                              ["close", True, True, 0, "original"]])

    def test_write_after_end(self):
        self.compare("""
            const s = createWriteStream(path);
            s.on("finish", () => log.push("unexpected finish"));
            s.on("error", err => log.push(["error", err.code]));
            s.on("close", () => {
                log.push(["close", s.writableFinished, s.bytesWritten,
                          fs.readFileSync(path,"utf8")]);
                console.log(JSON.stringify(log));
            });
            s.write("a", err => log.push(["first", err.code]));
            s.end("b", err => log.push(["end", err.code]));
            log.push(s.write("late", err => log.push(["late", err.code])));
        """, [False, ["late", "ERR_STREAM_WRITE_AFTER_END"], ["first", "ERR_STREAM_WRITE_AFTER_END"],
              ["end", "ERR_STREAM_WRITE_AFTER_END"], ["error", "ERR_STREAM_WRITE_AFTER_END"],
              ["close", False, 0, ""]])

    def test_destroy_before_open(self):
        self.compare("""
            const s = createWriteStream(path);
            const error = new Error("cancel");
            s.on("finish", () => log.push("unexpected finish"));
            s.on("error", err => log.push(["error", err === error]));
            s.on("close", () => {
                log.push(["close", s.destroyed, s.bytesWritten, fs.readFileSync(path, "utf8")]);
                console.log(JSON.stringify(log));
            });
            s.write("drop", err => log.push(["write", err === error]));
            s.end("drop", err => log.push(["end", err === error]));
            log.push(s.destroy(error) === s);
        """, [True, ["write", True], ["end", True], ["error", True], ["close", True, 0, ""]])

    def test_no_host_writes_or_path_redirection(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        host = Path(outside.name).resolve() / "canary"
        host.write_text("unchanged")
        (self.root / "link").symlink_to(host)
        for target, code in [(str(host), "EACCES"), ("../forbidden-bloodjs", "EACCES"), ("link", "EACCES"),
                             ("missing/../canary", "ENOENT")]:
            with self.subTest(target=target):
                script = self.write("guard.mjs", IMPORTS + """
                    const target = TARGET;
                    const s = createWriteStream(target);
                    s.path = path;
                    s.on("error", err => log.push([err.code, err.path === target, err.syscall]));
                    s.on("finish", () => log.push("unexpected finish"));
                    s.on("close", () => console.log(JSON.stringify(log)));
                    s.end("changed", err => log.push(err.code));
                """.replace("TARGET", json.dumps(target)))
                self.assertEqual(json.loads(self.cli(BIN, script)), [code, [code, True, "open"]])
                self.assertFalse((self.root.parent / "forbidden-bloodjs").exists())
                self.assertEqual(host.read_text(), "unchanged")

    def test_replaced_file_is_never_overwritten(self):
        script = self.write("replace.mjs", IMPORTS + """
            const s = createWriteStream(path);
            s.on("ready", () => {
                fs.unlinkSync(path);
                fs.writeFileSync(path, "replacement");
            });
            s.on("error", err => log.push(err.code));
            s.on("close", () => {
                log.push(fs.readFileSync(path, "utf8"));
                console.log(JSON.stringify(log));
            });
            s.end("unlinked", err => log.push(err ?? null));
        """)
        self.assertEqual(json.loads(self.cli(BIN, script)), [None, "replacement"])

    def test_await_and_file_isolation(self):
        files = [self.write(f"writer{i}.test.ts", """
            import {test, expect} from "vitest";
            import {createWriteStream, existsSync, readFileSync} from "node:fs";
            import {tmpdir} from "node:os";
            const dest = tmpdir() + "/shared";
            test("write", async () => {
                expect(existsSync(dest)).toBe(false);
                const s = createWriteStream(dest, {flags:"wx"});
                await new Promise((resolve, reject) => {
                    s.once("error", reject);
                    s.once("finish", resolve);
                    s.end("CONTENTS");
                });
                expect(s.writableFinished).toBe(true);
                expect(s.closed).toBe(false);
                await new Promise(resolve => s.once("close", resolve));
                expect(s.closed).toBe(true);
            });
            test("read", () => expect(readFileSync(dest,"utf8")).toBe("CONTENTS"));
        """.replace("CONTENTS", f"file-{i}")) for i in range(2)]
        for serial in [True, False]:
            self.check(*files, passed=4, serial=serial)

    def test_collection_writes_and_awaited_errors(self):
        path = self.write("collection.test.ts", """
            import {describe, test, expect} from "vitest";
            import * as fs from "node:fs";
            import {tmpdir} from "node:os";
            describe("nested", () => {
                const path = tmpdir() + "/out";
                fs.createWriteStream(path).end("done");
                test("read", () => expect(fs.readFileSync(path,"utf8")).toBe("done"));
                test("exclusive", async () => {
                    const result = new Promise((resolve, reject) => {
                        const s = fs.createWriteStream(path, {flags:"wx"});
                        s.once("error", reject);
                        s.once("close", resolve);
                        s.end("bad");
                    });
                    await expect(result).rejects.toThrow("EEXIST");
                    expect(fs.readFileSync(path,"utf8")).toBe("done");
                });
            });
        """)
        self.check(path, passed=2)

    def test_async_failures_and_repair(self):
        source = """
            import {test} from "node:test";
            import assert from "node:assert/strict";
            import {createWriteStream, readFileSync} from "node:fs";
            import {tmpdir} from "node:os";
            test("access", () => { createWriteStream(tmpdir() + "/missing/out").end("x"); });
            test("callback", () => {
                const s = createWriteStream(tmpdir() + "/cb");
                s.end("ok", () => assert.equal(readFileSync(s.path,"utf8"), "wrong", "callback check"));
            });
            test("listener", () => {
                const s = createWriteStream(tmpdir() + "/listener");
                s.on("close", () => assert.equal(s.bytesWritten, 99, "listener check"));
                s.end("ok");
            });
        """
        path = self.write("failure.test.js", source)
        self.check(path, passed=0, errors=["ENOENT", "callback check", "listener check"])
        self.write(path.name, source.replace("missing/out", "out").replace("wrong", "ok").replace("99", "2"))
        self.check(path, passed=3)

    def test_appended_streams_and_file_urls(self):
        path = self.write("boundary.test.ts", """
            import {test, expect} from "vitest";
            import fs from "node:fs";
            import {pathToFileURL} from "node:url";
            import {tmpdir} from "node:os";
            const dest = pathToFileURL(tmpdir() + "/boundary");
            function chunk() {
                const s = fs.createWriteStream(dest, {flags:"a"});
                s.end(Buffer.alloc(524288));
                s.on("finish", () => expect(s.bytesWritten).toBe(524288));
            }
            test("first", chunk);
            test("second", chunk);
            test("third", chunk);
            test("fourth", chunk);
            test("whole", () => expect(fs.readFileSync(dest).length).toBe(2097152));
            test("fifth", chunk);
            test("stat", () => expect(fs.statSync(dest).size).toBe(2621440));
            test("whole files over 2 MiB", () => {
                const text = "é".repeat(1500000);
                expect(fs.readFileSync(dest).length).toBe(2621440);
                fs.writeFileSync(dest, text);
                fs.copyFileSync(dest, tmpdir() + "/copy");
                expect(fs.readFileSync(tmpdir() + "/copy", "utf8") === text).toBe(true);
            });
            test("one chunk over 2 MiB", async () => {
                const s = fs.createWriteStream(tmpdir() + "/chunk");
                s.end(Buffer.alloc(3000000));
                await new Promise((resolve, reject) => s.on("finish", resolve).on("error", reject));
                expect(fs.statSync(tmpdir() + "/chunk").size).toBe(3000000);
            });
        """)
        self.check(path, passed=9)

    def test_unsupported_options_and_limits_cannot_be_caught_as_success(self):
        path = self.write("limits.test.js", """
            import {test} from "node:test";
            import {createWriteStream} from "node:fs";
            import {tmpdir} from "node:os";
            const path = tmpdir() + "/limits";
            test("fd", () => { try { createWriteStream(path, {fd:1}); } catch (e) {} });
            test("flags", () => { try { createWriteStream(path, {flags:"r+"}); } catch (e) {} });
        """)
        self.check(path, passed=0, errors=["option 'fd'", "option 'flags'"])
