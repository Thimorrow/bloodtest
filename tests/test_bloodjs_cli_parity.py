"""Verify BloodJS and Hybrid CLI parity: --test-ids, --watch, --stdin, selection, --fail-fast, --config."""

import json
import os
import select
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class BloodJSCliParity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "project"
        self.root.mkdir()
        self.cache = base / "cache"
        self.cache.mkdir()

    def env(self, *, no_cache=False):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "BLOODTEST_NO_CACHE"}
        env.update({
            "HOME": str(self.cache),
            "XDG_CACHE_HOME": str(self.cache),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        })
        if no_cache:
            env["BLOODTEST_NO_CACHE"] = "1"
        return env

    def write(self, rel, content):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def cli(self, *args, input_text=None, no_cache=False):
        return subprocess.run(
            [BIN, *args],
            cwd=self.root,
            env=self.env(no_cache=no_cache),
            input=input_text,
            capture_output=True,
            text=True,
            timeout=25,
        )

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=self.root,
            env=self.env(),
            check=True,
            capture_output=True,
            timeout=10,
        )

    def assert_totals(self, report):
        for status in ("passed", "failed", "skipped"):
            self.assertEqual(
                sum(t["status"] == status for t in report["tests"]),
                report[status],
                report,
            )

    def test_blood_test_ids_all_eight_adapters(self):
        cases = [
            ("vitest", [], """
                import {describe, test, expect} from "vitest";
                describe("math", () => {
                    test("pass", () => expect(1 + 1).toBe(2));
                    test("fail", () => expect(1).toBe(2));
                    test.skip("skip", () => {});
                    test.todo("todo");
                });
            """, [
                (["math", "pass"], "passed"),
                (["math", "fail"], "failed"),
                (["math", "skip"], "skipped"),
                (["math", "todo"], "skipped"),
            ]),
            ("bun:test", [], """
                import {describe, test, expect} from "bun:test";
                describe("bun", () => {
                    test("ok", () => expect(2).toBe(2));
                    test("bad", () => expect(2).toBe(3));
                    test.skip("skip", () => {});
                    test.todo("todo");
                });
            """, [
                (["bun", "ok"], "passed"),
                (["bun", "bad"], "failed"),
                (["bun", "skip"], "skipped"),
                (["bun", "todo"], "skipped"),
            ]),
            ("bun-globals", ["--framework", "bun"], """
                test("g1", () => expect(2).toBe(2));
                test.todo("g2");
            """, [(["g1"], "passed"), (["g2"], "skipped")]),
            ("jest", [], """
                import {describe, test, expect} from "@jest/globals";
                describe("j", () => {
                    test("ok", () => expect(1).toBe(1));
                    test("bad", () => expect(1).toBe(2));
                    test.skip("skip", () => {});
                });
            """, [
                (["j", "ok"], "passed"),
                (["j", "bad"], "failed"),
                (["j", "skip"], "skipped"),
            ]),
            ("rstest", [], """
                import {describe, test, expect} from "@rstest/core";
                describe("rs", () => {
                    test("ok", () => expect(3).toBe(3));
                    test("bad", () => expect(3).toBe(4));
                    test.skip("skip", () => {});
                });
            """, [
                (["rs", "ok"], "passed"),
                (["rs", "bad"], "failed"),
                (["rs", "skip"], "skipped"),
            ]),
            ("node:test", [], """
                import {test} from "node:test";
                import assert from "node:assert/strict";
                test("ok", () => assert.equal(1, 1));
                test("bad", () => assert.equal(1, 2));
            """, [
                (["ok"], "passed"),
                (["bad"], "failed"),
            ]),
            ("mocha", [], """
                import {describe, it} from "mocha";
                describe("outer", () => {
                    it("passes", () => {});
                    it("fails", () => { throw new Error("nope"); });
                    it.skip("skipped", () => {});
                    it("runtime skip", function () { this.skip(); });
                });
            """, [
                (["outer", "passes"], "passed"),
                (["outer", "fails"], "failed"),
                (["outer", "skipped"], "skipped"),
                (["outer", "runtime skip"], "skipped"),
            ]),
            ("mocha-globals", ["--framework", "mocha"], """
                describe("g", () => { it("ok", () => {}); it("pending"); });
            """, [(["g", "ok"], "passed"), (["g", "pending"], "skipped")]),
            ("ava", [], """
                import test from "ava";
                test.serial("first", t => t.is(1, 1));
                test.serial("second", t => t.is(1, 2));
                test.skip("third", t => t.pass());
                test.todo("fourth");
            """, [
                (["first"], "passed"),
                (["second"], "failed"),
                (["third"], "skipped"),
                (["fourth"], "skipped"),
            ]),
            ("deno", [], """
                Deno.test("steps", async (t) => {
                    await t.step("s1", () => {});
                    await t.step({ name: "s2", ignore: true, fn: () => {} });
                });
                Deno.test("broken", () => { throw new Error("boom"); });
                Deno.test({ name: "ignored", ignore: true, fn: () => {} });
            """, [
                (["steps", "s1"], "passed"),
                (["steps", "s2"], "skipped"),
                (["steps"], "passed"),
                (["broken"], "failed"),
                (["ignored"], "skipped"),
            ]),
        ]
        for name, extra_flags, source, expected in cases:
            with self.subTest(adapter=name):
                path = self.write("case.test.js", source)
                want_status = 1 if any(s == "failed" for _, s in expected) else 0
                proc = self.cli("--blood", "--json", "--test-ids", *extra_flags, path, no_cache=True)
                self.assertEqual(proc.returncode, want_status, proc)
                report = json.loads(proc.stdout)
                self.assertEqual(report["engine"], "bloodjs")
                got = [(t["titles"], t["status"]) for t in report["tests"] if t["file"] == str(path)]
                self.assertEqual(got, expected, report)
                self.assert_totals(report)

    def test_hybrid_test_ids_combines_bloodjs_and_jsc(self):
        a = self.write("a.test.ts", 'import {test, expect} from "vitest"; test("in-bloodjs", () => expect(1).toBe(1));')
        b = self.write("b.test.ts", 'import {test, expect} from "vitest"; test("in-jsc", () => expect(eval("2 + 2")).toBe(4));')
        proc = self.cli("--hybrid", "--json", "--test-ids", a, b, no_cache=True)
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "hybrid")
        self.assertEqual(report["bloodjs_files"], [str(a)])
        self.assertEqual(report["jsc_files"], [str(b)])
        self.assertEqual(
            [(t["file"], t["titles"], t["status"]) for t in report["tests"]],
            [(str(a), ["in-bloodjs"], "passed"), (str(b), ["in-jsc"], "passed")],
        )
        self.assert_totals(report)

    def test_blood_and_hybrid_selection_and_fail_fast(self):
        self.write("src/math.ts", "export const n = 1;")
        self.write("src/other.ts", "export const m = 2;")
        a = self.write("a.test.ts", 'import {test, expect} from "vitest"; import {n} from "./src/math"; test("math", () => expect(n).toBe(1));')
        b = self.write("b.test.ts", 'import {test, expect} from "vitest"; import {m} from "./src/other"; test("other", () => expect(m).toBe(2));')
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")

        for mode, engine in (("--blood", "bloodjs"), ("--hybrid", "hybrid")):
            with self.subTest(mode=mode):
                # --related selects only a.test.ts
                proc = self.cli(mode, "--json", "--test-ids", "--related", "src/math.ts", "--why")
                self.assertEqual(proc.returncode, 0, proc)
                r = json.loads(proc.stdout)
                self.assertEqual((r["engine"], r["files"], r["unchanged_files"]), (engine, 1, 1), r)
                self.assertEqual([t["file"] for t in r["tests"]], [str(a)])
                self.assertTrue(r["selection_reasons"])

                # --changed after editing src/math.ts to fail -> --last-failed reruns only a.test.ts
                self.write("src/math.ts", "export const n = 99;")
                proc = self.cli(mode, "--json", "--test-ids", "--changed")
                self.assertEqual(proc.returncode, 1, proc)
                r = json.loads(proc.stdout)
                self.assertEqual((r["files"], r["failed"]), (1, 1), r)

                proc = self.cli(mode, "--json", "--test-ids", "--last-failed")
                self.assertEqual(proc.returncode, 1, proc)
                r = json.loads(proc.stdout)
                self.assertEqual((r["files"], r["failed"]), (1, 1), r)
                self.assertEqual([t["file"] for t in r["tests"]], [str(a)])

                # --fail-fast stops after first failing file in serial mode
                proc = self.cli(mode, "--json", "--serial", "--fail-fast")
                self.assertEqual(proc.returncode, 1, proc)
                r = json.loads(proc.stdout)
                self.assertEqual((r["files"], r["not_run_files"], r["incomplete"]), (1, 1, True), r)

                # Repair clears last-failed
                self.write("src/math.ts", "export const n = 1;")
                proc = self.cli(mode, "--json", "--last-failed")
                self.assertEqual(proc.returncode, 0, proc)

    def watcher(self, *args):
        """Start a watcher. Return functions that read its next report and replace a file."""
        proc = subprocess.Popen([BIN, "--watch", "--json", *args], cwd=self.root, env=self.env(no_cache=True),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)

        def stop():
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            proc.stdout.close()

        self.addCleanup(stop)
        pending = b""

        def report(passed, failed, seconds=5):
            nonlocal pending
            end = time.monotonic() + seconds
            while b"\n" not in pending:
                left = end - time.monotonic()
                if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                    self.fail(f"timed out waiting for a watch report ({passed=}, {failed=})")
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    self.fail(f"watcher exited with status {proc.poll()}")
                pending += chunk
            line, _, pending = pending.partition(b"\n")
            r = json.loads(line)
            self.assertEqual((r["passed"], r["failed"]), (passed, failed), r)
            return r

        def replace(path, text):
            staged = self.root / ".next"
            staged.write_text(text)
            staged.replace(path)

        return report, replace

    def test_watch_notices_shadowing_and_missing_modules(self):
        lib = self.write("src/lib/index.ts", "export const n = 1;")
        test = self.write("a.test.ts", 'import {test, expect} from "vitest"; import {n} from "./src/lib"; test("n", () => expect(n).toBe(1));')
        report, replace = self.watcher("--blood", test)
        report(1, 0)
        replace(self.root / "src/lib.ts", "export const n = 2;")
        report(0, 1)
        (self.root / "src/lib.ts").unlink()
        report(1, 0)
        lib.unlink()
        self.assertIn("cannot resolve", report(0, 1)["errors"][0])
        replace(lib, "export const n = 1;")
        report(1, 0)

    def test_blood_watch_recovers_from_a_broken_dependency(self):
        dep = self.write("src/dep.ts", "export const n = 1;")
        test = self.write("a.test.ts", 'import {test, expect} from "vitest"; import {n} from "./src/dep"; test("n", () => expect(n).toBe(1));')
        report, replace = self.watcher("--blood", test)
        report(1, 0)
        replace(dep, "export const = 1;")
        report(0, 1)
        replace(dep, "export const n = 1;")
        report(1, 0)

    def test_blood_watch_reruns_affected_dependency_only(self):
        from time import monotonic
        dep = self.write("src/val.ts", "export const v = 1;")
        a = self.write("a.test.ts", 'import {test, expect} from "vitest"; import {v} from "./src/val"; test("v", () => expect(v).toBe(1));')
        b = self.write("b.test.ts", 'import {test, expect} from "vitest"; test("ok", () => expect(2).toBe(2));')

        proc = subprocess.Popen(
            [BIN, "--blood", "--watch", "--json", a, b],
            cwd=self.root,
            env=self.env(no_cache=True),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
        )
        pending = b""
        try:
            def next_report():
                nonlocal pending
                end = monotonic() + 5
                while b"\n" not in pending:
                    left = end - monotonic()
                    if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                        self.fail("timed out waiting for watch report")
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    if not chunk:
                        self.fail(f"watcher exited with status {proc.poll()}")
                    pending += chunk
                line, _, pending = pending.partition(b"\n")
                return json.loads(line)

            def replace(path, text):
                staged = self.root / ".next"
                staged.write_text(text)
                staged.replace(path)

            first = next_report()
            self.assertEqual((first["engine"], first["passed"], first["failed"], first["files"]), ("bloodjs", 2, 0, 2), first)

            replace(dep, "export const v = 22;")
            second = next_report()
            self.assertEqual((second["engine"], second["passed"], second["failed"], second["files"], second["unchanged_files"]), ("bloodjs", 0, 1, 1, 1), second)

            replace(dep, "export const v = 1;")
            third = next_report()
            self.assertEqual((third["engine"], third["passed"], third["failed"], third["files"], third["unchanged_files"]), ("bloodjs", 1, 0, 1, 1), third)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            finally:
                proc.stdout.close()

    def test_blood_watch_detects_shadowing_import_and_package_exports(self):
        from time import monotonic
        self.write("dep.js", "export const v = 'js';")
        self.write("node_modules/pkg/a.js", "export const p = 'a';")
        self.write("node_modules/pkg/b.js", "export const p = 'b';")
        pkg_json = self.write("node_modules/pkg/package.json", json.dumps({
            "name": "pkg",
            "type": "module",
            "exports": {".": "./a.js"},
        }))
        self.write("watch.test.ts", """
            import { test, expect } from "vitest";
            import { v } from "./dep";
            import { p } from "pkg";
            test("resolved", () => { expect(v).toBe("js"); expect(p).toBe("a"); });
        """)
        proc = subprocess.Popen(
            [str(BIN), "--blood", "--watch", "--json", "."],
            cwd=self.root,
            env=self.env(no_cache=True),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
        )
        pending = b""
        try:
            def next_report():
                nonlocal pending
                end = monotonic() + 5
                while b"\n" not in pending:
                    left = end - monotonic()
                    if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                        self.fail("timed out waiting for watch report")
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    if not chunk:
                        self.fail(f"watcher exited with status {proc.poll()}")
                    pending += chunk
                line, _, pending = pending.partition(b"\n")
                return json.loads(line)

            first = next_report()
            self.assertEqual((first["engine"], first["passed"], first["failed"]), ("bloodjs", 1, 0), first)

            # Higher-priority dep.ts shadows dep.js and must trigger a rerun.
            dep_ts = self.write("dep.ts", "export const v = 'ts';")
            second = next_report()
            self.assertEqual((second["engine"], second["passed"], second["failed"]), ("bloodjs", 0, 1), second)

            dep_ts.unlink()
            third = next_report()
            self.assertEqual((third["engine"], third["passed"], third["failed"]), ("bloodjs", 1, 0), third)

            # Editing package.json exports must trigger a rerun.
            staged = self.root / ".pkg_next"
            staged.write_text(json.dumps({"name": "pkg", "type": "module", "exports": {".": "./b.js"}}))
            staged.replace(pkg_json)
            fourth = next_report()
            self.assertEqual((fourth["engine"], fourth["passed"], fourth["failed"]), ("bloodjs", 0, 1), fourth)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            finally:
                proc.stdout.close()

    def test_blood_and_hybrid_stdin(self):
        self.write("a.test.ts", 'import {test, expect} from "vitest"; test("ok", () => expect(1).toBe(1));')
        for mode, engine in (("--blood", "bloodjs"), ("--hybrid", "hybrid")):
            with self.subTest(mode=mode):
                proc = self.cli(mode, "--stdin", "--json", input_text="\n\n", no_cache=True)
                self.assertEqual(proc.returncode, 0, proc)
                lines = [json.loads(line) for line in proc.stdout.strip().splitlines()]
                self.assertEqual(len(lines), 2, lines)
                self.assertEqual([(r["engine"], r["passed"]) for r in lines], [(engine, 1), (engine, 1)])

    def test_blood_and_hybrid_static_vitest_config(self):
        self.write("vitest.config.ts", """
            import { defineConfig } from "vitest/config";
            export default defineConfig({
                test: {
                    globals: true,
                    include: ["specs/**/*.spec.ts"],
                    env: { VITE_TAG: "blood-main" },
                },
            });
        """)
        self.write("specs/env.spec.ts", """
            test("configured", () => {
                expect(import.meta.env.VITE_TAG).toBe("blood-main");
            });
        """)
        for mode, engine in (("--blood", "bloodjs"), ("--hybrid", "hybrid")):
            with self.subTest(mode=mode):
                proc = self.cli(mode, "--config", "vitest.config.ts", "--json", "--test-ids", no_cache=True)
                self.assertEqual(proc.returncode, 0, proc)
                r = json.loads(proc.stdout)
                self.assertEqual((r["engine"], r["passed"], r["failed"]), (engine, 1, 0), r)
                self.assertEqual([t["titles"] for t in r["tests"]], [["configured"]])
                if mode == "--hybrid":
                    self.assertEqual(len(r.get("bloodjs_files", [])), 1, r)


if __name__ == "__main__":
    unittest.main()
