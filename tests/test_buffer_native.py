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
              for (const e of ["utf8", "hex", "base64", "base64url"])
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
            });
            test("unsupported inputs fail explicitly", () => {
              expect(() => Buffer.alloc(-1)).toThrow(RangeError);
              expect(() => Buffer.alloc("3")).toThrow(TypeError);
              expect(() => Buffer.from(2)).toThrow(TypeError);
              expect(() => Buffer.from("abc", "latin1")).toThrow(TypeError);
              expect(() => Buffer.alloc(1).toString("ascii")).toThrow(TypeError);
              expect(() => Buffer.byteLength("abc", "utf16le")).toThrow(TypeError);
              expect(() => Buffer.alloc(3, "zz", "hex")).toThrow(TypeError);
            });
            """,
            passed=2,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
