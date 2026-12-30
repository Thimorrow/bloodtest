"""Read-only FileHandle behavior through both standalone VM entry points."""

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
import {Buffer} from "node:buffer";
import fs, {promises} from "node:fs";
import api, {open} from "node:fs/promises";
import {open as bare} from "fs/promises";
import {pathToFileURL} from "node:url";
"""


class FileHandle(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fixture = self.root / "sample"
        self.fixture.write_bytes(b"abcdef")
        (self.root / "empty").touch()
        (self.root / "alias").symlink_to("sample")

    def suite(self, code, error="", *, node=True, passed=None):
        entry = self.root / "open.test.mjs"
        entry.write_text(IMPORTS + code)
        failed = int(bool(error))
        if passed is None:
            passed = 1 - failed
        tools = [(ROOT / "bloodjs", "--test"), (ROOT / "bloodtest", "--blood")]
        if node and NODE:
            tools.insert(0, (NODE, "--test"))
        for tool, mode in tools:
            with self.subTest(tool=tool, error=error):
                flags = [] if tool == NODE else ["--json"]
                result = subprocess.run(
                    [tool, mode, *flags, entry.name], cwd=self.root, text=True, capture_output=True,
                    timeout=15, env={"PATH": "", "HOME": str(self.root), "TMPDIR": str(self.root),
                                     "BLOODTEST_NO_CACHE": "1"},
                )
                self.assertEqual(result.returncode, failed, result)
                if tool == NODE:
                    if error:
                        self.assertIn(error, result.stdout)
                    continue
                report = json.loads(result.stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, passed, failed, 0], report)
                if error:
                    self.assertIn(error, report["errors"][0])

    def test_partial_positioned_reads_and_remainder(self):
        self.suite("""
            test("cursor", async () => {
                assert.equal(open, bare);
                assert.equal(api.open, fs.promises.open);
                assert.equal(promises.open, open);
                const f = await open(pathToFileURL("alias"), "r");
                const target = Buffer.from("......."), part = target.subarray(1, 6);
                const first = await f.read(part, 1, 2, null);
                assert.equal(first.buffer, part);
                assert.equal(first.bytesRead, 2);
                assert.equal(Object.getPrototypeOf(first), null);
                assert.equal(target.toString(), "..ab...");
                const last = await f.read(part, {offset:2, length:3, position:5});
                assert.equal(last.bytesRead, 1);
                assert.equal(target.toString(), "..af...");
                assert.equal((await f.read(part, 0, 0)).bytesRead, 0);
                assert.equal((await f.read(part, 0, 2, 99)).bytesRead, 0);
                const view = new DataView(target.buffer, target.byteOffset+1, 3);
                const step = await f.read({buffer:view, offset:1, length:1, position:-1});
                assert.equal(step.buffer, view);
                assert.equal(view.getUint8(1), 99);
                assert.equal(await f.readFile({encoding:"utf8"}), "def");
                assert.equal((await f.read(part)).bytesRead, 0);
                assert.equal((await f.readFile()).length, 0);
                assert.equal((await f.read(part, 0, 2, 0)).bytesRead, 2);
                assert.equal(await f.close(), undefined);
            });
        """)

    def test_default_buffer_stat_and_independent_handles(self):
        self.suite("""
            test("snapshot", async () => {
                const f = await bare("sample"), g = await promises.open("sample");
                const result = await f.read();
                assert.equal(Buffer.isBuffer(result.buffer), true);
                assert.equal(result.buffer.length, 16384);
                assert.equal(result.bytesRead, 6);
                assert.equal(result.buffer.toString("utf8", 0, 6), "abcdef");
                const stat = await f.stat({bigint:false});
                assert.equal(stat.isFile(), true);
                assert.equal(stat.isDirectory(), false);
                stat.size = 0;
                const again = await f.stat();
                assert.equal(again.size, 6);
                assert.notEqual(stat, again);
                assert.notEqual(stat.mtime, again.mtime);
                const b = await g.readFile();
                assert.equal(Buffer.isBuffer(b), true);
                b[0] = 90;
                const a = await g.read({length:2, position:BigInt("0")});
                assert.equal(a.buffer.toString("utf8", 0, 2), "ab");
                const close = g.close;
                await close();
                await f[Symbol.asyncDispose]();
                const empty = await open("empty");
                assert.equal((await empty.read(new Uint8Array(1))).bytesRead, 0);
                assert.equal(await empty.readFile("utf-8"), "");
                await empty.close();
            });
        """)

    def test_receiver_close_and_error_settlement(self):
        self.suite("""
            test("rejections", async () => {
                const missing = await open("missing").catch(e => e);
                assert.equal(missing.code, "ENOENT");
                assert.equal(missing.syscall, "open");
                assert.equal(missing.path, "missing");
                assert.equal(await open(123).catch(e => e.code), "ERR_INVALID_ARG_TYPE");
                const f = await api.open("sample");
                const read = f.read;
                assert.equal(await read().catch(e => e.name), "TypeError");
                assert.equal(await read.call({}).catch(e => e.code), "ERR_INTERNAL_ASSERTION");
                const buffer = new Uint8Array(3);
                assert.equal(await f.read(buffer, -1).catch(e => e.code), "ERR_OUT_OF_RANGE");
                assert.equal(await f.read(buffer, 1, 3).catch(e => e.code), "ERR_OUT_OF_RANGE");
                assert.equal(await f.read(buffer, 0, 1, -2).catch(e => e.code), "ERR_OUT_OF_RANGE");
                assert.equal(await f.read(buffer, 0, 1, 0.5).catch(e => e.name), "RangeError");
                assert.equal(await f.read(buffer, "0").catch(e => e.code), "ERR_INVALID_ARG_TYPE");
                assert.equal(await f.read({buffer:42}).catch(e => e.code), "ERR_INVALID_ARG_TYPE");
                assert.equal(await f.read(new Uint8Array(0),0,1).catch(e => e.code), "ERR_INVALID_ARG_VALUE");
                assert.equal((await read.call(f, buffer)).bytesRead, 3);
                assert.equal(buffer[0], 97);
                await f[Symbol.asyncDispose]();
                await f.close();
                const bad = await f.read().catch(e => e);
                assert.equal(bad.code, "EBADF");
                assert.equal(bad.syscall, "read");
                assert.equal(await f.readFile().catch(e => e.syscall), "readFile");
                assert.equal(await f.stat().catch(e => e.syscall), "fstat");
            });
        """)

    def test_temporary_file_and_callback_lifetime(self):
        self.suite("""
            import {tmpdir} from "node:os";
            import {join} from "node:path";
            let f;
            test("open and unlink", async () => {
                const file = join(tmpdir(), "temporary.txt");
                await api.writeFile(file, "hé!");
                f = await open(file);
                await api.unlink(file);
                assert.equal((await f.read({length:1})).bytesRead, 1);
            });
            test("still open", async () => {
                assert.equal((await f.stat()).size, 4);
                assert.equal(await f.readFile("utf8"), "é!");
                await f.close();
            });
        """, passed=2)
        self.assertFalse((self.root / "temporary.txt").exists())

    def test_failure_and_repair(self):
        for data, error in [(b"bad", "wrong header"), (b"ABC", "")]:
            self.fixture.write_bytes(data)
            self.suite("""
                test("header", async () => {
                    const f = await open("sample");
                    const header = await f.readFile("utf8");
                    await f.close();
                    assert.equal(header, "ABC", "wrong header");
                });
            """, error)

    def test_maximum_file_and_deferred_reactions(self):
        self.fixture.write_bytes(b"a" + bytes(2097150) + b"z")
        self.suite("""
            test("regular file at limit", async () => {
                let ready = false;
                const pending = open("sample").then(handle => {
                    assert.equal(ready, true);
                    return handle;
                });
                ready = true;
                const f = await pending;
                const view = new Uint8Array(2097152);
                const result = await f.read(view, 0, view.length, 0);
                assert.equal(result.bytesRead, 2097152);
                assert.equal(view[2097151], 122);
                view[0] = 0;
                const bytes = await f.readFile();
                await f.close();
                assert.equal(bytes.length, 2097152);
                assert.equal(bytes[0], 97);
                assert.equal(bytes[2097151], 122);
            });
        """)

    def test_limits_and_unobserved_rejections(self):
        with open(self.root / "large", "wb") as file:
            file.truncate((1 << 28) + 1)
        for call, error in [
            ('open("sample", "w")', "Unsupported open"),
            ('open("sample", "r+")', "Unsupported open"),
            ('open("sample", 1)', "Unsupported open"),
            ('open("large")', "256 MiB"),
            ('(await open("sample")).readFile("hex")', "Unsupported readFile"),
        ]:
            with self.subTest(call=call):
                self.suite('test("fatal", async () => { try { await ' + call +
                           '; } catch (e) {} });', error, node=False)
                self.assertEqual(self.fixture.read_bytes(), b"abcdef")
        self.suite("""
            test("detached", async () => {
                const f = await open("sample");
                await f.close();
                f.read();
            });
        """, "file closed", node=False)

    def test_no_descriptor_and_temp_path_guard(self):
        self.suite("""
            import {tmpdir} from "node:os";
            test("no IO extensions", async () => {
                const f = await open("sample");
                assert.equal(f.fd, undefined);
                assert.equal(f.write, undefined);
                await f.close();
                assert.equal(await open(tmpdir() + "/missing/../../../sample").catch(e => e.code), "ENOENT");
            });
        """, node=False)


if __name__ == "__main__":
    unittest.main()
