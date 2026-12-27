"""Offline loopback net.Socket.connect async ECONNREFUSED parity tests."""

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


class NetLoopbackRefused(unittest.TestCase):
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
        path = self.root / "loopback.test.mjs"
        path.write_text(PRELUDE + source)
        if reference and NODE:
            tap = self.cli(NODE, "--test", "--test-reporter=tap", path)
            self.assertIn("# pass 1", tap)
        failed = int(failure is not None)
        report = json.loads(self.cli(
            ROOT / "bloodjs", "--test", "--json", path, status=failed,
        ))
        self.assertEqual(
            (report["engine"], report["passed"], report["failed"], report["skipped"]),
            ("bloodjs", 1 - failed, failed, 0),
            report,
        )
        if failure:
            self.assertIn(failure, report["errors"][0])
        else:
            self.assertEqual(report["errors"], [])

    def test_explicit_loopback_matches_node(self):
        self.check("""
            import net from "node:net";
            function runCase(invoke, expectedAddr, expectedPort) {
                return new Promise((resolve, reject) => {
                    const s = new net.Socket();
                    const ret = invoke(s);
                    assert.equal(ret, s);
                    assert.equal(s.connecting, true);
                    assert.equal(s.destroyed, false);
                    assert.equal(s.pending, true);
                    assert.equal(s.readable, true);
                    assert.equal(s.writable, true);
                    assert.equal(s.readyState, "opening");
                    const events = [];
                    s.on("connect", () => events.push(["connect"]));
                    s.on("error", (err) => {
                        events.push(["error", {
                            isError: err instanceof Error,
                            name: err.name,
                            message: err.message,
                            code: err.code,
                            errno: err.errno,
                            syscall: err.syscall,
                            address: err.address,
                            port: err.port,
                            connecting: s.connecting,
                            destroyed: s.destroyed,
                            pending: s.pending,
                            readable: s.readable,
                            writable: s.writable,
                            readyState: s.readyState,
                        }]);
                    });
                    s.on("close", (hadError) => {
                        events.push(["close", {
                            hadError,
                            connecting: s.connecting,
                            destroyed: s.destroyed,
                            pending: s.pending,
                            readable: s.readable,
                            writable: s.writable,
                            readyState: s.readyState,
                        }]);
                        try {
                            assert.equal(events.length, 2);
                            assert.equal(events[0][0], "error");
                            assert.deepStrictEqual(events[0][1], {
                                isError: true,
                                name: "Error",
                                message: `connect ECONNREFUSED ${expectedAddr}:${expectedPort}`,
                                code: "ECONNREFUSED",
                                errno: process.platform === "linux" ? -111 : -61,
                                syscall: "connect",
                                address: expectedAddr,
                                port: expectedPort,
                                connecting: false,
                                destroyed: true,
                                pending: true,
                                readable: false,
                                writable: false,
                                readyState: "closed",
                            });
                            assert.equal(events[1][0], "close");
                            assert.deepStrictEqual(events[1][1], {
                                hadError: true,
                                connecting: false,
                                destroyed: true,
                                pending: true,
                                readable: false,
                                writable: false,
                                readyState: "closed",
                            });
                            resolve();
                        } catch (e) {
                            reject(e);
                        }
                    });
                    assert.equal(events.length, 0);
                });
            }
            test("explicit loopback overloads emit async ECONNREFUSED then close", async () => {
                await runCase(s => s.connect(1, "127.0.0.1"), "127.0.0.1", 1);
                await runCase(s => s.connect({ port: 1, host: "127.0.0.1" }), "127.0.0.1", 1);
                await runCase(s => s.connect({ port: "1", host: "127.0.0.1" }), "127.0.0.1", 1);
                await runCase(s => s.connect(1, "::1"), "::1", 1);
                await runCase(s => s.connect(1, "0.0.0.0"), "0.0.0.0", 1);
                await runCase(s => s.connect(1, "127.0.0.1", () => {}), "127.0.0.1", 1);
                await runCase(s => s.connect(1, "127.0.0.1", undefined), "127.0.0.1", 1);
                await runCase(s => s.connect({ port: 1, host: "127.0.0.1" }, () => {}), "127.0.0.1", 1);
            });
        """)

    def test_default_host_and_localhost_emit_refused(self):
        self.check("""
            import net from "node:net";
            function runDefault(invoke) {
                return new Promise((resolve) => {
                    const s = new net.Socket();
                    assert.equal(invoke(s), s);
                    assert.equal(s.connecting, true);
                    const order = [];
                    s.on("error", (err) => {
                        order.push("error");
                        assert.equal(err.code, "ECONNREFUSED");
                        assert.equal(err.errno, process.platform === "linux" ? -111 : -61);
                        assert.equal(err.syscall, "connect");
                        assert.equal(err.address, "127.0.0.1");
                        assert.equal(err.port, 1);
                        assert.equal(err.message, "connect ECONNREFUSED 127.0.0.1:1");
                        assert.equal(s.connecting, false);
                        assert.equal(s.destroyed, true);
                    });
                    s.on("close", (hadError) => {
                        order.push("close");
                        assert.equal(hadError, true);
                        assert.deepStrictEqual(order, ["error", "close"]);
                        resolve();
                    });
                });
            }
            test("default host and localhost", async () => {
                await runDefault(s => s.connect(1));
                await runDefault(s => s.connect({ port: 1 }));
                await runDefault(s => s.connect(1, "localhost"));
                await runDefault(s => s.connect(1, undefined, () => {}));
                await runDefault(s => s.connect(1, () => {}));
                await runDefault(s => s.connect("1"));
            });
        """, reference=False)

    def test_commonjs_socket_connect(self):
        (self.root / "sock.cjs").write_text("""
            const net = require("node:net");
            exports.open = (port, host) => {
                const s = new net.Socket();
                s.connect(port, host);
                return s;
            };
        """)
        self.check("""
            import lib from "./sock.cjs";
            test("cjs socket loopback refused", async () => {
                await new Promise((resolve) => {
                    const s = lib.open(1, "127.0.0.1");
                    assert.equal(s.connecting, true);
                    let sawError = false;
                    s.on("error", (err) => {
                        sawError = true;
                        assert.equal(err.code, "ECONNREFUSED");
                        assert.equal(err.message, "connect ECONNREFUSED 127.0.0.1:1");
                    });
                    s.on("close", (hadError) => {
                        assert.equal(sawError, true);
                        assert.equal(hadError, true);
                        resolve();
                    });
                });
            });
        """)

    def test_non_loopback_and_invalid_targets_fail_offline(self):
        cases = [
            's.connect(80, "example.com")',
            's.connect(53, "8.8.8.8")',
            's.connect({ port: 443, host: "192.0.2.1" })',
            's.connect("/var/run/app.sock")',
            's.connect({ path: "/tmp/test.sock" })',
            's.connect({ path: "/tmp/test.sock", port: 5432, host: "127.0.0.1" })',
            's.connect()',
            's.connect({ host: "127.0.0.1" })',
            's.connect(70000, "127.0.0.1")',
            's.connect(-1, "127.0.0.1")',
            's.connect(1.5, "127.0.0.1")',
            's.connect(1, 123)',
            's.connect({ port: 1, host: 123 })',
        ]
        for expr in cases:
            with self.subTest(expr=expr):
                self.check("""
                    import net from "node:net";
                    test("offline", () => {
                        const s = new net.Socket();
                        try { %s; } catch (e) {}
                    });
                """ % expr, reference=False, failure="Network sockets are offline in BloodJS")

    def test_synchronous_test_drains_events_and_propagates_failure(self):
        for expected_code, error in (
            ("ECONNRESET", "node.assert.strictEqual failed: ECONNREFUSED, ECONNRESET"),
            ("ECONNREFUSED", None),
        ):
            with self.subTest(expected_code=expected_code):
                self.check("""
                    import net from "node:net";
                    test("sync drain", () => {
                        let sync = true;
                        const s = new net.Socket();
                        s.connect(1, "127.0.0.1");
                        s.on("error", (err) => {
                            assert.equal(sync, false);
                            assert.equal(err.code, "%s");
                        });
                        sync = false;
                    });
                """ % expected_code, reference=False, failure=error)


if __name__ == "__main__":
    unittest.main()
