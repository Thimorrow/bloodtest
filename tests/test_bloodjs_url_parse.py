"""Differential tests for legacy node:url, node:os helpers, and node:process exports vs Node 24."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class LegacyUrlParseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood-url-parse-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def cli(self, tool, *args, status=0):
        env = {**os.environ, "PATH": ""}
        proc = subprocess.run(
            [tool, *args],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, status, f"{tool} {args}\nstdout={proc.stdout}\nstderr={proc.stderr}")
        return proc

    def node_json(self, source):
        if not NODE:
            self.skipTest("Node 24 required for differential comparison")
        entry = self.root / "node_ref.mjs"
        entry.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [NODE, str(entry)],
            cwd=self.root,
            env={**os.environ},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"node failed:\nstdout={proc.stdout}\nstderr={proc.stderr}")
        return json.loads(proc.stdout)

    def blood_compare(self, body_js, expected, name="entry.mjs"):
        entry = self.root / name
        expected_json = json.dumps(expected)
        source = (
            body_js
            + '\nimport { deepStrictEqual as verify } from "node:assert/strict";\n'
            + f'verify(results(), {expected_json});\nconsole.log("OK");\n'
        )
        entry.write_text(source, encoding="utf-8")
        self.assertEqual(self.cli(ROOT / "bloodjs", str(entry)).stdout, "OK\n")

    def test_url_parse_and_format_roundtrip_match_node(self):
        source = r"""
            import url, { parse, format, resolve, Url } from "node:url";
            import * as ns from "node:url";
            import bareUrl from "url";

            function results() {
                const cases = [
                    ["https://user:pass@example.com:8080/a/b?x=1&y=2#frag", false, false],
                    ["https://user:pass@example.com:8080/a/b?x=1&y=2#frag", true, false],
                    ["https://example.com/a/b?x=1&x=2", true, false],
                    ["https://example.com/a/b?x=1&y=2&x=3", false, false],
                    ["https://example.com", false, false],
                    ["https://example.com/", false, false],
                    ["http://[::1]:8080/x?a=1#h", false, false],
                    ["http://[::1]/x", false, false],
                    ["http://[2001:db8::1]:8080/p", false, false],
                    ["http://[FE80::1]:80/x", false, false],
                    ["http://[::1]:8080", false, false],
                    ["ws://example.com:9000/ws?token=abc", false, false],
                    ["ws://example.com", false, false],
                    ["wss://example.com", false, false],
                    ["wss://example.com/ws", false, false],
                    ["ftp://example.com", false, false],
                    ["gopher://example.com", false, false],
                    ["file:///tmp/a%20b/c.txt", false, false],
                    ["file://localhost/tmp/c.txt", false, false],
                    ["file:///C:/foo/bar", false, false],
                    ["file:/foo/bar", false, false],
                    ["custom+scheme://host:123/path?q=1#f", false, false],
                    ["/a/b?x=1#h", false, false],
                    ["/a/b?x=1#h", true, false],
                    ["a/b", false, false],
                    ["?x=1", false, false],
                    ["?x=1", true, false],
                    ["?a=1&b=2&a=3", true, false],
                    ["#frag", false, false],
                    ["//example.com/a?x=1#h", false, false],
                    ["//example.com/a?x=1#h", false, true],
                    ["//user:pass@example.com:8080/a", false, true],
                    ["//user@example.com/a", false, false],
                    ["//user@example.com/a", false, true],
                    ["//example.com", false, true],
                    ["//example.com:8080", false, true],
                    ["///a/b", false, true],
                    ["//", false, true],
                    ["//foo:bar", false, true],
                    ["//foo", false, false],
                    ["///foo", false, false],
                    ["//foo?a=1", false, false],
                    ["//foo#a", false, false],
                    ["mailto:user@host", false, false],
                    ["mailto:user@host", true, false],
                    ["mailto:user@host?subject=hi", false, false],
                    ["data:text/plain,hi", false, false],
                    ["data:text/plain;base64,SGk=#frag", false, false],
                    ["javascript:alert(1)", false, false],
                    ["about:blank", false, false],
                    ["urn:isbn:0451450523", false, false],
                    ["tel:+1-816-555-1212", false, false],
                    ["blob:https://example.com/550e8400", false, false],
                    ["", false, false],
                    ["", true, false],
                    ["   https://EXAMPLE.COM:80/a/../b/./c?q=1#h   ", false, false],
                    ["HTTP://EXAMPLE.COM", false, false],
                    ["http://example.com:80/path", false, false],
                    ["http://example.com:abc/a", false, false],
                    ["http://example.com:/a", false, false],
                    ["http://a@b@example.com/x", false, false],
                    ["http://a%20b@example.com/x", false, false],
                    ["http://example.com/a b?c d=e f#g h", false, false],
                    ["http://example.com/a\\b\\c", false, false],
                    ["http://example.com/a<b\"c>d`e{f}g|h\\i^j", false, false],
                    ["http://example.com/a'b", false, false],
                    ["http://example.com:8080?x=1", false, false],
                    ["http://example.com#frag", false, false],
                    ["http://example.com/?", false, false],
                    ["http://example.com/#", false, false],
                    ["/a/b?", false, false],
                    ["/a/b?", true, false],
                    ["/a/b#", false, false],
                    ["/a/b?#", false, false],
                    ["http:/a/b", false, false],
                    ["http:a/b", false, false],
                    ["foo:bar", false, false],
                    ["foo://bar", false, false],
                    ["foo://bar?a=1", false, false],
                    ["foo://bar#h", false, false],
                ];
                const parsed = cases.map(([s, pq, sdh]) => {
                    const p = parse(s, pq, sdh);
                    return {
                        protocol: p.protocol,
                        slashes: p.slashes,
                        auth: p.auth,
                        host: p.host,
                        port: p.port,
                        hostname: p.hostname,
                        hash: p.hash,
                        search: p.search,
                        query: pq ? { ...p.query } : p.query,
                        queryIsNullProto: pq ? Object.getPrototypeOf(p.query) === null : null,
                        pathname: p.pathname,
                        path: p.path,
                        href: p.href,
                        roundtrip: format(p),
                    };
                });
                const importsOk = [
                    url.parse === parse,
                    url.resolve === resolve,
                    url.format === format,
                    url.Url === Url,
                    ns.parse === parse,
                    ns.resolve === resolve,
                    ns.Url === Url,
                    ns.default === url,
                    bareUrl === url,
                    typeof parse,
                    typeof resolve,
                    typeof Url,
                ];
                return { parsed, importsOk };
            }
        """
        expected = self.node_json(source + "\nconsole.log(JSON.stringify(results()));\n")
        self.blood_compare(source, expected)

    def test_url_resolve_and_format_objects_match_node(self):
        source = r"""
            import { resolve, format } from "node:url";

            function results() {
                const pairs = [
                    ["/one/two/three", "four"],
                    ["http://example.com/", "/one"],
                    ["http://example.com/one", "/two"],
                    ["http://example.com/a/b/c", "../d"],
                    ["http://example.com/a/b/c", "./d"],
                    ["http://example.com/a/b/c", "?q=1"],
                    ["http://example.com/a/b/c?q=1", "#h"],
                    ["http://example.com/a/b/c?q=1", ""],
                    ["http://example.com/a/b/c?q=1", "?r=2"],
                    ["http://example.com/a/b#h", ""],
                    ["http://example.com/a/b/c", "//other.com/x"],
                    ["http://example.com/a/b/c", "https://other.org/y"],
                    ["http://example.com/a/b/", ""],
                    ["http://example.com/a/b", ""],
                    ["http://example.com", "a"],
                    ["http://example.com", "?q=1"],
                    ["http://example.com", "#h"],
                    ["http://user:pass@example.com/a/b", "c"],
                    ["http://user:pass@example.com/a/b", "//other.com/c"],
                    ["http://example.com/a/b", "http:c"],
                    ["http://example.com/a/b", "http:/c"],
                    ["http://example.com/a/b", "http://other.com/c"],
                    ["/a/b/c", "../../d"],
                    ["/a/b/c", "/d"],
                    ["/a/b/c", "?x=1"],
                    ["/a/b/c?x=1", "#h"],
                    ["/a/b/c", "../../../d"],
                    ["a/b/c", "d"],
                    ["a/b/c", "../d"],
                    ["a/b/c", "../../.."],
                    ["a/b/c", "../../../d"],
                    ["mailto:user@host", "other"],
                    ["mailto:user@host", "http://example.com/a"],
                    ["http://example.com/a/b", "mailto:user@host"],
                    ["http://example.com/a/b/c", "../../../.."],
                    ["http://example.com/a/b/c", ".."],
                    ["http://example.com/a/b/", ".."],
                    ["http://example.com/a/b/", "."],
                    ["http://example.com/a/b", "."],
                    ["http://example.com/a/b/", "./"],
                    ["http://example.com/a/b/", "../"],
                    ["http://example.com/a/b/", "../../.."],
                    ["http://example.com/a/b/c", "d/../e/./f"],
                    ["//example.com/a/b", "../c"],
                    ["//example.com/a/b", "//other.com/d"],
                    ["file:///a/b/c", "../d"],
                    ["", "a/b"],
                    ["", "/a/b"],
                    ["", "http://example.com/a"],
                ];
                const resolved = pairs.map(([f, t]) => resolve(f, t));
                const formatted = [
                    format("https://example.com/a?b=1"),
                    format({ protocol: "https", hostname: "example.com", port: 8443, pathname: "/x", query: { a: "1", b: "2" }, hash: "h" }),
                    format({ protocol: "http:", host: "example.com:8080", pathname: "p", search: "x=1" }),
                    format({ protocol: "http:", hostname: "::1", port: "8080", pathname: "/x" }),
                    format({ protocol: "file", slashes: true, pathname: "/tmp/a" }),
                    format({ protocol: "http", hostname: "example.com", pathname: "/a", query: { x: "1", y: ["2", "3"] } }),
                    format({ protocol: "http:", host: "example.com:90", pathname: "/a", search: "?ignored=0", query: { x: "1" } }),
                    format({ protocol: "https:", hostname: "example.com", port: "443", auth: "u:p", pathname: "no/lead", search: "a=1", hash: "top" }),
                    format({ protocol: "mailto:", auth: "user", host: "host" }),
                    format({ host: "example.com", pathname: "/a" }),
                    format({ slashes: true, host: "example.com", pathname: "/a" }),
                    format({ protocol: "javascript:", pathname: "alert(1)" }),
                    format({ pathname: "/only/path", search: "?q=1", hash: "#h" }),
                    format({}),
                    format(new URL("https://example.com/p?q=1#h"), { fragment: false }),
                ];
                return { resolved, formatted };
            }
        """
        expected = self.node_json(source + "\nconsole.log(JSON.stringify(results()));\n")
        self.blood_compare(source, expected)

    def test_commonjs_url_and_url_constructor_call(self):
        entry = self.root / "cjs.cjs"
        entry.write_text(r"""
            const url = require("url");
            const nodeUrl = require("node:url");
            const assert = require("node:assert/strict");
            assert.strictEqual(url, nodeUrl);
            const p = url.parse("https://example.com:8443/path?a=1&a=2#top", true);
            assert.strictEqual(p.protocol, "https:");
            assert.strictEqual(p.host, "example.com:8443");
            assert.strictEqual(p.hostname, "example.com");
            assert.strictEqual(p.port, "8443");
            assert.strictEqual(p.pathname, "/path");
            assert.deepStrictEqual({ ...p.query }, { a: ["1", "2"] });
            assert.strictEqual(Object.getPrototypeOf(p.query), null);
            assert.strictEqual(url.format(p), "https://example.com:8443/path?a=1&a=2#top");
            assert.strictEqual(url.resolve("https://example.com/a/b", "../c"), "https://example.com/c");
            const blank = url.Url();
            assert.deepStrictEqual(Object.keys(blank), [
                "protocol", "slashes", "auth", "host", "port", "hostname",
                "hash", "search", "query", "pathname", "path", "href",
            ]);
            assert.strictEqual(blank.href, null);
            console.log("CJS_OK");
        """, encoding="utf-8")
        self.assertEqual(self.cli(ROOT / "bloodjs", str(entry)).stdout, "CJS_OK\n")

    def test_invalid_inputs_and_bloodtest_runner_with_failure_propagation(self):
        entry = self.root / "url.test.mjs"
        entry.write_text(r"""
            import test from "node:test";
            import assert from "node:assert/strict";
            import { parse, resolve, format } from "node:url";

            test("invalid argument types throw TypeError ERR_INVALID_ARG_TYPE", () => {
                for (const bad of [null, undefined, 123, {}, []]) {
                    assert.throws(() => parse(bad), (err) => {
                        return err instanceof TypeError && err.code === "ERR_INVALID_ARG_TYPE";
                    });
                }
                for (const [f, t] of [[null, "a"], ["a", null], [123, "a"], ["a", 123]]) {
                    assert.throws(() => resolve(f, t), (err) => {
                        return err instanceof TypeError && err.code === "ERR_INVALID_ARG_TYPE";
                    });
                }
                assert.throws(() => format(123), (err) => {
                    return err instanceof TypeError && err.code === "ERR_INVALID_ARG_TYPE";
                });
                assert.throws(() => parse("http://[::1]:abc/x"), (err) => {
                    return err instanceof TypeError && err.code === "ERR_INVALID_URL";
                });
            });

            test("valid parse and resolve", () => {
                const p = parse("https://example.com/a?x=1#h", true);
                assert.strictEqual(p.hostname, "example.com");
                assert.strictEqual(p.query.x, "1");
                assert.strictEqual(resolve("https://example.com/a/b", "../c"), "https://example.com/c");
                assert.strictEqual(format(p), "https://example.com/a?x=1#h");
            });

            test("intentional failure propagates", () => {
                assert.strictEqual(resolve("https://example.com/a", "b"), "https://example.com/WRONG");
            });
        """, encoding="utf-8")
        for tool, args in [(ROOT / "bloodjs", ["--test", "--json", str(entry)]),
                           (ROOT / "bloodtest", ["--blood", "--json", str(entry)])]:
            with self.subTest(tool=tool.name):
                proc = self.cli(tool, *args, status=1)
                report = json.loads(proc.stdout)
                self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2, 1, 0), report)
                self.assertIn("intentional failure propagates", report["errors"][0])

    def test_node_os_helpers_and_process_exports(self):
        source = r"""
            import os, { release, type, platform, arch, endianness, EOL } from "node:os";
            import * as osNs from "node:os";
            import bareOs from "os";
            import * as procNs from "node:process";
            import { argv } from "node:process";
            import assert from "node:assert/strict";

            assert.strictEqual(os.release, release);
            assert.strictEqual(os.type, type);
            assert.strictEqual(os.platform, platform);
            assert.strictEqual(os.arch, arch);
            assert.strictEqual(os.endianness, endianness);
            assert.strictEqual(os.EOL, EOL);
            assert.strictEqual(osNs.default, os);
            assert.strictEqual(osNs.EOL, EOL);
            assert.strictEqual(osNs.release(), release());
            assert.strictEqual(osNs.type(), type());
            assert.strictEqual(osNs.platform(), platform());
            assert.strictEqual(osNs.arch(), arch());
            assert.strictEqual(osNs.endianness(), endianness());
            assert.strictEqual(bareOs, os);

            // Safe even before process.argv is populated on vm.process.
            assert.ok(argv === undefined || Array.isArray(argv));
            assert.ok(procNs.argv === undefined || Array.isArray(procNs.argv));

            console.log(JSON.stringify({
                type: type(),
                platform: platform(),
                arch: arch(),
                endianness: endianness(),
                EOL,
                releaseType: typeof release(),
                releaseNonEmpty: release().length > 0,
            }));
        """
        entry = self.root / "os_proc.mjs"
        entry.write_text(source, encoding="utf-8")
        blood_out = json.loads(self.cli(ROOT / "bloodjs", str(entry)).stdout)
        if NODE:
            node_out = self.node_json(source)
            self.assertEqual(blood_out, node_out)
        else:
            self.assertIn(blood_out["type"], ("Darwin", "Linux", "Windows_NT"))
            self.assertEqual(blood_out["endianness"], "LE")
            self.assertTrue(blood_out["releaseNonEmpty"])

        ns_test = self.root / "ns_exports.test.mjs"
        ns_test.write_text(r"""
            import test from "node:test";
            import assert from "node:assert/strict";

            test("dynamic namespace exports include os, process, and legacy url", async () => {
                const dynOs = await import("node:os");
                const dynProc = await import("node:process");
                const dynUrl = await import("node:url");
                for (const key of ["EOL", "arch", "availableParallelism", "endianness", "homedir", "platform", "release", "tmpdir", "type"]) {
                    assert.ok(Object.keys(dynOs).includes(key), `missing os export ${key}`);
                }
                for (const key of ["argv", "execArgv", "pid", "ppid", "platform", "arch", "env", "version", "versions"]) {
                    assert.ok(Object.keys(dynProc).includes(key), `missing process export ${key}`);
                }
                for (const key of ["URL", "URLSearchParams", "Url", "format", "parse", "resolve"]) {
                    assert.ok(Object.keys(dynUrl).includes(key), `missing url export ${key}`);
                }
            });
        """, encoding="utf-8")
        for tool, args in [(ROOT / "bloodjs", ["--test", "--json", str(ns_test)]),
                           (ROOT / "bloodtest", ["--blood", "--json", str(ns_test)])]:
            with self.subTest(tool=tool.name):
                report = json.loads(self.cli(tool, *args).stdout)
                self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1, 0, 0), report)

    def test_node_os_commonjs(self):
        entry = self.root / "os.cjs"
        entry.write_text(r"""
            const os = require("os");
            const nodeOs = require("node:os");
            const assert = require("node:assert/strict");
            assert.strictEqual(os, nodeOs);
            assert.strictEqual(typeof os.release(), "string");
            assert.ok(os.release().length > 0);
            assert.ok(["Darwin", "Linux", "Windows_NT"].includes(os.type()));
            assert.ok(["darwin", "linux", "win32"].includes(os.platform()));
            assert.ok(["arm64", "x64"].includes(os.arch()));
            assert.strictEqual(os.endianness(), "LE");
            assert.strictEqual(os.EOL, os.platform() === "win32" ? "\r\n" : "\n");
            console.log("OS_CJS_OK");
        """, encoding="utf-8")
        self.assertEqual(self.cli(ROOT / "bloodjs", str(entry)).stdout, "OS_CJS_OK\n")


if __name__ == "__main__":
    unittest.main()
