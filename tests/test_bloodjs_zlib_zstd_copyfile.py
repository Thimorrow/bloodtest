"""Differential tests for node:zlib Zstd (RFC 8878) and fs.copyFile* against Node v24.22.2."""

import base64
import json
import os
import random
import shutil
import subprocess
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
BLOODJS = ROOT / "bloodjs"


def make_samples():
    rng = random.Random(20261226)
    english = (
        "When designing a compression format that balances throughput and ratio, "
        "finite state entropy coding combines the speed of Huffman tables with "
        "fractional bit precision across literal lengths, match lengths, and offsets. "
    ) * 40
    json_payload = json.dumps(
        [
            {
                "id": i,
                "name": f"service-node-{i % 12}",
                "status": "healthy" if i % 5 else "degraded",
                "tags": ["http", "zstd", "stream", f"region-{i % 4}"],
                "latencyMs": round((i * 1.37) % 90, 2),
                "message": "ok response from upstream endpoint",
            }
            for i in range(180)
        ]
    ).encode()
    large = ("The quick brown fox jumps over the lazy dog. 0123456789\n" * 3500).encode()
    rand_bytes = bytes(rng.getrandbits(8) for _ in range(12000))
    return [
        ("empty", b""),
        ("single", b"x"),
        ("short", b"hello world"),
        ("utf8_nul", "a\0α💡🎉\n".encode()),
        ("rle_small", b"A" * 500),
        ("rle_large", b"Z" * 160000),
        ("english", english.encode()),
        ("json", json_payload),
        ("large_multiblock", large),
        ("random_incompressible", rand_bytes),
    ]


class ZstdAndCopyFile(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The folder above the project belongs to the test as well.
        self.dir = Path(tmp.name) / "project"
        self.dir.mkdir()

    def run_js(self, code, tool=None, ext=".mjs", args=(), status=0, env_extra=None):
        entry = self.dir / f"case{ext}"
        entry.write_text(code)
        cmd = [str(tool or BLOODJS), *args, str(entry)]
        env = {**os.environ, "PATH": ""} if tool is None else dict(os.environ)
        if env_extra:
            env.update(env_extra)
        run = subprocess.run(cmd, cwd=self.dir, env=env, timeout=30, capture_output=True, text=True)
        self.assertEqual(run.returncode, status, f"tool={tool}\nstdout:\n{run.stdout}\nstderr:\n{run.stderr}")
        return run

    @unittest.skipUnless(NODE, "Node v24.22.2 required")
    def test_zstd_constants_match_node(self):
        code = r"""
            import z, { constants } from "node:zlib";
            const names = Object.keys(constants).filter(k => k.startsWith("ZSTD_")).sort();
            const map = Object.fromEntries(names.map(k => [k, constants[k]]));
            const topOk = names.every(k => z[k] === constants[k]);
            const nonEnum = names.every(k => !Object.getOwnPropertyDescriptor(z, k).enumerable);
            console.log(JSON.stringify({ count: names.length, topOk, nonEnum, map }));
        """
        node_out = json.loads(self.run_js(code, tool=NODE).stdout)
        blood_out = json.loads(self.run_js(code).stdout)
        self.assertEqual(blood_out, node_out)

    @unittest.skipUnless(NODE, "Node v24.22.2 required")
    def test_zstd_interop_node_to_bloodjs(self):
        samples = make_samples()
        payloads = json.dumps([[name, base64.b64encode(data).decode()] for name, data in samples])
        node_encode = r"""
            import { zstdCompressSync, constants } from "node:zlib";
            const samples = __PAYLOADS__;
            const out = [];
            for (const [name, b64] of samples) {
                const raw = Buffer.from(b64, "base64");
                for (const [tag, opts] of [
                    ["default", {}],
                    ["checksum", { params: { [constants.ZSTD_c_checksumFlag]: 1 } }],
                    ["nocsize", { params: { [constants.ZSTD_c_contentSizeFlag]: 0 } }],
                    ["lvl1", { params: { [constants.ZSTD_c_compressionLevel]: 1 } }],
                    ["lvl9", { params: { [constants.ZSTD_c_compressionLevel]: 9 } }],
                    ["lvl19", { params: { [constants.ZSTD_c_compressionLevel]: 19 } }],
                ]) {
                    const frame = zstdCompressSync(raw, opts);
                    out.push([name, tag, frame.toString("base64"), b64]);
                }
            }
            console.log(JSON.stringify(out));
        """.replace("__PAYLOADS__", payloads)
        cases = json.loads(self.run_js(node_encode, tool=NODE).stdout)
        self.assertEqual(len(cases), len(samples) * 6)
        for name, tag, frame_b64, expected_b64 in cases:
            with self.subTest(sample=name, mode=tag):
                decode_script = (
                    'import { zstdDecompressSync } from "node:zlib";\n'
                    f'const frame = Buffer.from({json.dumps(frame_b64)}, "base64");\n'
                    'const got = zstdDecompressSync(frame);\n'
                    'if (!Buffer.isBuffer(got)) throw new Error("expected Buffer");\n'
                    'console.log(got.toString("base64"));\n'
                )
                got_b64 = self.run_js(decode_script).stdout.strip()
                self.assertEqual(got_b64, expected_b64, f"mismatch on {name}:{tag}")

    @unittest.skipUnless(NODE, "Node v24.22.2 required")
    def test_zstd_interop_bloodjs_to_node_and_roundtrip(self):
        samples = make_samples()
        for name, data in samples:
            b64 = base64.b64encode(data).decode()
            for tag, opts_js in [
                ("default", "{}"),
                ("checksum", "{ params: { [constants.ZSTD_c_checksumFlag]: 1 } }"),
                ("nocsize", "{ params: { [constants.ZSTD_c_contentSizeFlag]: 0 } }"),
                ("lvl0", "{ params: { [constants.ZSTD_c_compressionLevel]: 0 } }"),
            ]:
                with self.subTest(sample=name, mode=tag):
                    blood_encode = (
                        'import { zstdCompressSync, constants } from "node:zlib";\n'
                        f'const raw = Buffer.from({json.dumps(b64)}, "base64");\n'
                        f'const frame = zstdCompressSync(raw, {opts_js});\n'
                        'console.log(frame.toString("base64"));\n'
                    )
                    frame_b64 = self.run_js(blood_encode).stdout.strip()
                    blood_decode = (
                        'import { zstdDecompressSync } from "node:zlib";\n'
                        f'const frame = Buffer.from({json.dumps(frame_b64)}, "base64");\n'
                        'console.log(zstdDecompressSync(frame).toString("base64"));\n'
                    )
                    self.assertEqual(self.run_js(blood_decode).stdout.strip(), b64, f"self roundtrip mismatch on {name}:{tag}")
                    node_decode = (
                        'import { zstdDecompressSync } from "node:zlib";\n'
                        f'const frame = Buffer.from({json.dumps(frame_b64)}, "base64");\n'
                        'console.log(zstdDecompressSync(frame).toString("base64"));\n'
                    )
                    got_b64 = self.run_js(node_decode, tool=NODE).stdout.strip()
                    self.assertEqual(got_b64, b64, f"node decode mismatch on {name}:{tag}")

    @unittest.skipUnless(NODE, "Node v24.22.2 required")
    def test_zstd_compression_ratio_on_repeated_data(self):
        data = b"repetitive structured payload line 0123456789\n" * 500
        b64 = base64.b64encode(data).decode()
        code = (
            'import { zstdCompressSync, zstdDecompressSync } from "node:zlib";\n'
            f'const raw = Buffer.from({json.dumps(b64)}, "base64");\n'
            'const frame = zstdCompressSync(raw);\n'
            'console.log(JSON.stringify({ raw: raw.length, wire: frame.length, ok: zstdDecompressSync(frame).equals(raw) }));\n'
        )
        res = json.loads(self.run_js(code).stdout)
        self.assertTrue(res["ok"])
        self.assertLess(res["wire"], res["raw"] // 4, res)

    @unittest.skipUnless(NODE, "Node v24.22.2 required")
    def test_zstd_concatenated_and_skippable_frames(self):
        raw_a = b"alpha frame " * 100
        raw_b = b"beta frame " * 150
        skip_payload = b"metadata-skip"
        skippable = struct.pack("<II", 0x184D2A50, len(skip_payload)) + skip_payload
        make_node = (
            'import { zstdCompressSync } from "node:zlib";\n'
            'console.log(JSON.stringify([\n'
            f'    zstdCompressSync(Buffer.from({json.dumps(base64.b64encode(raw_a).decode())}, "base64")).toString("base64"),\n'
            f'    zstdCompressSync(Buffer.from({json.dumps(base64.b64encode(raw_b).decode())}, "base64")).toString("base64"),\n'
            ']));\n'
        )
        fa_b64, fb_b64 = json.loads(self.run_js(make_node, tool=NODE).stdout)
        joined = skippable + base64.b64decode(fa_b64) + skippable + base64.b64decode(fb_b64)
        expected_b64 = base64.b64encode(raw_a + raw_b).decode()
        code = (
            'import { zstdDecompressSync } from "node:zlib";\n'
            f'const joined = Buffer.from({json.dumps(base64.b64encode(joined).decode())}, "base64");\n'
            'const padded = Buffer.concat([Buffer.from([9, 8]), joined, Buffer.from([7])]);\n'
            'const view = new DataView(padded.buffer, padded.byteOffset + 2, joined.length);\n'
            'const sub = padded.subarray(2, 2 + joined.length);\n'
            'console.log(JSON.stringify([\n'
            '    zstdDecompressSync(joined).toString("base64"),\n'
            '    zstdDecompressSync(view).toString("base64"),\n'
            '    zstdDecompressSync(sub).toString("base64"),\n'
            ']));\n'
        )
        for tool in (None, NODE):
            with self.subTest(tool=tool):
                out = json.loads(self.run_js(code, tool=tool).stdout)
                self.assertEqual(out, [expected_b64, expected_b64, expected_b64])

    @unittest.skipUnless(NODE, "Node v24.22.2 required")
    def test_zstd_async_streams_and_bound_factory(self):
        code = r"""
            import test from "node:test";
            import assert from "node:assert/strict";
            import z, {
                createZstdCompress,
                createZstdDecompress,
                zstdCompress,
                zstdDecompress,
                zstdCompressSync,
                zstdDecompressSync,
                constants,
            } from "node:zlib";
            import * as ns from "zlib";

            const payload = Buffer.from("undici zstd payload 💡 ".repeat(1024));

            function collect(stream, writes) {
                return new Promise((resolve, reject) => {
                    const chunks = [];
                    stream.on("data", c => chunks.push(c));
                    stream.on("error", reject);
                    stream.on("end", () => resolve(Buffer.concat(chunks)));
                    for (const w of writes) stream.write(w);
                    stream.end();
                });
            }

            test("exports and bound createZstdDecompress", async () => {
                assert.equal(ns.default, z);
                assert.equal(ns.createZstdDecompress, createZstdDecompress);
                assert.equal(ns.createZstdCompress, createZstdCompress);
                assert.equal(ns.constants, constants);
                const factory = createZstdDecompress.bind(null, {
                    params: { [constants.ZSTD_d_windowLogMax]: 23 },
                });
                const compressed = zstdCompressSync(payload);
                const out = await collect(factory(), [
                    compressed.subarray(0, 5),
                    compressed.subarray(5, 19),
                    compressed.subarray(19),
                ]);
                assert.equal(out.equals(payload), true);
            });

            test("streaming compress -> decompress via pipe", async () => {
                const enc = createZstdCompress({ params: { [constants.ZSTD_c_checksumFlag]: 1 } });
                const dec = createZstdDecompress({ chunkSize: 1024 });
                const out = await new Promise((resolve, reject) => {
                    const chunks = [];
                    dec.on("data", c => chunks.push(c));
                    dec.on("error", reject);
                    enc.on("error", reject);
                    dec.on("end", () => resolve(Buffer.concat(chunks)));
                    enc.pipe(dec);
                    enc.write(payload.subarray(0, 100));
                    enc.end(payload.subarray(100));
                });
                assert.equal(out.equals(payload), true);
                assert.equal(enc.bytesWritten, payload.length);
            });

            test("streaming truncated frame emits error", async () => {
                const compressed = zstdCompressSync(payload);
                const err = await new Promise((resolve) => {
                    const dec = createZstdDecompress();
                    dec.on("error", resolve);
                    dec.end(compressed.subarray(0, compressed.length - 1));
                });
                assert.equal(err.code, "Z_BUF_ERROR");
            });

            test("async callbacks", async () => {
                const wire = await new Promise((ok, fail) => {
                    const input = Buffer.from(payload);
                    zstdCompress(input, (err, res) => (err ? fail(err) : ok(res)));
                    input.fill(0);
                });
                const back = await new Promise((ok, fail) => {
                    const copy = Buffer.from(wire);
                    zstdDecompress(copy, (err, res) => (err ? fail(err) : ok(res)));
                    copy.fill(0);
                });
                assert.equal(back.equals(payload), true);
                assert.equal(zstdDecompressSync(wire).equals(payload), true);
            });
        """
        run = self.run_js(code, args=("--test", "--json"))
        report = json.loads(run.stdout)
        self.assertEqual((report["passed"], report["failed"]), (4, 0), report)

    def test_zstd_cjs_require(self):
        code = r"""
            const { createZstdCompress, createZstdDecompress, zstdCompressSync, zstdDecompressSync, constants } = require("node:zlib");
            const input = Buffer.from("cjs zstd check ".repeat(200));
            const out = zstdDecompressSync(zstdCompressSync(input));
            console.log(JSON.stringify([
                typeof createZstdCompress,
                typeof createZstdDecompress,
                constants.ZSTD_d_windowLogMax,
                out.equals(input),
            ]));
        """
        for tool in (None, NODE):
            with self.subTest(tool=tool):
                out = json.loads(self.run_js(code, tool=tool, ext=".cjs").stdout)
                self.assertEqual(out, ["function", "function", 100, True])

    @unittest.skipUnless(NODE, "Node v24.22.2 required")
    def test_zstd_errors_and_limits(self):
        make_node = r"""
            import { zstdCompressSync, constants } from "node:zlib";
            const big = Buffer.from("A💡Z\0".repeat(4096));
            console.log(JSON.stringify(
                zstdCompressSync(big, { params: { [constants.ZSTD_c_checksumFlag]: 1 } }).toString("base64")
            ));
        """
        frame_b64 = self.run_js(make_node, tool=NODE).stdout.strip()
        code = r"""
            import { zstdDecompressSync, createZstdDecompress, constants } from "node:zlib";
            const frame = Buffer.from(__FRAME__, "base64");
            const badCsum = Buffer.from(frame);
            badCsum[badCsum.length - 1] ^= 1;
            function check(fn) {
                try { fn(); return "missed"; }
                catch (e) { return [e.name, e.code]; }
            }
            console.log(JSON.stringify([
                check(() => zstdDecompressSync(Buffer.alloc(0))),
                check(() => zstdDecompressSync(Buffer.from("not zstd"))),
                check(() => zstdDecompressSync(frame.subarray(0, frame.length - 1))),
                check(() => zstdDecompressSync(badCsum)),
                check(() => zstdDecompressSync(frame, { maxOutputLength: 10 })),
                check(() => zstdDecompressSync(frame, { params: { [constants.ZSTD_d_windowLogMax]: 10 } })),
                check(() => createZstdDecompress({ params: { 100: -1 } })),
                check(() => createZstdDecompress({ params: { 100: 9 } })),
                check(() => createZstdDecompress({ params: { 100: 32 } })),
                check(() => createZstdDecompress({ params: { 100: 1.5 } })),
                check(() => createZstdDecompress({ params: { 100: true } })),
                check(() => createZstdDecompress({ params: { 999: 1 } })),
            ]));
        """.replace("__FRAME__", frame_b64)
        out = json.loads(self.run_js(code).stdout)
        self.assertEqual(out[0], ["Error", "Z_BUF_ERROR"])
        self.assertEqual(out[1], ["Error", "ZSTD_error_prefix_unknown"])
        self.assertEqual(out[2], ["Error", "Z_BUF_ERROR"])
        self.assertEqual(out[3], ["Error", "ZSTD_error_checksum_wrong"])
        self.assertEqual(out[4], ["RangeError", "ERR_BUFFER_TOO_LARGE"])
        self.assertEqual(out[5], ["Error", "ZSTD_error_frameParameter_windowTooLarge"])
        for entry in out[6:]:
            self.assertNotEqual(entry, "missed")

    def test_fs_copy_file_all_apis_and_sandbox(self):
        (self.dir / "host_src.txt").write_bytes(b"host-bytes-\x00-\xff")
        code = r"""
            import test from "node:test";
            import assert from "node:assert/strict";
            import fs, { copyFile, copyFileSync, constants, readFileSync, writeFileSync, mkdirSync, symlinkSync } from "node:fs";
            import fsp, { copyFile as copyFileAsync } from "node:fs/promises";
            import os from "node:os";
            import path from "node:path";

            const tmp = os.tmpdir();

            test("constants and exports", () => {
                assert.equal(constants.COPYFILE_EXCL, 1);
                assert.equal(constants.COPYFILE_FICLONE, 2);
                assert.equal(constants.COPYFILE_FICLONE_FORCE, 4);
                assert.equal(fs.copyFileSync, copyFileSync);
                assert.equal(fs.copyFile, copyFile);
                assert.equal(fs.promises.copyFile, copyFileAsync);
                assert.equal(fsp.copyFile, copyFileAsync);
            });

            test("copyFileSync virtual and project -> virtual", () => {
                const dir = path.join(tmp, "cf-sync");
                mkdirSync(dir, { recursive: true });
                const src = path.join(dir, "src.bin");
                const dst = path.join(dir, "dst.bin");
                const fromHost = path.join(dir, "from_host.bin");
                const data = Buffer.from([0, 1, 2, 254, 255]);
                writeFileSync(src, data);
                copyFileSync(src, dst);
                assert.equal(readFileSync(dst).equals(data), true);
                copyFileSync(dst, dst);
                assert.equal(readFileSync(dst).equals(data), true);
                copyFileSync(src, dst, constants.COPYFILE_FICLONE);
                assert.equal(readFileSync(dst).equals(data), true);
                assert.throws(() => copyFileSync(src, dst, constants.COPYFILE_EXCL), e => e.code === "EEXIST" && e.syscall === "copyfile");
                assert.throws(() => copyFileSync(src, path.join(dir, "fc"), constants.COPYFILE_FICLONE_FORCE), e => e.code === "ENOSYS");
                copyFileSync("host_src.txt", fromHost);
                assert.equal(readFileSync(fromHost).equals(Buffer.from("host-bytes-\x00-\xff", "latin1")), true);
                const link = path.join(dir, "link.bin");
                symlinkSync(src, link);
                const fromLink = path.join(dir, "from_link.bin");
                copyFileSync(link, fromLink);
                assert.equal(readFileSync(fromLink).equals(data), true);
            });

            test("copyFileSync errors and host write denial", () => {
                const dir = path.join(tmp, "cf-err");
                mkdirSync(dir, { recursive: true });
                const src = path.join(dir, "ok.txt");
                writeFileSync(src, "ok");
                assert.throws(() => copyFileSync(path.join(dir, "missing"), path.join(dir, "x")), e => e.code === "ENOENT");
                assert.throws(() => copyFileSync(src, path.join(dir, "nope", "x")), e => e.code === "ENOENT");
                assert.throws(() => copyFileSync(dir, path.join(dir, "d")), e => e.code === "EISDIR");
                assert.throws(() => copyFileSync(src, dir), e => e.code === "EISDIR");
                assert.throws(() => copyFileSync(src, "../host_dest.txt"), e => e.code === "EACCES");
                assert.throws(() => copyFileSync("host_src.txt", "../host_dest.txt"), e => e.code === "EACCES");
                assert.throws(() => copyFileSync(src, path.join(dir, "m1"), 8), e => e.code === "ERR_OUT_OF_RANGE");
                assert.throws(() => copyFileSync(src, path.join(dir, "m2"), -1), e => e.code === "ERR_OUT_OF_RANGE");
                assert.throws(() => copyFileSync(src, path.join(dir, "m3"), "1"), e => e.code === "ERR_INVALID_ARG_TYPE");
                assert.throws(() => copyFileSync(src, dir + "/."), e => e.code === "EISDIR");
            });

            test("fs.copyFile callback and fs.promises.copyFile", async () => {
                const dir = path.join(tmp, "cf-async");
                mkdirSync(dir, { recursive: true });
                const dst1 = path.join(dir, "cb.bin");
                const dst2 = path.join(dir, "pr.bin");
                await new Promise((ok, fail) => copyFile("host_src.txt", dst1, err => (err ? fail(err) : ok())));
                assert.equal(readFileSync(dst1).equals(Buffer.from("host-bytes-\x00-\xff", "latin1")), true);
                await new Promise(resolve => {
                    copyFile(dst1, dst1, constants.COPYFILE_EXCL, err => {
                        assert.equal(err.code, "EEXIST");
                        resolve();
                    });
                });
                await copyFileAsync(dst1, dst2, constants.COPYFILE_EXCL);
                assert.equal(readFileSync(dst2).equals(Buffer.from("host-bytes-\x00-\xff", "latin1")), true);
                let err1;
                try { await copyFileAsync(dst1, dst2, constants.COPYFILE_EXCL); } catch (e) { err1 = e; }
                assert.equal(err1 && err1.code, "EEXIST");
                let err2;
                try { await copyFileAsync("host_src.txt", "../host_dest.txt"); } catch (e) { err2 = e; }
                assert.equal(err2 && err2.code, "EACCES");
            });
        """
        run = self.run_js(code, args=("--test", "--json"))
        report = json.loads(run.stdout)
        self.assertEqual((report["passed"], report["failed"]), (4, 0), report)
        self.assertFalse((self.dir.parent / "host_dest.txt").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
