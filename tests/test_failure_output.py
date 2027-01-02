"""Failure text is shared by the terminal and JSON. Source excerpts are not."""
import json
import os
from pathlib import Path
import pty
import subprocess
from tempfile import TemporaryDirectory
import unittest

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
ENGINES = ("--native", "--blood", "--hybrid")


class FailureOutput(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "sample.test.ts"
        self.env = {**os.environ, "XDG_CACHE_HOME": tmp.name}

    def cli(self, *args):
        proc = subprocess.run([BIN, *args, self.path], cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 1, proc)
        self.assertNotIn("\x1b", proc.stdout + proc.stderr)
        return proc

    def failures(self, engine, count):
        proc = self.cli(engine, "--json")
        report = json.loads(proc.stdout)
        self.assertEqual(report["failed"], count, report)
        errors = report["errors"]
        self.assertEqual(len(errors), count, report)
        terminal = self.cli(engine).stderr
        self.assertEqual(terminal.count("FAIL "), count, terminal)
        for error in errors:
            self.assertIn("FAIL " + error + "\n", terminal)
            self.assertNotIn(" | ", error)
            self.assertNotRegex(error, r"\n(?:check@|apply@|@)|runtime\.js")
        return errors, terminal

    def test_original_frames_across_imports_and_await(self):
        lib = self.root / "lib.ts"
        lib.write_text("""export type Options = {
  id: number;
  name?: string;
};
export function boom(n: number): never {
  const message = "boom " + n;
  throw new Error(message);
}

export async function later() {
  await Promise.resolve();
  throw new Error("after await");
}
""")
        self.path.write_text("""import {
  boom,
  later,
} from "./lib";
import { test } from "bun:test";
test("sync", () => boom(5));
test("async", async () => await later());
""")
        for engine in ENGINES:
            with self.subTest(engine=engine):
                (sync, later), terminal = self.failures(engine, 2)
                self.assertTrue(sync.startswith(f"{self.path} > sync: "), sync)
                self.assertIn("Error: boom 5", sync)
                frames = sync.split("\n    at ")[1:]
                self.assertTrue(frames[0].startswith(f"boom ({lib}:7:"), sync)
                self.assertIn(f"{self.path}:6:", frames[1])
                self.assertIn(f"    at later ({lib}:12:", later)
                self.assertIn("Error: after await", later)
                self.assertIn("> 7 |   throw new Error(message);", terminal)
                self.assertIn("  5 | export function boom", terminal)
                self.assertIn("  10 | export async function later", terminal)
                self.assertIn('> 12 |   throw new Error("after await");', terminal)
                self.assertIn("^", terminal)

        # Counters must not move a position.
        for engine in ENGINES:
            with self.subTest(engine=engine, coverage=True):
                sync, later = json.loads(self.cli(engine, "--coverage", "--json").stdout)["errors"]
                self.assertIn(f"    at boom ({lib}:7:", sync)
                self.assertIn(f"{self.path}:6:", sync)
                self.assertIn(f"    at later ({lib}:12:", later)

        # A dynamic import takes the separate module loader, not the bundle.
        self.path.write_text("""import { test } from "bun:test";
test("dynamic", async () => {
  const lib = await import("./lib");
  lib.boom(5);
});
""")
        (error,), _ = self.failures("--native", 1)
        self.assertIn(f"    at boom ({lib}:7:", error)
        self.assertIn(f"{self.path}:4:", error)

    def test_rewritten_modules_keep_exact_positions(self):
        (self.root / "lib.ts").write_text("export const value: number = 1;\n")
        body = """
type Row = {
  id: number;
};
const load = () => import("./lib");
const same = (row: Row) => { expect(row.id).toBe(0); };
test("first", async () => {
  await load(); const ä = "ä"; expect(ä + 1).toBe(2);
});
test("second", () => expect(
  3).toBe(4));
test("third", () => same({ id: 5 }));
const before = 1;
"""
        # A mock is hoisted, an import() reprints the module.
        mock = 'vi.mock("./lib", () => ({ value: 2 }));\n'
        for options, source in (((), 'import { test, expect } from "bun:test";\n' + body),
                                (("--framework", "vitest"), 'import { test, expect } from "bun:test";\n' + body),
                                ((), 'import { test, expect, vi } from "vitest";\n' + body + mock)):
            self.path.write_text(source)
            with self.subTest(options=options, source=source):
                first, second, third = json.loads(self.cli("--native", *options, "--json").stdout)["errors"]
                self.assertRegex(first, rf"at {self.path}:9:\d+$")
                self.assertRegex(second, rf"at {self.path}:1[12]:\d+$")
                self.assertIn(f"at {self.path}:7:", third)
                self.assertRegex(third, rf"at {self.path}:13:\d+$")

    def test_comparisons_and_limits(self):
        self.path.write_text("""import { test, expect } from "bun:test";
import assert from "node:assert/strict";
const a = {v: {a: 1}, list: [1, 2, 3]};
const b = {v: {a: 2}, list: [1, 3]};
test("primitive", () => expect(1).toBe(2));
test("equal", () => expect(a).toEqual(b));
test("strict", () => expect(a).toStrictEqual(b));
test("subset", () => expect(a).toMatchObject(b));
test("identity", () => expect(a).toBe(b));
test("node", () => assert.deepStrictEqual(a, b));
test("large", () => expect({a:"x".repeat(100000)}).toEqual({a:"y".repeat(100000)}));
""")
        for engine in ENGINES:
            with self.subTest(engine=engine):
                errors, _ = self.failures(engine, 7)
                self.assertIn("expected 1 toBe 2", errors[0])
                self.assertNotIn("- Expected", errors[0])
                self.assertIn(" toEqual ", errors[1].splitlines()[0])
                for n, error in enumerate(errors[1:6], 6):
                    self.assertIn("\n- Expected\n+ Received\n", error)
                    self.assertRegex(error, r'\n- +"a": 2')
                    self.assertRegex(error, r'\n\+ +"a": 1')
                    self.assertRegex(error, r'\n\+ +2,')
                    self.assertIn(f"{self.path}:{n}:", error)
                self.assertIn("...", errors[-1])
                self.assertLess(len(errors[-1]), 8192)

    def test_stack_read_by_user_code_is_unchanged(self):
        self.path.write_text("""import { test, expect } from "bun:test";
function read(): void {
  try { expect({n: 1}).toEqual({n: 2}); }
  catch (error) {
    console.log(error.stack);
    throw error;
  }
}
test("caught", read);
""")
        for engine in ("--native", "--blood"):
            with self.subTest(engine=engine):
                report = json.loads(self.cli(engine, "--json").stdout)
                log, = report["logs"]
                error, = report["errors"]
                self.assertNotIn("- Expected", log)
                self.assertIn("read@" if engine == "--native" else "    at read (", log)
                self.assertIn("- Expected", error)
                self.assertIn(f"    at read ({self.path}:3:", error)

    def test_colors_only_on_terminal(self):
        self.path.write_text('test("color", () => expect([1]).toEqual([2]));')
        for engine in ("--native", "--blood"):
            for disabled in (False, True):
                env = self.env.copy()
                env.pop("NO_COLOR", None)
                if disabled:
                    env["NO_COLOR"] = "1"
                master, slave = pty.openpty()
                try:
                    proc = subprocess.run([BIN, engine, self.path], env=env, cwd=self.root,
                                          stdout=subprocess.PIPE, stderr=slave, timeout=20)
                    self.assertEqual(proc.returncode, 1)
                    output = os.read(master, 4096)
                    self.assertIn(b"- Expected", output)
                    self.assertEqual(b"\x1b[" in output, not disabled, output)
                finally:
                    os.close(slave)
                    os.close(master)
