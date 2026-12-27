"""Regression and differential tests for WeakMap/WeakSet arena compaction, crypto bulk updates, and escape tracking."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BINARY = ROOT / "bloodjs"
NODE = shutil.which("node")


def run_bloodjs(cwd: Path, test_file: str, large: bool = False):
    cmd = [str(BINARY), "--test", "--json"]
    if large:
        cmd.append("--large")
    cmd.append(test_file)
    result = subprocess.run(
        cmd,
        cwd=cwd,
        env={"PATH": "", "HOME": str(cwd)},
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    payload = json.loads(result.stdout)
    return result.returncode, payload


def run_node_test(cwd: Path, test_file: str):
    result = subprocess.run(
        [NODE, "--test", "--test-reporter=tap", test_file],
        cwd=cwd,
        env={"PATH": "", "HOME": str(cwd)},
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    return result.returncode, result.stdout, result.stderr


class BloodjsRssCompactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bloodjs-rss-compact-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, rel: str, content: str) -> str:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return rel

    def assert_parity(self, source: str, expected_pass: int, expected_fail: int = 0, large: bool = False):
        rel = self.write("case.test.mjs", 'import { test } from "vitest";\n' + source)
        code, data = run_bloodjs(self.root, rel, large=large)
        self.assertEqual(data["passed"], expected_pass, data)
        self.assertEqual(data["failed"], expected_fail, data)
        self.assertEqual(code, 0 if expected_fail == 0 else 1, data)
        if NODE:
            node_rel = self.write("case.node.test.mjs", 'import { test } from "node:test";\n' + source)
            ncode, nout, nerr = run_node_test(self.root, node_rel)
            self.assertEqual(ncode == 0, expected_fail == 0, nout + nerr)
            self.assertIn(f"# pass {expected_pass}", nout)
            self.assertIn(f"# fail {expected_fail}", nout)
        return data

    def test_weakmap_ephemeral_keys_do_not_exhaust_budget_and_preserve_live_entries(self):
        # Allocate >4096 objects per test and register ephemeral objects in a
        # module-level WeakMap and WeakSet. Strongly held keys and values
        # associated with outer keys must still survive across tests.
        source = """
import assert from "node:assert/strict";

const wm = new WeakMap();
const ws = new WeakSet();
const outerKey = { name: "outer" };
let heldKey = null;

function churn(tag) {
    let last = null;
    for (let i = 0; i < 4500; i++) {
        const obj = { tag, i };
        if (i % 100 === 0) {
            wm.set(obj, { meta: tag + ":" + i });
            ws.add(obj);
            last = obj;
        }
    }
    return last;
}

test("seed outer and held entries", () => {
    wm.set(outerKey, { created: true, list: [1, 2, 3] });
    ws.add(outerKey);
    heldKey = { name: "held" };
    wm.set(heldKey, { answer: 42 });
    ws.add(heldKey);
    const local = churn("seed");
    assert.equal(wm.get(local).meta, "seed:4400");
    assert.equal(ws.has(local), true);
});

for (let t = 0; t < 12; t++) {
    test("ephemeral churn " + t, () => {
        const local = churn("t" + t);
        assert.equal(wm.get(local).meta, "t" + t + ":4400");
        assert.equal(ws.has(local), true);
        assert.deepEqual(wm.get(outerKey), { created: true, list: [1, 2, 3] });
        assert.equal(ws.has(outerKey), true);
        assert.deepEqual(wm.get(heldKey), { answer: 42 });
        assert.equal(ws.has(heldKey), true);
    });
}
"""
        self.assert_parity(source, expected_pass=13, expected_fail=0, large=False)

    def test_outer_key_mapped_to_new_value_survives(self):
        source = """
import assert from "node:assert/strict";

const wm = new WeakMap();
const outerKey = { id: 1 };

test("write new object under existing outer key", () => {
    for (let i = 0; i < 4500; i++) {
        const tmp = { i };
        wm.set(tmp, { i });
    }
    wm.set(outerKey, { nested: { ok: "yes" } });
});

test("read value attached to outer key", () => {
    assert.deepEqual(wm.get(outerKey), { nested: { ok: "yes" } });
});
"""
        self.assert_parity(source, expected_pass=2, expected_fail=0)

    def test_define_property_primitive_and_object_mutations_persist(self):
        source = """
import assert from "node:assert/strict";

const target = {};
class Box {}
const box = new Box();

test("mutate module objects with primitives and objects", () => {
    Object.defineProperty(target, "flag", { value: "optional", enumerable: true, configurable: true, writable: false });
    Object.defineProperty(target, "meta", { value: { count: 7 }, enumerable: true, configurable: true, writable: true });
    Object.defineProperty(box, "label", { value: "ready", enumerable: true, configurable: true, writable: true });
});

test("observe mutations in next test", () => {
    assert.equal(target.flag, "optional");
    assert.deepEqual(target.meta, { count: 7 });
    assert.equal(box.label, "ready");
});
"""
        self.assert_parity(source, expected_pass=2, expected_fail=0)

    def test_crypto_bulk_update_parity(self):
        source = """
import assert from "node:assert/strict";
import crypto from "node:crypto";

test("hash and hmac multi-chunk string and byte-view updates", () => {
    const big = "ab12cd34".repeat(4096) + "\\u00e9\\u2603\\ud83d\\ude00";
    const h1 = crypto.createHash("sha256");
    h1.update("");
    h1.update(big);
    h1.update(Buffer.from(big.slice(0, 1024), "utf8"));
    h1.update(new Uint8Array([0, 127, 128, 255]));
    const d1 = h1.digest("hex");

    const combined = Buffer.concat([
        Buffer.from(big, "utf8"),
        Buffer.from(big.slice(0, 1024), "utf8"),
        Buffer.from([0, 127, 128, 255]),
    ]);
    const d2 = crypto.createHash("sha256").update(combined).digest("hex");
    assert.equal(d1, d2);

    const d3 = crypto.hash("sha256", big, "hex");
    assert.equal(d3, crypto.createHash("sha256").update(big).digest("hex"));

    const m = crypto.createHmac("sha256", "secret-key");
    m.update(big);
    m.update(new Uint8Array([1, 2, 3, 4]));
    assert.equal(m.digest("hex").length, 64);

    assert.equal(d1, "20c11b07b0847d410b990445303d37c73d6cc9e459fb2051822977194b457594");
});
"""
        # Use Node to verify exact digest rather than hardcoding.
        if NODE:
            rel = self.write("digest_check.mjs", source.replace(
                'assert.equal(d1, "20c11b07b0847d410b990445303d37c73d6cc9e459fb2051822977194b457594");',
                'console.log(d1 + "|" + m_hex);',
            ))
            gen = self.write("get_digest.mjs", """
import crypto from "node:crypto";
const big = "ab12cd34".repeat(4096) + "\\u00e9\\u2603\\ud83d\\ude00";
const h1 = crypto.createHash("sha256");
h1.update("");
h1.update(big);
h1.update(Buffer.from(big.slice(0, 1024), "utf8"));
h1.update(new Uint8Array([0, 127, 128, 255]));
const m = crypto.createHmac("sha256", "secret-key");
m.update(big);
m.update(new Uint8Array([1, 2, 3, 4]));
console.log(h1.digest("hex") + "|" + m.digest("hex"));
""")
            res = subprocess.run([NODE, gen], cwd=self.root, text=True, capture_output=True, check=True)
            expected_hash, expected_hmac = res.stdout.strip().split("|")
            source = source.replace(
                'assert.equal(d1, "20c11b07b0847d410b990445303d37c73d6cc9e459fb2051822977194b457594");',
                f'assert.equal(d1, {json.dumps(expected_hash)});',
            ).replace(
                'assert.equal(m.digest("hex").length, 64);',
                f'assert.equal(m.digest("hex"), {json.dumps(expected_hmac)});',
            )
            os.remove(self.root / rel)
            os.remove(self.root / gen)
        self.assert_parity(source, expected_pass=1, expected_fail=0)

    def test_weakmap_with_bound_functions_and_ephemeral_fn_props(self):
        source = """
import assert from "node:assert/strict";

const wm = new WeakMap();
const baseObj = { factor: 3 };
const boundOuter = function (x) { return x * this.factor; }.bind(baseObj);
function outerFn() { return 1; }

test("seed outer function property", () => {
    Object.defineProperty(outerFn, "tag", { value: "keep", enumerable: true });
    assert.equal(boundOuter(7), 21);
});

for (let t = 0; t < 6; t++) {
    test("ephemeral fn metadata and weakmap " + t, () => {
        for (let i = 0; i < 4500; i++) {
            const obj = { t, i };
            if (i % 150 === 0) {
                wm.set(obj, i);
                const fn = () => i;
                Object.defineProperty(fn, "label", { value: "tmp" + i, enumerable: true });
                assert.equal(fn.label, "tmp" + i);
            }
        }
        assert.equal(outerFn.tag, "keep");
        assert.equal(boundOuter(5), 15);
    });
}
"""
        self.assert_parity(source, expected_pass=7, expected_fail=0)

    def test_weakmap_failure_propagates(self):
        source = """
import assert from "node:assert/strict";

const wm = new WeakMap();

test("intentional failure propagates", () => {
    for (let i = 0; i < 4500; i++) {
        if (i % 50 === 0) wm.set({ i }, i);
    }
    assert.equal(1, 2);
});
"""
        self.assert_parity(source, expected_pass=0, expected_fail=1)


if __name__ == "__main__":
    unittest.main()
