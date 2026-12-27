"""Node crypto integer bounds, public bindings and callback delivery."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class CryptoRandomInt(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, text=True, capture_output=True, timeout=20,
            env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected):
        path = self.root / "probe.mjs"
        path.write_text(source)
        actual = self.cli(ROOT / "bloodjs", path).splitlines()
        self.assertEqual(actual, expected)
        if NODE:
            self.assertEqual(actual, self.cli(NODE, path).splitlines())

    def test_bindings_and_ranges(self):
        (self.root / "crypto.cjs").write_text("""
            const a = require("node:crypto");
            const b = require("crypto");
            module.exports = [a.randomInt(1), b.randomInt(-7, -6), b.randomInt];
        """)
        self.compare("""
            import crypto, {randomInt} from "node:crypto";
            import * as ns from "crypto";
            import cjs from "./crypto.cjs";
            console.log(cjs[0], cjs[1], cjs[2] === randomInt);
            console.log(crypto.randomInt(1), ns.randomInt(-1, 0), randomInt(1, undefined));
            function check(min, max) {
                for (let i = 0; i < 32; i++) {
                    const x = randomInt(min, max);
                    if (!Number.isSafeInteger(x) || x < min || x >= max) throw Error("bounds");
                }
            }
            check(-10, 10);
            check(-9007199254740991, -9007199254740990);
            check(9007199254740990, 9007199254740991);
            check(0, 281474976710655);
            check(-140737488355328, 1);
            console.log("ranges ok");
        """, ["0 -7 true", "0 -1 0", "ranges ok"])

    def test_validation(self):
        invalid = ["", "null", "'5'", "true", "NaN", "Infinity", "0.5",
                   "9007199254740992", "-9007199254740992, 0", "1.5, 3",
                   "'1', 3", "0, null", "0, '5'", "1, 2, null", "0, 1, {}",
                   "3, 2, false", "NaN, unexpected"]
        ranges = ["0", "-1", "2, 2", "5, 3", "281474976710656",
                  "-1, 281474976710655", "2, 2, unexpected"]
        self.compare("""
            import {randomInt} from "crypto";
            function unexpected() { throw Error("unexpected callback"); }
            function check(call) {
                try { call(); } catch (e) { console.log(e.name, e.code); return; }
                throw Error("expected synchronous error");
            }
        """ + "\n".join(f"check(() => randomInt({args}));" for args in invalid + ranges),
                     ["TypeError ERR_INVALID_ARG_TYPE"] * len(invalid) +
                     ["RangeError ERR_OUT_OF_RANGE"] * len(ranges))

    def test_named_callbacks(self):
        self.compare("""
            import {randomInt} from "node:crypto";
            const result = randomInt(1, (err, n) => {
                console.log(err == null, n);
                randomInt(-10, 10, (e, x) => {
                    console.log(e == null, Number.isInteger(x), x >= -10 && x < 10);
                });
            });
            console.log(result === undefined);
        """, ["true", "true 0", "true true true"])

    def test_fill_validation(self):
        self.compare("""
            import {randomFill} from "node:crypto";
            const view = new Uint16Array(3);
            function unexpected() { throw Error("unexpected callback"); }
            function check(call) {
                try { call(); } catch (e) { console.log(e.name, e.code); return; }
                throw Error("expected synchronous error");
            }
            check(() => randomFill({}, unexpected));
            check(() => randomFill(view, 1, 1, null));
            check(() => randomFill(view, "1", unexpected));
            check(() => randomFill(view, -1, unexpected));
            check(() => randomFill(view, 2, 2, unexpected));
            check(() => randomFill(view, 4, unexpected));
        """, ["TypeError ERR_INVALID_ARG_TYPE"] * 3 + ["RangeError ERR_OUT_OF_RANGE"] * 3)

    def test_fill_and_hashes(self):
        self.compare("""
            import crypto, {randomFill, getHashes} from "node:crypto";
            const hashes = getHashes();
            console.log(hashes.includes("sha256"), hashes.includes("sha512"));
            const data = new Uint8Array([1, 2, 3, 4, 5, 6]);
            const view = data.subarray(1, 5);
            randomFill(view, 1, 2, (err, result) => {
                console.log(err === null, result === view, data[0], data[1], data[4], data[5]);
                crypto.randomFill(view, 3, (e, v) => {
                    console.log(e === null, v === view, data[5]);
                    randomFill(view, (error, value) => console.log(error === null, value === view));
                });
            });
            randomFill(view, 4, 0, (e, v) => console.log("empty", e === null, v === view));
            console.log("returned");
        """, ["true true", "empty true true", "returned", "true true 1 2 5 6",
              "true true 6", "true true"])

    def test_callback_failure_and_repair(self):
        path = self.root / "random.test.mjs"
        source = """
            import test from "node:test";
            import assert from "node:assert/strict";
            import {randomInt} from "crypto";
            test("callback", () => new Promise(resolve => {
                let returned = false;
                randomInt(-5, -4, (err, n) => {
                    assert.equal(returned, true);
                    assert.equal(err, null);
                    assert.equal(n, EXPECTED, "random integer mismatch");
                    resolve();
                });
                returned = true;
            }));
        """
        for expected, status in [(0, 1), (-5, 0)]:
            path.write_text(source.replace("EXPECTED", str(expected)))
            for binary, flag in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
                with self.subTest(binary=binary, expected=expected):
                    output = self.cli(ROOT / binary, flag, "--json", path.name, status=status)
                    report = json.loads(output)
                    self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                                     ["bloodjs", 1 - status, status, 0], report)
                    if status:
                        self.assertIn("random integer mismatch", output)
