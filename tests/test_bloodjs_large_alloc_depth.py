"""Differential tests for normalized vm.depth_limit checks under --large vs default."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


class LargeAllocDepth(unittest.TestCase):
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
        out = self.run_cli(BLOODJS, "--test", "--json", *opts, entry, status=int(failed > 0))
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

    def run_node_json(self, source):
        if not NODE:
            return None
        probe = self.root / "node_probe.mjs"
        probe.write_text(source)
        return json.loads(self.run_cli(NODE, probe))

    def test_default_depth_limits_stay_capped(self):
        # Migrating hardcoded vm.depth >= 128/158/160 to vm.depth_limit(...)
        # must preserve exact non---large recursion bounds.
        cases = [
            ("mock", """
                import { vi } from "vitest";
                test("default mock capped", () => {
                    const fn = vi.fn((n) => (n === 0 ? 0 : fn(n - 1)));
                    expect(fn(85)).toBe(0);
                });
            """),
            ("structuredClone", """
                test("default structuredClone capped", () => {
                    let cur = { leaf: 1 };
                    for (let i = 0; i < 185; i++) cur = { next: cur };
                    structuredClone(cur);
                });
            """),
            ("querystring", """
                import qs from "node:querystring";
                test("default querystring capped", () => {
                    let depth = 0;
                    const enc = (s) => (++depth < 80 ? qs.stringify({ a: "1" }, "&", "=", { encodeURIComponent: enc }) : s);
                    qs.stringify({ k: "v" }, "&", "=", { encodeURIComponent: enc });
                });
            """),
            ("String.raw", """
                test("default String.raw capped", () => {
                    let depth = 0;
                    const v = () => ({ toString() { return ++depth < 45 ? String.raw({ raw: ["", ""] }, v()) : "x"; } });
                    String.raw({ raw: ["", ""] }, v());
                });
            """),
            ("diagnostics_channel", """
                import dc from "node:diagnostics_channel";
                test("default diagnostics_channel capped", () => {
                    const ch = dc.channel("default-dc");
                    ch.subscribe((m) => { if (m.n > 0) ch.publish({ n: m.n - 1 }); });
                    ch.publish({ n: 60 });
                });
            """),
        ]
        for label, src in cases:
            with self.subTest(case=label):
                self.run_suite(src, passed=0, failed=1, large=False, message="recursion limit")

    def test_large_migrated_depth_paths_exceed_old_cap_and_match_node(self):
        # Each depth sits strictly above its default cap and below its --large cap.
        expected = self.run_node_json("""
            import qs from "node:querystring";
            import dc from "node:diagnostics_channel";

            let nested = { ok: 42 };
            for (let i = 0; i < 185; i++) nested = { n: nested };
            let cur = structuredClone(nested);
            for (let i = 0; i < 185; i++) cur = cur.n;

            let qCount = 0;
            const qEncode = (s) => {
                qCount++;
                if (qCount < 80) return qs.stringify({ a: "1" }, "&", "=", { encodeURIComponent: qEncode });
                return s;
            };
            const qOut = qs.stringify({ k: "v" }, "&", "=", { encodeURIComponent: qEncode });

            let rawCount = 0;
            const rawVal = () => ({
                toString() {
                    rawCount++;
                    return rawCount < 45 ? String.raw({ raw: ["", ""] }, rawVal()) : "end";
                },
            });
            const rawOut = String.raw({ raw: ["[", "]"] }, rawVal());

            let chCount = 0;
            const ch = dc.channel("depth-test");
            ch.subscribe((msg) => {
                chCount++;
                if (msg.n > 0) ch.publish({ n: msg.n - 1 });
            });
            ch.publish({ n: 60 });

            console.log(JSON.stringify([cur.ok, typeof qOut, qCount, rawOut, chCount]));
        """)

        source = """
            import qs from "node:querystring";
            import dc from "node:diagnostics_channel";
            import { vi } from "vitest";

            test("structuredClone 185 deep", () => {
                let nested = { ok: 42 };
                for (let i = 0; i < 185; i++) nested = { n: nested };
                let cur = structuredClone(nested);
                for (let i = 0; i < 185; i++) cur = cur.n;
                expect(cur.ok).toBe(42);
            });

            test("querystring reentrant 80 deep", () => {
                let qCount = 0;
                const qEncode = (s) => {
                    qCount++;
                    if (qCount < 80) return qs.stringify({ a: "1" }, "&", "=", { encodeURIComponent: qEncode });
                    return s;
                };
                const qOut = qs.stringify({ k: "v" }, "&", "=", { encodeURIComponent: qEncode });
                expect(typeof qOut).toBe("string");
                expect(qCount).toBe(160);
            });

            test("String.raw reentrant 45 deep", () => {
                let rawCount = 0;
                const rawVal = () => ({
                    toString() {
                        rawCount++;
                        return rawCount < 45 ? String.raw({ raw: ["", ""] }, rawVal()) : "end";
                    },
                });
                expect(String.raw({ raw: ["[", "]"] }, rawVal())).toBe("[end]");
            });

            test("diagnostics_channel publish 60 deep", () => {
                let chCount = 0;
                const ch = dc.channel("depth-test");
                ch.subscribe((msg) => {
                    chCount++;
                    if (msg.n > 0) ch.publish({ n: msg.n - 1 });
                });
                ch.publish({ n: 60 });
                expect(chCount).toBe(61);
            });

            test("vi.fn reentrant mock 85 deep", () => {
                const fn = vi.fn((n) => (n === 0 ? 7 : fn(n - 1)));
                expect(fn(85)).toBe(7);
            });

            test("intentional failure propagates", () => {
                expect(1 + 2).toBe(99);
            });
        """
        if expected is not None:
            self.assertEqual(expected, [42, "string", 160, "[end]", 61])
        self.run_suite(source, passed=5, failed=1, large=True, message="expected 3 toBe 99")

    def test_large_infinite_reentrancy_fails_cleanly_without_crash(self):
        cases = [
            ("mock", """
                import { vi } from "vitest";
                test("inf mock", () => {
                    const fn = vi.fn(() => fn());
                    fn();
                });
            """),
            ("querystring", """
                import qs from "node:querystring";
                test("inf qs", () => {
                    const enc = (s) => qs.stringify({ a: s }, "&", "=", { encodeURIComponent: enc });
                    enc("x");
                });
            """),
            ("string_raw", """
                test("inf raw", () => {
                    const v = { toString() { return String.raw({ raw: ["", ""] }, v); } };
                    String.raw({ raw: ["", ""] }, v);
                });
            """),
            ("diagnostics_channel", """
                import dc from "node:diagnostics_channel";
                test("inf dc", () => {
                    const ch = dc.channel("inf-dc");
                    ch.subscribe(() => ch.publish({}));
                    ch.publish({});
                });
            """),
            ("structuredClone", """
                test("deep clone", () => {
                    let c = { leaf: 1 };
                    for (let i = 0; i < 240; i++) c = { n: c };
                    structuredClone(c);
                });
            """),
        ]
        for label, src in cases:
            with self.subTest(case=label):
                self.run_suite(src, passed=0, failed=1, large=True, message="recursion limit")

    def test_large_migrated_paths_parallel_workers_no_crash(self):
        sources = []
        for i in range(4):
            path = self.root / f"par_{i}.test.js"
            path.write_text("""
                import { vi } from "vitest";
                import dc from "node:diagnostics_channel";
                import qs from "node:querystring";
                test("par mock 85", () => {
                    const fn = vi.fn((n) => (n === 0 ? 1 : fn(n - 1)));
                    expect(fn(85)).toBe(1);
                });
                test("par dc 60", () => {
                    let count = 0;
                    const ch = dc.channel("par-dc");
                    ch.subscribe((m) => { count++; if (m.n > 0) ch.publish({ n: m.n - 1 }); });
                    ch.publish({ n: 60 });
                    expect(count).toBe(61);
                });
                test("par qs 80", () => {
                    let count = 0;
                    const enc = (s) => (++count < 80 ? qs.stringify({ a: "1" }, "&", "=", { encodeURIComponent: enc }) : s);
                    qs.stringify({ k: "v" }, "&", "=", { encodeURIComponent: enc });
                    expect(count).toBe(160);
                });
            """)
            sources.append(path)
        report = json.loads(self.run_cli(BLOODJS, "--test", "--json", "--large", *sources))
        self.assertEqual((report["files"], report["passed"], report["failed"]), (4, 12, 0), report)


if __name__ == "__main__":
    unittest.main()
