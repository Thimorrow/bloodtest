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
