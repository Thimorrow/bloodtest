"""Offline Node IP adapters. Only numeric literals reach Node's lookup."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
PRELUDE = """
    import { test } from 'node:test';
    import assert from 'node:assert/strict';
"""


class NodeIP(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "HOME": tmp.name, "PATH": ""}

    def cli(self, *args, status=0):
        result = subprocess.run(
            args, cwd=self.root, env=self.env, text=True, capture_output=True,
            timeout=15, check=False,
        )
        self.assertEqual(result.returncode, status, result)
        return result.stdout

    def check(self, source, *, reference=True, failure=None):
        path = self.root / "ip.test.mjs"
        path.write_text(PRELUDE + source)
        if reference and NODE:
            tap = self.cli(NODE, "--test", "--test-reporter=tap", path)
            self.assertIn("# pass 1", tap)
        failed = int(failure is not None)
        report = json.loads(self.cli(
            ROOT / "bloodjs", "--test", "--json", path, status=failed,
        ))
        self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                         ("bloodjs", 1 - failed, failed, 0), report)
        if failure:
            self.assertIn(failure, report["errors"][0])
        else:
            self.assertEqual(report["errors"], [])

    def test_commonjs_lookup_uses_the_same_offline_queue(self):
        (self.root / "lookup.cjs").write_text("""
            const dns = require("dns");
            exports.family = require("node:net").isIP;
            exports.resolve = address => require("dns/promises").lookup(address);
            exports.later = (address, callback) => dns.lookup(address, callback);
        """)
        self.check("""
            import lib from "./lookup.cjs";
            test("literal", async () => {
                assert.equal(lib.family("::1"), 6);
                const out = await lib.resolve("::1");
                assert.deepStrictEqual(out, {address: "::1", family: 6});
            });
        """)
        self.check("""
            import lib from "./lookup.cjs";
            test("deferred failure", () => {
                lib.later("192.0.2.1", (err, address, family) => {
                    if (family === 4) throw Error("callback ran");
                });
            });
        """, reference=False, failure="callback ran")
        self.check("""
            import lib from "./lookup.cjs";
            test("offline", async () => {
                try { await lib.resolve("example.invalid"); } catch (e) {}
            });
        """, reference=False, failure="only supports IP literals")

    def test_strict_ip_literals(self):
        self.check(r"""
            import net, { isIP } from "node:net";
            import * as bare from "net";
            test("strict addresses", () => {
                assert.equal(typeof net, "object");
                assert.equal(net.isIP, isIP);
                const cases = [
                    [4, ["0.0.0.0", "127.0.0.1", "192.0.2.100", "255.255.255.255"]],
                    [6, ["::", "::1", "1::", "1:2:3:4:5:6:7:8", "2001:DB8::a:b",
                         "::ffff:192.0.2.1", "1:2:3:4:5:6:192.0.2.255", "fe80::1%eth0",
                         "::%a-b.2:3", "2001:db8:2:3:4:5:6::", "fe80::AB%3"]],
                    [0, ["", "localhost", "127.1", "1.2.3.4.", "1..2.3", "1.2.3.4:80",
                         "0x7f.0.0.1", "1.02.3.4", "256.0.0.1", "1.2.3.4\n", " 1.2.3.4",
                         "1.2.3.4/24", "1.2.3.4%a", "[::1]", "1:2:3:4:5:6:7", "1:2:3:4:5:6:7:8::",
                         "1::2::3", "1:::2", "1:2:3:4:5:6:7:8:9", "::ffff:001.2.3.4",
                         "1:2:3:4:5:6::1.2.3.4", "::ffff:256.2.3.4", "12345::", "g::",
                         "::%", "::%eth_0", "::%1%2", "::1/128", "::1\0", "::%é"]]
                ];
                for (const row of cases) {
                    for (const ip of row[1]) {
                        assert.equal(isIP(ip), row[0], "isIP " + ip);
                        assert.equal(net.isIPv4(ip), row[0] === 4, "isIPv4 " + ip);
                        assert.equal(bare.isIPv6(ip), row[0] === 6, "isIPv6 " + ip);
                    }
                }
            });
        """)

    def test_net_coercion(self):
        self.check("""
            import { isIP, isIPv6, isIPv4 } from "net";
            import { Buffer } from "node:buffer";
            test("coercions", () => {
                assert.equal(isIP(), 0);
                assert.equal(isIP(123), 0);
                assert.equal(isIPv6(null), false);
                assert.equal(isIP(["::1"]), 6);
                assert.equal(isIPv4(Buffer.from("127.0.0.1")), true);
                let calls = 0;
                const input = {toString() { calls++; return calls === 1 ? "x" : "::"; }};
                assert.equal(isIP(input), 6);
                assert.equal(calls, 2);
                assert.throws(() => isIP(Symbol("ip")));
                assert.throws(() => isIPv6({toString() { throw Error("abrupt"); }}), /abrupt/);
            });
        """)

    def test_callback_overloads_and_queue(self):
        self.check("""
            import dns, { lookup, ADDRCONFIG, ALL, V4MAPPED } from "node:dns";
            import * as bare from "dns";
            test("callback results", async () => {
                assert.equal(typeof dns, "object");
                assert.equal(dns.lookup, bare.lookup);
                const calls = [];
                await new Promise(resolve => {
                    const request = lookup("192.0.2.1", (err, address, family) => {
                        calls.push([err, address, family]);
                    });
                    assert.deepEqual(request, {});
                    dns.lookup("::1", 4, (err, address, family) => {
                        calls.push([err, address, family]);
                    });
                    bare.lookup("fe80::A%en1", {
                        family:"IPv4", hints:ALL | ADDRCONFIG | V4MAPPED,
                        all:true, order:"ipv6first", verbatim:false
                    }, (...args) => {
                        calls.push(args);
                        resolve();
                    });
                    assert.deepEqual(calls, []);
                });
                assert.deepEqual(calls, [
                    [null, "192.0.2.1", 4], [null, "::1", 6],
                    [null, [{address:"fe80::A%en1", family:6}]]
                ]);
            });
        """)

    def test_promise_lookup(self):
        self.check("""
            import dns, { promises } from "dns";
            import resolver, { lookup } from "node:dns/promises";
            import * as bare from "dns/promises";
            test("promise results", async () => {
                assert.equal(typeof resolver, "object");
                assert.equal(resolver, promises);
                assert.equal(dns.promises.lookup, lookup);
                assert.equal(lookup, bare.lookup);
                const first = await lookup("::FFFF:192.0.2.3", 4);
                assert.deepEqual(first, { address:"::FFFF:192.0.2.3", family:6 });
                const all = await dns.promises.lookup("192.0.2.5", {
                    family:6, all:true, hints:dns.ADDRCONFIG, order:"ipv4first"
                });
                assert.deepEqual(all, [{ address:"192.0.2.5", family:4 }]);
                const a = await promises.lookup("::", null);
                const b = await bare.lookup("::", {family:0, verbatim:true, all:false});
                assert.deepEqual(a, { address:"::", family:6 });
                assert.deepEqual(a, b);
                assert.notEqual(a, b);
            });
        """)

    def test_the_default_result_order(self):
        self.check("""
            import dns, { getDefaultResultOrder } from "node:dns";
            import { getDefaultResultOrder as read, setDefaultResultOrder } from "node:dns/promises";
            test("order", () => {
                assert.equal(read, getDefaultResultOrder);
                assert.equal(dns.promises.getDefaultResultOrder(), "verbatim");
                assert.equal(setDefaultResultOrder("ipv4first"), undefined);
                assert.equal(dns.getDefaultResultOrder(), "ipv4first");
                assert.throws(() => dns.setDefaultResultOrder("ipv4"), { code: "ERR_INVALID_ARG_VALUE" });
                assert.equal(read(), "ipv4first");
            });
        """)

    def test_option_getters_and_promise_timing(self):
        self.check("""
            import { promises } from "node:dns";
            test("observable options", async () => {
                const reads = [];
                const options = {
                    get hints() { reads.push("h"); return 0; },
                    get family() { reads.push("f"); return 4; },
                    get all() { reads.push("a"); return true; },
                    get verbatim() { reads.push("v"); return true; },
                    get order() { reads.push("o"); return "verbatim"; },
                    get unused() { throw Error("unused"); }
                };
                const result = promises.lookup("::1", options).then(rows => {
                    reads.push("then");
                    return rows;
                });
                assert.equal(reads.join(""), "hhhfffaaavvvooo");
                const rows = await result;
                assert.deepEqual(rows, [{address:"::1",family:6}]);
                assert.equal(reads.join(""), "hhhfffaaavvvooothen");
            });
        """)

    def test_validation_is_synchronous(self):
        self.check(r"""
            import { lookup, promises } from "node:dns";
            test("validation", () => {
                function error(fn, code) {
                    try { fn(); }
                    catch (err) {
                        assert.equal(err.name, "TypeError");
                        assert.equal(err.code, code);
                        return;
                    }
                    assert.fail("missing error");
                }
                const type = "ERR_INVALID_ARG_TYPE";
                const value = "ERR_INVALID_ARG_VALUE";
                const done = () => assert.fail("unexpected callback");
                error(() => lookup("::1"), type);
                error(() => lookup("::1", {}, false), type);
                error(() => lookup("::1", 5, done), value);
                error(() => lookup("::1", "IPv6", done), type);
                error(() => lookup("::1", {family:"4"}, done), value);
                error(() => lookup("::1", {all:1}, done), type);
                error(() => lookup("::1", {hints:1}, done), value);
                error(() => promises.lookup("::1", {hints:"8"}), type);
                error(() => promises.lookup("::1", {family:"IPv6"}), value);
                error(() => promises.lookup("::1", {verbatim:1}), type);
                error(() => promises.lookup("::1", {order:"wrong"}), value);
                error(() => promises.lookup("::1", false), type);
                error(() => promises.lookup("::1", {family:1}), value);
                error(() => promises.lookup(42), type);
                error(() => lookup("::1\0", done), value);
                assert.throws(() => lookup("::1", {get family() { throw Error("getter"); }}, done), /getter/);
            });
        """)

    def test_unavailable_operations_escape_catch(self):
        for expr, message in [
            ('dns.lookup("example.invalid", () => {})', "only supports IP literals"),
            ('dns.promises.lookup("localhost")', "only supports IP literals"),
            ('dns.promises.lookup("127.00.0.1")', "only supports IP literals"),
            ('dns.lookup("[::1]", () => {})', "only supports IP literals"),
            ('dns.lookup("", () => {})', "only supports IP literals"),
            ('dns.resolve("example.invalid", () => {})', "Unsupported"),
            ('net.connect()', "offline"),
        ]:
            with self.subTest(expr=expr):
                self.check("""
                    import dns from "dns";
                    import net from "net";
                    test("offline", () => { try { %s; } catch (e) {} });
                """ % expr, reference=False, failure=message)

    def test_synchronous_test_drains_callback_and_propagates_failure(self):
        for family, error in ((4, "node.assert.strictEqual failed: 6, 4"), (6, None)):
            with self.subTest(family=family):
                self.check("""
                    import dns from "node:dns";
                    test("deferred check", () => {
                        let sync = true;
                        dns.lookup("::1", (err, ip, family) => {
                            assert.equal(sync, false);
                            assert.equal(family, %d);
                        });
                        sync = false;
                    });
                """ % family, reference=False, failure=error)


if __name__ == "__main__":
    unittest.main()
