"""Differential tests for Wave 13.1 Node 24 APIs (property keys, fs.writeSync, stream helpers)."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


class XrayBatch13Tests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The folder above the project belongs to the test as well.
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        self.entry = self.root / "batch13.test.mjs"

    def run_js(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=15,
            env={
                "PATH": "",
                "HOME": str(self.root),
                "TMPDIR": str(self.root),
                "BLOODTEST_NO_CACHE": "1",
            },
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def run_suite(self, source, *, expected_failed=0, node=True):
        self.entry.write_text(source)
        if node and NODE:
            self.run_js(NODE, "--test", self.entry.name, status=1 if expected_failed else 0)
        report = json.loads(
            self.run_js(BLOODJS, "--test", "--json", self.entry.name, status=1 if expected_failed else 0)
        )
        self.assertEqual(report["engine"], "bloodjs", report)
        self.assertEqual(report["files"], 1, report)
        self.assertEqual(report["failed"], expected_failed, report)
        return report

    def test_function_and_class_to_property_key(self):
        self.run_suite(
            """
            import test from "node:test";
            import assert from "node:assert/strict";

            test("function and class values convert to property keys", () => {
                const obj = {};
                function fn() {}
                obj[fn] = 1;
                assert.equal(obj[String(fn)], 1);
                assert.equal(obj[fn], 1);
                assert.deepEqual(Object.keys(obj), [String(fn)]);

                function custom() {}
                custom.toString = () => "custom-key";
                obj[custom] = 2;
                assert.equal(obj["custom-key"], 2);

                class Box {}
                obj[Box] = 3;
                assert.equal(obj[String(Box)], 3);
                assert.equal(obj[Box], 3);
            });
            """
        )

    def test_fs_write_sync_in_temp_sandbox(self):
        self.run_suite(
            """
            import test from "node:test";
            import assert from "node:assert/strict";
            import fs, { openSync, readSync, writeSync, closeSync, fstatSync, readFileSync, mkdtempSync, rmSync } from "node:fs";
            import os from "node:os";
            import path from "node:path";
            import { Buffer } from "node:buffer";

            test("writeSync writes strings and buffers inside temp sandbox", () => {
                assert.equal(fs.writeSync, writeSync);
                const dir = mkdtempSync(path.join(os.tmpdir(), "b13-"));
                const file = path.join(dir, "sample.txt");

                const fd = openSync(file, "w+");
                assert.equal(writeSync(fd, "hello world"), 11);
                assert.equal(writeSync(fd, Buffer.from("!!"), 0, 2, 5), 2);
                assert.equal(readFileSync(file, "utf8"), "hello!!orld");
                assert.equal(fstatSync(fd).size, 11);

                const out = Buffer.alloc(11);
                assert.equal(readSync(fd, out, 0, 11, 0), 11);
                assert.equal(out.toString("utf8"), "hello!!orld");

                closeSync(fd);
                let closedErr;
                try { writeSync(fd, "x"); } catch (e) { closedErr = e; }
                assert.equal(closedErr.code, "EBADF");

                const afd = openSync(file, "a");
                assert.equal(writeSync(afd, Buffer.from("Z"), { offset: 0, length: 1 }), 1);
                closeSync(afd);
                assert.equal(readFileSync(file, "utf8"), "hello!!orldZ");

                const rfd = openSync(file, "r");
                let roErr;
                try { writeSync(rfd, "nope"); } catch (e) { roErr = e; }
                assert.equal(roErr.code, "EBADF");
                closeSync(rfd);

                rmSync(dir, { recursive: true, force: true });
            });
            """
        )

    def test_fs_write_sync_blocks_host_paths(self):
        # Nothing outside the project and the temporary directory opens for writing.
        self.entry.write_text(
            """
            import test from "node:test";
            import assert from "node:assert/strict";
            import fs from "node:fs";

            test("host path write open is rejected", () => {
                let err;
                try { fs.openSync("../outside.txt", "w"); } catch (e) { err = e; }
                assert.equal(Boolean(err), true);
                assert.equal(err.code, "EACCES");
            });
            """
        )
        report = json.loads(self.run_js(BLOODJS, "--test", "--json", self.entry.name, status=0))
        self.assertEqual(report["passed"], 1, report)
        self.assertEqual(report["failed"], 0, report)
        self.assertFalse((self.root.parent / "outside.txt").exists())

    def test_stream_uint8array_promises_abort_and_compose(self):
        self.run_suite(
            """
            import test from "node:test";
            import assert from "node:assert/strict";
            import stream from "node:stream";
            import { Buffer } from "node:buffer";

            test("_isUint8Array, _uint8ArrayToBuffer, and promises", () => {
                assert.equal(stream._isUint8Array(new Uint8Array(2)), true);
                assert.equal(stream._isUint8Array(Buffer.from("ab")), true);
                assert.equal(stream._isUint8Array([]), false);
                assert.equal(stream._isUint8Array(new Int8Array(2)), false);

                const u = new Uint8Array([1, 2, 3]);
                const b = stream._uint8ArrayToBuffer(u);
                assert.equal(Buffer.isBuffer(b), true);
                assert.equal(b.length, 3);
                u[0] = 9;
                assert.equal(b[0], 9);

                assert.equal(typeof stream.promises, "object");
                assert.equal(typeof stream.promises.pipeline, "function");
                assert.equal(typeof stream.promises.finished, "function");
            });

            test("addAbortSignal destroys stream on pre-aborted and live signals", async () => {
                let badErr;
                try { stream.addAbortSignal({}, new stream.PassThrough()); } catch (e) { badErr = e; }
                assert.equal(badErr.name, "TypeError");
                assert.equal(badErr.code, "ERR_INVALID_ARG_TYPE");

                const ac1 = new AbortController();
                const cause1 = new Error("stop-now");
                ac1.abort(cause1);
                const pt1 = new stream.PassThrough();
                let seen1;
                pt1.on("error", (e) => { seen1 = e; });
                const ret1 = stream.addAbortSignal(ac1.signal, pt1);
                assert.equal(ret1, pt1);
                assert.equal(pt1.destroyed, true);
                assert.equal(pt1.errored.name, "AbortError");
                assert.equal(pt1.errored.code, "ABORT_ERR");
                assert.equal(pt1.errored.cause, cause1);

                const ac2 = new AbortController();
                const pt2 = new stream.PassThrough();
                let seen2;
                pt2.on("error", (e) => { seen2 = e; });
                stream.addAbortSignal(ac2.signal, pt2);
                assert.equal(pt2.destroyed, false);
                ac2.abort(new Error("later"));
                assert.equal(pt2.destroyed, true);
                await new Promise((resolve) => pt1.once("close", resolve));
                if (!seen2) await new Promise((resolve) => pt2.once("close", resolve));
                assert.equal(seen1.code, "ABORT_ERR");
                assert.equal(seen2.code, "ABORT_ERR");
            });

            test("compose validates args and pipes streams", async () => {
                let emptyErr;
                try { stream.compose(); } catch (e) { emptyErr = e; }
                assert.equal(emptyErr.name, "TypeError");
                assert.equal(emptyErr.code, "ERR_MISSING_ARGS");

                const src = new stream.PassThrough();
                const upper = new stream.Transform({
                    transform(chunk, _enc, cb) {
                        cb(null, chunk.toString().toUpperCase());
                    }
                });
                const c = stream.compose(src, upper);
                const chunks = [];
                c.on("data", (d) => chunks.push(d.toString()));
                const done = new Promise((resolve) => c.on("end", resolve));
                src.write("a");
                src.end("b");
                await done;
                assert.equal(chunks.join(""), "AB");
            });
            """
        )

    def test_failure_propagates(self):
        report = self.run_suite(
            """
            import test from "node:test";
            import assert from "node:assert/strict";

            test("intentional mismatch fails", () => {
                const obj = {};
                function fn() {}
                obj[fn] = 1;
                assert.equal(obj[String(fn)], 2);
            });
            """,
            expected_failed=1,
        )
        self.assertEqual(report["failed"], 1)


if __name__ == "__main__":
    unittest.main()
