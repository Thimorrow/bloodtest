"""Differential tests for Wave 11.3 undici Node core APIs across Node and BloodJS."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")

ESM_BUFFER_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import {
    Buffer,
    INSPECT_MAX_BYTES,
    constants,
    isAscii,
    isUtf8,
    kMaxLength,
    kStringMaxLength,
    transcode,
} from "node:buffer";
import * as bufNs from "node:buffer";
import {
    INSPECT_MAX_BYTES as bareInspectMax,
    kMaxLength as bareMaxLen,
    kStringMaxLength as bareStrMaxLen,
    transcode as bareTranscode,
} from "buffer";

test("node:buffer constants, isUtf8, isAscii match Node 24", () => {
    assert.equal(kStringMaxLength, 536870888);
    assert.equal(kMaxLength, 9007199254740991);
    assert.equal(INSPECT_MAX_BYTES, 50);
    assert.equal(bufNs.kStringMaxLength, kStringMaxLength);
    assert.equal(bufNs.kMaxLength, kMaxLength);
    assert.equal(bufNs.INSPECT_MAX_BYTES, INSPECT_MAX_BYTES);
    assert.equal(bareStrMaxLen, kStringMaxLength);
    assert.equal(bareMaxLen, kMaxLength);
    assert.equal(bareInspectMax, INSPECT_MAX_BYTES);
    assert.equal(constants.MAX_LENGTH, 9007199254740991);
    assert.equal(constants.MAX_STRING_LENGTH, 536870888);
    assert.equal(bufNs.constants, constants);
    assert.equal(bufNs.transcode, transcode);
    assert.equal(bareTranscode, transcode);

    assert.equal(isUtf8(Buffer.from("hi€🎉")), true);
    assert.equal(isUtf8(new Uint8Array([0xc0, 0xaf])), false);
    assert.equal(isUtf8(new Uint8Array([0xed, 0xa0, 0x80])), false);
    assert.equal(isUtf8(new ArrayBuffer(4)), true);
    assert.equal(isUtf8(Buffer.from([0xff, 0x41, 0x42, 0xff]).subarray(1, 3)), true);

    assert.equal(isAscii(Buffer.from("hello\x7f")), true);
    assert.equal(isAscii(Buffer.from([0x80])), false);
    assert.equal(isAscii(new ArrayBuffer(4)), true);
    assert.equal(isAscii(Buffer.from([0xff, 0x41, 0x42, 0xff]).subarray(1, 3)), true);

    assert.throws(() => isUtf8("hi"), { code: "ERR_INVALID_ARG_TYPE" });
    assert.throws(() => isAscii(null), { code: "ERR_INVALID_ARG_TYPE" });
});

test("node:buffer transcode matches Node 24 across encodings and errors", () => {
    const u8 = Buffer.from("hi€🎉");
    const u16 = transcode(u8, "utf8", "utf16le");
    assert.equal(Buffer.isBuffer(u16), true);
    assert.equal(u16.toString("hex"), "68006900ac203cd889df");
    assert.equal(transcode(u16, "ucs-2", "utf-8").toString("hex"), u8.toString("hex"));
    assert.equal(transcode(u8, "utf8", "ascii").toString("hex"), "68693f3f");
    assert.equal(transcode(Buffer.from("hié€ÿ"), "utf8", "latin1").toString("hex"), "6869e93fff");

    const l1 = Buffer.from([0x68, 0x69, 0xe9, 0xff]);
    assert.equal(transcode(l1, "latin1", "utf8").toString("hex"), "6869c3a9c3bf");
    assert.equal(transcode(l1, "binary", "ascii").toString("hex"), "68693f3f");
    assert.equal(transcode(l1, "latin1", "utf16le").toString("hex"), "68006900e900ff00");
    assert.equal(transcode(l1, "latin1", "latin1").toString("hex"), "6869e9ff");

    const asc = Buffer.from([0x68, 0x80, 0xe9, 0xff]);
    assert.equal(transcode(asc, "ascii", "ascii").toString("hex"), "683f3f3f");
    assert.equal(transcode(asc, "ascii", "latin1").toString("hex"), "683f3f3f");
    assert.equal(transcode(asc, "ascii", "utf8").toString("hex"), "68efbfbdefbfbdefbfbd");
    assert.equal(transcode(asc, "ascii", "utf16le").toString("hex"), "68008000e900ff00");

    assert.equal(transcode(Buffer.from([0x68, 0x00, 0x7f, 0x00, 0x80, 0x00, 0xe9, 0x00]), "utf16le", "ascii").toString("hex"), "687f3f3f");
    assert.equal(transcode(Buffer.from([0x68, 0x00, 0xff, 0x00, 0x00, 0x01]), "utf16le", "latin1").toString("hex"), "68ff3f");
    assert.equal(transcode(Buffer.from([0x68, 0x00, 0x69]), "utf16le", "utf8").toString("hex"), "68");
    assert.equal(transcode(Buffer.from([0x68, 0x00, 0x69]), "utf16le", "utf16le").toString("hex"), "6800fdff");
    assert.equal(transcode(Buffer.from([0x00, 0xd8]), "utf16le", "latin1").toString("hex"), "3f");
    assert.equal(transcode(Buffer.from([0x00, 0xd8]), "utf16le", "ascii").toString("hex"), "3f");
    assert.equal(transcode(Buffer.from([0x00, 0xd8]), "utf16le", "utf16le").toString("hex"), "fdff");
    assert.equal(transcode(Buffer.from("🎉", "utf16le"), "utf16le", "latin1").toString("hex"), "3f");
    assert.equal(transcode(Buffer.from("🎉", "utf16le"), "utf16le", "ascii").toString("hex"), "3f");

    // Maximal subpart U+FFFD replacement on invalid UTF-8
    assert.equal(transcode(Buffer.from([0xc0, 0xaf, 0x62]), "utf8", "utf8").toString("hex"), "efbfbdefbfbd62");
    assert.equal(transcode(Buffer.from([0xe2, 0x82, 0x41]), "utf8", "utf8").toString("hex"), "efbfbd41");
    assert.equal(transcode(Buffer.from([0xf0, 0x9f, 0x8e, 0x41]), "utf8", "utf8").toString("hex"), "efbfbd41");
    assert.equal(transcode(Buffer.from([0xed, 0xa0, 0x80, 0x41]), "utf8", "utf8").toString("hex"), "efbfbdefbfbdefbfbd41");
    assert.equal(transcode(Buffer.from([0xf4, 0x90, 0x80, 0x80, 0x41]), "utf8", "utf8").toString("hex"), "efbfbdefbfbdefbfbdefbfbd41");
    assert.equal(transcode(Buffer.from([0x61, 0xff, 0x62]), "utf8", "latin1").toString("hex"), "613f62");
    assert.equal(transcode(Buffer.from([0x61, 0xff, 0x62]), "utf8", "ascii").toString("hex"), "613f62");

    // Always returns a fresh Buffer copy, and respects subarray slices
    const copy = transcode(u8, "utf8", "utf8");
    assert.equal(Buffer.isBuffer(copy), true);
    assert.equal(copy === u8, false);
    assert.equal(copy.toString("hex"), u8.toString("hex"));
    const sub = new Uint8Array([0xff, 0x41, 0x42, 0xff]).subarray(1, 3);
    assert.equal(transcode(sub, "utf8", "utf16le").toString("hex"), "41004200");
    assert.equal(transcode(Buffer.alloc(0), "utf8", "utf16le").length, 0);

    // Errors match Node 24
    assert.throws(() => transcode(Buffer.from([0x61, 0xff]), "utf8", "utf16le"), { code: "U_INVALID_CHAR_FOUND" });
    assert.throws(() => transcode(Buffer.from([0x00, 0xd8]), "utf16le", "utf8"), { code: "U_INVALID_CHAR_FOUND" });
    assert.throws(() => transcode(Buffer.from("a"), "hex", "utf8"), { code: "U_ILLEGAL_ARGUMENT_ERROR" });
    assert.throws(() => transcode(Buffer.from("a"), "utf8", "bogus"), { code: "U_ILLEGAL_ARGUMENT_ERROR" });
    assert.throws(() => transcode("abc", "utf8", "utf8"), { code: "ERR_INVALID_ARG_TYPE" });
    assert.throws(() => transcode(new ArrayBuffer(2), "utf8", "utf16le"), { code: "ERR_INVALID_ARG_TYPE" });
    assert.throws(() => transcode(new DataView(new ArrayBuffer(2)), "utf8", "utf16le"), { code: "ERR_INVALID_ARG_TYPE" });
    assert.throws(() => transcode(new Int16Array([0x4142]), "utf8", "utf16le"), { code: "ERR_INVALID_ARG_TYPE" });
});
"""

ESM_CORE_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import httpMod, { maxHeaderSize } from "node:http";
import * as httpNs from "node:http";
import { maxHeaderSize as bareMaxHeaderSize } from "http";
import utilMod, { types as utilTypes } from "node:util";
import utilTypesMod, { isProxy } from "node:util/types";
import * as utilTypesNs from "node:util/types";
import wtMod, { MessageChannel, markAsUncloneable } from "node:worker_threads";
import * as wtNs from "node:worker_threads";
import {
    Duplex,
    PassThrough,
    Readable,
    Writable,
    isDestroyed,
} from "node:stream";
import * as streamNs from "node:stream";
import { isDestroyed as bareIsDestroyed } from "stream";

test("node:http maxHeaderSize matches Node 24", () => {
    assert.equal(maxHeaderSize, 16384);
    assert.equal(httpMod.maxHeaderSize, 16384);
    assert.equal(httpNs.maxHeaderSize, 16384);
    assert.equal(bareMaxHeaderSize, 16384);
});

test("node:util.types.isProxy and node:worker_threads.markAsUncloneable match Node 24", () => {
    assert.equal(Object.keys(utilMod).includes("markAsUncloneable"), false);
    assert.equal(typeof wtMod.markAsUncloneable, "function");
    assert.equal(wtNs.markAsUncloneable, markAsUncloneable);
    assert.equal(markAsUncloneable({}), undefined);
    assert.equal(markAsUncloneable(42), undefined);
    assert.equal(markAsUncloneable(null), undefined);

    const mc = new MessageChannel();
    const blocked = { x: 1 };
    markAsUncloneable(blocked);
    assert.throws(() => mc.port1.postMessage(blocked), { name: "DataCloneError" });
    mc.port1.close();
    mc.port2.close();

    const target = { a: 1 };
    const proxy = new Proxy(target, {});
    assert.equal(utilTypes.isProxy(proxy), true);
    assert.equal(utilTypes.isProxy(target), false);
    assert.equal(utilTypes.isProxy(null), false);
    assert.equal(utilTypes.isProxy(123), false);
    assert.equal(utilTypesMod.isProxy(proxy), true);
    assert.equal(utilTypesNs.isProxy(proxy), true);
    assert.equal(isProxy(proxy), true);
    assert.equal(isProxy(target), false);
});

test("node:stream.isDestroyed matches Node 24", () => {
    assert.equal(streamNs.isDestroyed, isDestroyed);
    assert.equal(bareIsDestroyed, isDestroyed);
    assert.equal(isDestroyed(undefined), null);
    assert.equal(isDestroyed(null), null);
    assert.equal(isDestroyed(1), null);
    assert.equal(isDestroyed("s"), null);
    assert.equal(isDestroyed([]), null);
    assert.equal(isDestroyed({}), null);
    assert.equal(isDestroyed({ destroyed: true }), null);
    assert.equal(isDestroyed({ destroyed: false }), null);
    assert.equal(isDestroyed({ _readableState: { destroyed: true } }), true);
    assert.equal(isDestroyed({ _writableState: { destroyed: true } }), true);
    assert.equal(isDestroyed({ _readableState: { destroyed: false }, _writableState: { destroyed: true } }), true);
    assert.equal(isDestroyed({ _readableState: { destroyed: true }, _writableState: { destroyed: false } }), false);
    assert.equal(isDestroyed({ _readableState: {} }), false);
    assert.equal(isDestroyed({ _readableState: null }), null);
    assert.equal(isDestroyed({ _readableState: true }), false);
    assert.equal(isDestroyed(new ReadableStream({})), null);

    const rs = new Readable({ read() {} });
    assert.equal(isDestroyed(rs), false);
    rs.destroy();
    assert.equal(isDestroyed(rs), true);

    const ws = new Writable({ write(_c, _e, cb) { cb(); } });
    assert.equal(isDestroyed(ws), false);
    ws.destroy();
    assert.equal(isDestroyed(ws), true);

    const dx = new Duplex({ read() {}, write(_c, _e, cb) { cb(); } });
    assert.equal(isDestroyed(dx), false);
    dx.destroy();
    assert.equal(isDestroyed(dx), true);

    const pt = new PassThrough();
    assert.equal(isDestroyed(pt), false);
    pt.destroy();
    assert.equal(isDestroyed(pt), true);
});
"""

ESM_ZLIB_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import zlibMod, {
    brotliCompressSync,
    constants,
    createBrotliDecompress,
    createZstdDecompress,
    zstdCompressSync,
} from "node:zlib";
import * as zlibNs from "node:zlib";

test("node:zlib constants match Node 24", () => {
    assert.equal(zlibMod.Z_DEFAULT_WINDOWBITS, 15);
    assert.equal(constants.Z_DEFAULT_WINDOWBITS, 15);
    assert.equal(zlibMod.Z_SYNC_FLUSH, 2);
    assert.equal(constants.Z_SYNC_FLUSH, 2);
    assert.equal(constants.BROTLI_OPERATION_FLUSH, 1);
    assert.equal(zlibMod.ZSTD_d_windowLogMax, 100);
    assert.equal(constants.ZSTD_d_windowLogMax, 100);
    assert.equal(zlibMod.ZSTD_e_continue, 0);
    assert.equal(constants.ZSTD_e_continue, 0);
    assert.equal(zlibMod.ZSTD_e_end, 2);
    assert.equal(constants.ZSTD_e_end, 2);
    assert.equal(zlibNs.createBrotliDecompress, createBrotliDecompress);
    assert.equal(zlibNs.createZstdDecompress, createZstdDecompress);
});

test("node:zlib createBrotliDecompress and createZstdDecompress round-trip", async () => {
    const payload = Buffer.from("undici core api compression payload ".repeat(8));

    const brData = brotliCompressSync(payload);
    const brOut = await new Promise((resolve, reject) => {
        const chunks = [];
        const dec = createBrotliDecompress();
        dec.on("data", (c) => chunks.push(c));
        dec.on("error", reject);
        dec.on("end", () => resolve(Buffer.concat(chunks)));
        dec.end(brData);
    });
    assert.equal(brOut.equals(payload), true);

    const zsData = zstdCompressSync(payload);
    const zsOut = await new Promise((resolve, reject) => {
        const chunks = [];
        const dec = createZstdDecompress();
        dec.on("data", (c) => chunks.push(c));
        dec.on("error", reject);
        dec.on("end", () => resolve(Buffer.concat(chunks)));
        dec.end(zsData);
    });
    assert.equal(zsOut.equals(payload), true);
});
"""

CJS_CORE_TEST = r"""
"use strict";
const assert = require("node:assert/strict");
const http = require("node:http");
const util = require("node:util");
const utilTypes = require("node:util/types");
const wt = require("node:worker_threads");
const zlib = require("node:zlib");

assert.equal(http.maxHeaderSize, 16384);
assert.equal(Object.keys(util).includes("markAsUncloneable"), false);
assert.equal(typeof wt.markAsUncloneable, "function");
assert.equal(wt.markAsUncloneable({}), undefined);
assert.equal(util.types.isProxy(new Proxy({}, {})), true);
assert.equal(utilTypes.isProxy({}), false);
assert.equal(zlib.Z_DEFAULT_WINDOWBITS, 15);
assert.equal(zlib.Z_SYNC_FLUSH, 2);
assert.equal(zlib.constants.BROTLI_OPERATION_FLUSH, 1);
assert.equal(zlib.constants.ZSTD_d_windowLogMax, 100);
assert.equal(zlib.constants.ZSTD_e_continue, 0);
assert.equal(zlib.constants.ZSTD_e_end, 2);
assert.equal(typeof zlib.createBrotliDecompress, "function");
assert.equal(typeof zlib.createZstdDecompress, "function");
console.log("CJS_OK");
"""

INTENTIONAL_FAIL_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import { maxHeaderSize } from "node:http";

test("intentional mismatch must fail", () => {
    assert.equal(maxHeaderSize, 1);
});
"""


@unittest.skipUnless(NODE, "node binary required for differential tests")
class TestBloodjsUndiciCoreApis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def run_cmd(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(cmd, cwd=self.root, text=True, capture_output=True)

    def assert_node_and_blood_pass(self, name: str, content: str):
        path = self.write(name, content)
        node_res = self.run_cmd([NODE, "--test", str(path)])
        self.assertEqual(node_res.returncode, 0, f"node failed:\n{node_res.stdout}\n{node_res.stderr}")
        js_res = self.run_cmd([str(BLOODJS), "--test", str(path)])
        self.assertEqual(js_res.returncode, 0, f"bloodjs failed:\n{js_res.stdout}\n{js_res.stderr}")
        bt_res = self.run_cmd([str(BLOODTEST), "--blood", "--json", name])
        self.assertEqual(bt_res.returncode, 0, f"bloodtest failed:\n{bt_res.stdout}\n{bt_res.stderr}")

    def test_buffer_constants_utf8_ascii_transcode(self):
        self.assert_node_and_blood_pass("buffer.test.mjs", ESM_BUFFER_TEST)

    def test_http_util_worker_threads_stream(self):
        self.assert_node_and_blood_pass("core.test.mjs", ESM_CORE_TEST)

    def test_zlib_constants_and_decompress_streams(self):
        self.assert_node_and_blood_pass("zlib.test.mjs", ESM_ZLIB_TEST)

    def test_cjs_core_exports(self):
        path = self.write("core.cjs", CJS_CORE_TEST)
        node_res = self.run_cmd([NODE, str(path)])
        self.assertEqual(node_res.returncode, 0, f"node failed:\n{node_res.stdout}\n{node_res.stderr}")
        js_res = self.run_cmd([str(BLOODJS), str(path)])
        self.assertEqual(js_res.returncode, 0, f"bloodjs failed:\n{js_res.stdout}\n{js_res.stderr}")
        self.assertEqual(js_res.stdout.strip(), node_res.stdout.strip())

    def test_assertion_failure_propagates(self):
        path = self.write("fail.test.mjs", INTENTIONAL_FAIL_TEST)
        node_res = self.run_cmd([NODE, "--test", str(path)])
        self.assertNotEqual(node_res.returncode, 0)
        js_res = self.run_cmd([str(BLOODJS), "--test", str(path)])
        self.assertNotEqual(js_res.returncode, 0)
        bt_res = self.run_cmd([str(BLOODTEST), "--blood", "--json", "fail.test.mjs"])
        self.assertNotEqual(bt_res.returncode, 0)


if __name__ == "__main__":
    unittest.main()
