"""Differential tests for node:path matchesGlob and node:http/node:https offline request exports."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"
RUN = ROOT / "bloodrun"
NODE = shutil.which("node")


class PathGlobAndHttpRequest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=15,
            env={"PATH": "", "HOME": str(self.root)},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, filename, source):
        self.write(filename, source)
        expected = None
        tools = ([NODE] if NODE else []) + [CLI, RUN]
        outputs = {}
        for tool in tools:
            proc = self.cli(tool, filename)
            outputs[str(tool)] = proc.stdout
            if expected is None:
                expected = proc.stdout
            else:
                self.assertEqual(proc.stdout, expected, f"Mismatch on {tool}:\n{proc.stdout}\nvs\n{expected}")

    def test_matches_glob_exports_and_posix(self):
        self.compare("exports.mjs", r"""
import path, { matchesGlob } from "node:path";
import * as pathNs from "node:path";
import pathPosix, { matchesGlob as posixMatchesGlob } from "node:path/posix";
import * as posixNs from "node:path/posix";
import { createRequire } from "node:module";

const req = createRequire(import.meta.url);
const cjsPath = req("path");
const cjsPosix = req("path/posix");

console.log(
    typeof matchesGlob === "function",
    typeof path.matchesGlob === "function",
    typeof path.posix.matchesGlob === "function",
    typeof pathNs.matchesGlob === "function",
    typeof posixMatchesGlob === "function",
    typeof pathPosix.matchesGlob === "function",
    typeof posixNs.matchesGlob === "function",
    typeof cjsPath.matchesGlob === "function",
    typeof cjsPosix.matchesGlob === "function",
    path.matchesGlob("a/b/c.ts", "a/**/*.ts"),
    path.posix.matchesGlob("a/b/c.ts", "a/**/*.ts"),
    posixMatchesGlob("a/b/c.ts", "a/**/*.ts"),
    cjsPath.matchesGlob("a/b/c.ts", "a/**/*.ts"),
    cjsPosix.matchesGlob("a/b/c.ts", "a/**/*.ts"),
);
""")

    def test_matches_glob_differential_patterns(self):
        cases = [
            ("", ""),
            ("", "*"),
            ("", "**"),
            ("a", ""),
            ("a", "*"),
            ("a/b", "*"),
            ("a/b", "*/*"),
            ("a/b", "**"),
            ("a/b/c.ts", "a/**/*.ts"),
            ("a/c.ts", "a/**/*.ts"),
            ("c.ts", "**/*.ts"),
            ("a/b/c.ts", "**/*.ts"),
            ("a/b/c.ts", "a/**"),
            ("a", "a/**"),
            ("a/", "a/**"),
            ("a/b", "a/**"),
            ("a/b", "a/b/**"),
            ("a/b/", "a/b/**"),
            ("a/b/c", "a/b/**"),
            (".hidden", "*"),
            (".hidden", ".*"),
            ("dir/.hidden", "dir/*"),
            ("dir/.hidden", "dir/.*"),
            ("dir/.hidden", "**/*"),
            ("dir/.hidden", "**/.*"),
            (".dir/file", "**/*"),
            (".dir/file", "**/file"),
            (".dir/file", ".dir/*"),
            ("a/.b/c", "a/**/c"),
            ("a/.b/c", "a/**/.b/c"),
            ("a/x/.b/c", "a/**/.b/c"),
            ("a/.b/c", "a/*/c"),
            ("a/b/c", "a/*/c"),
            ("a/b/c", "a/?/c"),
            ("a/bc/c", "a/?/c"),
            ("a/.hidden", "a/?hidden"),
            ("a/b", "a/."),
            ("a/./b", "a/b"),
            ("a//b", "a/b"),
            ("a/b/", "a/b"),
            ("a/b", "a/b/"),
            ("a/b/", "a/b/"),
            ("./a/b", "a/b"),
            ("./a/b", "./a/b"),
            ("a/b/.", "a/b"),
            ("a/b/.", "a/b/."),
            ("a/x/../b", "a/b"),
            ("a/b/..", "a"),
            ("../a", "../*"),
            (".", "."),
            (".", "*"),
            (".", ".*"),
            ("..", ".."),
            ("..", "*"),
            ("..", ".*"),
            ("/a/b", "/a/*"),
            ("/a/b", "a/*"),
            ("a/b", "/a/*"),
            ("/a", "**/a"),
            ("a", "**/a"),
            ("/a", "/**/a"),
            ("a", "/**/a"),
            ("/", "/"),
            ("//", "/"),
            ("/", "/**"),
            ("/a", "/**"),
            ("/.a", "/**"),
            ("/", "/*"),
            ("/", "**/"),
            ("foo/a.ts", "{foo,bar}/*.ts"),
            ("bar/b.ts", "{foo,bar}/*.ts"),
            ("baz/b.ts", "{foo,bar}/*.ts"),
            ("a/b", "{a,a/b}/c"),
            ("a/b/c", "{a,a/b}/c"),
            ("foo", "foo{,.bak}"),
            ("foo.bak", "foo{,.bak}"),
            ("a/b/c", "{a/{b,d},e}/c"),
            ("a/d/c", "{a/{b,d},e}/c"),
            ("e/c", "{a/{b,d},e}/c"),
            ("{a}", "{a}"),
            ("a", "{a}"),
            ("a.js", "[a-z].js"),
            ("a1.js", "[a-z]?.js"),
            ("A1.js", "[a-z]?.js"),
            ("0.js", "[a-z].js"),
            ("a", "[A-Z]"),
            ("A", "[a]"),
            ("a.js", "[!a].js"),
            ("b.js", "[!a].js"),
            ("a.js", "[^a].js"),
            ("b.js", "[^a].js"),
            ("-.js", "[-a].js"),
            ("].js", "[]a].js"),
            ("a/.x", "a/[.]x"),
            ("a/.x", "a/[!.]x"),
            ("a/x", "a/[!.]x"),
            ("a*b", "a[*]b"),
            ("a?b", "a[?]b"),
            ("a[b", "a[[]b"),
            ("a{b", "a[{]b"),
            ("a/b", "a\\b"),
            ("a/xb", "a\\*b"),
            ("a*b", "a\\*b"),
            ("a\\b", "a\\b"),
            ("a/b", "a\\/*"),
            ("a", "a\\"),
            ("a/", "a\\"),
            ("foo/bar.js", "foo/**.js"),
            ("foo/a/bar.js", "foo/**.js"),
            ("foo/bar.js", "foo/***.js"),
            ("foo/a/bar.js", "foo/***.js"),
            ("a/b/c.js", "a/**/**.js"),
            ("a/b", "a/**/"),
            ("a/b/", "a/**/"),
            ("a/b", "a/**/b"),
            ("a/b/c/b", "a/**/b"),
            ("a/b/c", "a/**/b"),
            ("a/b", "a**b"),
            ("ab", "a**b"),
            ("a", "!(b)"),
            ("b", "!(b)"),
            ("a/.b", "a/!(c)"),
            ("ab", "?(a)b"),
            ("b", "?(a)b"),
            ("aab", "+(a)b"),
            ("b", "+(a)b"),
            ("b", "*(a)b"),
            ("aab", "*(a)b"),
            ("a", "@(a|b)"),
            ("b", "@(a|b)"),
            ("c", "@(a|b)"),
            ("é", "?"),
            ("😀", "?"),
            ("a😀b", "a?b"),
            ("a[b", "a[b"),
            ("a{b", "a{b"),
            ("foo.js", "*.js"),
            (".js", "*.js"),
            (".js", ".*.js"),
            ("a/b.js", "*.js"),
        ]
        source = f"""
import path from "node:path";
const cases = {json.dumps(cases)};
for (let i = 0; i < cases.length; i++) {{
    const [p, pat] = cases[i];
    console.log(i, JSON.stringify(p), JSON.stringify(pat), path.posix.matchesGlob(p, pat));
}}
"""
        self.compare("patterns.mjs", source)

    def test_matches_glob_errors_and_adversarial(self):
        self.compare("errors.mjs", r"""
import path from "node:path";
for (const [p, pat] of [[123, "*"], ["a", 123], [null, "*"], ["a", null], [undefined, "*"], ["a", undefined]]) {
    try {
        path.matchesGlob(p, pat);
        console.log("NO_ERR");
    } catch (e) {
        console.log(e.name, e.code);
    }
}
""")
        # Verify BloodJS DP avoids exponential backtracking (Node's regexp times out on this pattern).
        self.write("adversarial.mjs", r"""
import path from "node:path";
const longA = "a".repeat(80) + "b";
const evilPat = "a*".repeat(25) + "c";
console.log("evil", path.matchesGlob(longA, evilPat));
const evilStar = "a".repeat(120);
console.log("star", path.matchesGlob(evilStar, "*a*a*a*a*a*a*a*a*a*a*b"));
console.log("evil_match", path.matchesGlob("a".repeat(80) + "c", evilPat));
""")
        for tool in (CLI, RUN):
            proc = self.cli(tool, "adversarial.mjs")
            self.assertEqual(proc.stdout, "evil false\nstar false\nevil_match true\n", proc)

    def test_http_and_https_exports_parity(self):
        self.compare("http_exports.mjs", r"""
import http, { request, get, ClientRequest, METHODS, validateHeaderName, validateHeaderValue, OutgoingMessage } from "node:http";
import * as httpNs from "node:http";
import https, { request as sreq, get as sget } from "node:https";
import * as httpsNs from "node:https";
import { createRequire } from "node:module";

const req = createRequire(import.meta.url);
const cjsHttp = req("http");
const cjsHttps = req("https");

console.log(
    typeof request === "function",
    typeof get === "function",
    typeof ClientRequest === "function",
    Array.isArray(METHODS),
    typeof validateHeaderName === "function",
    typeof validateHeaderValue === "function",
    http.request === request,
    http.get === get,
    http.ClientRequest === ClientRequest,
    http.METHODS === METHODS,
    http.validateHeaderName === validateHeaderName,
    http.validateHeaderValue === validateHeaderValue,
    httpNs.request === request,
    httpNs.ClientRequest === ClientRequest,
    httpNs.METHODS === METHODS,
    cjsHttp.request === request,
    cjsHttp.ClientRequest === ClientRequest,
    cjsHttp.METHODS === METHODS,
    typeof sreq === "function",
    typeof sget === "function",
    https.request === sreq,
    https.get === sget,
    httpsNs.request === sreq,
    httpsNs.get === sget,
    cjsHttps.request === sreq,
    cjsHttps.get === sget,
);
console.log("METHODS", JSON.stringify(METHODS));
console.log("CR", ClientRequest.name, ClientRequest.length, Object.getPrototypeOf(ClientRequest) === OutgoingMessage);
try { ClientRequest(); console.log("NO_ERR"); } catch (e) { console.log("call", e.name); }
""")

    def test_http_header_validation_parity(self):
        self.compare("validate_headers.mjs", r"""
import { validateHeaderName, validateHeaderValue } from "node:http";

console.log("ok_name", validateHeaderName("X-Custom-1!#$%&'*+-.^_`|~"));
for (const bad of ["", "bad name", "a:b", "a\nb", 123, null, undefined]) {
    try {
        validateHeaderName(bad);
        console.log("NO_ERR", bad);
    } catch (e) {
        console.log("name_err", e.name, e.code);
    }
}
try {
    validateHeaderName("bad name", "Custom header");
} catch (e) {
    console.log("label_err", e.name, e.code, e.message);
}

console.log("ok_val_str", validateHeaderValue("x", "hello\tworld"));
console.log("ok_val_empty", validateHeaderValue("x", ""));
console.log("ok_val_latin1", validateHeaderValue("x", "\u00ff"));
console.log("ok_val_num", validateHeaderValue("x", 123));
console.log("ok_val_null", validateHeaderValue("x", null));
console.log("ok_val_arr", validateHeaderValue("x", ["a", "b"]));
console.log("ok_val_arr_undef", validateHeaderValue("x", ["a", undefined]));
console.log("ok_val_obj", validateHeaderValue("x", { toString() { return "ok"; } }));
console.log("ok_bad_name", validateHeaderValue("bad name", "ok"));
for (const bad of [undefined, "a\nb", "a\rb", "a\x7fb", "\u0100", ["ok", "\n"], { toString() { return "x\ry"; } }, Symbol("s")]) {
    try {
        validateHeaderValue("x-test", bad);
        console.log("NO_ERR");
    } catch (e) {
        console.log("val_err", e.name, e.code);
    }
}
""")

    def test_http_and_https_requests_fail_offline(self):
        cases = [
            ('import { request } from "node:http"; request("http://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import { get } from "node:http"; get("http://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import http from "node:http"; http.request("http://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import http from "node:http"; http.get("http://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import { ClientRequest } from "node:http"; new ClientRequest("http://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import http from "node:http"; new http.ClientRequest("http://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import { request } from "node:https"; request("https://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import { get } from "node:https"; get("https://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import https from "node:https"; https.request("https://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import https from "node:https"; https.get("https://example.invalid");', "Network sockets are offline in BloodJS"),
            ('import { request } from "node:http"; try { request("http://example.invalid"); console.log("CAUGHT"); } catch { console.log("CAUGHT"); }', "Network sockets are offline in BloodJS"),
        ]
        for idx, (src, msg) in enumerate(cases):
            with self.subTest(idx=idx, src=src):
                name = f"offline_{idx}.mjs"
                self.write(name, src)
                for tool in (CLI, RUN):
                    proc = self.cli(tool, name, status=1)
                    self.assertIn(msg, proc.stderr)
                    self.assertEqual(proc.stdout, "")
