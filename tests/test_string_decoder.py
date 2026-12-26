"""Incremental byte decoding through the native Node module and streams."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class StringDecoder(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def compare(self, body):
        source = """
          const {StringDecoder} = require("node:string_decoder");
          function decode() {
        """ + body + "\n}\n"
        expected = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(decode()))"],
            text=True, timeout=10,
        ).strip()
        self.check(
            source + """
            test("chunk boundaries agree with Node", () => {
              expect(require("string_decoder")).toBe(require("node:string_decoder"));
              expect(JSON.stringify(decode())).toBe(EXPECTED);
            });""".replace("EXPECTED", json.dumps(expected)),
            passed=1,
        )

    def test_partial_chunks_and_reset(self):
        self.compare(r"""
          const rows = [];
          for (const label of [undefined, null, "", "UTF-8", "ucs-2", "utf-16le", "binary",
                               "ascii", "latin1", "hex", "base64", "base64url"]) {
            const bytes = Buffer.from([239,187,191,65,240,159,153,130,61,216,0,222,226,130]);
            for (let i = 0; i <= bytes.length; i++) {
              const d = new StringDecoder(label);
              const chunk = bytes.subarray(0, i);
              const view = new DataView(bytes.buffer, bytes.byteOffset + i, bytes.length - i);
              rows.push([d.encoding, d.write(chunk), d.lastNeed, d.lastTotal, d.write("x"),
                         d.end(view), d.lastNeed, d.lastTotal, d.end(Buffer.from("ab"))]);
            }
          }
          return rows;
        """)

    def test_invalid_sequences_and_mutated_inputs(self):
        self.compare(r"""
          const rows = [];
          for (const bytes of [[0xed,0xa0,0x80], [0xf0,0x9f,0x61,0xe2], [0xff,0xc0,0x81],
                               [0xe2,0x82,0xac], [0xf0,0x9f,0x98,0x80]]) {
            const d = new StringDecoder();
            for (const b of bytes) {
              const chunk = Uint8Array.of(b);
              rows.push([d.write(chunk), d.lastNeed, d.lastTotal]);
              chunk.fill(0);
            }
            rows.push(d.end(), d.end());
          }
          const d = new StringDecoder("base64");
          rows.push(d.write(Buffer.from("x")), d.text(Buffer.from("abcd"), 1), d.end());
          for (const v of [[], new ArrayBuffer(4), null, 2, {}]) {
            try { d.write(v); } catch (e) { rows.push([e.name, e.code]); }
          }
          try { new StringDecoder("bad"); } catch (e) { rows.push([e.name, e.code]); }
          return rows;
        """)

    def test_streams_share_the_decoder_and_keep_independent_state(self):
        self.compare("""
          const {Readable} = require("node:stream");
          const stream = new Readable({read() {}});
          stream.setEncoding("utf8");
          stream.push(Buffer.from([0xf0, 0x9f]));
          const d = stream._readableState.decoder;
          const state = [d instanceof StringDecoder, d.lastNeed, Array.from(d.lastChar)];
          const other = new StringDecoder();
          stream.push(Buffer.from([0x99, 0x82]));
          stream.push(null);
          return [state, stream.read(), other.end(Buffer.from([0x82]))];
        """)

    def test_named_import_and_failures(self):
        errors = self.check("""
          import {StringDecoder} from "string_decoder";
          test("truncated character", () => {
            const d = new StringDecoder();
            d.write(Buffer.from([0xf0, 0x9f]));
            expect(d.end()).toBe("");
          });
        """, failed=1)
        self.assertIn("truncated character", errors[0])
        self.assertIn("toBe", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
