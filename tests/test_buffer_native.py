"""Buffer in the built JavaScriptCore CLI, with Node as the codec reference."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeBuffer(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_module_and_global(self):
        self.check(
            """
            import { Buffer as Imported } from "node:buffer";
            test("one constructor", () => {
              expect(require("node:buffer").Buffer).toBe(Imported);
              expect(Imported).toBe(globalThis.Buffer);
              const b = Buffer.from([256, -1, 257]);
              expect(b).toBeInstanceOf(Uint8Array);
              expect(Imported.isBuffer(b)).toBe(true);
              expect(Buffer.isBuffer(b.subarray(1))).toBe(true);
              expect(Buffer.isBuffer(new Uint8Array(2))).toBe(false);
              expect(b.toString("hex")).toBe("00ff01");
            });
            """,
            passed=1,
        )

    def test_global_against_node(self):
        source = r"""
            function samples() {
              const results = [];
              for (const [encoding, inputs] of [
                ["UTF-8", ["", "\ufeffA\0é€😀", "\ud800!\udfff"]],
                ["latin1", ["hi\0Éÿ", "😀ß"]],
                ["ASCII", ["hi\0Éÿ", "😀ß"]],
                ["ucs-2", ["\ufeff\0Éÿ", "€😀", "\ud800!\udfff"]],
                ["hex", ["0", "Ab01f", "00fgff", "abcd 1"]],
                ["base64", ["YQ==", "YWI", "YWJj", " +/8=\n", "-_8", "a!a=bc"]],
                ["BASE64URL", ["-_8=", "+/8", "a", "Z g\n=="]]
              ]) {
                for (const input of inputs) {
                  const b = Buffer.from(input, encoding);
                  results.push([Buffer.byteLength(input, encoding), [...b], b.toString(encoding)]);
                }
              }
              const raw = Buffer.from([0xfb, 0xff, 0xe2, 0x82, 65, 0]);
              for (const signed of ["UInt", "Uint", "Int"]) {
                for (const order of ["BE", "LE"]) {
                  for (let width = 1; width <= 6; width++) {
                    for (let i = 0; i + width <= raw.length; i++) {
                      const base = "read" + signed;
                      results.push(raw[base + order](i, width));
                      if ([1, 2, 4].includes(width))
                        results.push(raw[base + (width * 8) + (width === 1 ? "" : order)](i));
                    }
                  }
                }
              }
              for (const args of [[0, 0], [1, 6], [0, 7], [0, 1.2], [], [null, 2], [0, "2"]]) {
                try { raw.readUintBE(...args); } catch (e) { results.push(e.name, e.code); }
              }
              for (const order of ["BE", "LE"]) {
                for (let width = 1; width <= 6; width++) {
                  const b = Buffer.alloc(10, 0xa5).subarray(1, 9);
                  for (const sign of ["Int", "UInt", "Uint"]) {
                    const max = 2 ** (width * 8 - (sign === "Int" ? 1 : 0));
                    for (const n of [0, 1, 2.4, max - 1, sign === "Int" ? -max : max - 2]) {
                      results.push(b["write" + sign + order](n, 1, width), b.toString("hex"));
                    }
                    try { b["write" + sign + order](max, 1, width); }
                    catch (e) { results.push(e.name, e.code); }
                  }
                }
              }
              for (const enc of ["utf8", "ucs2", "ascii", "base64", "hex"]) {
                for (let n = 0; n < 9; n++) {
                  const b = Buffer.alloc(9, 0xff);
                  results.push(b.write("14é😀ab", 1, n, enc), b.toString("hex"));
                }
              }
              for (const e of ["utf8", "hex", "base64", "base64url", "latin1", "ascii", "binary", "utf-16le"])
                for (let i = 0; i <= raw.length; i++)
                  results.push(raw.toString(e, -1, i), raw.toString(e, i, 99));
              const words = new Uint16Array([0x1234, 0xabcd]);
              results.push([...Buffer.from(words)], Buffer.byteLength(words),
                [...Buffer.alloc(3)], [...Buffer.alloc(3, -1)], [...Buffer.alloc(5, "é")],
                [...Buffer.alloc(5, "aabb", "hex")], [...Buffer.alloc(5, Buffer.from("xy"))]);
              return results;
            }
        """
        expected = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(samples()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("Node samples", () => expect(samples()).toEqual('
            + json.dumps(json.loads(expected)) + "));",
            passed=1,
        )

    def test_storage_and_errors(self):
        self.check(
            """
            test("views share storage, typed array input copies", () => {
              const a = Uint8Array.of(1, 2, 3, 4);
              const b = Buffer.from(a.buffer, 1, 2);
              const copy = Buffer.from(b);
              b.slice(1)[0] = 9;
              expect([...a]).toEqual([1, 2, 9, 4]);
              expect([...copy]).toEqual([2, 3]);
              expect(() => Buffer.from(a.buffer, 2, 3)).toThrow(RangeError);
              expect(b.readUintBE(0, 2)).toBe(521);
              expect(b.readUInt16LE()).toBe(2306);
              expect(() => b.readUintBE(0, 3)).toThrow(RangeError);
              expect(() => b.readInt8(-1)).toThrow(RangeError);
            });
            test("unsupported inputs fail explicitly", () => {
              expect(() => Buffer.alloc(-1)).toThrow(RangeError);
              expect(() => Buffer.alloc("3")).toThrow(TypeError);
              expect(() => Buffer.from(2)).toThrow(TypeError);
              expect(() => Buffer.from("abc", "unknown")).toThrow(TypeError);
              expect(() => Buffer.alloc(1).toString("utf32")).toThrow(TypeError);
              expect(() => Buffer.byteLength(7)).toThrow(TypeError);
              expect(() => Buffer.alloc(3, "zz", "hex")).toThrow(TypeError);
            });
            """,
            passed=2,
        )

    def test_concat_compare_and_encodings(self):
        self.check("""
            test("raw bytes", () => {
              const a = Buffer.from([1, 2, 3]).subarray(1);
              const b = Uint8Array.of(4, 5);
              const c = Buffer.concat([a, b]);
              a[0] = 77;
              expect([...c]).toEqual([2, 3, 4, 5]);
              expect(Buffer.isBuffer(c)).toBe(true);
              expect(JSON.parse(JSON.stringify(c))).toEqual({type:"Buffer", data:[2,3,4,5]});
              expect(Buffer.compare(c, b)).toBe(-1);
              expect(Buffer.compare(b, b.subarray(0, 1))).toBe(1);
              expect(c.slice(2).equals(b)).toBe(true);
              expect([...Buffer.concat([a,b], 3)]).toEqual([77,3,4]);
              expect([...Buffer.concat([b], 3)]).toEqual([4,5,0]);
              expect(Buffer.concat([], 23)).toHaveLength(0);
              expect(Buffer.isEncoding("BiNaRy")).toBe(true);
              expect(Buffer.isEncoding("utf32")).toBe(false);
              expect(() => Buffer.concat([b, {}], 1)).toThrow(TypeError);
              expect(() => Buffer.concat([a], -1)).toThrow(RangeError);
              expect(() => Buffer.compare({}, a)).toThrow(TypeError);
            });
        """, passed=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
