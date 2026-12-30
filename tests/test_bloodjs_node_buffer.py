"""Standalone Buffer tests. Run identical JavaScript fixtures in Node and BloodJS."""

import base64
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")

HEADER = """
import test from "node:test";
import assert from "node:assert/strict";
import moduleBuffer, {Buffer} from "node:buffer";
import {Buffer as Bare} from "buffer";
import * as other from "node:buffer";
"""

ENCODINGS = HEADER + r"""
test("import identity, UTF-8 bytes and partial characters", () => {
    assert.equal(Bare, Buffer);
    assert.equal(moduleBuffer.Buffer, Buffer);
    assert.equal(other.Buffer, Buffer);
    assert.equal(typeof Buffer, "function");
    const text = "é💡!\0";
    const bytes = Bare.from(text, "UTF-8");
    assert.equal(bytes.length, 8);
    assert.equal(Buffer.byteLength(text), 8);
    assert.equal(Buffer.byteLength(bytes), 8);
    assert.equal(Buffer.byteLength(bytes.buffer), bytes.buffer.byteLength);
    assert.equal(Buffer.byteLength(new DataView(bytes.buffer, bytes.byteOffset, 2)), 2);
    assert.equal(bytes.toString("hex"), "c3a9f09f92a12100");
    assert.equal(bytes.toString("utf8"), text);
    assert.equal(bytes.toString("utf-8", 0, 4), "é�");
    assert.equal(bytes.toString("hex", 2, 6), "f09f92a1");
    assert.equal(bytes.toString("hex", -2, 2), "c3a9");
    assert.equal(bytes.toString("hex", 2, -1), "");
    assert.equal(Buffer.isEncoding("bAsE64url"), true);
    assert.equal(Buffer.isEncoding("unknown"), false);
    assert.equal(Buffer.isEncoding(undefined), false);
    assert.equal(Buffer.byteLength("é", "unknown"), 2);
});
test("binary and UTF-16 code units", () => {
    assert.equal(Buffer.from("éÿ😎", "ascii").toString("hex"), "e9ff3d0e");
    assert.equal(Buffer.from("éÿ", "latin1").toString("binary"), "éÿ");
    assert.equal(Buffer.from([255, 65]).toString("ascii"), "\x7fA");
    assert.equal(Buffer.from("éÿ😎", "ucs-2").toString("hex"), "e900ff003dd80ede");
    assert.equal(Buffer.from("e900ff003dd80ede01", "hex").toString("utf16le"), "éÿ😎");
    assert.equal(Buffer.byteLength("éÿ😎", "UTF-16LE"), 8);
    assert.equal(Buffer.byteLength("éÿ😎", "latin1"), 4);
});
test("truncated hex and forgiving base64", () => {
    assert.equal(Buffer.from("abCDe", "Hex").toString("hex"), "abcd");
    assert.equal(Buffer.from("aaZZbb", "hex").toString("hex"), "aa");
    assert.equal(Buffer.byteLength("aaZZbb", "hex"), 3);
    assert.equal(Buffer.from("TQ==more", "base64").toString(), "M");
    assert.equal(Buffer.from("Y Q=\n", "base64").toString(), "a");
    assert.equal(Buffer.byteLength("Y Q=\n", "base64"), 3);
    assert.equal(Buffer.from("a!!!b+c/", "base64").toString("hex"), "69bf9c");
    assert.equal(Buffer.from("Ze", "base64").toString(), "e");
    assert.equal(Buffer.from("___-", "base64").toString("base64"), "///+");
    assert.equal(Buffer.from("/w==", "base64url").toString("base64url"), "_w");
    assert.equal(Buffer.from("T", "base64").length, 0);
    assert.equal(Buffer.from("ŁA", "hex").toString("hex"), "aa");
    assert.equal(Buffer.from("ŁBBB", "base64").toString("hex"), "001041");
    assert.equal(Buffer.byteLength("💡", "hex"), 1);
    assert.equal(Buffer.from("f0808080", "hex").toString("utf8"), "����");
});
"""

VIEWS = HEADER + """
test("copy vs shared storage", () => {
    const source = new Uint8Array([0, 1, 2, 3, 4]);
    const shared = Buffer.from(source.buffer, 1, 3);
    const copied = Buffer.from(source.subarray(1, 4));
    assert.equal(shared.byteOffset, 1);
    assert.equal(shared.buffer, source.buffer);
    assert.equal(shared.constructor, Buffer);
    assert.equal(shared instanceof Buffer, true);
    assert.equal(shared instanceof Uint8Array, true);
    assert.equal(source instanceof Buffer, false);
    assert.equal(Buffer.isBuffer(source), false);
    assert.equal(Buffer.isBuffer(source.buffer), false);
    assert.equal(Buffer.isBuffer(null), false);
    assert.equal(Buffer.isBuffer(shared), true);
    assert.equal(Buffer.isBuffer(shared.slice()), true);
    assert.equal(Buffer.isBuffer(shared.subarray(1)), true);
    assert.equal(Buffer.isBuffer(new Uint8Array(shared)), false);
    assert.deepStrictEqual(shared, copied);
    assert.notDeepStrictEqual(shared, source.subarray(1, 4));
    assert.equal(copied.equals(source.subarray(1, 4)), true);
    const snapshot = Buffer.from(shared);
    shared.slice(1, 2)[0] = 77;
    assert.equal(source[2], 77);
    source[3] = 255;
    assert.equal(shared.toString("hex"), "014dff");
    assert.equal(copied.toString("hex"), "010203");
    assert.equal(snapshot.toString("hex"), "010203");
    assert.equal(snapshot.equals(shared), false);
    assert.equal(Buffer.from(source.buffer, 3).toString("hex"), "ff04");
    assert.equal(Buffer.from(source.buffer, 3, -1).length, 0);
    assert.equal(Buffer.from(new DataView(source.buffer)).length, 0);
    assert.equal(Buffer.from({type:"Buffer", data:[1, 255]}).toString("hex"), "01ff");
    assert.equal(Buffer.from([-1, 256, 511, 1.8, null, true, "7", NaN]).toString("hex"), "ff00ff0100010700");
});
test("concat validates, truncates, zero pads and copies", () => {
    const first = Buffer.alloc(3, 0x141);
    const middle = new Uint8Array([1, 2, 3]).subarray(1);
    const tail = Buffer.alloc(3, "ff00", "hex");
    const list = [first, middle, tail];
    const joined = Buffer.concat(list);
    assert.equal(Buffer.isBuffer(joined), true);
    assert.equal(joined.toString("hex"), "4141410203ff00ff");
    assert.equal(Buffer.concat(list, 4).toString("hex"), "41414102");
    assert.equal(Buffer.concat(list, 10).toString("hex"), "4141410203ff00ff0000");
    assert.equal(Buffer.concat([], 4).length, 0);
    assert.equal(Buffer.alloc(3).toString("hex"), "000000");
    assert.equal(Buffer.alloc(5, middle).toString("hex"), "0203020302");
    first[0] = 0;
    middle[0] = 0;
    assert.equal(joined.toString("hex"), "4141410203ff00ff");
});
"""

ERRORS = HEADER + """
function check(run, type, code) {
    let count = 0;
    try { run(); }
    catch (e) {
        count++;
        assert.equal(e.name, type);
        assert.equal(e.code, code);
    }
    assert.equal(count, 1);
}
test("argument and range errors are catchable", () => {
    const buf = Buffer.from("abc");
    check(() => Buffer.from(42), "TypeError", "ERR_INVALID_ARG_TYPE");
    check(() => Buffer.from({}), "TypeError", "ERR_INVALID_ARG_TYPE");
    check(() => Buffer.from("", "bad"), "TypeError", "ERR_UNKNOWN_ENCODING");
    check(() => Buffer.byteLength([]), "TypeError", "ERR_INVALID_ARG_TYPE");
    check(() => buf.toString("bad"), "TypeError", "ERR_UNKNOWN_ENCODING");
    check(() => buf.equals({}), "TypeError", "ERR_INVALID_ARG_TYPE");
    check(() => Buffer.concat({}), "TypeError", "ERR_INVALID_ARG_TYPE");
    check(() => Buffer.concat([buf, 1], 0), "TypeError", "ERR_INVALID_ARG_TYPE");
    check(() => Buffer.concat([buf], -1), "RangeError", "ERR_OUT_OF_RANGE");
    check(() => Buffer.concat([buf], 2.5), "RangeError", "ERR_OUT_OF_RANGE");
    check(() => Buffer.concat([buf], "4"), "TypeError", "ERR_INVALID_ARG_TYPE");
    check(() => Buffer.alloc(-1), "RangeError", "ERR_OUT_OF_RANGE");
    check(() => Buffer.alloc(2, "xx", "hex"), "TypeError", "ERR_INVALID_ARG_VALUE");
    const backing = new ArrayBuffer(3);
    check(() => Buffer.from(backing, 4), "RangeError", "ERR_BUFFER_OUT_OF_BOUNDS");
    check(() => Buffer.from(backing, 1, 3), "RangeError", "ERR_BUFFER_OUT_OF_BOUNDS");
    check(() => Buffer.from(backing, -1), "RangeError", undefined);
    check(() => Buffer.from(backing, -0.9999999999999999, 4), "RangeError", undefined);
});
"""


class NodeBuffer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory in ("node", "bloodjs"):
            (self.root / directory).mkdir()

    def run_js(self, source, passed, failed=0, compare=True):
        name = "buffer.test.mjs"
        for directory in ("node", "bloodjs"):
            if directory == "node" and not (NODE and compare):
                continue
            root = self.root / directory
            (root / name).write_text(source, encoding="utf-8")
            cmd = ([NODE, "--test", "--test-reporter=tap", name] if directory == "node"
                   else [BIN, "--test", "--json", name])
            proc = subprocess.run(cmd, cwd=root, env={"PATH": "", "HOME": str(root)},
                                  text=True, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, int(failed > 0), proc)
            if directory == "node":
                self.assertIn(f"# pass {passed}\n", proc.stdout)
                self.assertIn(f"# fail {failed}\n", proc.stdout)
            else:
                report = json.loads(proc.stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, passed, failed, 0], report)
                self.assertEqual(len(report["errors"]), failed, report)
                return report["errors"]

    def test_encodings(self):
        self.run_js(ENCODINGS, 3)

    def test_views_and_concat(self):
        self.run_js(VIEWS, 2)

    def test_write_boundaries_and_allocators(self):
        self.run_js(HEADER + """
            test("allocation and sharing", () => {
                for (const alloc of [Buffer.allocUnsafe, Buffer.allocUnsafeSlow]) {
                    const dst = alloc(4);
                    assert.equal(Buffer.isBuffer(dst), true);
                    assert.equal(dst.write("ab12ef34", "hex"), 4);
                    const part = dst.subarray(1, 3);
                    assert.equal(part.write("abc", 0, 2), 2);
                    assert.equal(dst.toString("hex"), "ab616234");
                }
            });
            test("truncation and offsets", () => {
                const dst = Buffer.alloc(6);
                assert.equal(dst.write("x😀", 0, 4), 1);
                assert.equal(dst.write("é", 2, "utf8"), 2);
                assert.equal(dst.write("ab", 4, 3, "utf16le"), 2);
                assert.equal(dst.toString("hex"), "7800c3a96100");
                assert.equal(dst.write("Zg==", 5, "base64"), 1);
                assert.equal(dst.write("X", 6), 0);
                assert.equal(dst[5], 102);
                assert.throws(() => dst.write("bad", 0.5));
                assert.throws(() => dst.write("bad", 7));
                assert.throws(() => dst.write("bad", 0, 7));
                assert.throws(() => dst.write("bad", "xyz"));
            });
        """, 2)
        self.run_js(HEADER + """
            test("the VM never exposes reclaimed bytes", () => {
                assert.equal(Buffer.allocUnsafe(3).toString("hex"), "000000");
                assert.equal(Buffer.allocUnsafeSlow(3).toString("hex"), "000000");
            });
        """, 1, compare=False)

    def test_errors(self):
        self.run_js(ERRORS, 1)

    def test_fixed_width_integers_and_subarray_limits(self):
        body = []
        for width in (1, 2, 4):
            bits = width * 8
            for byteorder in ("big", "little"):
                suffix = "" if width == 1 else ("BE" if byteorder == "big" else "LE")
                for kind in ("Int", "UInt", "Uint"):
                    signed = kind == "Int"
                    method = f"{kind}{bits}{suffix}"
                    high = 2 ** (bits - signed) - 1
                    low = -(high + 1) if signed else 0
                    for value in (low, min(high, 0x12345678), high):
                        encoded = value.to_bytes(width, byteorder, signed=signed).hex()
                        body.extend([
                            f"assert.equal(view.write{method}({value}, 1), {width + 1});",
                            f"assert.equal(view.read{method}(1), {value});",
                            f'assert.equal(view.toString("hex", 1, {width + 1}), "{encoded}");',
                        ])
                    body.append(f"assert.throws(() => view.write{method}({high + 1}));")
                    body.append(f"assert.throws(() => view.read{method}(5));")
        self.run_js(HEADER + """
            test("integer views", () => {
                const bytes = Buffer.alloc(7, 42);
                const view = bytes.subarray(1, 6);
        """ + "\n".join(body) + """
                assert.equal(bytes[0], 42);
                assert.equal(bytes[6], 42);
            });
        """, 1)

    def test_byte_vectors(self):
        # Cover the full byte range and all base64 padding lengths.
        body = []
        for n in (0, 1, 2, 3, 16, 63, 64, 255, 256, 257):
            data = bytes((i * 197 + 31) % 256 for i in range(n))
            for encoding, expected in (
                ("hex", data.hex()),
                ("base64", base64.b64encode(data).decode()),
                ("base64url", base64.urlsafe_b64encode(data).decode().rstrip("=")),
            ):
                body.append(f'assert.equal(Buffer.from({list(data)}).toString("{encoding}"), "{expected}");')
                body.append(f'assert.equal(Buffer.from("{expected}", "{encoding}").toString("hex"), "{data.hex()}");')
                body.append(f'assert.equal(Buffer.byteLength("{expected}", "{encoding}"), {n});')
        self.run_js(HEADER + 'test("vectors", () => {\n' + '\n'.join(body) + '\n});', 1)

    def test_budget_and_unsupported_cases(self):
        for body, message in (
            ('Buffer.alloc(600000000)', "allocation limit"),
            ('Buffer.concat([Buffer.from("x")], 600000000)', "allocation limit"),
            ('Buffer.concat([Buffer.from("x")], 500000000)', "execution limit"),
            ('Buffer.from(new Uint8Array(500000000))', "allocation limit"),
            ('Buffer.from(new ArrayBuffer(500000000)).toString("base64")', "execution limit"),
            ('Buffer.from("00d8", "hex").toString("utf16le")', "isolated UTF-16 surrogate"),
            ('Buffer.from({length:3, "0":42})', "Unsupported array-like"),
        ):
            with self.subTest(body=body):
                errors = self.run_js(HEADER + 'test("limit", () => { try { ' + body +
                                     '; } catch (e) {} });', 0, 1, compare=False)
                self.assertIn(message, errors[0])

    def test_vitest_import_and_shared_node_apis(self):
        self.run_js("""
            import {test, expect} from "vitest";
            import {Buffer} from "node:buffer";
            import {createHash, timingSafeEqual} from "node:crypto";
            import {mkdtemp, writeFile, readFile, rm} from "node:fs/promises";
            import {tmpdir} from "node:os";
            import {join} from "node:path";
            test("bytes cross adapter boundaries", async () => {
                const dir = await mkdtemp(join(tmpdir(), "buffer-"));
                const path = join(dir, "bytes");
                const bytes = Buffer.concat([Buffer.from("00ff", "hex"), Buffer.from("é")]);
                await writeFile(path, bytes);
                const result = await readFile(path);
                expect(Buffer.isBuffer(result)).toBe(true);
                expect(result.toString("hex")).toBe("00ffc3a9");
                const digest = createHash("sha256").update(result).digest();
                expect(Buffer.isBuffer(digest)).toBe(true);
                expect(timingSafeEqual(digest, Buffer.from(digest.toString("base64"), "base64"))).toBe(true);
                await rm(dir, {recursive:true});
            });
        """, 1, compare=False)

    def test_defect_and_repair(self):
        source = HEADER + """
        import {encoded} from "./data.mjs";
        test("decoded bytes", () => {
            const input = Buffer.from(encoded, "base64");
            assert.deepStrictEqual(input, Buffer.from([0, 1, 255]), "payload changed");
            assert.equal(input.toString("hex"), "0001ff");
        });
        """
        for encoded in ("AAH/", "AAH+", "AAH/"):
            for directory in ("node", "bloodjs"):
                (self.root / directory / "data.mjs").write_text(
                    f'export const encoded = "{encoded}";', encoding="utf-8")
            failed = int(encoded != "AAH/")
            errors = self.run_js(source, 1 - failed, failed)
            if failed:
                self.assertIn("payload changed", errors[0])


if __name__ == "__main__":
    unittest.main()
