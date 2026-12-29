"""Optional property deletion in pure BloodJS and Node."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("BLOODTEST_BIN", ROOT / "bloodtest")).resolve()
NODE = shutil.which("node")


class DeleteOptional(unittest.TestCase):
    def check(self, body):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "delete.test.mjs"
            path.write_text("""
                import test from "node:test";
                import assert from "node:assert/strict";
                test("delete", async () => {
            """ + body + "\n});\n", encoding="utf-8")

            def run(*args):
                return subprocess.run(
                    [*args, path], cwd=tmp, timeout=15, text=True, capture_output=True,
                    env={**os.environ, "PATH": ""},
                )

            if NODE:
                node = run(NODE, "--test")
                self.assertEqual(node.returncode, 0, node)
            result = run(BINARY, "--blood", "--json", "--test-ids")
            self.assertEqual(result.returncode, 0, result)
            report = json.loads(result.stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1, 0, 0))
            self.assertEqual([case["status"] for case in report["tests"]], ["passed"])

    def test_cookie_index(self):
        self.check("""
            const store = {
                idx: {example: {"/": {session: "abc", other: 42}}},
                remove(domain, path, key) { return delete this.idx[domain]?.[path]?.[key]; }
            };
            assert.equal(store.remove("missing", "/", "session"), true);
            assert.equal(store.remove("example", "/missing", "session"), true);
            assert.equal(store.idx.example["/"].session, "abc");
            assert.equal(store.remove("example", "/", "session"), true);
            assert.equal("session" in store.idx.example["/"], false);
            assert.equal(store.idx.example["/"].other, 42);
        """)

    def test_receiver_and_keys_run_once_without_reading_final_property(self):
        self.check("""
            let log = "";
            const leaf = {get x() { throw new Error("read x"); }};
            const key = {toString() { log += "K"; return "x"; }};
            function base(value) { log += "B"; return value; }
            function path() { log += "P"; return "child"; }
            function last() { log += "L"; return key; }
            function remove(value) { return delete base(value)?.[path()]?.[last()]; }
            assert.equal(remove(null), true);
            assert.equal(log, "B");
            assert.equal(remove({}), true);
            assert.equal(log, "BBP");
            assert.equal(remove({get child() { log += "G"; return leaf; }}), true);
            assert.equal(log, "BBPBPGLK");
            assert.equal("x" in leaf, false);
            function fail() { log += "F"; throw new RangeError("bad key"); }
            assert.equal(delete (null)?.[fail()], true);
            assert.throws(() => { delete leaf?.[fail()]; }, RangeError);
            assert.equal(log, "BBPBPGLKF");
        """)

    def test_chain_boundaries(self):
        self.check("""
            let log = "";
            function key() { log += "K"; return {toString() { log += "C"; return "x"; }}; }
            const absent = null;
            assert.equal(delete absent?.child[key()], true);
            assert.equal(log, "");
            assert.throws(() => { delete (absent?.child)[key()]; }, TypeError);
            assert.throws(() => { delete ({})?.child[key()]; }, TypeError);
            assert.equal(log, "KK");
            const obj = {x: 1};
            assert.equal(delete (obj?.x), true);
            assert.equal("x" in obj, false);
        """)

    def test_method_and_proxy(self):
        self.check("""
            let log = "";
            const target = new Proxy({}, {
                get() { throw new Error("unexpected get"); },
                deleteProperty(obj, k) { log += k; return k === "ok"; }
            });
            const obj = {target, getTarget() { log += "M"; return this.target; }};
            assert.equal(delete obj.getTarget?.().ok, true);
            assert.throws(() => { delete target?.denied; }, TypeError);
            assert.equal(log, "Mokdenied");
        """)

    def test_awaited_receiver_and_key(self):
        self.check("""
            let log = "";
            async function key() { log += "K"; return {toString() { log += "C"; return "x"; }}; }
            async function remove(obj) { return delete (await obj)?.child?.[await key()]; }
            assert.equal(await remove(null), true);
            assert.equal(await remove({child: null}), true);
            assert.equal(log, "");
            const obj = {child: {x: 1}};
            assert.equal(await remove(obj), true);
            assert.equal(log, "KC");
            assert.equal("x" in obj.child, false);
        """)


if __name__ == "__main__":
    unittest.main()
