"""Numeric BlockList operations on documentation addresses, without sockets."""

import json
import os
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
    import net, {BlockList} from "node:net";
    import * as bare from "net";
"""


class BlockListTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "block.test.mjs"
        self.env = {**os.environ, "HOME": tmp.name, "PATH": ""}

    def cli(self, *args, status=0):
        result = subprocess.run(args, cwd=self.file.parent, env=self.env, text=True,
                                capture_output=True, timeout=15, check=False)
        self.assertEqual(result.returncode, status, result)
        return result.stdout

    def check(self, source, *, count=1, error=None):
        self.file.write_text(HEADER + source)
        if NODE and error is None:
            tap = self.cli(NODE, "--test", "--test-reporter=tap", self.file)
            self.assertIn(f"# pass {count}", tap)
        failed = int(error is not None)
        report = json.loads(self.cli(BIN, "--test", "--json", self.file, status=failed))
        self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                         ("bloodjs", count - failed, failed, 0), report)
        if error:
            self.assertIn(error, report["errors"][0])
        else:
            self.assertEqual(report["errors"], [])

    def test_constructor_identity_and_exact_addresses(self):
        self.check("""
            test("independent lists", () => {
                const a = new net.BlockList();
                const b = new bare.BlockList();
                assert.equal(typeof BlockList, "function");
                assert.equal(BlockList, bare.BlockList);
                assert.equal(a.constructor, BlockList);
                assert.equal(a instanceof BlockList, true);
                assert.equal({} instanceof BlockList, false);
                assert.equal(BlockList.isBlockList(a), true);
                assert.equal(BlockList.isBlockList({}), false);
                assert.equal(BlockList.isBlockList(), false);
                assert.equal(a.size, 0);
                assert.equal(a.addAddress("192.0.2.13"), undefined);
                a.addAddress("192.0.2.13", undefined);
                a.addAddress("::ffff:c000:20d", "IPv6");
                assert.equal(a.size, 1);
                assert.equal(a.check("192.0.2.13", "IPV4"), true);
                assert.equal(a.check("::ffff:192.0.2.13", "ipv6"), true);
                assert.equal(a.check("::192.0.2.13", "ipv6"), false);
                assert.equal(a.check("::ffff:192.0.2.13"), false);
                assert.equal(a.check("192.0.2.13", "IPv6"), false);
                assert.equal(b.check("192.0.2.13"), false);
                b.addAddress("2001:DB8:0000::0001", "iPv6");
                assert.equal(b["check"]("2001:db8::1", "IPv6"), true);
                assert.equal(b.check("2001:db8::1%3", "ipv6"), true);
                assert.equal(b.check("2001:db8::2", "ipv6"), false);
                const check = b.check;
                assert.throws(() => check("192.0.2.13"), /undefined|receiver/);
                assert.throws(() => BlockList(), /new/);
            });
        """)

    def test_inclusive_numeric_ranges(self):
        self.check("""
            test("crossing octets and words", () => {
                const b = new BlockList();
                assert.equal(b.addRange("192.0.2.9", "192.0.2.100"), undefined);
                b.addRange("198.51.100.40", "198.51.100.40");
                for (const n of [8, 9, 10, 99, 100, 101]) {
                    assert.equal(b.check("192.0.2." + n), n >= 9 && n <= 100);
                }
                assert.equal(b.check("198.51.100.40"), true);
                assert.equal(b.check("::ffff:192.0.2.50", "ipv6"), true);
                b.addRange("::ffff:203.0.113.2", "::ffff:203.0.113.9", "ipv6");
                assert.equal(b.check("203.0.113.4"), true);
                b.addRange("2001:db8:1:7:ffff:ffff:ffff:fffe", "2001:db8:1:8::1", "ipv6");
                for (const suffix of ["7:ffff:ffff:ffff:fffe", "7:ffff:ffff:ffff:ffff", "8::", "8::1"]) {
                    assert.equal(b.check("2001:db8:1:" + suffix, "ipv6"), true);
                }
                assert.equal(b.check("2001:db8:1:7:ffff:ffff:ffff:fffd", "ipv6"), false);
                assert.equal(b.check("2001:db8:1:8::2", "ipv6"), false);
                assert.equal(b.size, 4);
            });
        """)

    def test_subnet_prefixes_and_unaligned_networks(self):
        self.check("""
            test("host bits are ignored", () => {
                const a = new BlockList();
                assert.equal(a.addSubnet("192.0.2.77", 27), undefined);
                assert.equal(a.check("192.0.2.63"), false);
                assert.equal(a.check("192.0.2.64"), true);
                assert.equal(a.check("::ffff:192.0.2.95", "ipv6"), true);
                assert.equal(a.check("192.0.2.96"), false);
                a.addSubnet("198.51.100.45", 32);
                assert.equal(a.check("198.51.100.45"), true);
                assert.equal(a.check("198.51.100.44"), false);
                a.addSubnet("::ffff:203.0.113.33", 120, "ipv6");
                assert.equal(a.check("203.0.113.9"), true);
                for (const prefix of [63,64,65,127,128]) {
                    const v = new BlockList();
                    v.addSubnet("2001:db8:1:2::1", prefix, "IPv6");
                    assert.equal(v.check("2001:db8:1:2::1", "ipv6"), true);
                    assert.equal(v.check("2001:db8:1:2::", "ipv6"), prefix < 128);
                    assert.equal(v.check("2001:db8:1:2::2", "ipv6"), prefix < 127);
                    assert.equal(v.check("2001:db8:1:2:8000::", "ipv6"), prefix <= 64);
                    assert.equal(v.check("2001:db8:1:3::", "ipv6"), prefix < 64);
                }
                const v4 = new BlockList();
                v4.addSubnet("192.0.2.1", -0);
                assert.equal(v4.check("198.51.100.23"), true);
                assert.equal(v4.check("2001:db8::1", "ipv6"), false);
                const v6 = new BlockList();
                v6.addSubnet("2001:db8::1", 0, "ipv6");
                assert.equal(v6.check("2001:db8:ffff::", "ipv6"), true);
                assert.equal(v6.check("203.0.113.9"), true);
            });
        """)

    def test_errors_are_catchable_and_atomic(self):
        self.check("""
            test("validation", () => {
                const b = new BlockList();
                b.addAddress("192.0.2.4");
                function check(fn, code, name = "TypeError") {
                    try { fn(); } catch (e) {
                        assert.equal(e.name, name);
                        assert.equal(e.code, code);
                        return;
                    }
                    assert.fail("expected validation failure");
                }
                const type = "ERR_INVALID_ARG_TYPE";
                const value = "ERR_INVALID_ARG_VALUE";
                const invalid = "ERR_INVALID_ADDRESS";
                check(() => b.addAddress(), type);
                check(() => b.addAddress({}, "ipv4"), type);
                check(() => b.addAddress("192.0.2.15", 4), type);
                check(() => b.addAddress("192.0.2.15", "v4"), value);
                check(() => b.addAddress("2001:db8::1"), invalid, "Error");
                check(() => b.check("192.0.2.1", null), type);
                check(() => b.check(42), type);
                for (const bad of ["192.0.2.04", "192.0.2.256", "192.0.2", "192.0.2.4/24", "192.0.2.4:80"]) {
                    check(() => b.addAddress(bad), invalid, "Error");
                    assert.equal(b.check(bad), false);
                }
                for (const bad of ["2001:db8:::1", "[2001:db8::1]", "2001:db8::1/64"]) {
                    check(() => b.addAddress(bad, "ipv6"), invalid, "Error");
                    assert.equal(b.check(bad, "ipv6"), false);
                }
                check(() => b.addRange("192.0.2.9", "192.0.2.8"), value);
                check(() => b.addRange("192.0.2.8", "2001:db8::1"), invalid, "Error");
                check(() => b.addRange("192.0.2.8", false), type);
                check(() => b.addSubnet("192.0.2.1", "24"), type);
                check(() => b.addSubnet("192.0.2.1"), type);
                for (const n of [-1, 33, 3.5, NaN, Infinity]) {
                    check(() => b.addSubnet("192.0.2.1", n), "ERR_OUT_OF_RANGE", "RangeError");
                }
                check(() => b.addSubnet("2001:db8::1", 129, "ipv6"), "ERR_OUT_OF_RANGE", "RangeError");
                assert.equal(b.size, 1);
                assert.equal(b.check("192.0.2.4"), true);
                assert.equal(b.check("192.0.2.8"), false);
            });
        """)

    def test_shared_state_across_callbacks(self):
        self.check("""
            const list = new BlockList();
            test("insert", () => {
                for (let i = 0; i < 64; i++) list.addAddress("192.0.2." + i);
                list.addSubnet("2001:db8::1", 64, "ipv6");
            });
            test("look up", () => {
                assert.equal(list.size, 65);
                assert.equal(list.check("192.0.2.63"), true);
                assert.equal(list.check("192.0.2.64"), false);
                assert.equal(list.check("2001:db8::ffff", "ipv6"), true);
            });
        """, count=2)

    def test_rule_budget_is_fatal(self):
        self.check("""
            test("rule budget", () => {
                const list = new BlockList();
                try {
                    for (let i = 0; i < 16385; i++) list.addSubnet("192.0.2.1", 24);
                } catch (e) {}
            });
        """, error="BlockList rule limit exceeded")

    def test_negative_and_repair(self):
        for expected, error in (("false", "node.assert.strictEqual failed: true, false"), ("true", None)):
            self.check("""
                test("address is blocked", () => {
                    const b = new BlockList();
                    b.addAddress("203.0.113.7");
                    assert.equal(b.check("203.0.113.7"), %s);
                });
            """ % expected, error=error)


if __name__ == "__main__":
    unittest.main()
