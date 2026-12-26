"""Text codecs in the built native CLI. Run after make."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeEncoding(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_encode(self):
        self.check(
            r"""
            const encoder = new TextEncoder();
            test("UTF-16 input and lone surrogates", () => {
              expect(encoder.encoding).toBe("utf-8");
              expect(encoder.encode()).toBeInstanceOf(Uint8Array);
              expect(encoder.encode().length).toBe(0);
              expect([...encoder.encode("\0é€😀\ud800a\udfff")]).toEqual([
                0, 0xc3, 0xa9, 0xe2, 0x82, 0xac, 0xf0, 0x9f, 0x98, 0x80,
                0xef, 0xbf, 0xbd, 97, 0xef, 0xbf, 0xbd
              ]);
              const long = "Aé€😀".repeat(20000);
              expect(new TextDecoder().decode(encoder.encode(long))).toBe(long);
            });
            test("encodeInto counts code units and writes whole scalars", () => {
              const bytes = new Uint8Array(8).fill(99);
              const dest = bytes.subarray(1, 7);
              expect(encoder.encodeInto("€😀", dest)).toEqual({read: 1, written: 3});
              expect([...bytes]).toEqual([99, 0xe2, 0x82, 0xac, 99, 99, 99, 99]);
              expect(encoder.encodeInto("😀é!", dest)).toEqual({read: 3, written: 6});
              expect([...bytes]).toEqual([99, 0xf0, 0x9f, 0x98, 0x80, 0xc3, 0xa9, 99]);
              expect(encoder.encodeInto("\ud800", dest.subarray(0, 2)))
                .toEqual({read: 0, written: 0});
              expect(() => encoder.encodeInto("a", new Int8Array(1))).toThrow(TypeError);
            });
            """,
            passed=2,
        )

    def test_single_and_double_byte_codecs(self):
        source = r"""
          function samples() {
            const out = [];
            for (const label of ["Windows-1251", "cp1251", "latin1", "big5", "shift-jis", "sjis"]) {
              const d = new TextDecoder(label);
              const bytes = Uint8Array.from({ length: 256 }, (_, i) => i);
              out.push(d.encoding, d.decode(bytes));
              for (const lead of [0x81, 0x82, 0xa6, 0xc1, 0xe1, 0xfc]) {
                let result = "";
                for (const tail of [0, 31, 32, 63, 64, 65, 127, 128, 160, 202, 254, 255]) {
                  result += d.decode(Uint8Array.of(lead), {stream: true});
                  result += d.decode(Uint8Array.of(tail));
                }
                out.push(result);
              }
            }
            return out;
          }
        """
        ref = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(samples()))"],
            text=True, timeout=10,
        )
        self.check(source + """
            test("matches ICU", () => expect(samples()).toEqual(REFERENCE));
            test("fatal errors and caller-controlled chunking", () => {
              const d = new TextDecoder("big5", {fatal:true});
              expect(d.decode(Uint8Array.of(167), {stream:true})).toBe("");
              expect(d.decode(Uint8Array.of(65,166,110))).toBe("你好");
              expect(() => d.decode(Uint8Array.of(167))).toThrow(TypeError);
              expect(d.decode(Uint8Array.of(65))).toBe("A");
              expect(() => d.decode(Uint8Array.of(167,0))).toThrow(TypeError);
            });
        """.replace("REFERENCE", json.dumps(json.loads(ref))), passed=2)

    def test_decode(self):
        self.check(
            r"""
            test("labels and raw byte ranges", () => {
              const d = new TextDecoder(" \tUtF8\n");
              expect(d.encoding).toBe("utf-8");
              expect(d.fatal).toBe(false);
              expect(d.ignoreBOM).toBe(false);
              expect(d.decode()).toBe("");
              const b = Uint8Array.of(65, 66, 0xc3, 0xa9, 67, 68);
              expect(d.decode(b.buffer)).toBe("ABéCD");
              expect(d.decode(b.subarray(1, 5))).toBe("BéC");
              expect(d.decode(new Uint16Array(b.buffer, 2, 1))).toBe("é");
              expect(d.decode(new DataView(b.buffer, 2, 3))).toBe("éC");
              expect(() => d.decode([65])).toThrow(TypeError);
              for (const label of ["", "unknown", "utf16", "utf-32", "\u00a0utf8"])
                expect(() => new TextDecoder(label)).toThrow(RangeError);
            });
            test("one replacement per malformed prefix", () => {
              const d = new TextDecoder();
              const strict = new TextDecoder("utf-8", {fatal: true});
              expect(strict.fatal).toBe(true);
              for (const [bytes, text] of [
                [[0x80, 0xff], "��"],
                [[0xc0, 0xaf], "��"],
                [[0xe0, 0x80, 0x80], "���"],
                [[0xed, 0xa0, 0x80], "���"],
                [[0xf4, 0x90, 0x80, 0x80], "����"],
                [[0xe2, 0x82, 65, 0xe2, 0xc2, 0xa2], "�A�¢"],
                [[0xf0, 0x90, 0x80], "�"],
              ]) {
                expect(d.decode(new Uint8Array(bytes))).toBe(text);
                expect(() => strict.decode(new Uint8Array(bytes))).toThrow(TypeError);
              }
              expect(strict.decode(Uint8Array.of(0xf4, 0x8f, 0xbf, 0xbf))).toBe("\u{10ffff}");
            });
            """,
            passed=2,
        )

    def test_streams(self):
        self.check(
            r"""
            test("split BOM, split scalar and fresh stream", () => {
              const d = new TextDecoder();
              const more = {stream: true};
              const bom = Uint8Array.of(0xef, 0xbb, 0xbf);
              expect(d.decode(bom.subarray(0, 1), more)).toBe("");
              expect(d.decode(bom.subarray(1), more)).toBe("");
              expect(d.decode(bom, more)).toBe("\ufeff");
              const head = Uint8Array.of(0xf0, 0x9f);
              expect(d.decode(head, more)).toBe("");
              head.fill(0);
              expect(d.decode(Uint8Array.of(0x98, 0x80))).toBe("😀");
              expect(d.decode(bom)).toBe("");
              const keep = new TextDecoder("utf8", {ignoreBOM: true});
              expect(keep.ignoreBOM).toBe(true);
              expect(keep.decode(bom)).toBe("\ufeff");
            });
            test("invalid continuation and incomplete flush", () => {
              const d = new TextDecoder();
              const more = {stream: true};
              const head = Uint8Array.of(0xe2, 0x82);
              expect(d.decode(head, more)).toBe("");
              expect(d.decode(Uint8Array.of(65), more)).toBe("�A");
              expect(d.decode(head, more)).toBe("");
              expect(d.decode()).toBe("�");
              expect(d.decode()).toBe("");
              const strict = new TextDecoder("utf8", {fatal: true});
              expect(strict.decode(head, more)).toBe("");
              expect(() => strict.decode()).toThrow(TypeError);
              expect(strict.decode(Uint8Array.of(65))).toBe("A");
            });
            """,
            passed=2,
        )

    def test_uncaught_decode_error_fails_the_test(self):
        errors = self.check(
            """
            test("bad bytes", () => {
              new TextDecoder("utf8", {fatal: true}).decode(Uint8Array.of(0xff));
            });
            """,
            failed=1,
        )
        self.assertIn("bad bytes", errors[0])
        self.assertIn("TypeError", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
