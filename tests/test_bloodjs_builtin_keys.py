"""Own keys, descriptor consistency and key conversion in both BloodJS CLIs."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
HEADER = """
import test from "node:test";
import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
"""


class BuiltinKeys(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *cmd, status=0):
        proc = subprocess.run(
            cmd, cwd=self.root, capture_output=True, text=True, timeout=30,
            env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1", "TZ": "UTC"},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def suite(self, source, passed=1, failed=0):
        path = self.root / "keys.test.mjs"
        path.write_text(HEADER + source, encoding="utf-8")
        if NODE and self.cli(NODE, "-p", "process.versions.node.split('.')[0]").strip() == "24":
            tap = self.cli(NODE, "--test", "--test-reporter=tap", path, status=int(failed > 0))
            self.assertIn(f"# pass {passed}\n", tap)
            self.assertIn(f"# fail {failed}\n", tap)
        for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(tool=tool):
                output = self.cli(ROOT / tool, mode, "--json", path, status=int(failed > 0))
                report = json.loads(output)
                self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", passed, failed, 0], report)
                self.assertEqual(len(report["errors"]), failed, report)
                if failed:
                    self.assertIn("intentional", str(report["errors"]))

    def test_buffer(self):
        self.suite("""
        test("Buffer descriptors and enumerable values", () => {
            const keys = Object.keys(Buffer);
            assert.equal(keys.join(","), "poolSize,from,copyBytesFrom,of,alloc,allocUnsafe,allocUnsafeSlow,isBuffer,compare,isEncoding,concat,byteLength");
            const names = Object.getOwnPropertyNames(Buffer);
            assert.equal(names.join(","), "length,name,prototype," + keys.join(","));
            const all = Object.getOwnPropertyDescriptors(Buffer);
            assert.equal(Object.keys(all).join(","), names.join(","));
            const entries = Object.entries(Buffer);
            const values = Object.values(Buffer);
            const copied = {};
            keys.forEach((key, i) => {
                const d = Object.getOwnPropertyDescriptor(Buffer, key);
                assert.equal(d.enumerable && d.configurable && d.writable, true);
                assert.equal(entries[i][0], key);
                assert.equal(entries[i][1], values[i]);
                assert.equal(d.value, all[key].value);
                assert.equal(d.value, values[i]);
                copied[key] = d.value;
            });
            assert.equal(copied.from("hello").toString(), "hello");
            assert.equal(copied.poolSize, 65536);
            assert.equal(all.prototype.value, Buffer.prototype);
            assert.equal(all.prototype.writable, true);
            assert.equal(all.prototype.configurable, false);
            assert.equal(all.length.value, 3);
            assert.equal(all.name.value, "Buffer");
            assert.equal(Object.hasOwn(Buffer, "missing"), false);
            const seen = [];
            for (const k in Buffer) seen.push(k);
            assert.equal(seen.join(","), keys.join(","));
            const symbols = Object.getOwnPropertySymbols(Buffer);
            assert.equal(symbols[0], Symbol.species);
            assert.equal(Reflect.ownKeys(Buffer).length, names.length + 2);
            assert.equal(all[symbols[1]].value, Buffer.isEncoding);
        });
        """)

    @unittest.skipUnless(NODE, "Node is needed for differential reflection")
    def test_node_reflection(self):
        if self.cli(NODE, "-p", "process.versions.node.split('.')[0]").strip() != "24":
            self.skipTest("the own key lists target Node 24")
        path = self.root / "reflection.mjs"
        path.write_text("""
        import buffer from "node:buffer";
        import path from "node:path";
        class Example { static field = 1; static method() {} }
        function ordinary() {}
        for (const target of [Buffer, Object, Array, Number, String, Boolean, Symbol, BigInt,
            Function, Promise, Date, RegExp, Map, Set, WeakMap, WeakSet, Error, TypeError,
            SyntaxError, RangeError, ReferenceError, ArrayBuffer, DataView, Uint8Array,
            Int8Array, Uint8ClampedArray, Int16Array, Uint16Array, Int32Array, Uint32Array,
            Float32Array, Float64Array, BigInt64Array, BigUint64Array, URL, URLSearchParams,
            Math, JSON, Reflect, Intl, AbortController, AbortSignal, Event, EventTarget,
            Headers, Request, Response, Blob, File, FormData, ReadableStream, WritableStream,
            TransformStream, TextEncoder, TextDecoder, MessagePort, MessageChannel, buffer, path, Example, ordinary, () => 1]) {
            console.log(Object.keys(target).join(","), Object.getOwnPropertyNames(target).join(","));
            console.log(Object.getOwnPropertySymbols(target).map(s => String(s)).join(","));
            console.log(Object.keys(Object.getOwnPropertyDescriptors(target)).join(","));
        }
        for (const key of Object.getOwnPropertyNames(Buffer)) {
            const d = Object.getOwnPropertyDescriptor(Buffer, key);
            console.log(key, d.enumerable, d.writable, d.configurable, typeof d.value);
        }
        """, encoding="utf-8")
        expected = self.cli(NODE, path)
        # In the pinned Node 24 build, Uint8Array codecs require this flag.
        # Check both views and keep every other key identical.
        codecs = self.cli(NODE, "--js-base-64", path)
        self.assertEqual(codecs.count(",fromBase64,fromHex"), 2)
        self.assertEqual(codecs.replace(",fromBase64,fromHex", ""), expected)
        expected = codecs
        # Node 24 predates the keyed combinators in the pinned Test262 suite.
        # Require both own keys in both reflection views, in the same order.
        node_promise = "length,name,prototype,all,allSettled,any,race,resolve,reject,withResolvers,try"
        self.assertEqual(expected.count(node_promise), 2)
        expected = expected.replace(node_promise, node_promise.replace(
            ",any,", ",allKeyed,allSettledKeyed,any,"))
        # Node 24 also predates Math.sumPrecise. Require its own key in
        # both getOwnPropertyNames and getOwnPropertyDescriptors.
        math_tail = "SQRT1_2,SQRT2,f16round"
        self.assertEqual(expected.count(math_tail), 2)
        expected = expected.replace(math_tail, math_tail + ",sumPrecise")
        self.assertEqual(self.cli(ROOT / "bloodjs", path), expected)

    def test_property_keys(self):
        self.suite("""
        test("keys with a string hint", () => {
            const target = {};
            const keys = [new URL("https://example.com"), [1, null, [2,3]], /abc/gi,
                new Error("oops"), new Date(0), new Map(), new Set(), {}, Buffer.from("data"),
                new Uint8Array([5,6]), {toString() { return "custom"; }}];
            keys.forEach((k,i) => Object.defineProperty(target,k,{value:i, enumerable:true}));
            assert.equal(Object.keys(target).join("|"),
                "https://example.com/|1,,2,3|/abc/gi|Error: oops|Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)|[object Map]|[object Set]|[object Object]|data|5,6|custom");
            keys.forEach((k,i) => assert.equal(Object.getOwnPropertyDescriptor(target,k).value,i));
            assert.equal(target[/abc/gi],2);
            assert.equal(target[new Map()],5);
            const sym = Symbol("key");
            const key = { [Symbol.toPrimitive](hint) { assert.equal(hint, "string"); return sym; } };
            Object.defineProperty(target, key, { value: 42 });
            assert.equal(target[sym], 42);
            assert.equal(Object.getOwnPropertyDescriptor(target, {toString() { return sym; }}).value, 42);
            assert.equal(Object.hasOwn({"": 1}, []), true);
            assert.equal(target[new Date(0)], 4);
        });
        """)

    def test_class_and_function_keys(self):
        self.suite("""
        test("class metadata and custom key conversion", () => {
            class C {
                constructor(a, b = 1) {}
                static field = 1;
                static toString() { return "classKey"; }
            }
            function f() {}
            f.toString = () => "functionKey";
            const descriptors = Object.getOwnPropertyDescriptors(C);
            assert.equal(descriptors.name.value, "C");
            assert.equal(descriptors.length.value, 1);
            assert.equal(descriptors.prototype.value, C.prototype);
            assert.equal(descriptors.prototype.configurable, false);
            assert.equal(Object.keys(C).join(","), "field");
            const obj = {};
            Object.defineProperty(obj, C, {value: 1});
            Object.defineProperty(obj, f, {value: 2});
            assert.equal(obj.classKey, 1);
            assert.equal(obj.functionKey, 2);
        });
        """)

    def test_failure_propagates(self):
        self.suite("""
        test("intentional failure", () => assert.equal(Object.keys(Buffer)[0], "intentional"));
        """, passed=0, failed=1)
