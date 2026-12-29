"""ArrayBuffer and DataView equality checks for BloodJS expect matchers."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("BLOODTEST_BIN", ROOT / "bloodtest")).resolve()
NODE = os.environ.get("NODE_BIN") or shutil.which("node")

VITEST_CASES = """
test("ArrayBuffer equality checks content and length", () => {
    const a = new Uint8Array([1, 2, 3]).buffer;
    const b = new Uint8Array([1, 2, 3]).buffer;
    const diff = new Uint8Array([1, 2, 4]).buffer;
    const shorter = new Uint8Array([1, 2]).buffer;
    const longer = new Uint8Array([1, 2, 3, 0]).buffer;
    const emptyA = new ArrayBuffer(0);
    const emptyB = new ArrayBuffer(0);
    const sliced = new Uint8Array([9, 1, 2, 3, 9]).buffer.slice(1, 4);
    const encA = new TextEncoder().encode("foo=bar").buffer;
    const encB = new TextEncoder().encode("foo=bar").buffer;

    expect(a).toBe(a);
    expect(a).not.toBe(b);
    expect(a).toEqual(b);
    expect(a).toStrictEqual(b);
    expect(a).toEqual(sliced);
    expect(encA).toEqual(encB);
    expect(emptyA).toEqual(emptyB);
    expect(emptyA).toStrictEqual(emptyB);

    expect(a).not.toEqual(diff);
    expect(a).not.toStrictEqual(diff);
    expect(a).not.toEqual(shorter);
    expect(a).not.toStrictEqual(shorter);
    expect(a).not.toEqual(longer);
    expect(emptyA).not.toEqual(new ArrayBuffer(1));
});

test("DataView equality checks visible byte range", () => {
    const dvA = new DataView(new Uint8Array([9, 1, 2, 3, 9]).buffer, 1, 3);
    const dvB = new DataView(new Uint8Array([1, 2, 3]).buffer);
    const dvDiff = new DataView(new Uint8Array([1, 2, 4]).buffer);
    const dvShort = new DataView(new Uint8Array([9, 1, 2, 9]).buffer, 1, 2);
    const dvEmptyA = new DataView(new ArrayBuffer(2), 2, 0);
    const dvEmptyB = new DataView(new ArrayBuffer(0));

    expect(dvA).toBe(dvA);
    expect(dvA).not.toBe(dvB);
    expect(dvA).toEqual(dvB);
    expect(dvA).toStrictEqual(dvB);
    expect(dvEmptyA).toEqual(dvEmptyB);
    expect(dvEmptyA).toStrictEqual(dvEmptyB);

    expect(dvA).not.toEqual(dvDiff);
    expect(dvA).not.toStrictEqual(dvDiff);
    expect(dvA).not.toEqual(dvShort);
    expect(dvA).not.toStrictEqual(dvShort);
});

test("Cross-type comparisons remain distinct", () => {
    const buf = new Uint8Array([1, 2, 3]).buffer;
    const dv = new DataView(buf);
    const u8 = new Uint8Array(buf);

    expect(buf).not.toEqual(dv);
    expect(buf).not.toStrictEqual(dv);
    expect(buf).not.toEqual(u8);
    expect(buf).not.toStrictEqual(u8);
    expect(dv).not.toEqual(u8);
    expect(dv).not.toStrictEqual(u8);
    expect(buf).not.toEqual({});
    expect(dv).not.toEqual({});
    expect(buf).not.toEqual(null);
    expect(buf).not.toEqual(undefined);
});

test("Negative control: differing ArrayBuffer fails toEqual", () => {
    const a = new Uint8Array([1, 2, 3]).buffer;
    const b = new Uint8Array([1, 2, 4]).buffer;
    expect(a).toEqual(b);
});

test("Negative control: shorter ArrayBuffer fails toEqual", () => {
    const a = new Uint8Array([1, 2, 3]).buffer;
    const b = new Uint8Array([1, 2]).buffer;
    expect(a).toEqual(b);
});

test("Negative control: distinct ArrayBuffer fails toBe", () => {
    const a = new Uint8Array([1, 2, 3]).buffer;
    const b = new Uint8Array([1, 2, 3]).buffer;
    expect(a).toBe(b);
});

test("Negative control: equal DataView fails not.toEqual", () => {
    const a = new DataView(new Uint8Array([9, 1, 2, 3, 9]).buffer, 1, 3);
    const b = new DataView(new Uint8Array([1, 2, 3]).buffer);
    expect(a).not.toEqual(b);
});
"""

NODE_ORACLE = """
import assert from "node:assert/strict";

const same = (a, b) => {
    try { assert.deepStrictEqual(a, b); return true; }
    catch { return false; }
};

const bufA = new Uint8Array([1, 2, 3]).buffer;
const bufB = new Uint8Array([1, 2, 3]).buffer;
const bufDiff = new Uint8Array([1, 2, 4]).buffer;
const bufShort = new Uint8Array([1, 2]).buffer;
const bufSlice = new Uint8Array([9, 1, 2, 3, 9]).buffer.slice(1, 4);
const dvA = new DataView(new Uint8Array([9, 1, 2, 3, 9]).buffer, 1, 3);
const dvB = new DataView(new Uint8Array([1, 2, 3]).buffer);
const dvDiff = new DataView(new Uint8Array([1, 2, 4]).buffer);
const dvShort = new DataView(new Uint8Array([9, 1, 2, 9]).buffer, 1, 2);
const u8 = new Uint8Array(bufA);

assert.equal(bufA === bufB, false);
assert.equal(same(bufA, bufB), true);
assert.equal(same(bufA, bufSlice), true);
assert.equal(same(new ArrayBuffer(0), new ArrayBuffer(0)), true);
assert.equal(same(bufA, bufDiff), false);
assert.equal(same(bufA, bufShort), false);
assert.equal(same(dvA, dvB), true);
assert.equal(same(new DataView(new ArrayBuffer(2), 2, 0), new DataView(new ArrayBuffer(0))), true);
assert.equal(same(dvA, dvDiff), false);
assert.equal(same(dvA, dvShort), false);
assert.equal(same(bufA, new DataView(bufA)), false);
assert.equal(same(bufA, u8), false);
assert.equal(same(new DataView(bufA), u8), false);
assert.equal(same(bufA, {}), false);
assert.equal(same(dvA, {}), false);
console.log("node-oracle-ok");
"""


class BufferComparisonTests(unittest.TestCase):
    def test_bloodjs_buffer_and_dataview_matchers(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "buffer.test.js"
            path.write_text(VITEST_CASES, encoding="utf-8")
            proc = subprocess.run(
                [str(BINARY), "--blood", "--json", "--test-ids", str(path)],
                cwd=tmp, capture_output=True, text=True, timeout=30, check=False,
            )
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(report["engine"], "bloodjs")
        self.assertEqual((report["passed"], report["failed"], report["skipped"]), (3, 4, 0))
        by_title = {tuple(t["titles"]): t["status"] for t in report["tests"]}
        self.assertEqual(by_title, {
            ("ArrayBuffer equality checks content and length",): "passed",
            ("DataView equality checks visible byte range",): "passed",
            ("Cross-type comparisons remain distinct",): "passed",
            ("Negative control: differing ArrayBuffer fails toEqual",): "failed",
            ("Negative control: shorter ArrayBuffer fails toEqual",): "failed",
            ("Negative control: distinct ArrayBuffer fails toBe",): "failed",
            ("Negative control: equal DataView fails not.toEqual",): "failed",
        })

    @unittest.skipUnless(NODE, "node is required for oracle cross-check")
    def test_node_oracle_matches(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "oracle.mjs"
            path.write_text(NODE_ORACLE, encoding="utf-8")
            proc = subprocess.run(
                [NODE, str(path)], capture_output=True, text=True, timeout=15, check=True,
            )
        self.assertEqual(proc.stdout.strip(), "node-oracle-ok")


if __name__ == "__main__":
    unittest.main()
