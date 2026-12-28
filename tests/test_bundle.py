"""Single native runs with bundled files, their cache and shared VMs."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class Bundle(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def run_cli(self, *args, **env):
        # Files changed just before a build are not cached.
        sleep(0.05)
        proc = subprocess.run(
            [BIN, "--native", "--json", *args],
            cwd=self.root,
            env={**os.environ, "HOME": str(self.home), "XDG_CACHE_HOME": str(self.home), **env},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        r = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, int(r["failed"] > 0), proc)
        return r

    def check(self, compiled, passed=1, failed=0):
        r = self.run_cli()
        self.assertEqual((r["passed"], r["failed"]), (passed, failed), r)
        self.assertEqual(r["compiled"], compiled, r)
        return r

    def test_bun_global_spy_keeps_cache_and_observes_dependency_changes(self):
        source = self.write("client.ts", "export const read = () => fetch('/first')")
        self.write("client.test.ts", """
            import {test, expect, spyOn as observe} from "bun:test";
            import {read} from "./client";
            const network = observe(globalThis, "fetch");
            test("global fetch", () => {
                network.mockReturnValueOnce(12);
                expect(read()).toBe(12);
                expect(network.mock.calls[0][0]).toBe("/first");
                network.mockRestore();
            });
        """)
        self.check(2)
        self.check(0)
        source.write_text("export const read = () => fetch('/other')")
        for compiled in (2, 0):
            errors = self.check(compiled, passed=0, failed=1)["errors"]
            self.assertIn("/other", errors[0])
        source.write_text("export const read = () => fetch('/first')")
        self.check(2)
        self.check(0)

    def test_cache_sees_every_kind_of_change(self):
        self.write("a.test.ts", 'import {n} from "./lib/n"; import {p} from "pkg"; test("n", () => expect(n + p).toBe(2))')
        source = self.write("lib/n.js", "export const n = 1")
        package = self.write("node_modules/pkg/package.json", '{"main":"one.js"}')
        self.write("node_modules/pkg/one.js", "export const p = 1")
        self.write("node_modules/pkg/two.js", "export const p = 2")
        self.check(3)
        self.check(0)
        # An edit that restores the size and modification time.
        before = source.stat()
        source.write_text("export const n = 2")
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.check(3, passed=0, failed=1)
        source.write_text("export const n = 1")
        self.check(3)
        # A new file takes precedence.
        better = self.write("lib/n.ts", "export const n = 5")
        self.check(3, passed=0, failed=1)
        better.unlink()
        self.check(3)
        package.write_text('{"main":"two.js"}')
        self.check(3, passed=0, failed=1)
        package.write_text('{"main":"one.js"}')
        self.check(3)
        # A nearer package does too.
        self.write("lib/n.js", 'export {p as n} from "pkg"')
        self.check(3)
        self.check(0)
        self.write("lib/node_modules/pkg/index.js", "export const p = 7")
        self.check(4, passed=0, failed=1)

    def test_cached_failure_stays_a_failure_and_names_the_module(self):
        self.write("a.test.ts", 'import {f} from "./lib"; test("bad", () => f())')
        self.write("lib.ts", "\n\nexport function f() {\n  throw Error('from lib');\n}")
        for compiled in (2, 0):
            errors = self.check(compiled, passed=0, failed=1)["errors"]
            self.assertIn(f"{self.root}/lib.ts:", errors[0])

    def test_file_can_shadow_a_nested_package_index(self):
        for pkg in ["pkg", "@scope/pkg"]:
            with self.subTest(pkg=pkg):
                self.write("a.test.ts", f'import {{n}} from "{pkg}/lib/util"; test("n", () => expect(n).toBe(1))')
                self.write(f"node_modules/{pkg}/lib/util/index.js", "export const n = 1")
                self.check(2)
                self.check(0)
                shadow = self.write(f"node_modules/{pkg}/lib/util.ts", "export const n = 2")
                self.check(2, passed=0, failed=1)
                shadow.unlink()
                self.check(2)

    def test_cache_can_be_damaged_or_disabled(self):
        self.write("a.test.ts", 'test("one", () => {})')
        self.check(1)
        files = [p for p in self.home.rglob("*") if p.is_file()]
        self.assertEqual(len(files), 1)
        files[0].write_bytes(files[0].read_bytes()[:-5])
        self.check(1)
        self.check(0)
        self.assertEqual(self.run_cli(BLOODTEST_NO_CACHE="1")["compiled"], 1)

    def test_shared_modules_are_an_option(self):
        self.write("count.ts", "export const state = {n: 0}")
        for name in "abcdefgh":
            self.write(
                f"{name}.test.ts",
                'import {state} from "./count"; test("n", () => console.log("n=" + ++state.n))',
            )
        r = self.run_cli("--serial")
        self.assertEqual([x.split("n=")[1] for x in r["logs"]], ["1"] * 8)
        for _ in range(2):
            r = self.run_cli("--serial", "--no-isolate")
            self.assertEqual((r["passed"], r["files"]), (8, 8))
            self.assertEqual([x.split("n=")[1] for x in r["logs"]], list("12345678"))
        self.assertEqual(self.run_cli("--no-isolate")["passed"], 8)

    def test_shared_files_report_their_own_failures(self):
        self.write("a.test.ts", 'beforeEach(() => console.log("hook a")); test("a", () => {})')
        self.write("b.test.ts", 'test("b", () => { throw Error("wrong") })')
        self.write("c.test.ts", 'throw Error("load")')
        self.write("d.test.ts", 'test("d", () => {}); test.skip("e", () => {})')
        r = self.run_cli("--serial", "--no-isolate")
        self.assertEqual((r["passed"], r["failed"], r["skipped"]), (2, 2, 1), r)
        self.assertEqual(len(r["logs"]), 1)
        self.assertIn("b.test.ts > b: Error: wrong", r["errors"][0])
        self.assertIn("c.test.ts > suite: Error: load", r["errors"][1])
        # A file that cannot join runs on its own.
        self.write("e.test.ts", 'import "./missing"; test("x", () => {})')
        r = self.run_cli("--serial", "--no-isolate")
        self.assertEqual((r["passed"], r["failed"]), (2, 3), r)
        self.assertIn("missing", " ".join(r["errors"]))

    def test_shared_files_cannot_hide_a_stuck_promise(self):
        self.write("a.test.ts", 'test("a", () => {})')
        self.write("b.test.ts", 'test("b", () => new Promise(() => {}))')
        self.write("c.test.ts", 'test("c", () => {})')
        r = self.run_cli("--serial", "--no-isolate")
        self.assertEqual((r["passed"], r["failed"]), (1, 2), r)
        self.write("b.test.ts", 'test("b", () => { Promise.reject(Error("lost")) })')
        self.assertGreater(self.run_cli("--serial", "--no-isolate")["failed"], 0)

    def test_completed_shared_reports_survive_late_pending_files(self):
        for i in range(35):
            self.write(f"{i:02}.test.ts", f'test("file {i}", () => console.log("ran {i}"))')
        self.write("35.test.ts", 'test("pending", () => new Promise(() => {}))')
        self.write("36.test.ts", 'test("unreached", () => console.log("unexpected"))')
        r = self.run_cli("--no-isolate", "--serial")
        self.assertEqual((r["passed"], r["failed"], r["files"]), (35, 2, 37), r)
        self.assertEqual([x.split(" > ")[-1] for x in r["logs"]], [f"ran {i}" for i in range(35)])
        self.assertIn("35.test.ts", r["errors"][0])
        self.assertIn("36.test.ts", r["errors"][1])

    def test_reused_vms_isolate_files_of_the_module_loader(self):
        # The dynamic import keeps every file out of a bundle. With more than
        # 16 files, their contexts take turns in a few VMs.
        self.write("lazy.ts", "export const lazy = 1")
        self.write("clock.ts", "export const now = () => 'real'")
        shared = """import {AsyncLocalStorage} from 'node:async_hooks'
            import {now} from './clock'
            export const store = new AsyncLocalStorage(), state = {n: 0}
            export const load = () => import('./lazy')
            export async function read() { await null; return [store.getStore(), now()] }"""
        self.write("shared.ts", shared)
        for i in range(24):
            mock = i % 3 == 0
            self.write(
                f"f{i:02}.test.ts",
                f"""import {{test, expect{", vi" if mock else ""}}} from 'vitest'
                import {{store, state, load, read}} from './shared'
                {f"vi.mock('./clock', () => ({{now: () => 'mock{i}'}}))" if mock else ""}
                test('fresh', async () => {{
                  expect([state.n++, globalThis.leak, [].leak, Array.prototype.map.leak]).toEqual([0, undefined, undefined, undefined])
                  globalThis.leak = Array.prototype.leak = Array.prototype.map.leak = {i}
                  expect(Object.hasOwn(Promise.prototype, 'patched') || String(Promise.prototype.finally).includes('patched')).toBe(false)
                  Promise.prototype.patched = Promise.prototype.finally = () => {{ throw Error('patched by {i}') }}
                  setInterval(() => {{ state.n++ }}, 1)
                  expect(await store.run({i}, read)).toEqual([{i}, {f"'mock{i}'" if mock else "'real'"}])
                  expect((await load()).lazy).toBe(1)
                }})""",
            )
        stuck = self.write("g0.test.ts", "import {test} from 'vitest'; import './shared'; test('stuck', () => { for (;;); })")
        self.write("g1.test.ts", "import './shared'; throw Error('not loaded')")
        report = self.run_cli("--framework", "vitest")
        self.assertEqual((report["passed"], report["failed"], report["files"]), (24, 2, 26), report["errors"])
        self.assertEqual(sorted(Path(e.split(" > ")[0]).name for e in report["errors"]), ["g0.test.ts", "g1.test.ts"])
        stuck.unlink()
        report = self.run_cli("--framework", "vitest", "--serial")
        self.assertEqual((report["passed"], report["failed"], report["files"]), (24, 1, 25), report["errors"])
        # Shared sources never outlive an edit.
        self.write("lazy.ts", "export const lazy = 2")
        report = self.run_cli("--framework", "vitest")
        self.assertEqual((report["passed"], report["failed"]), (0, 25))

    def test_reused_vms_isolate_lowered_groups(self):
        self.write("shared.ts", "import {AsyncLocalStorage} from 'node:async_hooks'\nexport const store = new AsyncLocalStorage(), state = {n: 0}")
        for i in range(20):
            self.write(
                f"f{i:02}.test.ts",
                f"""import {{test, expect}} from 'vitest'
                import {{store, state}} from './shared'
                test('fresh', async () => {{
                  expect([state.n++, globalThis.leak]).toEqual([0, undefined])
                  globalThis.leak = {i}
                  expect(await store.run({i}, async () => {{ await null; return store.getStore() }})).toBe({i})
                }})""",
            )
        self.write("plain.test.ts", "import {test, expect} from 'vitest'; test('native', () => expect((async () => {}).constructor.name).toBe('AsyncFunction'))")
        first = self.run_cli()
        self.assertEqual((first["passed"], first["failed"]), (21, 0), first["errors"])
        # Each group compiles the shared module once.
        self.assertLess(first["compiled"], 30)
        self.assertEqual(self.run_cli()["compiled"], 0)
        self.write("shared.ts", "export const store = {run: (n) => -1}, state = {n: 0}")
        self.assertEqual(self.run_cli()["failed"], 20)

    def test_first_classes_in_parallel_files(self):
        for i in range(16):
            self.write(f"{i}.test.ts", "class A {} test('a', () => { new A() })")
        for _ in range(15):
            self.assertEqual(self.run_cli()["passed"], 16)


if __name__ == "__main__":
    unittest.main()
