"""Wave 2 differential tests for node:buffer and node:util across Node and BloodJS."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")

ESM_BUFFER_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import bufMod, { Buffer, isUtf8, isAscii } from "node:buffer";
import { isUtf8 as bareUtf8, isAscii as bareAscii } from "buffer";

test("isUtf8 and isAscii exports and RFC 3629 validation", () => {
    assert.equal(bufMod.isUtf8, isUtf8);
    assert.equal(bufMod.isAscii, isAscii);
    assert.equal(isUtf8, bareUtf8);
    assert.equal(isAscii, bareAscii);

    // Valid UTF-8 sequences (1, 2, 3, 4 bytes) and ASCII boundary
    assert.equal(isUtf8(Buffer.alloc(0)), true);
    assert.equal(isUtf8(Buffer.from("hello world")), true);
    assert.equal(isUtf8(Buffer.from([0x7f])), true);
    assert.equal(isUtf8(Buffer.from("é")), true);
    assert.equal(isUtf8(Buffer.from("€")), true);
    assert.equal(isUtf8(Buffer.from("𝄞")), true);
    assert.equal(isUtf8(Buffer.from([0xdf, 0xbf])), true);       // U+07FF
    assert.equal(isUtf8(Buffer.from([0xe0, 0xa0, 0x80])), true); // U+0800
    assert.equal(isUtf8(Buffer.from([0xed, 0x9f, 0xbf])), true); // U+D7FF
    assert.equal(isUtf8(Buffer.from([0xee, 0x80, 0x80])), true); // U+E000
    assert.equal(isUtf8(Buffer.from([0xf0, 0x90, 0x80, 0x80])), true); // U+10000
    assert.equal(isUtf8(Buffer.from([0xf4, 0x8f, 0xbf, 0xbf])), true); // U+10FFFF
    assert.equal(isUtf8(new Uint8Array([0x61, 0x62])), true);
    assert.equal(isUtf8(new Uint16Array([0x0061])), true);
    assert.equal(isUtf8(new Int32Array([0x00000061])), true);
    assert.equal(isUtf8(new Uint8Array([0x61, 0x62]).buffer), true);

    // Subarray views only validate visible slice
    const full = Buffer.from([0xff, 0x61, 0x62, 0x80]);
    assert.equal(isUtf8(full), false);
    assert.equal(isUtf8(full.subarray(1, 3)), true);

    // Invalid UTF-8: lone continuations, overlong, surrogates, >U+10FFFF, truncated
    for (const bad of [
        [0x80],
        [0xbf],
        [0xc0, 0xaf],             // overlong 2-byte '/'
        [0xc1, 0xbf],             // overlong 2-byte
        [0xc2],                   // truncated 2-byte
        [0xc2, 0x41],             // bad continuation
        [0xe0, 0x80, 0xaf],       // overlong 3-byte
        [0xe0, 0x9f, 0xbf],       // overlong 3-byte
        [0xe0, 0xa0],             // truncated 3-byte
        [0xed, 0xa0, 0x80],       // surrogate U+D800
        [0xed, 0xbf, 0xbf],       // surrogate U+DFFF
        [0xf0, 0x80, 0x80, 0xaf], // overlong 4-byte
        [0xf0, 0x8f, 0xbf, 0xbf], // overlong 4-byte
        [0xf4, 0x90, 0x80, 0x80], // U+110000
        [0xf5, 0x80, 0x80, 0x80], // invalid lead
        [0xff],
        [0xf0, 0x90, 0x80],       // truncated 4-byte
    ]) {
        assert.equal(isUtf8(Buffer.from(bad)), false);
    }

    // isAscii checks every byte < 0x80
    assert.equal(isAscii(Buffer.alloc(0)), true);
    assert.equal(isAscii(Buffer.from([0x00, 0x41, 0x7f])), true);
    assert.equal(isAscii(Buffer.from([0x80])), false);
    assert.equal(isAscii(Buffer.from("é")), false);
    assert.equal(isAscii(new Uint8Array([0x01, 0x7f])), true);
    assert.equal(isAscii(new Uint8Array([0x01, 0x80]).buffer), false);
    assert.equal(isAscii(full.subarray(1, 3)), true);

    // Invalid input types throw TypeError ERR_INVALID_ARG_TYPE
    for (const bad of ["hi", [1, 2], null, undefined, 42, {}, new DataView(new ArrayBuffer(2))]) {
        for (const fn of [isUtf8, isAscii]) {
            let caught = false;
            try { fn(bad); } catch (e) {
                caught = true;
                assert.equal(e.name, "TypeError");
                assert.equal(e.code, "ERR_INVALID_ARG_TYPE");
            }
            assert.equal(caught, true);
        }
    }
});

test("Buffer.compare and Buffer.prototype methods", () => {
    const a = Buffer.from([0x00, 0x01, 0x02, 0x03]);
    const b = Buffer.from([0x01, 0x02]);
    const c = Buffer.from([0x01, 0x03]);
    const u8 = new Uint8Array([0x01, 0x02]);

    assert.equal(Buffer.compare(b, c), -1);
    assert.equal(Buffer.compare(c, b), 1);
    assert.equal(Buffer.compare(b, b), 0);
    assert.equal(Buffer.compare(b, u8), 0);
    assert.equal(Buffer.compare(Buffer.from([1]), Buffer.from([1, 0])), -1);
    assert.equal(Buffer.compare(Buffer.from([1, 0]), Buffer.from([1])), 1);
    assert.equal(Buffer.compare(Buffer.from([0x80]), Buffer.from([0x7f])), 1);

    // Prototype / detached calls
    assert.equal(Buffer.prototype.compare.call(a, b, 0, 2, 1, 3), 0);
    assert.equal(Buffer.prototype.compare.call(a, b, 2, 2, 1, 1), 0);
    assert.equal(Buffer.prototype.compare.call(a, Buffer.from([1]), 5), 1);
    assert.equal(Buffer.prototype.compare.call(a, Buffer.from([1]), 2, 1, 0, 0), 0);
    assert.equal(Buffer.prototype.compare.call(a, Buffer.from([1]), 0, 0, 2, 1), 0);
    assert.equal(Buffer.prototype.compare.call(Buffer.from([1, 2, 3]), Buffer.from([1, 2, 3]), 1, undefined, 1, undefined), 0);
    assert.equal(Buffer.prototype.equals.call(a, Buffer.from([0, 1, 2, 3])), true);
    assert.equal(Buffer.prototype.equals.call(a, u8), false);

    const hay = Buffer.from("this is a buffer");
    assert.equal(Buffer.prototype.indexOf.call(hay, "is"), 2);
    assert.equal(Buffer.prototype.indexOf.call(hay, "is", 3), 5);
    assert.equal(Buffer.prototype.indexOf.call(hay, "is", -100), 2);
    assert.equal(Buffer.prototype.indexOf.call(hay, "", 100), 16);
    assert.equal(Buffer.prototype.indexOf.call(hay, "", -5), 11);
    assert.equal(Buffer.prototype.indexOf.call(hay, 0x69), 2);
    assert.equal(Buffer.prototype.indexOf.call(hay, 0x169), 2);
    assert.equal(Buffer.prototype.indexOf.call(hay, Buffer.from("buf")), 10);
    assert.equal(Buffer.prototype.indexOf.call(hay, "nope"), -1);
    assert.equal(Buffer.prototype.indexOf.call(Buffer.from("0102ff", "hex"), "02ff", "hex"), 1);

    assert.equal(Buffer.prototype.lastIndexOf.call(hay, "is"), 5);
    assert.equal(Buffer.prototype.lastIndexOf.call(hay, "is", 4), 2);
    assert.equal(Buffer.prototype.lastIndexOf.call(hay, "is", -1), 5);
    assert.equal(Buffer.prototype.lastIndexOf.call(hay, "", 100), 16);
    assert.equal(Buffer.prototype.lastIndexOf.call(hay, "", -5), 11);
    assert.equal(Buffer.prototype.lastIndexOf.call(hay, 0x66), 13);
    assert.equal(Buffer.prototype.lastIndexOf.call(Buffer.from("ababa"), "ab", -1), 2);
    assert.equal(Buffer.prototype.lastIndexOf.call(Buffer.from("ababa"), "ab", -10), -1);
    assert.equal(Buffer.prototype.lastIndexOf.call(Buffer.from("0102ff", "hex"), "02", "hex"), 1);

    assert.equal(Buffer.prototype.includes.call(hay, "is"), true);
    assert.equal(Buffer.prototype.includes.call(hay, "is", 6), false);
    assert.equal(Buffer.prototype.includes.call(hay, Buffer.from("buffer")), true);
    assert.equal(Buffer.prototype.includes.call(hay, 0x74), true);
    assert.equal(Buffer.prototype.includes.call(hay, "nope"), false);

    assert.equal(Buffer.prototype.swap16.call(Buffer.from([1, 2, 3, 4])).toString("hex"), "02010403");
    assert.equal(Buffer.prototype.swap32.call(Buffer.from([1, 2, 3, 4, 5, 6, 7, 8])).toString("hex"), "0403020108070605");
    assert.equal(Buffer.prototype.swap64.call(Buffer.from([1, 2, 3, 4, 5, 6, 7, 8])).toString("hex"), "0807060504030201");

    // Errors
    for (const [fn, name, code] of [
        [() => Buffer.compare("a", b), "TypeError", "ERR_INVALID_ARG_TYPE"],
        [() => Buffer.prototype.compare.call(a, "a"), "TypeError", "ERR_INVALID_ARG_TYPE"],
        [() => Buffer.prototype.compare.call(a, b, -1), "RangeError", "ERR_OUT_OF_RANGE"],
        [() => Buffer.prototype.compare.call(a, b, 0, 10), "RangeError", "ERR_OUT_OF_RANGE"],
        [() => Buffer.prototype.compare.call(a, b, 0, 1, 0, 10), "RangeError", "ERR_OUT_OF_RANGE"],
        [() => Buffer.prototype.indexOf.call(Buffer.from("a"), "a", 0, "bad"), "TypeError", "ERR_UNKNOWN_ENCODING"],
        [() => Buffer.prototype.swap16.call(Buffer.alloc(3)), "RangeError", "ERR_INVALID_BUFFER_SIZE"],
        [() => Buffer.prototype.swap32.call(Buffer.alloc(6)), "RangeError", "ERR_INVALID_BUFFER_SIZE"],
        [() => Buffer.prototype.swap64.call(Buffer.alloc(12)), "RangeError", "ERR_INVALID_BUFFER_SIZE"],
    ]) {
        let caught = false;
        try { fn(); } catch (e) {
            caught = true;
            assert.equal(e.name, name);
            assert.equal(e.code, code);
        }
        assert.equal(caught, true);
    }
});
"""

ESM_UTIL_FORMAT_TYPES_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import util, { format, types } from "node:util";
import { format as bareFormat } from "util";

test("util.format specifiers and trailing args", () => {
    assert.equal(util.format, format);
    assert.equal(format, bareFormat);
    assert.equal(format(), "");
    assert.equal(format("a=%s b=%d c=%i d=%f e=%j %%", "hi", 42, "3.9", "2.5", { k: 1 }),
                 'a=hi b=42 c=3 d=2.5 e={"k":1} %');
    assert.equal(format("%i %i %i", "42.9", "0x10", true), "42 16 NaN");
    assert.equal(format("%d %d %d", "42", "abc", null), "42 NaN 0");
    assert.equal(format("%f %f", "3.14", "nope"), "3.14 NaN");
    assert.equal(format("%s", undefined, null, true, 0, -0), "undefined null true 0 -0");
    assert.equal(format("trailing %", "x"), "trailing % x");
    assert.equal(format("%%s", "x"), "%s x");
    assert.equal(format("%s %s", "onlyone"), "onlyone %s");
    assert.equal(format("%j %j %j", undefined, null, "hi"), 'undefined null "hi"');
    assert.equal(format("base", 1, "two"), "base 1 two");
    assert.equal(format("%s", "x", "y"), "x y");
    assert.equal(format("%d", 10n), "10n");
    assert.equal(format("%i", Symbol("s")), "NaN");
    assert.equal(format("%o %O", { a: 1 }, { b: 2 }), "{ a: 1 } { b: 2 }");
    const cyc = {};
    cyc.self = cyc;
    assert.equal(format("%j", cyc), "[Circular]");
    assert.throws(() => format("%j", 10n), TypeError);
    assert.equal(format(123, 456), "123 456");
    assert.equal(format("%z", 1), "%z 1");
});

test("util.types brand checks", () => {
    assert.equal(types, util.types);
    assert.equal(types.isAnyArrayBuffer(new ArrayBuffer(2)), true);
    assert.equal(types.isAnyArrayBuffer(new Uint8Array(2)), false);
    assert.equal(types.isArrayBufferView(new Uint8Array(2)), true);
    assert.equal(types.isArrayBufferView(new DataView(new ArrayBuffer(2))), true);
    assert.equal(types.isArrayBufferView(new ArrayBuffer(2)), false);
    assert.equal(types.isTypedArray(new Uint8Array(2)), true);
    assert.equal(types.isTypedArray(new DataView(new ArrayBuffer(2))), false);
    assert.equal(types.isUint8Array(new Uint8Array(2)), true);
    assert.equal(types.isUint8Array(Buffer.alloc(2)), true);
    assert.equal(types.isDataView(new DataView(new ArrayBuffer(2))), true);
    assert.equal(types.isDate(new Date(0)), true);
    assert.equal(types.isRegExp(/abc/), true);
    assert.equal(types.isMap(new Map()), true);
    assert.equal(types.isMap(new WeakMap()), false);
    assert.equal(types.isSet(new Set()), true);
    assert.equal(types.isSet(new WeakSet()), false);
    assert.equal(types.isPromise(Promise.resolve(1)), true);
    assert.equal(types.isPromise({ then() {} }), false);
    assert.equal(types.isNativeError(new Error("x")), true);
    assert.equal(types.isNativeError(new TypeError("x")), true);
    class MyError extends Error {}
    assert.equal(types.isNativeError(new MyError("x")), true);
    assert.equal(types.isNativeError({ name: "Error", message: "fake" }), false);
    assert.equal(types.isBigInt64Array(new BigInt64Array(1)), true);
    assert.equal(types.isBigInt64Array(new BigUint64Array(1)), false);
    assert.equal(types.isBigUint64Array(new BigUint64Array(1)), true);
    assert.equal(types.isBigUint64Array(new BigInt64Array(1)), false);
});
"""

ESM_DEBUGLOG_ISOLATED_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import util, { debuglog, debug } from "node:util";
import { debuglog as bareDebuglog } from "util";

test("util.debuglog identity, matching and host env isolation", () => {
    assert.equal(debug, debuglog);
    assert.equal(util.debuglog, debuglog);
    assert.equal(debuglog, bareDebuglog);

    // Host env has NODE_DEBUG=*; isolated VM must stay disabled when unset.
    let initCount = 0;
    const off = debuglog("ws", (fn) => { initCount++; assert.equal(fn.enabled, false); });
    assert.equal(off.enabled, false);
    assert.equal(initCount, 0);
    off("ignored %d", 1);
    off("ignored %d", 2);
    assert.equal(initCount, 1);

    // Setting VM-local process.env.NODE_DEBUG enables matching sections for new loggers.
    process.env.NODE_DEBUG = "app*,exact.match,mid*end";
    for (const [section, expected] of [
        ["app", true],
        ["ApP:trace", true],
        ["midXXend", true],
        ["exact.match", true],
        ["exactXmatch", false],
        ["none", false],
        ["pre-app", false],
    ]) {
        let called = 0;
        const log = debuglog(section, (fn) => { called++; assert.equal(fn.enabled, expected); });
        assert.equal(log.enabled, expected);
        log("id=%d", 7);
        log("second");
        assert.equal(called, 1);
    }

    assert.throws(() => debuglog(Symbol()).enabled, TypeError);
});
"""

ESM_DEBUGLOG_NODE_MATCH_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import { debuglog } from "node:util";

test("util.debuglog wildcard matching matches Node", () => {
    for (const [section, expected] of [
        ["app", true],
        ["ApP:trace", true],
        ["midXXend", true],
        ["exact.match", true],
        ["exactXmatch", false],
        ["none", false],
        ["pre-app", false],
    ]) {
        let called = 0;
        const log = debuglog(section, (fn) => { called++; assert.equal(fn.enabled, expected); });
        log("id=%d", 7);
        log("second");
        assert.equal(log.enabled, expected);
        assert.equal(called, 1);
    }
    assert.throws(() => debuglog(Symbol()).enabled, TypeError);
});
"""

CJS_TEST = r"""
const assert = require("node:assert/strict");
const { isUtf8, isAscii, Buffer } = require("buffer");
const { debuglog, debug, format, types } = require("util");

assert.equal(isUtf8(Buffer.from("ok")), true);
assert.equal(isUtf8(Buffer.from([0xc0, 0xaf])), false);
assert.equal(isAscii(Buffer.from("ok")), true);
assert.equal(isAscii(Buffer.from([0x80])), false);
assert.equal(Buffer.compare(Buffer.from([1]), Buffer.from([2])), -1);
assert.equal(debug, debuglog);
assert.equal(debuglog("x").enabled, false);
assert.equal(format("%s:%d", "n", 3), "n:3");
assert.equal(types.isNativeError(new RangeError("r")), true);
assert.equal(types.isBigInt64Array(new BigInt64Array(1)), true);
console.log("cjs-ok");
"""

FAIL_TEST = r"""
import test from "node:test";
import assert from "node:assert/strict";
import { isUtf8 } from "node:buffer";

test("failure propagates", () => {
    assert.equal(isUtf8(Buffer.from([0xed, 0xa0, 0x80])), true, "surrogate must fail");
});
"""


class BufferUtilWave2(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _run_test_file(self, filename, source, passed, failed=0, node_env_extra=None, blood_env_extra=None):
        path = self.root / filename
        path.write_text(source, encoding="utf-8")
        if NODE:
            env = {k: v for k, v in os.environ.items() if k != "NODE_DEBUG"}
            env.update(node_env_extra or {})
            ref = subprocess.run(
                [NODE, "--test", "--test-reporter=tap", filename],
                cwd=self.root, env=env, text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(ref.returncode, int(failed > 0), ref)
            self.assertIn(f"# pass {passed}\n", ref.stdout)
            self.assertIn(f"# fail {failed}\n", ref.stdout)
        if BLOODJS.exists():
            env = {"PATH": "", "HOME": str(self.root), **(blood_env_extra or {})}
            res = subprocess.run(
                [str(BLOODJS), "--test", "--json", filename],
                cwd=self.root, env=env, text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(res.returncode, int(failed > 0), res)
            report = json.loads(res.stdout)
            self.assertEqual(
                [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                ["bloodjs", 1, passed, failed, 0], report,
            )
            return report

    def test_buffer_esm(self):
        self._run_test_file("buffer_wave2.test.mjs", ESM_BUFFER_TEST, passed=2)

    def test_util_format_and_types_esm(self):
        self._run_test_file("util_format_types_wave2.test.mjs", ESM_UTIL_FORMAT_TYPES_TEST, passed=2)

    def test_debuglog_isolated_env(self):
        if not BLOODJS.exists():
            self.skipTest("bloodjs binary not present")
        path = self.root / "debuglog_isolated.test.mjs"
        path.write_text(ESM_DEBUGLOG_ISOLATED_TEST, encoding="utf-8")
        res = subprocess.run(
            [str(BLOODJS), "--test", "--json", "debuglog_isolated.test.mjs"],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "NODE_DEBUG": "*"},
            text=True, capture_output=True, timeout=20,
        )
        self.assertEqual(res.returncode, 0, res)
        report = json.loads(res.stdout)
        self.assertEqual(
            [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
            ["bloodjs", 1, 1, 0, 0], report,
        )
        # Matching sections emitted to logs; non-matching sections absent.
        logged = "\n".join(report["logs"])
        self.assertIn("APP: id=7", logged)
        self.assertIn("APP:TRACE: id=7", logged)
        self.assertIn("MIDXXEND: id=7", logged)
        self.assertIn("EXACT.MATCH: id=7", logged)
        self.assertNotIn("EXACTXMATCH", logged)
        self.assertNotIn("NONE:", logged)
        self.assertNotIn("PRE-APP", logged)

        if NODE:
            match_path = self.root / "debuglog_node_match.test.mjs"
            match_path.write_text(ESM_DEBUGLOG_NODE_MATCH_TEST, encoding="utf-8")
            ref = subprocess.run(
                [NODE, "--test", "--test-reporter=tap", "debuglog_node_match.test.mjs"],
                cwd=self.root,
                env={**os.environ, "NODE_DEBUG": "app*,exact.match,mid*end"},
                text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(ref.returncode, 0, ref)
            self.assertIn("# pass 1\n", ref.stdout)

    def test_cjs_interop(self):
        path = self.root / "wave2.cjs"
        path.write_text(CJS_TEST, encoding="utf-8")
        if NODE:
            ref = subprocess.run([NODE, "wave2.cjs"], cwd=self.root, text=True, capture_output=True, timeout=20)
            self.assertEqual(ref.returncode, 0, ref)
            self.assertEqual(ref.stdout.strip(), "cjs-ok")
        if BLOODJS.exists():
            res = subprocess.run([str(BLOODJS), "wave2.cjs"], cwd=self.root, text=True, capture_output=True, timeout=20)
            self.assertEqual(res.returncode, 0, res)
            self.assertEqual(res.stdout.strip(), "cjs-ok")

    def test_failure_propagation(self):
        report = self._run_test_file("fail_wave2.test.mjs", FAIL_TEST, passed=0, failed=1)
        if report:
            self.assertIn("surrogate must fail", report["errors"][0])

    def test_bloodtest_runner_if_built(self):
        if not BLOODTEST.exists():
            self.skipTest("bloodtest binary not present")
        path = self.root / "bt_wave2.test.mjs"
        path.write_text(ESM_BUFFER_TEST, encoding="utf-8")
        res = subprocess.run(
            [str(BLOODTEST), "--blood", "--json", "bt_wave2.test.mjs"],
            cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(res.returncode, 0, res)


if __name__ == "__main__":
    unittest.main(verbosity=2)
