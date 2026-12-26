"""Brotli and Zstandard decoding through the compiled, offline CLI."""

import json
import subprocess
import unittest

if __package__:
    from . import test_host
else:
    import test_host


class ModernDecoders(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def fixtures(self):
        # The reference encoder runs only here. The tested VM has no PATH.
        return json.loads(subprocess.check_output(
            ["node", "-e", r"""
            const z = require("node:zlib");
            const input = Buffer.from("A💡Z\0".repeat(4096));
            const fixtures = {};
            for (const codec of ["brotli", "zstd"]) {
              const encode = z[codec + "CompressSync"];
              fixtures[codec] = [encode(input).toString("base64"),
                                 encode(Buffer.alloc(0)).toString("base64")];
            }
            console.log(JSON.stringify(fixtures));
            """],
            text=True,
            timeout=10,
        ))

    def test_reference_bytes_callbacks_and_transforms(self):
        source = r"""
            import z from "node:zlib";
            import {Readable, Writable} from "node:stream";
            import {pipeline} from "node:stream/promises";
            const samples = FIXTURES;
            const original = Buffer.from("A💡Z\0".repeat(4096));
            for (const [codec, [frame, empty]] of Object.entries(samples)) {
              test(codec + " bounded decoding", async () => {
                const name = codec + "Decompress";
                const data = Buffer.from(frame, "base64");
                const sync = z[name + "Sync"];
                const view = Buffer.concat([Buffer.from([1]), data, Buffer.from([2])]).subarray(1,1+data.length);
                expect(sync(view, {maxOutputLength:original.length}).equals(original)).toBe(true);
                expect(sync(Buffer.from(empty, "base64"))).toHaveLength(0);
                const result = await new Promise((ok, fail) => {
                  const input = Buffer.from(data);
                  z[name](input, (error, value) => error ? fail(error) : ok(value));
                  input.fill(0);
                });
                expect(result.equals(original)).toBe(true);
                const decoder = codec === "zstd"
                  ? z.createZstdDecompress({params:{[z.constants.ZSTD_d_windowLogMax]:23},chunkSize:1024})
                  : z.createBrotliDecompress({chunkSize:1024});
                const out = [];
                const dest = new Writable({write(bytes, encoding, done) { out.push(bytes); done(); }});
                await pipeline(Readable.from([data.subarray(0,3),data.subarray(3)]),decoder,dest);
                expect(Buffer.concat(out).equals(original)).toBe(true);
                expect(decoder.bytesWritten).toBe(data.length);
              });
              test(codec + " failures", async () => {
                const name = codec + "Decompress";
                const sync = z[name + "Sync"];
                const frameBytes = Buffer.from(frame, "base64");
                for (const bytes of [Buffer.alloc(0), frameBytes.subarray(0,-1), Buffer.from([1,2,3,4])])
                  expect(() => sync(bytes)).toThrow();
                try { sync(frameBytes, {maxOutputLength:original.length - 1}); throw Error("ignored limit"); }
                catch (e) { expect(e.code).toBe("ERR_BUFFER_TOO_LARGE"); }
                const failure = await new Promise(resolve => {
                  z[name](frameBytes, {maxOutputLength:1}, (error,value) => resolve([error.code,value]));
                });
                expect(failure).toEqual(["ERR_BUFFER_TOO_LARGE",undefined]);
                const decoder = codec === "zstd" ? z.createZstdDecompress() : z.createBrotliDecompress();
                await expect(pipeline(Readable.from([frameBytes.subarray(0,-1)]), decoder,
                  new Writable({write(bytes, encoding, done){done()}}))).rejects.toThrow();
              });
            }
        """
        self.check(source.replace("FIXTURES", json.dumps(self.fixtures())), passed=4)

    def test_zstd_window_bounds_and_concatenated_frames(self):
        self.check("""
            import z from "zlib";
            const frame = Buffer.from(FRAME, "base64");
            test("window bounds and joined frames", () => {
              expect(z.constants.ZSTD_d_windowLogMax).toBe(100);
              const pair = Buffer.concat([frame,frame]);
              expect(z.zstdDecompressSync(pair)).toHaveLength(57344);
              expect(() => z.zstdDecompressSync(pair, {maxOutputLength:57343})).toThrow();
              try { z.zstdDecompressSync(frame, {params:{100:10}}); throw Error("ignored window"); }
              catch (e) { expect(e.code).toBe("ZSTD_error_frameParameter_windowTooLarge"); }
              for (const n of [-1, 1, 9, 32, 1.5])
                expect(() => z.createZstdDecompress({params:{100:n}})).toThrow();
              expect(() => z.createZstdDecompress({params:{999:1}})).toThrow();
              expect(() => z.createBrotliDecompress({params:{1:1}})).toThrow();
            });
        """.replace("FRAME", json.dumps(self.fixtures()["zstd"][0])), passed=1)

    def test_broken_input_cannot_pass_silently(self):
        self.check("""
            import {zstdDecompressSync} from "node:zlib";
            test("bad header", () => zstdDecompressSync(Buffer.from("not zstd")));
        """, failed=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
