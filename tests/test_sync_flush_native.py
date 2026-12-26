"""Explicit Z_SYNC_FLUSH for bounded response decoders."""

import json
import subprocess as sp
import unittest

if __package__:
    from . import test_host
else:
    import test_host


class NativeSyncFlush(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_reference_prefixes_and_strict_defaults(self):
        script = r"""
          const z = require("node:zlib");
          const input = Buffer.from("abcä💡".repeat(10));
          const fixtures = [];
          for (const [decoder, encoder] of [
            ["gunzip","gzip"], ["inflate","deflate"], ["inflateRaw","deflateRaw"],
            ["unzip","gzip"], ["unzip","deflate"]
          ]) {
            const frame = z[encoder+"Sync"](input);
            const prefixes = [];
            for (let i=0; i<=frame.length; i++) {
              prefixes.push(z[decoder+"Sync"](frame.subarray(0,i), {
                finishFlush:z.constants.Z_SYNC_FLUSH
              }).toString("hex"));
            }
            fixtures.push([decoder, frame.toString("hex"), prefixes]);
          }
          console.log(JSON.stringify(fixtures));
        """
        fixtures = json.loads(sp.check_output(["node", "-e", script], text=True, timeout=12))
        self.check(r"""
          import z from "node:zlib";
          const fixtures = FIXTURES;
          test("prefix decoding is opt-in", () => {
            const options = {flush:z.constants.Z_SYNC_FLUSH, finishFlush:z.constants.Z_SYNC_FLUSH};
            for (const [method, hex, expected] of fixtures) {
              const decode = z[method+"Sync"];
              const frame = Buffer.from(hex, "hex");
              for (let i=0; i<=frame.length; i++)
                expect(decode(frame.subarray(0,i), options).toString("hex")).toBe(expected[i]);
              const short = frame.subarray(0,-1);
              expect(() => decode(short)).toThrow();
              expect(() => decode(short,{flush:z.constants.Z_SYNC_FLUSH})).toThrow();
              expect(() => decode(short,{...options,maxOutputLength:10})).toThrow(RangeError);
              if (method !== "inflateRaw") {
                frame[frame.length-1] ^= 128;
                expect(() => decode(frame,options)).toThrow();
              }
            }
          });
          test("malformed headers and unsupported encoders fail", () => {
            const opt = {finishFlush:z.constants.Z_SYNC_FLUSH};
            expect(() => z.gunzipSync(Buffer.from("no"),opt)).toThrow();
            expect(() => z.inflateSync(Buffer.from("no"),opt)).toThrow();
            expect(() => z.gzipSync("text",opt)).toThrow();
            expect(() => z.createBrotliDecompress(opt)).toThrow();
            expect(() => z.createZstdDecompress(opt)).toThrow();
          });
        """.replace("FIXTURES", json.dumps(fixtures)), passed=2)

    def test_transforms_and_callbacks(self):
        self.check("""
          import z from "node:zlib";
          import {Readable} from "node:stream";
          import {pipeline} from "node:stream/promises";
          test("gzip HTTP response with incomplete trailer", async () => {
            const input = Buffer.from("short payload ü");
            const frame = z.gzipSync(input).subarray(0,-3);
            const opts = {flush:z.constants.Z_SYNC_FLUSH,finishFlush:z.constants.Z_SYNC_FLUSH};
            const decoder = z.createGunzip(opts);
            const chunks = [];
            decoder.on("data", chunk => chunks.push(chunk));
            await pipeline(Readable.from([frame.subarray(0,5), frame.subarray(5)]), decoder);
            expect(Buffer.concat(chunks).equals(input)).toBe(true);
            const out = await new Promise((ok,fail) => {
              z.gunzip(frame,opts,(error,data) => error ? fail(error) : ok(data));
            });
            expect(out.equals(input)).toBe(true);
          });
        """, passed=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
