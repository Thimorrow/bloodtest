"""Regression tests for --large single-charge JS call-frame depth accounting."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class TsDeepDepth(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def run_cli(self, binary, *args, status=0, timeout=30):
        proc = subprocess.run([binary, *args], env=self.env, cwd=self.root,
                              timeout=timeout, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def run_bloodjs(self, source, passed=1, failed=0, skipped=0, large=False, message="",
                    filename="sample.test.js"):
        entry = self.root / filename
        entry.write_text(source)
        opts = ["--large"] if large else []
        out = self.run_cli(ROOT / "bloodjs", "--test", "--json", *opts, entry,
                           status=int(failed > 0))
        report = json.loads(out)
        self.assertEqual(report["engine"], "bloodjs")
        self.assertEqual(
            (report["files"], report["passed"], report["failed"], report["skipped"]),
            (1, passed, failed, skipped),
            report,
        )
        if message:
            self.assertIn(message, " ".join(report["errors"]))
        return report

    def run_parallel(self, sources, passed=None, failed=0, large=True, message=""):
        files = []
        for idx, src in enumerate(sources):
            path = self.root / f"par_{idx}.test.js"
            path.write_text(src)
            files.append(path)
        opts = ["--large"] if large else []
        out = self.run_cli(ROOT / "bloodjs", "--test", "--json", *opts, *files,
                           status=int(failed > 0))
        report = json.loads(out)
        self.assertEqual(report["files"], len(files), report)
        if passed is not None:
            self.assertEqual(report["passed"], passed, report)
        self.assertEqual(report["failed"], failed, report)
        if message:
            self.assertIn(message, " ".join(report["errors"]))

    def test_default_non_large_depth_unchanged(self):
        # Default mode still charges nested argument calls toward vm.depth (160).
        self.run_bloodjs("""
            function id(v) { return v; }
            function parse(n) { return n === 0 ? 1 : id(parse(n - 1)); }
            test("default nested args capped", () => { expect(parse(70)).toBe(1); });
        """, passed=0, failed=1, large=False, message="recursion limit")

        self.run_bloodjs("""
            function f(n) { return n === 0 ? 0 : f(n - 1); }
            test("default 190 direct capped", () => { expect(f(190)).toBe(0); });
        """, passed=0, failed=1, large=False, message="recursion limit")

    def test_large_ts_parser_depth_patterns_match_node(self):
        source = """
            function finish(node) { return node; }
            function withFlag(fn) { return fn(); }
            function parseDirect(n) {
                if (n === 0) return 11;
                const v = parseDirect(n - 1);
                return v;
            }
            function parseNestedArgs(n) {
                if (n === 0) return 22;
                return finish(parseNestedArgs(n - 1));
            }
            function parseCallbackWrap(n) {
                if (n === 0) return 33;
                return withFlag(() => parseCallbackWrap(n - 1));
            }
            const parser = {
                parseMethod(n) {
                    if (n === 0) return 44;
                    return finish(this.parseMethod(n - 1));
                },
            };
            function deepToPrimitive(n) {
                const box = {
                    [Symbol.toPrimitive]() {
                        return n === 0 ? 55 : deepToPrimitive(n - 1);
                    },
                };
                return box + 0;
            }
            test("direct 220", () => expect(parseDirect(220)).toBe(11));
            test("nested args 160", () => expect(parseNestedArgs(160)).toBe(22));
            test("callback wrap 70 (210 frames)", () => expect(parseCallbackWrap(70)).toBe(33));
            test("method nested args 160", () => expect(parser.parseMethod(160)).toBe(44));
            test("toPrimitive 60", () => expect(deepToPrimitive(60)).toBe(55));
            test("intentional failure propagates", () => expect(2 + 2).toBe(5));
        """
        if NODE:
            probe = self.root / "node_probe.mjs"
            probe.write_text("""
                function finish(node) { return node; }
                function withFlag(fn) { return fn(); }
                function parseDirect(n) { if (n === 0) return 11; const v = parseDirect(n - 1); return v; }
                function parseNestedArgs(n) { if (n === 0) return 22; return finish(parseNestedArgs(n - 1)); }
                function parseCallbackWrap(n) { if (n === 0) return 33; return withFlag(() => parseCallbackWrap(n - 1)); }
                const parser = { parseMethod(n) { if (n === 0) return 44; return finish(this.parseMethod(n - 1)); } };
                function deepToPrimitive(n) {
                    const box = { [Symbol.toPrimitive]() { return n === 0 ? 55 : deepToPrimitive(n - 1); } };
                    return box + 0;
                }
                console.log(JSON.stringify([
                    parseDirect(220),
                    parseNestedArgs(160),
                    parseCallbackWrap(70),
                    parser.parseMethod(160),
                    deepToPrimitive(60),
                ]));
            """)
            self.assertEqual(json.loads(self.run_cli(NODE, probe)), [11, 22, 33, 44, 55])
        self.run_bloodjs(source, passed=5, failed=1, large=True, message="expected 4 toBe 5")

    def test_large_parallel_workers_deep_depth_no_crash(self):
        src = """
            function finish(node) { return node; }
            function parseDirect(n) {
                if (n === 0) return 1;
                const v = parseDirect(n - 1);
                return v;
            }
            function parseNestedArgs(n) {
                if (n === 0) return 2;
                return finish(parseNestedArgs(n - 1));
            }
            const p = {
                step(n) { return n === 0 ? 3 : finish(this.step(n - 1)); },
            };
            test("direct 220", () => expect(parseDirect(220)).toBe(1));
            test("nested args 160", () => expect(parseNestedArgs(160)).toBe(2));
            test("method nested 160", () => expect(p.step(160)).toBe(3));
        """
        self.run_parallel([src] * 8, passed=24, failed=0, large=True)

    def test_large_unbounded_recursion_parallel_fails_cleanly(self):
        cases = [
            ("direct", "function f() { return f(); } test('t', () => { f(); });", "recursion limit"),
            ("nested_args", "function w(x) { return x; } function f(n) { return n === 0 ? 0 : w(w(f(n - 1))); } test('t', () => { f(500); });", "recursion limit"),
            ("nested_args3", "function w(x) { return x; } function f(n) { return n === 0 ? 0 : w(w(w(f(n - 1)))); } test('t', () => { f(500); });", "recursion limit"),
            ("call", "function f() { return f.call(null); } test('t', () => { f(); });", "Function call recursion limit exceeded"),
            ("reflect", "function f() { return Reflect.apply(f, null, []); } test('t', () => { f(); });", "Reflect.apply recursion limit exceeded"),
            ("bind", "function f() { return f.bind(null)(); } test('t', () => { f(); });", "Function call recursion limit exceeded"),
            ("setter", "const o = { set x(v) { this.x = v; } }; test('t', () => { o.x = 1; });", "recursion limit"),
            ("to_primitive", "const o = { [Symbol.toPrimitive]() { return o + 0; } }; test('t', () => { o + 0; });", "recursion limit"),
            ("proxy_apply", "const p = new Proxy(() => {}, { apply() { return p(); } }); test('t', () => { p(); });", "Proxy recursion limit exceeded"),
            ("class_ctor", "class A { constructor() { new A(); } } test('t', () => { new A(); });", "recursion limit"),
        ]
        for label, src, expected in cases:
            with self.subTest(case=label):
                self.run_parallel([src] * 8, passed=0, failed=8, large=True, message=expected)


if __name__ == "__main__":
    unittest.main()
