"""Verify byte operations, buffered file streams and compression in the real CLI."""

import base64
import gzip
import json
import subprocess
import unittest
import zlib

if __package__:
    from . import test_host
else:
    import test_host


class BinaryIO(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_compare_search_and_copy_with_node(self):
        source = r"""
            function operations() {
              const out = [];
              const a = Buffer.from("abcéabc\0");
              for (const needle of [Buffer.from("ab"), Uint8Array.of(0xc3, 0xa9), "", "é", "abc", 353]) {
                for (const pos of [undefined, -90, -7, -1, 0, 1, 5, 6, 9, 40]) {
                  out.push([a.indexOf(needle, pos), a.lastIndexOf(needle, pos), a.includes(needle, pos)]);
                }
              }
              for (const args of [[1,0,6], [0,2,9], [3,0,1], [10,0,6]]) {
                const b = Buffer.from(a);
                out.push(b.copy(b, ...args), [...b]);
              }
              return out;
            }
        """
        expected = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(operations()))"], text=True, timeout=10,
        )
        self.check(source + 'test("matches Node", () => expect(operations()).toEqual(' + expected + '));', passed=1)

    def test_external_data_callbacks_and_limits(self):
        data = bytes(range(256)) * 3
        fixtures = {name: base64.b64encode(value).decode() for name, value in {
            "gunzip": gzip.compress(data),
            "inflate": zlib.compress(data),
            "inflateRaw": zlib.compress(data)[2:-4],
        }.items()}
        self.check("""
            import * as z from "node:zlib";
            const data = Buffer.from(Array.from({length:768}, (_, i) => i & 255));
            const input = FIXTURES;
            test("decode data produced outside the VM", async () => {
              for (const [codec, b64] of Object.entries(input)) {
                const body = Buffer.from(b64, "base64");
                const view = Buffer.concat([Buffer.from([1]),body]).subarray(1);
                expect(z[codec+"Sync"](view).equals(data)).toBe(true);
                if (codec !== "inflateRaw") expect(z.unzipSync(view).equals(data)).toBe(true);
                expect(() => z[codec+"Sync"](body, {maxOutputLength:767})).toThrow();
                const plain = await new Promise((ok,fail) => {
                  z[codec](body, (err, bytes) => err ? fail(err) : ok(bytes));
                });
                expect(plain.equals(data)).toBe(true);
              }
            });
            test("roundtrip, empty output, invalid data", () => {
              expect(require("node:zlib")).toBe(require("zlib"));
              expect(z.inflateSync(z.deflateSync(data)).equals(data)).toBe(true);
              expect(z.inflateRawSync(z.deflateRawSync(data)).equals(data)).toBe(true);
              expect(z.gunzipSync(z.gzipSync(""))).toHaveLength(0);
              expect(() => z.inflateSync(new Uint8Array(4))).toThrow();
              expect(() => z.deflateSync(data, {strategy:3})).toThrow("strategy");
              expect(() => z.gzipSync("x", {level:10})).toThrow(RangeError);
            });
        """.replace("FIXTURES", json.dumps(fixtures)), passed=2)

    def test_streams_and_file_ranges(self):
        (self.root / "sample").write_bytes(b"0123456789")
        (self.root / "file.gz").write_bytes(gzip.compress(b"hello world"))
        self.check("""
            import {createReadStream} from "node:fs";
            import {createGunzip} from "node:zlib";
            import {pipeline} from "node:stream/promises";
            import {Writable} from "stream";
            test("file range", async () => {
              const stream = createReadStream("./sample", {start: 2, end: 7, highWaterMark:2});
              expect(Buffer.concat(await stream.toArray()).toString()).toBe("234567");
              expect(stream.bytesRead).toBe(6);
              expect(() => createReadStream("./sample", {flags:"w"})).toThrow();
              await expect(createReadStream("./missing").toArray()).rejects.toThrow("ENOENT");
            });
            test("short chunks", async () => {
              const chunks = [];
              const sink = new Writable({ write(chunk, enc, done) { chunks.push(chunk); done(); } });
              await pipeline(createReadStream("./file.gz", {highWaterMark:3}), createGunzip(), sink);
              expect(Buffer.concat(chunks).toString()).toBe("hello world");
              await expect(pipeline(createReadStream("./sample"), createGunzip(),
                new Writable({write(c,e,cb){cb()}}))).rejects.toThrow();
            });
        """, passed=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
