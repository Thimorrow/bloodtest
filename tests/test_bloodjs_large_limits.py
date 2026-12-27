"""Regression tests for --large-only recursion, step, and allocation bounds."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class LargeLimits(unittest.TestCase):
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

    def test_default_recursion_limits_unchanged(self):
        self.run_suite("""
            function f(n) { return n === 0 ? 0 : f(n - 1); }
            test("default 200 deep", () => { expect(f(200)).toBe(0); });
        """, passed=0, failed=1, large=False, message="recursion limit")

        self.run_suite("""
            function f(n) { return n === 0 ? 0 : f.call(null, n - 1); }
            test("default call 20 deep", () => { expect(f(20)).toBe(0); });
        """, passed=0, failed=1, large=False, message="Function call recursion limit exceeded")

        self.run_suite("""
            function f(n) { return n === 0 ? 0 : Reflect.apply(f, null, [n - 1]); }
            test("default reflect 20 deep", () => { expect(f(20)).toBe(0); });
        """, passed=0, failed=1, large=False, message="Reflect.apply recursion limit exceeded")

    def test_large_deep_recursion_direct_and_call(self):
        # Verify deeper direct calls (fails at default limit 160), plus 45-deep
        # .call() and Reflect.apply frames succeed cleanly under --large.
        source = """
            function direct(n) { return n === 0 ? 42 : direct(n - 1); }
            function viaCall(n) { return n === 0 ? 7 : viaCall.call(null, n - 1); }
            function viaReflect(n) { return n === 0 ? 9 : Reflect.apply(viaReflect, null, [n - 1]); }
            function mixed(n) {
                if (n === 0) return 11;
                return n <= 10 ? mixed.call(null, n - 1) : mixed(n - 1);
            }
            test("85 direct", () => expect(direct(85)).toBe(42));
            test("95 direct", () => expect(direct(95)).toBe(42));
            test("45 via call", () => expect(viaCall(45)).toBe(7));
            test("45 via Reflect.apply", () => expect(viaReflect(45)).toBe(9));
            test("mixed 70 direct + 10 call", () => expect(mixed(80)).toBe(11));
        """
        if NODE:
            probe = self.root / "node_probe.mjs"
            probe.write_text("""
                function direct(n) { return n === 0 ? 42 : direct(n - 1); }
                function viaCall(n) { return n === 0 ? 7 : viaCall.call(null, n - 1); }
                function viaReflect(n) { return n === 0 ? 9 : Reflect.apply(viaReflect, null, [n - 1]); }
                function mixed(n) {
                    if (n === 0) return 11;
                    return n <= 10 ? mixed.call(null, n - 1) : mixed(n - 1);
                }
                console.log(JSON.stringify([direct(85), direct(95), viaCall(45), viaReflect(45), mixed(80)]));
            """)
            self.assertEqual(json.loads(self.run_cli(NODE, probe)), [42, 42, 7, 9, 11])
        self.run_suite(source, passed=5, failed=0, large=True)

    def test_large_deep_recursion_parallel_workers(self):
        # Multiple files trigger std.tasks.par_map_dynamic worker threads, which
        # can have smaller stacks than the main thread on macOS ARM64.
        files = []
        for idx in range(2):
            path = self.root / f"worker_{idx}.test.js"
            path.write_text("""
                function direct(n) { return n === 0 ? 1 : direct(n - 1); }
                function viaCall(n) { return n === 0 ? 2 : viaCall.call(null, n - 1); }
                test("parallel 95 direct", () => expect(direct(95)).toBe(1));
                test("parallel 45 call", () => expect(viaCall(45)).toBe(2));
            """)
            files.append(path)
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary):
                report = json.loads(
                    self.run_cli(ROOT / binary, mode, "--json", "--large", *files)
                )
                self.assertEqual((report["files"], report["passed"], report["failed"]), (2, 4, 0), report)

    def test_large_infinite_recursion_still_fails_cleanly(self):
        self.run_suite("""
            test("inf direct", () => { function f() { return f(); } f(); });
        """, passed=0, failed=1, large=True, message="recursion limit")

        self.run_suite("""
            test("inf call", () => { function f() { return f.call(null); } f(); });
        """, passed=0, failed=1, large=True, message="Function call recursion limit exceeded")

        self.run_suite("""
            test("inf reflect", () => { function f() { return Reflect.apply(f, null, []); } f(); });
        """, passed=0, failed=1, large=True, message="Reflect.apply recursion limit exceeded")

    def test_default_execution_limit_unchanged(self):
        self.run_suite("""
            test("inf loop", () => { while (true) {} });
        """, passed=0, failed=1, large=False, message="execution limit")

    def test_large_escaped_bytes_replenished_from_bounded_reserve(self):
        # Each test mutates a module-level object (setting vm.escaped = true)
        # and allocates 64 MiB (10 * 64 MiB = 640 MiB > old 512 MiB file cap).
        tests = "\n".join(
            f'test("alloc {i}", () => {{ shared.last = {{ i: {i} }}; const b = new ArrayBuffer(67108864); expect(b.byteLength).toBe(67108864); }});'
            for i in range(10)
        )
        self.run_suite(f"const shared = {{ last: null }};\n{tests}", passed=10, failed=0, large=True)

        # Single-test allocation above 512 MiB still fails immediately.
        self.run_suite("""
            test("single huge", () => { new ArrayBuffer(600000000); });
        """, passed=0, failed=1, large=True, message="allocation limit")

    def test_large_intentional_failure_propagates(self):
        self.run_suite("""
            test("passes", () => expect(1 + 1).toBe(2));
            test("fails", () => expect(1 + 1).toBe(3));
        """, passed=1, failed=1, large=True, message="expected 2 toBe 3")


if __name__ == "__main__":
    unittest.main()
