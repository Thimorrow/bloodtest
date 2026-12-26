"""UTF-16 endianness, streaming and malformed input in JavaScriptCore."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeUTF16(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_labels_views_and_byte_order(self):
        self.check(
            r"""
            test("labels work without any implicit endianness detection", () => {
              for (const label of ["csunicode", "iso-10646-ucs-2", "ucs-2", "unicode",
                  "unicodefeff", "utf-16", " \tUtF-16Le\n"]) {
                const d = new TextDecoder(label);
                expect(d.encoding).toBe("utf-16le");
                expect(d.decode(Uint8Array.of(0xff, 0xfe, 65, 0))).toBe("A");
                expect(d.decode(Uint8Array.of(0xfe, 0xff, 65, 0))).toBe("\ufffeA");
              }
              for (const label of ["unicodefffe", "UtF-16BE"]) {
                const d = new TextDecoder(label);
                expect(d.encoding).toBe("utf-16be");
                const b = Uint8Array.of(7, 0xfe, 0xff, 0, 65, 8);
                expect(d.decode(new DataView(b.buffer, 1, 4))).toBe("A");
                expect(d.decode(b.subarray(3, 5))).toBe("A");
              }
              for (const bad of ["utf16", "utf16be", "utf16le", "\u00a0utf-16", "ucs2"])
                expect(() => new TextDecoder(bad)).toThrow(RangeError);
            });
            """,
            passed=1,
        )

    def test_all_split_points_against_node(self):
        source = r"""
          function results() {
            const out = [];
            for (const encoding of ["utf-16le", "utf-16be"]) {
              // Check resumption even after a fatal split-pair error. A broken
              // lead and the next unit can cross different chunk boundaries.
              const broken = new Uint8Array(4);
              const view = new DataView(broken.buffer);
              view.setUint16(0, 0xd812, encoding === "utf-16le");
              view.setUint16(2, 0x4142, encoding === "utf-16le");
              for (let split = 0; split < broken.length; split++) {
                const d = new TextDecoder(encoding, {fatal:true});
                for (const bytes of [broken.slice(0, split), broken.slice(split), Uint8Array.of(67, 68)]) {
                  try { out.push(d.decode(bytes, {stream:true})); }
                  catch (error) { out.push(error.name); }
                }
              }
              for (const ignoreBOM of [false, true]) {
                const d = new TextDecoder(encoding, {ignoreBOM});
                for (const units of [
                  [0xfeff, 65, 0xd83d, 0xde00, 0xfeff, 0x20ac],
                  [0xfffe, 0, 0xdbff, 0xdfff], [0xd800, 65, 0xdc00],
                  [0xd800, 0xd801, 0xdc00, 0xdfff], [0xd800, 0xfeff], [0xdc00, 0xfeff],
                ]) {
                  const input = new Uint8Array(units.length * 2);
                  const view = new DataView(input.buffer);
                  units.forEach((unit, i) => view.setUint16(i * 2, unit, encoding === "utf-16le"));
                  for (let split = 0; split <= input.length; split++) {
                    const prefix = input.slice(0, split);
                    const first = d.decode(prefix, {stream:true});
                    prefix.fill(0);
                    const second = d.decode(input.subarray(split), {stream:true});
                    out.push([first, second, d.decode()]);
                  }
                }
              }
            }
            return out;
          }
        """
        reference = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("match every chunk", () => expect(results()).toEqual('
            + json.dumps(json.loads(reference)) + "));",
            passed=1,
        )

    def test_errors_and_stream_lifetime(self):
        self.check(
            r"""
            test("flush once and start a fresh byte stream", () => {
              const d = new TextDecoder("utf-16be");
              for (const input of [[0x41], [0xd8, 0], [0xd8, 0, 0xff]]) {
                expect(d.decode(Uint8Array.from(input), {stream:true})).toBe("");
                expect(d.decode()).toBe("\ufffd");
                expect(d.decode()).toBe("");
              }
              for (const b of [0xfe, 0xff, 0xd8, 0x3d, 0xde]) {
                expect(d.decode(Uint8Array.of(b), {stream:true})).toBe("");
              }
              expect(d.decode(Uint8Array.of(0))).toBe("😀");
              expect(d.decode(Uint8Array.of(0xfe, 0xff))).toBe("");
            });
            test("fatal errors never consume the next valid sequence", () => {
              const d = new TextDecoder("utf-16le", {fatal:true});
              for (const input of [[0], [0, 0xd8], [0, 0xdc], [0, 0xd8, 65, 0]]) {
                expect(() => d.decode(Uint8Array.from(input))).toThrow(TypeError);
                expect(d.decode(Uint8Array.of(0xff, 0xfe, 65, 0))).toBe("A");
              }
              expect(d.decode(Uint8Array.of(0, 0xd8, 65), {stream:true})).toBe("");
              try { d.decode(); throw Error("missing error"); }
              catch (e) { expect(e.code).toBe("ERR_ENCODING_INVALID_ENCODED_DATA"); }
              expect(d.decode(Uint8Array.of(0xff, 0xfe, 66, 0))).toBe("B");
            });
            test("long inputs keep complete surrogate pairs", () => {
              const input = new Uint8Array(4 * 40000);
              for (let i = 0; i < input.length; i += 4) input.set([0xd8, 0x3d, 0xde, 0], i);
              expect(new TextDecoder("utf-16be").decode(input)).toBe("😀".repeat(40000));
            });
            """,
            passed=3,
        )

    def test_uncaught_failure_is_reported(self):
        errors = self.check(
            """
            test("truncated text", () => {
              new TextDecoder("utf-16be", {fatal:true}).decode(Uint8Array.of(0x41));
            });
            """,
            failed=1,
        )
        self.assertIn("truncated text", errors[0])
        self.assertIn("TypeError", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
