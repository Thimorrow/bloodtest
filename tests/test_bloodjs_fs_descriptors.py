"""Read-only VM file descriptors with Node as a differential oracle."""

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
import fs, {openSync, fstatSync, readSync, closeSync, constants} from "node:fs";
import * as other from "fs";
import {Buffer} from "node:buffer";
import {pathToFileURL} from "node:url";
function failure(action) {
    try { action(); } catch (e) { return e; }
    throw new Error("expected an error");
}
"""


class Descriptors(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input"
        self.input.write_bytes(b"abcdef")
        (self.root / "alias").symlink_to("input")
        self.entry = self.root / "descriptor.test.mjs"

    def run_js(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, text=True, capture_output=True, timeout=15,
            env={"PATH": "", "HOME": str(self.root), "TMPDIR": str(self.root),
                 "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def suite(self, source, error="", *, node=True, passed=None, flags=()):
        self.entry.write_text(IMPORTS + source)
        failed = int(bool(error))
        if node and NODE:
            out = self.run_js(NODE, "--test", self.entry.name, status=failed)
            if error:
                self.assertIn(error, out)
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, error=error):
                report = json.loads(self.run_js(ROOT / binary, mode, "--json", *flags, self.entry.name, status=failed))
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 1-failed if passed is None else passed, failed, 0], report)
                if error:
                    self.assertIn(error, report["errors"][0])

    def test_reflection_and_aliases(self):
        self.suite("""
            test("fs exports", () => {
                const binding = (source = other) => source;
                assert.equal(binding().default, fs);
                assert.equal(binding().constants, fs.constants);
                assert.equal(binding().promises, fs.promises);
                assert.equal(other.openSync, openSync);
                assert.equal(other.fstatSync, fstatSync);
                assert.equal(other.readSync, readSync);
                assert.equal(other.closeSync, closeSync);
                for (const [fn, key, n] of [[openSync,"openSync",3], [fstatSync,"fstatSync",1],
                    [readSync,"readSync",5], [closeSync,"closeSync",1]]) {
                    assert.equal(typeof fn, "function");
                    assert.equal(fn.name, key);
                    assert.equal(fn.length, n);
                    assert.equal(Object.hasOwn(fn, "name"), true);
                    assert.deepEqual(Object.getOwnPropertyDescriptor(fn, "length"),
                        {value:n, writable:false, enumerable:false, configurable:true});
                    assert.equal(fs[key], fn);
                    assert.equal(key in fs, true);
                    assert.equal(Object.hasOwn(fs, key), true);
                    assert.equal(Object.keys(fs).includes(key), true);
                    const d = Object.getOwnPropertyDescriptor(fs, key);
                    assert.equal(d.value, fn);
                    assert.equal(d.enumerable && d.configurable && d.writable, true);
                }
            });
        """)

    def test_sequential_positioned_and_partial_reads(self):
        self.suite("""
            test("range", () => {
                const f = openSync(pathToFileURL("alias"), constants.O_RDONLY);
                const g = fs.openSync("input", "r", "644");
                assert.equal(Number.isInteger(f), true);
                assert.notEqual(f, g);
                const stat = fstatSync(f, {bigint:false});
                assert.equal(stat.isFile(), true);
                assert.equal(stat.isDirectory(), false);
                assert.equal(stat.mode & constants.S_IFMT, constants.S_IFREG);
                assert.equal(stat.size, 6);
                stat.size = 0;
                assert.equal(fs.fstatSync(f).size, 6);
                const b = Buffer.from("......."), part = b.subarray(1,6);
                assert.equal(readSync(f, part, 1, 2, null), 2);
                assert.equal(b.toString(), "..ab...");
                assert.equal(fs.readSync(f, part, {offset:2, position:5}), 1);
                assert.equal(b.toString(), "..af...");
                assert.equal(readSync(f, part, 0, 3, 60), 0);
                assert.equal(readSync(f, part, 0, 0, -1), 0);
                const view = new DataView(b.buffer, b.byteOffset + 2, 3);
                assert.equal(readSync(f, view, {offset:1, length:1}), 1);
                assert.equal(view.getUint8(1), 99);
                assert.equal(readSync(f, part, 0, 3, -1), 3);
                assert.equal(b.toString(), ".def...");
                assert.equal(readSync(f, part), 0);
                assert.equal(readSync(f, part, 1, 2, BigInt("1")), 2);
                assert.equal(b.toString(), ".dbc...");
                const bytes = new Uint8Array(2);
                assert.equal(other.readSync(g, bytes), 2);
                assert.equal(bytes[0], 97);
                assert.equal(bytes[1], 98);
                assert.equal(closeSync(f), undefined);
                assert.equal(fs.closeSync(g), undefined);
            });
        """)

    def test_validation_and_closed_errors(self):
        self.suite("""
            test("invalid inputs", () => {
                const missing = failure(() => openSync("missing"));
                assert.equal(missing.code, "ENOENT");
                assert.equal(missing.syscall, "open");
                assert.equal(missing.path, "missing");
                assert.equal(failure(() => openSync(3)).code, "ERR_INVALID_ARG_TYPE");
                assert.equal(failure(() => openSync("input", "r", "9")).code, "ERR_INVALID_ARG_VALUE");
                const f = openSync("input"), b = new Uint8Array(2);
                assert.equal(failure(() => readSync(f, {})).code, "ERR_INVALID_ARG_TYPE");
                assert.equal(failure(() => readSync(f, b, 1)).code, "ERR_INVALID_ARG_TYPE");
                assert.equal(failure(() => readSync(f, b, -1, 1)).code, "ERR_OUT_OF_RANGE");
                assert.equal(failure(() => readSync(f, b, {offset:1, length:2})).code, "ERR_OUT_OF_RANGE");
                assert.equal(failure(() => readSync(f, b, {position:-2})).code, "ERR_OUT_OF_RANGE");
                assert.equal(failure(() => readSync(f, b, 0, 2, 0.1)).name, "RangeError");
                assert.equal(failure(() => readSync(f, b, 0, 2, "0")).code, "ERR_INVALID_ARG_TYPE");
                assert.equal(failure(() => readSync(f, new Uint8Array(0), 0, 1)).code, "ERR_INVALID_ARG_VALUE");
                assert.equal(readSync(f, b, 0, undefined), 0);
                assert.equal(readSync(f, b, {length:null}), 0);
                assert.equal(readSync(f, b), 2);
                assert.equal(b[0], 97);
                closeSync(f);
                for (const [action, op] of [[fd => readSync(fd, b), "read"],
                     [fd => fstatSync(fd), "fstat"], [fd => closeSync(fd), "close"]]) {
                    const e = failure(() => action(f));
                    assert.equal(e.code, "EBADF");
                    assert.equal(e.syscall, op);
                    assert.equal(e.errno, -9);
                    assert.equal(failure(() => action("1")).code, "ERR_INVALID_ARG_TYPE");
                    for (const invalid of [-1, 1.5, 2147483648]) {
                        assert.equal(failure(() => action(invalid)).code, "ERR_OUT_OF_RANGE");
                    }
                }
            });
        """)

    def test_descriptor_across_callbacks_and_unlink(self):
        self.suite("""
            import {tmpdir} from "node:os";
            import {join} from "node:path";
            let fd;
            test("create", () => {
                const path = join(tmpdir(), "descriptor.tmp");
                fs.writeFileSync(path, "xyz");
                fd = openSync(path, "r");
                fs.unlinkSync(path);
                assert.equal(readSync(fd, new Uint8Array(1)), 1);
            });
            test("reuse", () => {
                assert.equal(fstatSync(fd).size, 3);
                const b = Buffer.alloc(3);
                assert.equal(readSync(fd, b), 2);
                assert.equal(b.toString("utf8",0,2), "yz");
                closeSync(fd);
            });
        """, passed=2)
        self.assertFalse((self.root / "descriptor.tmp").exists())

    def test_vm_only_and_no_recycling(self):
        self.suite("""
            test("local only", () => {
                const old = openSync("input");
                closeSync(old);
                const current = openSync("input");
                assert.notEqual(old, current);
                for (const fd of [0,1,2,3,old,2147483647]) {
                    // Descriptors 1 and 2 can be written and described.
                    if (fd !== 1 && fd !== 2) assert.equal(failure(() => fstatSync(fd)).code, "EBADF");
                    assert.equal(failure(() => closeSync(fd)).code, "EBADF");
                    assert.equal(failure(() => readSync(fd, new Uint8Array(1))).code, "EBADF");
                    assert.equal(failure(() => readSync(fd, new Uint8Array(0))).code, "EBADF");
                }
                assert.equal(fstatSync(current).size, 6);
                closeSync(current);
                assert.equal(failure(() => openSync("../bloodjs-forbidden", "w")).code, "EACCES");
            });
        """, node=False)

    def test_per_file_isolation_on_one_worker(self):
        names = ["first.test.mjs", "second.test.mjs"]
        for name in names:
            (self.root / name).write_text(IMPORTS + """
                test("independent descriptor tables", () => {
                    const fd = openSync("input");
                    assert.equal(failure(() => fstatSync(fd - 1)).code, "EBADF");
                    assert.equal(failure(() => fstatSync(fd + 1)).code, "EBADF");
                    const another = openSync("input");
                    assert.equal(fstatSync(another).size, 6);
                });
            """)
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            report = json.loads(self.run_js(ROOT / binary, mode, "--serial", "--json", *names))
            self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 2, 2, 0, 0], report)

    def test_regular_file_at_limit(self):
        self.input.write_bytes(b"a" + bytes(2097150) + b"z")
        source = """
            test("maximum sized input", () => {
                const f = openSync("input");
                const b = new Uint8Array(fstatSync(f).size);
                assert.equal(readSync(f, b), 2097152);
                assert.equal(readSync(f, b), 0);
                assert.equal(readSync(f, b, 0, 1, 2097151), 1);
                closeSync(f);
                assert.equal(b[0], 122);
                assert.equal(b[2097151], 122);
            });
        """
        self.suite(source)
        # Buffer.alloc charges a step per byte in addition to the file read.
        self.suite(source.replace("new Uint8Array", "Buffer.alloc"), flags=("--large",))

    def test_larger_file_is_read_in_place(self):
        self.input.write_bytes(b"a" + bytes(3000000) + b"z")
        self.suite("""
            for (const name of ["input", "alias"]) test("head and tail of " + name, () => {
                const f = openSync(name, "r");
                assert.equal(fstatSync(f).size, 3000002);
                const b = Buffer.alloc(4);
                assert.equal(readSync(f, b, 0, 4, 0), 4);
                assert.deepEqual([...b], [97, 0, 0, 0]);
                assert.equal(readSync(f, b, 0, 4, 3000000), 2);
                assert.deepEqual([...b], [0, 122, 0, 0]);
                assert.equal(readSync(f, b), 4);
                assert.equal(b[0], 97);
                assert.equal(failure(() => fs.writeSync(f, "x")).code, "EBADF");
                closeSync(f);
                assert.equal(failure(() => readSync(f, b)).code, "EBADF");
            });
            test("stream through a link", async () => {
                let size = 0;
                await new Promise((done, fail) => fs.createReadStream("alias")
                    .on("data", (chunk) => { size += chunk.length; }).on("error", fail).on("end", done));
                assert.equal(size, 3000002);
            });
        """, passed=3)

    def test_limit_and_unsupported_modes_are_fatal(self):
        with open(self.root / "large", "wb") as file:
            file.truncate((1 << 28) + 1)
        outside = TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        host = Path(outside.name) / "host"
        host.write_bytes(b"abcdef")
        for flags in ('"r+"', '"w"', '"rs+"', "constants.O_WRONLY | constants.O_TRUNC"):
            with self.subTest(flags=flags):
                self.suite('test("write denied", () => {openSync(' + json.dumps(str(host)) + "," + flags + ');});', "EACCES", node=False)
                self.assertEqual(host.read_bytes(), b"abcdef")
        self.suite("""
            test("project files", () => {
                for (const [flags, left] of [["r+", "Xbcdef"], ["rs+", "Xbcdef"], [constants.O_WRONLY | constants.O_TRUNC, "X"], ["w", "X"]]) {
                    fs.writeFileSync("mine", "abcdef");
                    const fd = openSync("mine", flags);
                    fs.writeSync(fd, "X");
                    closeSync(fd);
                    assert.equal(fs.readFileSync("mine", "utf8"), left);
                }
            });
        """, node=False)
        for call, error in [
            ('openSync("input", constants.O_WRONLY | constants.O_NOFOLLOW)', "Unsupported openSync"),
            ('openSync("input", "w!")', "Unsupported openSync"),
            ('openSync("large")', "256 MiB"),
            ('fstatSync(openSync("input"), {bigint:true})', "Unsupported stat"),
            ('for(let i=0;i<1025;i++) openSync("input")', "descriptor limit"),
        ]:
            with self.subTest(call=call):
                self.suite('test("fatal", () => {try {' + call + ';} catch(e) {}});', error, node=False)
                self.assertEqual(self.input.read_bytes(), b"abcdef")

    def test_shared_writable_descriptors_preserve_writes(self):
        self.suite("""
            import os from "node:os";
            import path from "node:path";
            import {mkdtempSync, writeFileSync, readFileSync, writeSync} from "node:fs";
            test("two r+ and two append descriptors share backing contents", () => {
                const dir = mkdtempSync(path.join(os.tmpdir(), "fd-shared-"));
                const target = path.join(dir, "data.txt");
                writeFileSync(target, "abc");
                const fd1 = openSync(target, "r+");
                const fd2 = openSync(target, "r+");
                assert.equal(writeSync(fd1, "X", 0), 1);
                assert.equal(writeSync(fd2, "Y", 1), 1);
                const buf = Buffer.alloc(3);
                assert.equal(readSync(fd1, buf, 0, 3, 0), 3);
                assert.equal(buf.toString(), "XYc");
                assert.equal(readFileSync(target, "utf8"), "XYc");
                closeSync(fd1);
                closeSync(fd2);

                const app = path.join(dir, "append.txt");
                writeFileSync(app, "a");
                const a1 = openSync(app, "a+");
                const a2 = openSync(app, "a+");
                assert.equal(writeSync(a1, "b"), 1);
                assert.equal(writeSync(a2, "c"), 1);
                assert.equal(fstatSync(a1).size, 3);
                assert.equal(readFileSync(app, "utf8"), "abc");
                closeSync(a1);
                closeSync(a2);
            });
        """)

    def test_failure_and_repair(self):
        for data, error in [(b"01", "short header"), (b"012", "")]:
            self.input.write_bytes(data)
            self.suite("""
                test("header", () => {
                    const fd = openSync("input"), bytes = Buffer.alloc(3);
                    const n = readSync(fd, bytes);
                    closeSync(fd);
                    assert.equal(n, 3, "short header");
                    assert.equal(bytes.toString(), "012");
                });
            """, error)


if __name__ == "__main__":
    unittest.main()
