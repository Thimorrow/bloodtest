"""Encoding-specific Buffer slices as used by Node HTTP clients."""

import json
import subprocess as sp
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeBufferSlices(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_bounds_and_decoders_match_node(self):
        source = r"""
          function results() {
            const holder = Buffer.from([255, 0xef, 0xbb, 0xbf, 65, 0xe2, 0x82, 0xac, 255, 0, 0xd8, 255]);
            const b = holder.subarray(1, -1);
            const view = new DataView(b.buffer, b.byteOffset + 1, 4);
            const word = new Uint16Array([0x1234, 0xabcd]);
            const empty = b.subarray(0, 0);
            const outputs = [];
            for (const codec of ["utf8", "ucs2", "latin1", "ascii", "base64", "base64url", "hex"]) {
              const slice = b[codec + "Slice"];
              function sample(value, ...args) {
                try {outputs.push(slice.call(value, ...args))}
                catch (e) {outputs.push([e.name, e.code ?? null])}
              }
              for (const args of [
                [], [3], [3, 7], [5, 6], [b.length], [0, 0], [1, 0], [3, 3], [20, 20], [20],
                [undefined, 3], [3, undefined], [1.2, 4.9], [null, 2], ["2", "6"], [NaN, 1],
                [0, -1], [-1, 2], [0, b.length + 1], [1, Infinity], [1e99, Infinity], [1n, 2],
              ]) sample(b, ...args);
              sample(view, 1, 3);
              sample(word);
              sample(empty, -1, 9);
              sample({}, 0, 1);
            }
            return outputs;
          }
        """
        expected = sp.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True, timeout=12,
        )
        self.check(
            source + 'test("Buffer slices", () => expect(results()).toEqual('
            + json.dumps(json.loads(expected)) + "));",
            passed=1,
        )

    def test_bom_aware_json_across_offset_chunks(self):
        self.check(
            r"""
            import {Buffer} from "node:buffer";
            test("assemble a response and skip a leading BOM exactly once", () => {
              const source = Buffer.from('!\ufeff{"user":"ä💡"}?');
              const view = source.subarray(1, -1);
              for (const body of [view, Buffer.concat([view.subarray(0, 1), view.subarray(1)])]) {
                expect(body.utf8Slice(0, 3)).toBe("\ufeff");
                expect(JSON.parse(body.utf8Slice(3, body.length))).toEqual({user:"ä💡"});
              }
              expect(view.hexSlice(0, 3)).toBe("efbbbf");
              expect(source[0]).toBe(33);
              expect(source[source.length - 1]).toBe(63);
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
