"""Native watch regressions against the built CLI."""

import json
import os
import select
import subprocess as sp
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


@unittest.skipUnless(sys.platform in ("darwin", "linux"), "requires native Bloodtest")
class Watch(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.test = self.root / "case.test.ts"
        self.package = self.root / "node_modules" / "watch-fixture"

    def start(self, *roots, hot=True):
        self.pending = b""
        self.proc = sp.Popen(
            [BIN, "--native", "--watch", *(["--hot"] if hot else []), "--json", *roots],
            cwd=self.root,
            stdin=sp.DEVNULL,
            stdout=sp.PIPE,
        )
        self.addCleanup(self.stop)

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=1)
        except sp.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=2)
        finally:
            self.proc.stdout.close()

    def report(self, passed, failed, unchanged=0):
        # Bound the entire read, including partial lines, and retain extra reports.
        end = monotonic() + 5
        out = self.proc.stdout
        while b"\n" not in self.pending:
            left = end - monotonic()
            if left <= 0 or not select.select([out], [], [], left)[0]:
                self.fail(f"Timed out waiting for watch report ({passed=}, {failed=})")
            chunk = os.read(out.fileno(), 4096)
            if not chunk:
                self.fail(f"watcher exited with status {self.proc.poll()}")
            self.pending += chunk
        line, _, self.pending = self.pending.partition(b"\n")
        r = json.loads(line)
        self.assertEqual(r["engine"], "blood")
        self.assertEqual(
            (r["passed"], r["failed"], r["unchanged_files"]),
            (passed, failed, unchanged),
            r,
        )
        self.assertEqual(len(r["errors"]), failed, r)
        return r["errors"]

    def replace(self, path, text):
        staged = self.root / ".next"
        staged.write_text(text)
        staged.replace(path)

    def test_isolated_watch_switches_the_first_affected_file(self):
        body = """
          test("fresh", () => {
            expect(globalThis.previous).toBeUndefined();
            globalThis.previous = true;
            expect(n).toBe(1);
          });
        """
        other = self.root / "other.test.ts"
        for path in (self.test, other):
            path.write_text("const n = 1;" + body)
        self.start(hot=False)
        self.report(2, 0)
        # A file initially run by another worker can borrow the standby VM.
        for path in (other, self.test, other):
            self.replace(path, "const n = 2;" + body)
            error, = self.report(0, 1, unchanged=1)
            self.assertIn(path.name, error)
            self.assertIn("expected 2 toBe 1", error)
            self.replace(path, "const n = 1;" + body)
            self.report(1, 0, unchanged=1)

    def test_in_place_save_does_not_run_truncated_dependency(self):
        dependency = self.root / "value.ts"
        dependency.write_text("export const n=1")
        self.test.write_text('import {n} from "./value"; test("n",()=>expect(n).toBe(1))')
        self.start()
        self.report(1, 0)
        with dependency.open("w") as out:
            sleep(0.012)
            out.write("export const n=2")
        self.assertIn("expected 2 toBe 1", self.report(0, 1)[0])
        # A genuinely empty file still invalidates its importer.
        dependency.write_text("")
        self.assertIn("expected undefined toBe 1", self.report(0, 1)[0])
        dependency.write_text("export const n=1")
        self.report(1, 0)

    def test_raw_asset_and_source_have_distinct_slots(self):
        dep = self.root / "dep.ts"
        dep.write_text("export const n = 1")
        self.test.write_text("""
          import {n} from './dep.ts';
          import text from './dep.ts?raw';
          test('same file',()=>expect(text).toBe('export const n = ' + n));
        """)
        self.start()
        self.report(1, 0)
        self.replace(dep, "export const n = 2")
        self.report(1, 0)
        self.replace(dep, "export const n = 2;")
        self.assertIn("same file", self.report(0, 1)[0])
        self.replace(dep, "export const n = 3")
        self.report(1, 0)

    def watch_package(self):
        self.test.write_text(
            'import {n} from "watch-fixture"; test("package",()=>expect(n).toBe(1))'
        )
        self.start()
        self.report(1, 0)

    def test_optional_require_can_be_installed_and_removed(self):
        self.test.write_text("""
          test("optional", () => {
            let actual;
            try { actual = require("watch-fixture").n; }
            catch (e) { if (e.code !== "MODULE_NOT_FOUND") throw e; }
            expect(actual).toBeUndefined();
          });
        """)
        self.start()
        self.report(1, 0)
        stage = self.root / ".prepared"
        stage.mkdir()
        (stage / "index.js").write_text("exports.n = 1")
        self.package.parent.mkdir()
        stage.rename(self.package)
        self.assertIn("expected 1 toBe undefined", self.report(0, 1)[0])
        self.package.rename(stage)
        self.report(1, 0)

    def test_package_entry_changes_with_both_targets_present(self):
        self.package.mkdir(parents=True)
        (self.package / "good.js").write_text("export const n=1")
        (self.package / "bad.js").write_text("export const n=2")
        manifest = self.package / "package.json"
        manifest.write_text('{"main":"good.js"}')
        self.watch_package()
        self.replace(manifest, '{"main":"bad.js"}')
        self.assertIn("expected 2 toBe 1", self.report(0, 1)[0])
        self.replace(manifest, '{"main":"good.js"}')
        self.report(1, 0)

    def test_runtime_file_reads_include_missing_files(self):
        self.test.write_text(
            'import { readFileSync, existsSync } from "node:fs";'
            'test("read", () => { expect(existsSync("value")).toBe(true);'
            'expect(readFileSync("value", "utf8")).toBe("ok") });'
        )
        self.start()
        self.report(0, 1)
        path = self.root / "value"
        self.replace(path, "ok")
        self.report(1, 0)
        self.replace(path, "no")
        self.report(0, 1)
        self.replace(path, "ok")
        self.report(1, 0)

    def test_svelte_compiler_is_a_dependency_of_each_component(self):
        pkg = self.root / "node_modules" / "svelte"
        compiler = pkg / "compiler" / "index.js"
        compiler.parent.mkdir(parents=True)
        (pkg / "package.json").write_text("{}")
        (self.root / "A.svelte").write_text("<p/>")
        self.test.write_text(
            'import value from "./A.svelte"; test("component", () => expect(value).toBe(1))'
        )
        source = 'exports.compile = () => ({js:{code:"export default 1"}})'
        compiler.write_text(source)
        self.start()
        self.report(1, 0)
        self.replace(compiler, source.replace("default 1", "default 2"))
        self.assertIn("expected 2 toBe 1", self.report(0, 1)[0])
        self.replace(compiler, source)
        self.report(1, 0)

    def test_missing_package_recovers_without_touching_importer(self):
        self.package.mkdir(parents=True)
        (self.package / "index.js").write_text("export const n=1")
        self.watch_package()
        removed = self.package.rename(self.root / ".removed")
        self.assertIn("Cannot resolve watch-fixture", self.report(0, 1)[0])
        removed.rename(self.package)
        self.report(1, 0)

    def test_explicit_root_disappears_then_returns(self):
        self.test.write_text('test("present",()=>{})')
        self.start(self.test)
        self.report(1, 0)
        removed = self.test.rename(self.root / ".removed")
        self.assertIn(self.test.name, self.report(0, 1)[0])
        # A missing root should stay quiet through the next 500 ms rescan.
        self.assertFalse(
            self.pending or select.select([self.proc.stdout], [], [], 1)[0],
            "Repeated error for the same missing root",
        )
        removed.rename(self.test)
        self.report(1, 0)

    def test_directory_import_ignores_sibling_replacement(self):
        lib = self.root / "lib"
        lib.mkdir()
        (lib / "index.ts").write_text("export const n=1")
        sibling = lib / "sibling.ts"
        sibling.write_text("export const n=1")
        self.test.write_text(
            'import {n} from "./lib"; test("index",()=>expect(n).toBe(1))'
        )
        (self.root / "other.test.ts").write_text(
            'import {n} from "./lib/sibling"; test("sibling",()=>expect(n).toBe(1))'
        )
        self.start()
        self.report(2, 0)
        self.replace(sibling, "export const n=2")
        self.assertIn("expected 2 toBe 1", self.report(0, 1, unchanged=1)[0])
        self.replace(sibling, "export const n=1")
        self.report(1, 0, unchanged=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
