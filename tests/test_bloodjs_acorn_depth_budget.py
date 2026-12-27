"""Regression tests for --large expression/call depth separation and stack safety."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class AcornDepthBudget(unittest.TestCase):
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

    def run_suite(self, source, passed=1, failed=0, skipped=0, large=False, message="",
                  filename="sample.test.js"):
        entry = self.root / filename
        entry.write_text(source)
        opts = ["--large"] if large else []
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, large=large):
                out = self.run_cli(ROOT / binary, mode, "--json", *opts, entry,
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
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, files=len(files)):
                out = self.run_cli(ROOT / binary, mode, "--json", *opts, *files,
                                   status=int(failed > 0))
                report = json.loads(out)
                self.assertEqual(report["files"], len(files), report)
                if passed is not None:
                    self.assertEqual(report["passed"], passed, report)
                self.assertEqual(report["failed"], failed, report)
                if message:
                    self.assertIn(message, " ".join(report["errors"]))

    def test_default_limits_unchanged(self):
        # Non---large mode still counts every AST expression node toward vm.depth (160).
        self.run_suite("""
            function f(n) { return n === 0 ? 0 : (true && f(n - 1)); }
            test("default ternary+binary+call capped", () => { expect(f(70)).toBe(0); });
        """, passed=0, failed=1, large=False, message="recursion limit")

        self.run_suite("""
            test("default inf loop", () => { while (true) {} });
        """, passed=0, failed=1, large=False, message="execution limit")

    def test_large_recursive_descent_patterns_match_node(self):
        # Previously capped at ~67 frames (ternary + binary + call = +3/frame against 208).
        source = """
            function directStmt(n) {
                if (n === 0) return 11;
                const x = directStmt(n - 1);
                return x;
            }
            function directTernary(n) { return n === 0 ? 22 : directTernary(n - 1); }
            function ternaryBinary(n) { return n === 0 ? 33 : (true && ternaryBinary(n - 1)); }
            const parser = {
                parseExpr(n) { return n === 0 ? 44 : (true ? this.parseExpr(n - 1) : 0); },
                parseMember(n) { return n === 0 ? 55 : (this.ok && this.parseMember(n - 1)); },
                ok: true,
            };
            test("directStmt 190", () => expect(directStmt(190)).toBe(11));
            test("directTernary 190", () => expect(directTernary(190)).toBe(22));
            test("ternaryBinary 175", () => expect(ternaryBinary(175)).toBe(33));
            test("method ternary 175", () => expect(parser.parseExpr(175)).toBe(44));
            test("method member+binary 140", () => expect(parser.parseMember(140)).toBe(55));
        """
        if NODE:
            probe = self.root / "node_probe.mjs"
            probe.write_text("""
                function directStmt(n) {
                    if (n === 0) return 11;
                    const x = directStmt(n - 1);
                    return x;
                }
                function directTernary(n) { return n === 0 ? 22 : directTernary(n - 1); }
                function ternaryBinary(n) { return n === 0 ? 33 : (true && ternaryBinary(n - 1)); }
                const parser = {
                    parseExpr(n) { return n === 0 ? 44 : (true ? this.parseExpr(n - 1) : 0); },
                    parseMember(n) { return n === 0 ? 55 : (this.ok && this.parseMember(n - 1)); },
                    ok: true,
                };
                console.log(JSON.stringify([
                    directStmt(190), directTernary(190), ternaryBinary(175),
                    parser.parseExpr(175), parser.parseMember(140),
                ]));
            """)
            self.assertEqual(json.loads(self.run_cli(NODE, probe)), [11, 22, 33, 44, 55])
        self.run_suite(source, passed=5, failed=0, large=True)

    def test_large_recursive_descent_parallel_workers_no_crash(self):
        src = """
            function directTernary(n) { return n === 0 ? 1 : directTernary(n - 1); }
            function ternaryBinary(n) { return n === 0 ? 2 : (true && ternaryBinary(n - 1)); }
            const p = { f(n) { return n === 0 ? 3 : (true ? this.f(n - 1) : 0); } };
            test("par directTernary 190", () => expect(directTernary(190)).toBe(1));
            test("par ternaryBinary 175", () => expect(ternaryBinary(175)).toBe(2));
            test("par method ternary 175", () => expect(p.f(175)).toBe(3));
        """
        self.run_parallel([src] * 4, passed=12, failed=0, large=True)

    def test_large_unbounded_recursion_parallel_fails_cleanly(self):
        cases = [
            ("mutual_bin", """
                function a() { return true && (true ? b() : 0); }
                function b() { return true && (true ? a() : 0); }
                test("mutual bin", () => { a(); });
            """),
            ("mutual_method", """
                const o = { a() { return true && this.b(); }, b() { return true && this.a(); } };
                test("mutual method", () => { o.a(); });
            """),
            ("nested_call", """
                function f() { return f(f()); }
                test("nested call", () => { f(); });
            """),
            ("getter", """
                const o = { get x() { return this.x; } };
                test("getter", () => { o.x; });
            """),
            ("deep_member", """
                const a = { b: { c: { d: true } } };
                function f(n) { return n === 0 ? 0 : (a.b.c.d && f(n - 1)); }
                test("deep member", () => { f(500); });
            """),
        ]
        for label, src in cases:
            with self.subTest(case=label):
                self.run_parallel([src] * 4, passed=0, failed=4, large=True, message="recursion limit")

    def test_large_expression_and_object_array_semantics(self):
        # Exercise outlined expression helpers: member, binary, fields, object/array literals,
        # array/ordinary assign, await, unary, index, and call/construct.
        source = """
            class Box {
                constructor(v) { this.v = v; }
                get value() { return this.v; }
            }
            test("outlined expression helpers", async () => {
                const obj = { a: 1, b: 2, ...{ c: 3 }, ["d"]: 4 };
                const arr = [10, ...[20, 30]];
                let [x, , z] = arr;
                let acc = 0;
                acc += obj.a + obj.b + obj.c + obj.d;
                acc += (true && (false ? 99 : x + z));
                const box = new Box(await Promise.resolve(5));
                expect(acc).toBe(50);
                expect(box.value).toBe(5);
                expect(typeof obj).toBe("object");
                expect(delete obj.d).toBe(true);
                expect("d" in obj).toBe(false);
            });
            test("intentional failure propagates", () => {
                expect(1 + 2).toBe(4);
            });
        """
        if NODE:
            probe = self.root / "expr_probe.mjs"
            probe.write_text("""
                class Box { constructor(v) { this.v = v; } get value() { return this.v; } }
                const obj = { a: 1, b: 2, ...{ c: 3 }, ["d"]: 4 };
                const arr = [10, ...[20, 30]];
                let [x, , z] = arr;
                let acc = obj.a + obj.b + obj.c + obj.d + (true && (false ? 99 : x + z));
                const box = new Box(await Promise.resolve(5));
                const del = delete obj.d;
                console.log(JSON.stringify([acc, box.value, typeof obj, del, "d" in obj]));
            """)
            self.assertEqual(json.loads(self.run_cli(NODE, probe)), [50, 5, "object", True, False])
        self.run_suite(source, passed=1, failed=1, large=True, message="expected 3 toBe 4")


if __name__ == "__main__":
    unittest.main()
