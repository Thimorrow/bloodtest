"""Differential tests vs Node 24.22.2 for Wave 7F APIs reachable without node_api.blood changes."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODRUN = ROOT / "bloodrun"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")


class UndiciHttpStreamWave7F(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            text=True,
            capture_output=True,
            env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare_script(self, source):
        path = self.write("probe.mjs", source)
        self.assertIsNotNone(NODE, "node 24 must be on PATH")
        expected = json.loads(self.cli(NODE, path).stdout)
        for binary in (BLOODJS, BLOODRUN):
            with self.subTest(binary=binary.name):
                actual = json.loads(self.cli(binary, path).stdout)
                self.assertEqual(actual, expected)

    def test_http_status_codes_matches_node24(self):
        self.compare_script("""
            import http from "node:http";
            const codes = http.STATUS_CODES;
            console.log(JSON.stringify({
                protoIsObject: Object.getPrototypeOf(codes) === Object.prototype,
                keys: Object.keys(codes),
                table: codes,
                missing: codes[999] === undefined,
            }));
        """)

    def test_events_add_abort_listener_matches_node24(self):
        self.compare_script("""
            import events from "node:events";
            import { setTimeout } from "node:timers";
            const out = { errors: [], order: [], count3: 0, disposeKeys: [], disposedType: "" };

            for (const [label, fn] of [
                ["no_args", () => events.addAbortListener()],
                ["null_sig", () => events.addAbortListener(null, () => {})],
                ["obj_sig", () => events.addAbortListener({}, () => {})],
                ["event_target", () => events.addAbortListener(new EventTarget(), () => {})],
                ["num_listener", () => events.addAbortListener(new AbortController().signal, 123)],
                ["null_listener", () => events.addAbortListener(new AbortController().signal, null)],
            ]) {
                try {
                    fn();
                    out.errors.push([label, "ok"]);
                } catch (e) {
                    out.errors.push([label, e.name, e.code]);
                }
            }

            const ac1 = new AbortController();
            ac1.abort("why");
            const d1 = events.addAbortListener(ac1.signal, (ev) => {
                out.order.push(["aborted_cb", ev === undefined]);
            });
            out.disposeKeys = Object.keys(d1);
            out.disposedType = typeof d1[Symbol.dispose];
            out.order.push(["after_add_aborted"]);
            queueMicrotask(() => out.order.push(["microtask"]));

            const ac2 = new AbortController();
            const d2 = events.addAbortListener(ac2.signal, () => {
                out.order.push(["should_not_fire"]);
            });
            d2[Symbol.dispose]();
            d2[Symbol.dispose]();
            ac2.abort();

            const ac3 = new AbortController();
            events.addAbortListener(ac3.signal, () => { out.count3 += 1; });
            ac3.abort();
            ac3.abort();

            const ac4 = new AbortController();
            ac4.abort();
            let cancelFired = false;
            const d4 = events.addAbortListener(ac4.signal, () => { cancelFired = true; });
            d4[Symbol.dispose]();

            setTimeout(() => {
                out.cancelFired = cancelFired;
                console.log(JSON.stringify(out));
            }, 10);
        """)

    def test_performance_mark_resource_timing_offline_noop(self):
        path = self.write("perf.mjs", """
            import { performance as perf } from "node:perf_hooks";
            const ret = perf.markResourceTiming({}, "https://example.test/a", "fetch", globalThis, "", {}, 200);
            console.log(JSON.stringify([
                typeof perf.markResourceTiming,
                globalThis.performance === perf,
                ret === undefined,
                perf.getEntries().length,
            ]));
        """)
        for binary in (BLOODJS, BLOODRUN):
            with self.subTest(binary=binary.name):
                self.assertEqual(
                    json.loads(self.cli(binary, path).stdout),
                    ["function", True, True, 0],
                )

    def test_non_relative_top_level_await_import_via_alias(self):
        self.write("node_modules/@core/server/package.json", json.dumps({
            "name": "@core/server",
            "type": "module",
            "exports": "./index.js",
        }))
        self.write("node_modules/@core/server/index.js", "export const answer = 42;\n")
        test_path = self.write("alias_tla.test.ts", """
            import { test, expect } from "vitest";
            const { answer } = await import("@core/server");
            test("bare package top-level await import", () => {
                expect(answer).toBe(42);
            });
        """)
        for binary, mode in ((BLOODJS, "--test"), (BLOODTEST, "--blood")):
            with self.subTest(binary=binary.name):
                proc = self.cli(binary, mode, "--serial", "--json", test_path)
                report = json.loads(proc.stdout)
                self.assertEqual(
                    [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                    ["bloodjs", 1, 1, 0, 0],
                    report,
                )

        bad_path = self.write("missing_bare.test.ts", """
            import { test, expect } from "vitest";
            const x = await import("@missing/does-not-exist");
            test("must not run", () => expect(x).toBeDefined());
        """)
        proc = self.cli(BLOODJS, "--test", "--serial", "--json", bad_path, status=1)
        report = json.loads(proc.stdout)
        self.assertEqual(report["failed"], 1)
        self.assertNotIn("Expected a relative literal top-level import", report["errors"][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
