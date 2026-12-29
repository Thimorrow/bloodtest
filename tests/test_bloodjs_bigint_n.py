"""Fixed-width BigInt conversions in pure BloodJS and Node."""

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


class BigIntWidth(unittest.TestCase):
    def check(self, body, *, large=False, limit=False, broken=False):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "width.test.mjs"
            path.write_text("""
                import assert from "node:assert/strict";
                import test from "node:test";
                test("fixed-width conversion", () => {
            """ + body + "\n});\n", encoding="utf-8")

            def run(*args):
                return subprocess.run([*args, path], cwd=tmp, capture_output=True,
                                      text=True, timeout=20, env={**os.environ, "PATH": ""})

            if not limit:
                self.assertIsNotNone(NODE)
                node = run(NODE, "--test", "--test-reporter=tap")
                self.assertEqual(node.returncode, int(broken), node)
                self.assertIn(("not ok" if broken else "ok") + " 1 - fixed-width conversion", node.stdout)
                self.assertIn("# skipped 0", node.stdout)
            flags = ["--large"] if large else []
            result = run(BINARY, "--blood", "--json", "--test-ids", *flags)
            failed = int(limit or broken)
            self.assertEqual(result.returncode, failed, result)
            report = json.loads(result.stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual((report["passed"], report["failed"], report["skipped"]),
                             (1 - failed, failed, 0), report)
            self.assertEqual([(case["titles"], case["status"]) for case in report["tests"]],
                             [(["fixed-width conversion"], "failed" if failed else "passed")], report)
            if limit:
                self.assertIn("BloodJS BigInt size limit exceeded", " ".join(report["errors"]))

    def test_webidl_detached_methods_and_failure_repair(self):
        for expected in ("-1n", "1n", "-1n"):
            with self.subTest(expected=expected):
                self.check("""
                    const signed = BigInt.asIntN;
                    const unsigned = BigInt.asUintN;
                    assert.equal(signed.name, "asIntN");
                    assert.equal(unsigned.name, "asUintN");
                    assert.equal(signed.length, 2);
                    assert.equal(unsigned.length, 2);
                    assert.equal(signed(8, 255n), -1n);
                    assert.equal(unsigned(8, -1n), 255n);
                    assert.equal(unsigned(64, -1n), 18446744073709551615n);
                    assert.equal(signed(64, 18446744073709551615n), EXPECTED);
                """.replace("EXPECTED", expected), broken=expected == "1n")

    def test_signed_and_unsigned_boundaries(self):
        cases = []
        for width in (1, 2, 8, 31, 32, 53, 63, 64, 65, 127, 128, 129, 257):
            modulus = 1 << width
            sign = modulus // 2
            for center in (-2 * modulus, -sign, 0, sign, modulus, 3 * modulus):
                for value in (center - 1, center, center + 1):
                    cases.append([width, str(value), str((value + sign) % modulus - sign),
                                  str(value % modulus)])
        self.check("const cases = " + json.dumps(cases) + """;
            for (const [width, value, signed, unsigned] of cases) {
                const x = BigInt(value);
                assert.equal(BigInt.asIntN(width, x), BigInt(signed));
                assert.equal(BigInt.asUintN(width, x), BigInt(unsigned));
            }
        """)

    def test_to_index_then_to_bigint(self):
        self.check(r"""
            for (const wrap of [BigInt.asIntN, BigInt.asUintN]) {
                for (const width of [undefined, null, NaN, -0.5, "invalid", 0]) {
                    assert.equal(wrap(width, -1n), 0n);
                }
                assert.equal(wrap(8.9, " \ufeff0x107 "), 7n);
                assert.equal(wrap("0b1000", true), 1n);
                assert.equal(wrap(8, false), 0n);
                assert.equal(wrap(8, ["0o400"]), 0n);
                assert.equal(wrap(8, Object(9n)), 9n);
                assert.equal(wrap(new Date(8), {valueOf: () => ({}), toString: () => "257"}), 1n);
                const order = [];
                const width = { valueOf() { order.push("width"); return 8; } };
                const value = { [Symbol.toPrimitive](hint) { order.push(hint); return 257n; } };
                assert.equal(wrap.call(null, width, value), 1n);
                assert.equal(order.join(","), "width,number");
                for (const invalid of [-1, -1.5, Infinity, -Infinity, 9007199254740992]) {
                    assert.throws(() => wrap(invalid, value), RangeError);
                }
                assert.equal(order.join(","), "width,number");
                for (const invalid of [8n, Symbol()]) {
                    assert.throws(() => wrap(invalid, 1n), TypeError);
                }
                for (const invalid of [undefined, null, Symbol(), 1, 0.1, NaN, {valueOf: () => 1}]) {
                    assert.throws(() => wrap(0, invalid), TypeError);
                }
                assert.throws(() => wrap(), TypeError);
                assert.throws(() => new wrap(8, 1n), TypeError);
                assert.throws(() => wrap(8), TypeError);
                assert.throws(() => wrap(0, "0x"), SyntaxError);
                assert.throws(() => wrap(8, "-0x1"), SyntaxError);
                assert.throws(() => wrap(8, {valueOf() { throw new RangeError("stop"); }}), RangeError);
            }
        """)

    def test_wide_results_and_vm_limits(self):
        self.check("""
            assert.equal(BigInt.asIntN(Number.MAX_SAFE_INTEGER, -1n), -1n);
            assert.equal(BigInt.asUintN(Number.MAX_SAFE_INTEGER, 42n), 42n);
            const max = BigInt.asUintN(65536, -1n);
            assert.equal(max.toString().length, 19729);
            assert.equal(BigInt.asIntN(65536, max), -1n);
            assert.equal(BigInt.asUintN(64, max), 18446744073709551615n);
        """, large=True)
        for width in ("65537", "Number.MAX_SAFE_INTEGER"):
            with self.subTest(width=width):
                self.check("try { BigInt.asUintN(" + width + ", -1n); } catch (e) {}", limit=True)


if __name__ == "__main__":
    unittest.main()
