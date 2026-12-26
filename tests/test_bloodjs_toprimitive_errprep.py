"""Default primitive conversion and host properties in both BloodJS CLIs."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
HEADER = """
const test = require("node:test");
const assert = require("node:assert/strict");
const buffer = require("buffer");
const BufferCtor = buffer.Buffer;
"""


class PrimitiveConversion(unittest.TestCase):
    def suite(self, source, *, differential=True, failed=0, module=False):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ("conversion.test.mjs" if module else "conversion.test.cjs")
            path.write_text(source if module else HEADER + source, encoding="utf-8")

            def run(*cmd):
                proc = subprocess.run(
                    cmd, cwd=tmp, capture_output=True, text=True, timeout=30,
                    env={"HOME": tmp, "PATH": "", "BLOODTEST_NO_CACHE": "1", "TZ": "UTC"},
                )
                self.assertEqual(proc.returncode, int(failed > 0), proc)
                return proc.stdout

            if NODE and differential:
                tap = run(NODE, "--test", "--test-reporter=tap", path)
                self.assertIn(f"# pass {1 - failed}\n", tap)
                self.assertIn(f"# fail {failed}\n", tap)
            for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool):
                    report = json.loads(run(ROOT / tool, mode, "--json", path))
                    self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                                     ["bloodjs", 1 - failed, failed, 0], report)
                    self.assertEqual(len(report["errors"]), failed, report)
                    if failed:
                        self.assertIn("intentional", str(report["errors"]))

    def test_default_and_string_hints(self):
        self.suite("""
        test("conversion order and tags", () => {
            const item = Object.create(null);
            item[Symbol.toPrimitive] = function(hint) { return hint; };
            assert.equal(item + "", "default");
            assert.equal(String(item), "string");
            const tagged = { [Symbol.toStringTag]: "Result" };
            assert.equal("" + tagged, "[object Result]");
            assert.equal({} + "", "[object Object]");
            assert.equal(1 + { valueOf() { return 4; } }, 5);
            assert.equal("" + new Error(), "Error");
            assert.equal(new TypeError("bad") + "", "TypeError: bad");
            assert.equal("" + Promise.resolve(1), "[object Promise]");
            const date = new Date(0);
            const epoch = "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)";
            assert.equal(date + 1, epoch + "1");
            assert.equal(1 + date, "1" + epoch);
            assert.equal("" + new Date(NaN), "Invalid Date");
            assert.equal("" + new (require("node:stream").Readable)(), "[object Object]");
        });
        """)

    def test_proxy(self):
        self.suite("""
        test("get trap observes each method once", () => {
            const keys = [];
            const obj = new Proxy({}, { get(target, key) {
                keys.push(key);
                if (key === "valueOf") return function() { return {}; };
                if (key === "toString") return function() { return "done"; };
            } });
            assert.equal(obj + "", "done");
            assert.equal(keys.length, 3);
            assert.equal(keys[0], Symbol.toPrimitive);
            assert.equal(keys[1], "valueOf");
            assert.equal(keys[2], "toString");
            const exotic = new Proxy({}, { get(target, key) {
                if (key === Symbol.toPrimitive) return hint => hint;
            } });
            assert.equal("" + exotic, "default");
            assert.equal("" + new Proxy({}, {}), "[object Object]");
            const forwarded = new Proxy({}, { get(t, k) { return Reflect.get(t, k); } });
            assert.equal("" + forwarded, "[object Object]");
        });
        """)

    def test_conversion_exceptions(self):
        self.suite("""
        test("bad conversions throw TypeError", () => {
            let caught = false;
            try { ({ [Symbol.toPrimitive]: 3 }) + 1; } catch (e) { caught = e instanceof TypeError; }
            assert.equal(caught, true);
            const bad = { [Symbol.toPrimitive]() { return {}; } };
            const proxy = new Proxy({}, { get() { return undefined; } });
            for (const value of [Object.create(null), bad, proxy, { toString: null }]) {
                let error;
                try { value + ""; } catch (e) { error = e; }
                assert.equal(error instanceof TypeError, true);
                assert.equal(error.message, "Cannot convert object to primitive value");
            }
        });
        """)

    def test_host_methods(self):
        self.suite("""
        test("buffer exports and constructors", () => {
            assert.equal(buffer.hasOwnProperty("Buffer"), true);
            assert.equal(buffer.hasOwnProperty("nonexistent"), false);
            assert.equal(BufferCtor.hasOwnProperty("from"), true);
            assert.equal(BufferCtor.hasOwnProperty("toString"), false);
            assert.equal(buffer.propertyIsEnumerable("Buffer"), true);
            assert.equal(buffer.valueOf(), buffer);
            assert.equal(buffer.toString(), "[object Object]");
            assert.equal("" + buffer, "[object Object]");
            assert.equal(buffer.isPrototypeOf({}), false);
            for (const key in buffer) assert.equal(buffer.hasOwnProperty(key), true);
            for (const key in BufferCtor) assert.equal(BufferCtor.hasOwnProperty(key), true);
            for (const ctor of [Object, Array, Error, Promise, Map, Set, Date, RegExp]) {
                assert.equal(ctor.hasOwnProperty("prototype"), true);
                assert.equal(ctor.valueOf(), ctor);
                assert.equal("" + ctor, ctor.toString());
            }
            assert.equal("" + Array.isArray, "function isArray() { [native code] }");
        });
        """)

    def test_function_and_class(self):
        # BloodJS uses native placeholders instead of retaining source text.
        self.suite("""
        import { test, vi } from "vitest";
        import assert from "node:assert/strict";
        test("function and class text", () => {
            assert.equal("" + vi.fn(), "function () { [native code] }");
            function sample() {}
            class Result {}
            assert.equal("" + sample, "function sample() { [native code] }");
            assert.equal(Result + "", "class Result { [native code] }");
            sample.valueOf = () => 5;
            assert.equal(sample + 2, 7);
        });
        """, differential=False, module=True)

    def test_nullish(self):
        self.suite("""
        test("nullish reads", () => {
            for (const value of [null, undefined]) {
                let error;
                try { value.foo; } catch (e) { error = e; }
                assert.equal(error instanceof TypeError, true);
                assert.equal(error.message, "Cannot read properties of " + value + " (reading 'foo')");
                assert.equal(value?.foo, undefined);
            }
        });
        """)

    def test_prepare_stack_trace_default(self):
        # Node installs its own formatter. BloodJS starts without one.
        self.suite("""
        test("formatter starts unset", () => {
            assert.equal(Error.prepareStackTrace, undefined);
        });
        """, differential=False)

    def test_failure_propagates(self):
        self.suite("""
        test("intentional failure", () => {
            assert.equal("" + Promise.resolve(), "intentional");
        });
        """, failed=1)
