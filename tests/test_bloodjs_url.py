"""Differential checks for the standalone Blood engine. Node only supplies the reference."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class URLCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood URL # % ? ü ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.entry = self.root / "nested" / "entry.mjs"
        self.entry.parent.mkdir()

    def cli(self, tool, *args, status=0):
        proc = sp.run([ROOT / tool, *args], cwd=self.root, env={**os.environ, "PATH": ""},
                      capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source):
        """Compare structured results even without JSON support in the interpreter."""
        if not NODE:
            self.skipTest("Node required for the reference")
        self.entry.write_text(source + "\nconsole.log(JSON.stringify(results()));\n")
        expected = self.cli(NODE, self.entry).stdout.strip()
        self.entry.write_text(source + '\nimport {deepStrictEqual as verify} from "node:assert/strict";'
                              + f'\nverify(results(), {expected});\nconsole.log("checked");\n')
        self.assertEqual(self.cli("bloodrun", self.entry).stdout, "checked\n")
        self.cli("bloodpack", self.entry, "-o", "bundle.mjs")
        self.assertEqual(self.cli(NODE, "bundle.mjs").stdout, "checked\n")

    def report(self, mode, passed, failed=0):
        proc = self.cli("bloodtest", mode, "--json", self.entry, status=int(failed > 0))
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], report["skipped"], report["files"]),
                         (passed, failed, 0, 1), report)
        self.assertEqual(report["engine"], "bloodjs" if mode == "--blood" else "hybrid")
        if mode == "--hybrid":
            self.assertEqual(report["bloodjs_files"], [str(self.entry)])
            self.assertNotIn("jsc_files", report)
            self.assertEqual(report["compiled"], 0)
        return report


class PosixPath(URLCase):
    def test_components_and_resolution_match_node(self):
        self.compare(r"""
            import p, {delimiter, sep, posix, join, relative, resolve} from "node:path";
            import * as ns from "node:path/posix";
            import bare from "path";
            import {parse as parseBare} from "path/posix";
            function results() {
                const paths = ["", "/", "//", "///", ".", "./", "..", "/..", "/../", "a/..", "//..",
                    "a/../", ".config", "x/y.", "a/.x.y", "a/...", "//foo", "///bar/",
                    "../a//b/..", "/../x", "../../x/./", "/dir//sub///", "a\\b", "é #/😀.tar.gz"];
                const pairs = [["/", "/"], ["/", "/x"], ["/a", "/"], ["a/", "./a"], ["", "../u"],
                    ["/x/y", "/x/yes"], ["../a", "/path/"], ["a", "b/../c"], ["é/😀.ts", "../_"]];
                return [
                    delimiter, sep, ns.sep, p.posix === p, ns.default === p, posix === p,
                    ns.join === join, bare === p, parseBare === p.parse, typeof p, typeof p.join,
                    p.join(), p.resolve(), p.resolve("a", "b", "/c", "", "d/.."), resolve(1, "/abs"),
                    paths.map(s => [p.normalize(s), p.isAbsolute(s), p.dirname(s), p.basename(s),
                        p.extname(s), p.parse(s), p.format(p.parse(s)), p.toNamespacedPath(s)]),
                    pairs.map(([a, b]) => [join(a, b), resolve(a, b), relative(a, b)]),
                    p.basename("/dir/a.ts/", ".ts"), p.basename("/dir/a.ts", "a.ts"),
                    p.basename("a.ts", "a.ts"), p.basename("a.ts", ".js"), p.basename("///", "/"),
                    p.basename("/dir/a///", "ba"), p.basename("/dir/a/", undefined),
                    p.format({ root: "/", name: "app", ext: "js" }),
                    p.format({ dir: "a", base: "x", name: "ignored", ext: ".ts" }),
                    p.format({ dir: "/", name: "main", ext: ".ts" }), p.format({}),
                ];
            }
        """)

    def test_invalid_operands_throw_but_unsupported_features_still_fail(self):
        self.entry.write_text("""
            import p from "node:path";
            import assert from "node:assert/strict";
            import test from "node:test";
            test("type checks", () => {
                for (const fn of [p.join, p.resolve, p.normalize, p.basename, p.dirname, p.parse,
                                  p.format, p.extname, p.isAbsolute, p.relative]) {
                    assert.throws(() => fn(null));
                }
                assert.throws(() => p.basename("a", 0));
                assert.throws(() => p.join("a", false));
                assert.throws(() => p.relative("a", {}));
                assert.throws(() => p.format([]));
            });
            test("missing method", () => assert.throws(() => p.missing("x")));
        """)
        for mode in ("--blood", "--hybrid"):
            report = self.report(mode, 1, 1)
            self.assertIn("missing method", report["errors"][0])
            self.assertIn("missing", report["errors"][0])



class ModuleURL(URLCase):
    def test_an_object_with_the_parts_of_a_url_names_a_file(self):
        self.compare("""
            import {fileURLToPath, parse} from "node:url";
            import {existsSync, readFileSync} from "node:fs";
            const own = {href: import.meta.url, protocol: "file:", hostname: "", pathname: new URL(import.meta.url).pathname};
            const size = readFileSync(own, "utf8").length;
            function results() {
                const refused = [parse(import.meta.url), {href: import.meta.url}, {}].map(value => {
                    try { return fileURLToPath(value); } catch (error) { return error.code; }
                });
                return [fileURLToPath(own) === fileURLToPath(import.meta.url), size > 0, existsSync(own), refused];
            }
        """)

    def test_resource_paths_belong_to_the_defining_module(self):
        helper = self.entry.parent / "deeper" / "asset.mjs"
        helper.parent.mkdir()
        (self.entry.parent / "a #?% ü.txt").write_text("contents")
        helper.write_text("""
            import {fileURLToPath} from "node:url";
            import {readFileSync} from "node:fs";
            export const own = import.meta.url;
            export const resource = new URL("../a%20%23%3F%25%20ü.txt?mode=1#hash", own);
            export function get() {
                return [import.meta.url, fileURLToPath(resource), readFileSync(resource, "utf8"),
                        readFileSync(resource, {encoding: "utf-8"})];
            }
        """)
        source = """
            import {get, resource, own} from "./deeper/asset.mjs";
            import {dirname, resolve} from "node:path";
            import {fileURLToPath, pathToFileURL, URL as NodeURL} from "node:url";
            const URL = "local binding";
            function results() {
                const filename = fileURLToPath(import.meta.url);
                const path = resolve(dirname(filename), "a #?% ü.txt");
                const link = pathToFileURL(path);
                return [import.meta.url, own, get(), URL, path, resource.href, link.href,
                        resource.pathname, new NodeURL(".", link).href, link.toJSON()];
            }
        """
        self.compare(source)
        # Omit the expected absolute paths injected by compare() when inspecting portability.
        self.entry.write_text(source + "\nconsole.log(JSON.stringify(results()));\n")
        expected = self.cli(NODE, self.entry).stdout
        bundle = self.root / "dist" / "app.mjs"
        bundle.parent.mkdir()
        self.cli("bloodpack", self.entry, "-o", bundle)
        content = bundle.read_text()
        self.assertNotIn(str(self.root), content)
        self.assertNotIn(self.root.name.split()[-1], content)
        # Rebase paths from the emitted file. No source module is needed at runtime.
        helper.unlink()
        self.entry.unlink()
        self.assertEqual(self.cli(NODE, bundle).stdout, expected)
        moved = self.root / "moved"
        moved.mkdir()
        (self.root / "dist").rename(moved / "dist")
        (self.root / "nested").rename(moved / "nested")
        output = self.cli(NODE, moved / "dist" / "app.mjs").stdout
        self.assertEqual(output, expected.replace("/nested/", "/moved/nested/"))

    def test_repair_after_bad_fixture_and_failure_does_not_retry(self):
        data = self.entry.parent / "fixture #%.txt"
        self.entry.write_text("""
            import {fileURLToPath} from "node:url";
            import {readFileSync} from "node:fs";
            import {dirname, join} from "node:path";
            import {test, expect} from "vitest";
            const fixture = new URL("./fixture%20%23%25.txt", import.meta.url);
            test("module-relative", () => {
                expect(fileURLToPath(fixture)).toBe(join(dirname(fileURLToPath(import.meta.url)), "fixture #%.txt"));
            });
            test("contents", () => {
                console.log("read");
                expect(readFileSync(fixture, "utf8")).toBe("hello");
            });
        """)
        for mode in ("--blood", "--hybrid"):
            for text in ("hello", "wrong", "hello"):
                data.write_text(text)
                failed = int(text == "wrong")
                report = self.report(mode, 2 - failed, failed)
                self.assertEqual(report["logs"], [f"{self.entry} > read"])
                if failed:
                    self.assertIn("contents", report["errors"][0])

    def test_posix_file_urls_match_node(self):
        self.compare(r"""
            import url, {pathToFileURL, fileURLToPath} from "node:url";
            import * as other from "url";
            function results() {
                const files = [".", "", "./", "x/y/..", "../here", "dir///", "/tmp/input #?%20",
                    "/é☃/💡.ts", "/:/~[]!@#$%&'()*+,;=<>{}|\\^\t\n", "/dir/./a/../", "/%2F/%2e"];
                const urls = ["file:./x", "file://LOCALHOST/tmp/a?foo#bar", "file:///a//b/%2e/../c/",
                    "file:///C:/", "file:////a////", "file:///a+b/%5C/%252F/%00",
                    "file:///space here/name%3F%23", "file:///é/", "file:///%F0%9F%92%A1"];
                return [other.pathToFileURL === pathToFileURL, url.URL === URL, url.fileURLToPath === fileURLToPath,
                    files.map(p => {
                        const u = pathToFileURL(p);
                        return [u.href, fileURLToPath(u), fileURLToPath(u.href + "?q#f"), u.toString()];
                    }),
                    urls.map(s => [fileURLToPath(s), fileURLToPath(new other.URL(s))])];
            }
        """)

    def test_invalid_urls_are_catchable(self):
        self.compare("""
            import {fileURLToPath, pathToFileURL} from "node:url";
            function report(fn) {
                try { fn(); return "unexpected success"; }
                catch (err) { return [err.name, err.code || ""]; }
            }
            function results() {
                return ["relative", "http://", "https://x:65536/", "http://[xyz]", "file://host/a",
                        "file:///%2F", "file:///x%2f", "file:///%FF", "file:///%", "https://x/", {href:"file:///a"}]
                        .map(s => report(() => fileURLToPath(s)))
                        .concat([report(() => pathToFileURL(1)), report(() => new URL("relative")),
                                 report(() => new URL("https://a/", "invalid-base"))]);
            }
        """)
