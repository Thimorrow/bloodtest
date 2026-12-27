"""Cold bundles must keep independent contexts, errors, hooks and cache invalidation."""

import json
import os
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class ColdStart(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.root = home / "project"
        self.root.mkdir()
        self.env = {**os.environ, "HOME": str(home), "XDG_CACHE_HOME": str(home), "PATH": ""}
        self.env.pop("BLOODTEST_NO_CACHE", None)
        self.lib = self.root / "shared.ts"
        self.lib.write_text("export const state = {value:0};")
        self.paths = []
        for i in range(8):
            test = self.root / f"{i}.test.ts"
            test.write_text(f"""
                import {{test, expect, beforeEach}} from "vitest";
                import {{ state }} from "./shared";
                if (globalThis.loaded) throw Error("global leaked");
                globalThis.loaded = {i + 1};
                beforeEach(() => {{ state.value++; }});
                test("file {i}", () => {{
                    expect(globalThis.loaded).toBe({i + 1});
                    expect(state.value).toBe(1);
                    console.log("body {i}");
                }});
            """)
            self.paths.append(test)

    def cli(self, *args, passed=8, failed=0, disable=False):
        sleep(0.05)
        env = self.env.copy()
        if disable:
            env["BLOODTEST_NO_CACHE"] = "1"
        p = sp.run([BIN, "--native", "--json", *args], env=env, cwd=self.root,
                   text=True, capture_output=True, timeout=30, check=False)
        self.assertEqual(p.returncode, int(failed > 0), p)
        r = json.loads(p.stdout)
        self.assertEqual((r["engine"], r["passed"], r["failed"], r["files"]),
                         ("blood", passed, failed, len(self.paths)), r)
        return r

    def test_isolation_order_and_reuse(self):
        for args, disabled, count in (((), False, 9), (("--serial",), False, 0), ((), True, 9)):
            with self.subTest(args=args, disabled=disabled):
                r = self.cli(*args, disable=disabled)
                self.assertEqual(r["compiled"], count, r)
                self.assertEqual(r["logs"], [f"{p} > body {i}" for i, p in enumerate(self.paths)])
        r = self.cli("-t", "file 4", passed=1)
        self.assertEqual((r["skipped"], r["logs"]), (7, [f"{self.paths[4]} > body 4"]))

    def test_reused_vm_has_fresh_intrinsics_and_promise_state(self):
        for path in self.paths:
            path.write_text(path.read_text() + """
                if (Object.prototype.leaked || Array.prototype.leaked || globalThis.spy)
                    throw Error("previous realm leaked");
                Object.prototype.leaked = Array.prototype.leaked = true;
                vi.stubGlobal("spy", vi.fn());
            """)
        original = self.paths[1].read_text()
        self.cli("--serial")
        for body, message in (
            ("Promise.reject(Error('lost'))", "Unhandled promise rejection"),
            ("return new Promise(() => {})", "Promise did not settle"),
            ("setTimeout(() => { throw Error('failed callback') }, 1)", "failed callback"),
        ):
            with self.subTest(message=message):
                source = original.replace('console.log("body 1");', body)
                self.paths[1].write_text(source)
                for flags in (("--serial",), ()):
                    r = self.cli(*flags, passed=7, failed=1)
                    self.assertEqual(len(r["errors"]), 1, r)
                    self.assertIn(str(self.paths[1]), r["errors"][0])
                    self.assertIn(message, r["errors"][0])
        self.paths[1].write_text(original)
        self.cli()

    def test_independent_bundles_reuse_only_the_vm(self):
        for i in range(8, 32):
            path = self.root / f"{i}.test.ts"
            self.paths.append(path)
            path.write_text(f"""
                import {{ state }} from "./shared";
                if (Object.prototype.leaked || globalThis.loaded || state.value)
                    throw Error("previous realm leaked");
                Object.prototype.leaked = true;
                state.value++;
                test("load {i}", () => expect(state.value).toBe(1));
            """)
        for flags, n in [(("--serial",), 34), ((), 0)]:
            self.assertEqual(self.cli(*flags, passed=32)["compiled"], n)
        path = self.paths[10]
        original = path.read_text()
        path.write_text(original.replace("toBe(1)", "toBe(2)"))
        for flags, n in [((), 17), (("--serial",), 0)]:
            r = self.cli(*flags, passed=31, failed=1)
            self.assertEqual(r["compiled"], n, r)
            self.assertIn(f"{path} > load 10:", r["errors"][0])
        path.write_text(original)
        self.assertEqual(self.cli(passed=32)["compiled"], 17)

    def test_isolation_is_independent_of_cached_script(self):
        # These two modes may load the same bytes. Only --no-isolate can
        # share a module instance or global across different entry functions.
        for i, path in enumerate(self.paths):
            path.write_text(f"""
                import {{state}} from "./shared";
                test("load {i}", () => {{
                    console.log(++state.value);
                    expect(state.value).toBeGreaterThan(0);
                }});
            """)
        for flags, n in [(("--no-isolate", "--serial"), 9), ((), 0),
                         (("--serial",), 0), (("--no-isolate", "--serial"), 0)]:
            r = self.cli(*flags)
            self.assertEqual(r["compiled"], n, r)
            shared = "--no-isolate" in flags
            self.assertEqual(r["logs"], [f"{p} > {i+1 if shared else 1}"
                                         for i, p in enumerate(self.paths)])

    def test_branch_error_location_and_repair(self):
        path = self.paths[3]
        original = path.read_text()
        self.cli()
        path.write_text(original.replace("state.value).toBe(1)", "state.value).toBe(7)"))
        for compiled in (9, 0):
            r = self.cli(passed=7, failed=1)
            self.assertEqual(r["compiled"], compiled)
            self.assertEqual(len(r["errors"]), 1)
            self.assertIn(f"{path} > file 3:", r["errors"][0])
            self.assertIn("expected 1 toBe 7", r["errors"][0])
        path.write_text(original)
        self.cli()
        self.lib.write_text("export const state = {value:0}; throw Error('shared error');")
        errors = self.cli(passed=0, failed=8)["errors"]
        for path, error in zip(self.paths, errors):
            self.assertIn(str(path) + " > suite:", error)
            self.assertIn(str(self.lib), error)
        self.lib.write_text("export const state = {value:0};")
        self.cli()

    def test_rejected_group_preserves_individual_diagnostics(self):
        self.paths[-1].write_text('// @vitest-environment jsdom\ntest("no DOM",()=>{})')
        r = self.cli(passed=7, failed=1)
        self.assertIn("DOM test environment", r["errors"][0])
        self.assertIn(str(self.paths[-1]), r["errors"][0])
        self.paths[-1].write_text("import './missing'; test('bad', () => {})")
        r = self.cli(passed=7, failed=1)
        self.assertIn("Cannot resolve ./missing", r["errors"][0])

    def test_mix_of_existing_and_new_bundles(self):
        partial = sp.run([BIN, "--native", "--json", *self.paths[:2]], cwd=self.root,
                         env=self.env, capture_output=True, timeout=30, check=True)
        self.assertEqual(json.loads(partial.stdout)["passed"], 2)
        self.cli()
        self.assertEqual(self.cli()["compiled"], 0)


if __name__ == "__main__":
    unittest.main()
