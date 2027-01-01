"""Both engines run in-process. No project CLI may mask a failure."""

import json
import os
import subprocess as sp
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class Hybrid(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.js = self.root / "a.test.ts"
        self.jsc = self.root / "b.test.ts"

    def cli(self, *args, status=0):
        proc = sp.run(
            [BIN, "--hybrid", *args], cwd=self.root, capture_output=True, check=False,
            text=True, timeout=20, env={**os.environ, "PATH": ""},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def report(self, passed, failed, *args):
        r = json.loads(self.cli("--json", *args, status=int(failed > 0)).stdout)
        self.assertEqual((r["engine"], r["passed"], r["failed"]), ("hybrid", passed, failed), r)
        a = r.get("bloodjs_files", [])
        b = r.get("jsc_files", [])
        self.assertEqual(r["files"], len(set(a + b)), r)
        self.assertEqual(r["files"], len(a) + len(b), r)
        self.assertEqual(len(r["errors"]), failed, r)
        return r

    def test_vitest_namespace_uses_the_right_mock_engine(self):
        self.js.write_text("""
          import * as v from 'vitest';
          v.test('mock', () => {
            const add = v.vi.fn(x => x + 1);
            v.expect(add(2)).toBe(3);
            v.expect(add).toHaveBeenCalledWith(2);
          });
        """)
        self.jsc.write_text("""
          import * as v from 'vitest';
          v.test('spy', () => {
            const x = {inc: n => n+1};
            const spy = v.vi.spyOn(x, 'inc');
            v.expect(x.inc(3)).toBe(4);
            v.expect(spy).toHaveBeenCalledOnce();
          });
        """)
        r = self.report(2, 0)
        self.assertEqual(r["bloodjs_files"], [str(self.js)])
        self.assertEqual(r["jsc_files"], [str(self.jsc)])

    def test_dependency_changes_engine_before_execution(self):
        dep = self.root / "lib.ts"
        self.js.write_text('import {n} from "./lib"; test("plain", () => expect(n).toBe(5));')
        self.jsc.write_text('test("eval", () => { expect(eval("2 + 3")).toBe(5); });')
        dep.write_text("export const n: number = 5;")
        r = self.report(2, 0)
        self.assertEqual(r["bloodjs_files"], [str(self.js)])
        self.assertEqual(r["jsc_files"], [str(self.jsc)])
        dep.write_text('export const n = eval("6");')
        r = self.report(1, 1, "--serial")
        self.assertEqual(r["jsc_files"], [str(self.js), str(self.jsc)])
        self.assertIn("plain", r["errors"][0])
        dep.write_text("export const n: number = 5;")
        self.assertEqual(self.report(2, 0)["bloodjs_files"], [str(self.js)])
        output = self.cli().stdout
        self.assertIn("BloodJS  " + str(self.js), output)
        self.assertIn("JavaScriptCore  " + str(self.jsc), output)

    def test_modern_bloodjs_features_stay_on_bloodjs(self):
        self.js.write_text("""
            import {basename} from "node:path";
            class Box {
                #v: number;
                constructor(v: number) { this.#v = v; }
                get value() { return this.#v; }
            }
            async function* seq() { yield 1; yield 2; }
            test("classes, Buffer, process.env, Array, Promise, for-await", async () => {
                const box = new Box(42);
                expect(box.value).toBe(42);
                expect(basename("/a/b")).toBe("b");
                expect(process.env.NODE_ENV).toBe("test");
                expect(Buffer.from("hi").toString("hex")).toBe("6869");
                expect(new Array(3).fill(1)).toEqual([1, 1, 1]);
                const resolved = await new Promise(resolve => resolve(7));
                expect(resolved).toBe(7);
                let sum = 0;
                for await (const x of seq()) sum += x;
                expect(sum).toBe(3);
            });
        """)
        r = self.report(1, 0)
        self.assertEqual(r["bloodjs_files"], [str(self.js)])
        self.assertNotIn("jsc_files", r)
        self.assertEqual(r["compiled"], 0)

    def test_filter_applies_to_the_combined_result(self):
        self.js.write_text('test("math", () => expect(1).toBe(1))')
        self.jsc.write_text('test("env", () => expect(eval("1 + 1")).toBe(2))')
        for name in ("env", "math"):
            r = self.report(1, 0, "-t", name)
            self.assertEqual(r["skipped"], 1, r)
        self.assertIn("No runnable tests", self.report(0, 1, "-t", "missing")["errors"][0])

    def test_interpreter_failure_is_final(self):
        self.js.write_text("""
            test("sentinel", () => { console.log("one"); expect(1).toBe(2); });
            test("radix", () => expect([parseInt("1", {})]).toEqual([1]));
            test("unsupported", () => expect([2, 1].sort(() => ({}))).toEqual([2, 1]));
        """)
        r = self.report(1, 2)
        self.assertEqual(r["bloodjs_files"], [str(self.js)])
        self.assertEqual(r["compiled"], 0)
        self.assertEqual(r["logs"], [f"{self.js} > one"])
        self.assertIn("sentinel", r["errors"][0])
        self.assertIn("Unsupported conversion", r["errors"][1])

    def test_batch_compiles_only_declined_files_and_shares_inputs(self):
        dep = self.root / "shared.ts"
        dep.write_text('export const State = { n: eval("1") }')
        self.js.write_text('test("jit-free", () => { console.log("one"); expect(1).toBe(2); })')
        native = [self.root / f"case{i}.test.ts" for i in range(6)]
        for i, path in enumerate(native):
            path.write_text('import {State} from "./shared";' +
                            f'test("case {i}", () => expect(State.n).toBe(1))')
        r = self.report(6, 1)
        self.assertEqual(r["compiled"], 7)
        self.assertEqual(r["bloodjs_files"], [str(self.js)])
        self.assertEqual(r["jsc_files"], [str(p) for p in native])
        self.assertEqual(r["logs"], [f"{self.js} > one"])
        self.assertIn("jit-free", r["errors"][0])
        dep.write_text('export const State = { n: eval("2") }')
        r = self.report(0, 7)
        self.assertEqual(r["logs"], [f"{self.js} > one"])
        self.assertEqual(r["compiled"], 7)
        dep.write_text("export const State = {n: 1}")
        r = self.report(6, 1)
        self.assertNotIn("jsc_files", r)
        self.assertEqual(r["compiled"], 0)

    def test_reject_dom_and_bad_paths(self):
        self.js.write_text('// @vitest-environment jsdom\ntest("x", () => {});')
        self.assertIn("DOM test environment", self.report(0, 1)["errors"][0])
        self.assertIn("Cannot read", self.report(0, 1, "missing.ts")["errors"][0])

    def test_default_cli_runs_bloodjs_first_while_native_forces_jsc(self):
        self.js.write_text("""
            test("timers, revocable proxy, segmenter", async () => {
                const { proxy, revoke } = Proxy.revocable({ n: 1 }, {});
                expect(proxy.n).toBe(1);
                revoke();
                const segs = [...new Intl.Segmenter("en", { granularity: "grapheme" }).segment("a👨‍👩‍👧‍👦b")];
                expect(segs.length).toBe(3);
                const delayed = await new Promise(resolve => setTimeout(() => resolve(9), 1));
                expect(delayed).toBe(9);
            });
        """)
        self.jsc.write_text('test("eval fallback", () => expect(eval("2 + 2")).toBe(4));')
        default_proc = sp.run(
            [BIN, "--json"], cwd=self.root, capture_output=True, check=False,
            text=True, timeout=20, env={**os.environ, "PATH": ""},
        )
        self.assertEqual(default_proc.returncode, 0, default_proc)
        default_report = json.loads(default_proc.stdout)
        self.assertEqual((default_report["passed"], default_report["failed"]), (2, 0), default_report)
        self.assertEqual(default_report.get("bloodjs_files"), [str(self.js)], default_report)
        self.assertEqual(default_report.get("jsc_files"), [str(self.jsc)], default_report)

        native_proc = sp.run(
            [BIN, "--native", "--json"], cwd=self.root, capture_output=True, check=False,
            text=True, timeout=20, env={**os.environ, "PATH": ""},
        )
        self.assertEqual(native_proc.returncode, 0, native_proc)
        native_report = json.loads(native_proc.stdout)
        self.assertEqual((native_report["engine"], native_report["passed"], native_report["failed"]), ("blood", 2, 0), native_report)
        self.assertNotIn("bloodjs_files", native_report)
        self.assertNotIn("jsc_files", native_report)

    @unittest.skipUnless(sys.platform == "linux", "Linux dynamic loader")
    def test_load_javascriptcore_only_when_needed(self):
        self.js.write_text('test("plain", () => expect(7).toBe(7));')
        self.jsc.write_text('test("eval", () => expect(eval("3+4")).toBe(7));')
        for flags, files, loaded in [
            (["--blood"], [self.js], False),
            ([], [self.js], False),
            (["--hybrid"], [self.js, self.jsc], True),
            (["--native"], [self.js], True),
        ]:
            with self.subTest(flags=flags):
                proc = sp.run(
                    [BIN, *flags, "--json", *files], cwd=self.root, capture_output=True,
                    text=True, timeout=20, env={"PATH": "", "HOME": str(self.root), "LD_DEBUG": "libs"},
                )
                self.assertEqual(proc.returncode, 0, proc)
                report = json.loads(proc.stdout)
                self.assertEqual((report["passed"], report["failed"]), (len(files), 0), report)
                self.assertEqual("libjavascriptcoregtk-4.1.so" in proc.stderr, loaded, proc.stderr)
                if flags == ["--hybrid"]:
                    self.assertEqual(report["bloodjs_files"], [str(self.js)])
                    self.assertEqual(report["jsc_files"], [str(self.jsc)])

    def test_conflicting_flags(self):
        for flag in ("--native", "--blood", "--project", "--parallel",
                     "--hot", "--no-isolate"):
            with self.subTest(flag=flag):
                self.assertIn("--hybrid", self.cli(flag, status=2).stderr)


if __name__ == "__main__":
    unittest.main()
