"""Standalone Node utility and crypto imports, with unchanged Node 24 fixtures."""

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
import util, {isDeepStrictEqual as equal} from "node:util";
import {isDeepStrictEqual as bare} from "util";
import crypto, {createHash, timingSafeEqual} from "node:crypto";
import * as other from "crypto";
"""

STRUCTURES = HEADER + """
test("strict primitives, keys and array holes", () => {
    assert.equal(typeof util, "object");
    assert.equal(util.isDeepStrictEqual, equal);
    assert.equal(equal, bare);
    assert.equal(equal(NaN, NaN), true);
    assert.equal(equal(-0, 0), false);
    assert.equal(equal(false, 0), false);
    assert.equal(equal(1, "1"), false);
    assert.equal(equal(null, undefined), false);
    assert.equal(equal([undefined], []), false);
    assert.equal(equal(new Array(1), [undefined]), false);
    assert.equal(equal({missing:undefined}, {}), false);
    const symbol = Symbol("key");
    const a = {x:[1, 2], [symbol]:true};
    const b = {[symbol]:true, x:[1, 2]};
    Object.defineProperty(b, "hidden", {value:"ignore"});
    assert.equal(equal(a, b), true);
    assert.equal(equal(a, {x:[1, 2], [Symbol("key")]:true}), false);
    const f = () => true;
    assert.equal(equal({f}, {f}), true);
    assert.equal(equal({f}, {f:() => true}), false);
});
test("cycles and unordered deep keys", () => {
    const a = {value:1};
    const b = {value:1};
    a.self = a;
    b.self = b;
    assert.equal(equal(a, b), true);
    assert.equal(equal([a, a], [b, a]), true);
    const x = new Map([[{id:1}, new Set([a, 2])], [2, "text"]]);
    const y = new Map([[2, "text"], [{id:1}, new Set([2, b])]]);
    assert.equal(equal(x, y), true);
    b.value = 2;
    assert.equal(equal(x, y), false);
    assert.equal(equal(new Set([{a:1}, {a:1}]), new Set([{a:1}, {a:2}])), false);
    assert.equal(equal(new WeakMap(), new WeakMap()), false);
});
test("dates, errors, URL and regexp state", () => {
    assert.equal(equal(new Date(NaN), new Date(NaN)), true);
    assert.equal(equal(new Date(10), new Date(11)), false);
    assert.equal(equal(new TypeError("x"), new TypeError("x")), true);
    assert.equal(equal(new Error("x"), new TypeError("x")), false);
    assert.equal(equal(new Error("x"), new Error("y")), false);
    assert.equal(equal(new URL("https://example.org/a"), new URL("https://example.org/b")), false);
    assert.equal(equal(new URLSearchParams("x=1"), new URLSearchParams("x=2")), true);
    const x = /ab/g;
    const y = /ab/g;
    assert.equal(equal(x, y), true);
    x.lastIndex = 2;
    assert.equal(equal(x, y), false);
    y.lastIndex = 2;
    assert.equal(equal(x, y), true);
    assert.equal(equal(x, /ab/i), false);
});
"""

PROTOTYPES = HEADER + """
test("constructor checks and recursive skipPrototype", () => {
    class A { value = 5; }
    class B { value = 5; }
    const a = new A();
    const b = new B();
    assert.equal(equal(a, new A()), true);
    assert.equal(equal(a, b), false);
    assert.equal(equal(a, {value:5}), false);
    assert.equal(equal(a, b, true), true);
    assert.equal(equal(a, {value:6}, true), false);
    assert.equal(equal({key:[a]}, {key:[b]}, true), true);
    assert.equal(equal(new Set([a]), new Set([b]), false), false);
    assert.equal(equal(new Set([a]), new Set([b]), true), true);
    assert.equal(equal(Object.create(null), {}), false);
    assert.equal(equal(Object.create(null), {}, true), true);
    assert.equal(equal(Object.create(A.prototype), Object.create(B.prototype)), false);
    assert.equal(equal(Object.create({inherited:true}), {}), true);
    assert.equal(equal(Object.create(Object.prototype), {}), true);
    function First() { this.x = 1; }
    function Second() { this.x = 1; }
    assert.equal(equal(new First(), new Second()), false);
    assert.equal(equal(new First(), new First()), true);
});
"""

BYTES = HEADER + """
test("visible ranges, original backing stores and empty input", () => {
    assert.equal(typeof crypto, "object");
    assert.equal(crypto.createHash, createHash);
    assert.equal(crypto.timingSafeEqual, other.timingSafeEqual);
    const a = new Uint8Array(4);
    a[0] = 99;
    a[1] = 20;
    a[2] = 42;
    const b = new Uint8Array(2);
    b[0] = 20;
    b[1] = 42;
    const part = a.subarray(1, 3);
    const view = new DataView(a.buffer, 1, 2);
    assert.equal(timingSafeEqual(part, b), true);
    assert.equal(crypto.timingSafeEqual(view, b.buffer), true);
    assert.equal(createHash("sha256").update(view).digest("hex"),
                 createHash("sha256").update(b).digest("hex"));
    assert.equal(other.timingSafeEqual(new ArrayBuffer(0), b.subarray(2)), true);
    assert.equal(equal([part], [b]), true);
    assert.equal(equal(view, new DataView(b.buffer)), true);
    assert.equal(equal(view, b), false);
    assert.equal(equal(view, b.buffer), false);
    assert.equal(equal(b.buffer, view, true), false);
    assert.equal(equal(view, a.buffer, true), false);
    assert.throws(() => equal([view], [b.buffer], true), /argument must be a buffer/);
    assert.throws(() => equal(view, {byteLength:2}, true), /argument must be a buffer/);
    assert.equal(equal(part.buffer, b.buffer), false);
    assert.equal(equal(new ArrayBuffer(2), new ArrayBuffer(2)), true);
    b[1] = 43;
    assert.equal(equal(new Map([[0, part]]), new Map([[0, b]])), false);
    assert.equal(timingSafeEqual(part, b), false);
    assert.equal(timingSafeEqual(view, b.buffer), false);
});
test("error classes and codes", () => {
    let count = 0;
    try { timingSafeEqual(new Uint8Array(2), new ArrayBuffer(1)); }
    catch (e) {
        count++;
        assert.equal(e.name, "RangeError");
        assert.equal(e.code, "ERR_CRYPTO_TIMING_SAFE_EQUAL_LENGTH");
        assert.equal(e.message, "Input buffers must have the same byte length");
    }
    try { timingSafeEqual("bad", new Uint8Array(0)); }
    catch (e) {
        count++;
        assert.equal(e.name, "TypeError");
        assert.equal(e.code, "ERR_INVALID_ARG_TYPE");
        assert.equal(e.message.includes("buf1"), true);
    }
    try { timingSafeEqual(new ArrayBuffer(0)); }
    catch (e) {
        count++;
        assert.equal(e.code, "ERR_INVALID_ARG_TYPE");
        assert.equal(e.message.includes("buf2"), true);
    }
    assert.equal(count, 3);
});
test("explicit UTF-8 input and hash outputs", () => {
    const hash = crypto.createHash("sha256");
    assert.equal(hash.update("mün", "utf8"), hash);
    assert.equal(hash.update("chen ", "UTF-8"), hash);
    hash.update("🐝", "Utf8");
    assert.equal(hash.digest("hex"), "4f488749f40053b3a5200d76fcc747aed5be71b259aef549a34fd767f1b0ca12");
    const one = createHash("sha256").update("abc", "utf-8").digest();
    const two = other.createHash("sha256").update("abc").digest();
    const three = createHash("sha256").update("abe").digest();
    assert.equal(equal({one}, {one:two}), true);
    assert.equal(timingSafeEqual(one, two), true);
    assert.equal(timingSafeEqual(one, three), false);
    assert.equal(equal(one, new Uint8Array(one.buffer, one.byteOffset, one.byteLength)), false);
    assert.equal(equal(one, new Uint8Array(one.buffer, one.byteOffset, one.byteLength), true), true);
    assert.throws(() => hash.update("x", "utf8"), /Digest already called/);
});
"""


class NodeUtilities(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory in ("node", "bloodjs"):
            (self.root / directory).mkdir()

    def run_js(self, source, passed, failed=0, compare=True):
        name = "utility.test.mjs"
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

    def test_structures(self):
        self.run_js(STRUCTURES, 3)

    def test_format_number_directives(self):
        self.run_js(HEADER + '''
test("number directives convert like Node", () => {
    const inputs = [undefined, null, {}, [], true, "2", "5px", 1.5, {valueOf: () => 3, toString: () => "4.5"}, 1n, Symbol("s"), /1/g];
    assert.deepEqual(inputs.map(value => util.format("%d %i %f", value, value, value)), [
        "NaN NaN NaN", "0 NaN NaN", "NaN NaN NaN", "0 NaN NaN", "1 NaN NaN", "2 2 2", "NaN 5 5", "1.5 1 1.5", "3 4 4.5", "1n 1n 1", "NaN NaN NaN", "NaN NaN NaN",
    ]);
});
''', 1)

    def test_util_type_checks_and_shared_bindings(self):
        self.run_js(HEADER + """
            import types, {isDate} from "node:util/types";
            import {types as bareTypes} from "util";
            test("brands", () => {
                assert.equal(types, util.types);
                assert.equal(bareTypes, types);
                assert.equal(isDate(new Date(0)), true);
                assert.equal(isDate({constructor: Date}), false);
                assert.equal(types.isRegExp(/abc/), true);
                assert.equal(types.isUint8Array(new Uint8Array(2)), true);
                assert.equal(types.isArrayBufferView(new DataView(new ArrayBuffer(4))), true);
                assert.equal(types.isTypedArray(new DataView(new ArrayBuffer(4))), false);
                assert.equal(types.isWeakSet(new WeakSet()), true);
                assert.equal(types.isMap(new WeakMap()), false);
                assert.equal(types.isSet(new Set()), true);
                function check(){ return types.isArgumentsObject(arguments); }
                assert.equal(check(1), true);
                assert.equal(types.isArgumentsObject([]), false);
            });
        """, 1)

    def test_webcrypto_buffer_views(self):
        self.run_js(HEADER + """
            import {webcrypto, subtle} from "node:crypto";
            test("view boundaries", () => {
                assert.equal(webcrypto, globalThis.crypto);
                assert.equal(webcrypto.subtle, subtle);
                const bytes = new Uint8Array([7, 0, 0, 9]);
                const part = bytes.subarray(1, 3);
                assert.equal(webcrypto.getRandomValues(part), part);
                assert.equal(bytes[0], 7);
                assert.equal(bytes[3], 9);
                assert.equal(webcrypto.randomUUID().length, 36);
                assert.throws(() => webcrypto.getRandomValues(new Uint8Array(65537)));
            });
        """, 1)
        self.run_js("""
            import {test, expect} from "vitest";
            test("digest reads the view before the caller can change it", async () => {
                const input = new Uint8Array([0,97,98,99,0]);
                const promise = crypto.subtle.digest({name:"SHA-256"}, input.subarray(1, 4));
                input[1] = 0;
                const result = await promise;
                expect(result.byteLength).toBe(32);
                expect(new Uint8Array(result)[0]).toBe(186);
                expect(new Uint8Array(result)[31]).toBe(173);
            });
        """, 1, compare=False)

    def test_prototypes(self):
        self.run_js(PROTOTYPES, 1)

    def test_bytes(self):
        self.run_js(BYTES, 3)

    def test_vitest_buffer_views(self):
        self.run_js("""
            import {test, expect} from "vitest";
            import crypto, {timingSafeEqual} from "node:crypto";
            import {isDeepStrictEqual} from "node:util";
            test("buffers and digest ranges", () => {
                const input = Buffer.from("xé!");
                const view = input.subarray(1, 3);
                const expected = Buffer.from("é");
                expect(timingSafeEqual(view, expected)).toBe(true);
                expect(isDeepStrictEqual([view], [expected])).toBe(true);
                const hash = crypto.createHash("sha256").update(view, "utf8");
                input[1] = 0;
                expect(timingSafeEqual(view, expected)).toBe(false);
                expect(isDeepStrictEqual([view], [expected])).toBe(false);
                const digest = crypto.createHash("sha256").update("é", "UTF8").digest();
                expect(crypto.timingSafeEqual(hash.digest(), digest)).toBe(true);
            });
        """, 1, compare=False)

    def test_fault_and_repair(self):
        source = HEADER + """
        import {payload} from "./data.mjs";
        test("file comparison", () => {
            assert.equal(equal(payload, {a:[1, 2]}), true, "wrong object");
        });
        test("digest comparison", () => {
            const expected = createHash("sha256").update('{"a":[1,2]}', "utf8").digest();
            const actual = crypto.createHash("sha256").update(JSON.stringify(payload), "utf-8").digest();
            assert.equal(timingSafeEqual(actual, expected), true, "wrong digest");
        });
        """
        for value in (2, 3, 2):
            for directory in ("node", "bloodjs"):
                (self.root / directory / "data.mjs").write_text(
                    f"export const payload = {{a:[1, {value}]}};", encoding="utf-8")
            errors = self.run_js(source, 2 if value == 2 else 0, 0 if value == 2 else 2)
            if value == 3:
                self.assertIn("wrong object", errors[0])
                self.assertIn("wrong digest", errors[1])

    def test_unsupported_operations_and_limits_are_final(self):
        for body, message in (
            ('createHash("sha256").update("ff", "hex");', "UTF-8"),
            ('equal({get x() { return 1; }}, {x:1});', "Unsupported getter"),
            ('equal(createHash("sha256"), createHash("sha256"));', "opaque Node objects"),
            ('const a = new Uint8Array(250000000), b = new Uint8Array(250000000); equal(a, b); equal(a, b);', "Comparison limit"),
            ('const a = new Uint8Array(250000000), b = a.slice(); timingSafeEqual(a, b); timingSafeEqual(a, b);', "execution limit"),
        ):
            with self.subTest(body=body):
                errors = self.run_js(HEADER + 'test("unsupported", () => { try { ' + body +
                                     ' } catch (e) {} });', 0, 1, compare=False)
                self.assertIn(message, errors[0])


if __name__ == "__main__":
    unittest.main()
