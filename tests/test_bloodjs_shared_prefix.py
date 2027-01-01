"""Files that reuse the syntax tree of an earlier file run as if alone.

A worker keeps the nodes of shared modules for its next test file. Nothing
that a file does to its modules may reach another file, and neither node
numbers nor leftover modules may show in results, sources or stack traces.
"""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BLOODTEST = Path(__file__).resolve().parents[1] / "bloodtest"

MODULES = {
    "src/state.ts": """// state
let count = 0;
export const seen: string[] = [];
export function next(name: string): number { seen.push(name); return ++count; }
export class Box<T> {
  static made = 0;
  #value: T;
  constructor(value: T) { this.#value = value; Box.made++; }
  get(): T { return this.#value; }
}
export function fail(reason: string): never {
  throw new Error(reason);
}
""",
    "src/math.ts": """import { next } from "./state";
export const sum = (list: number[]): number => { let all = 0; for (const n of list) all += n; return all; };
export const ticket = (name: string) => `${name}:${next(name)}`;
""",
    # import() and require are linked for each file on its own.
    "src/later.ts": """export const later = async () => (await import("./math")).sum([1, 2, 3]);
export const paths = () => typeof require;
""",
    "src/index.ts": 'export * from "./state";\nexport * from "./math";\nexport * from "./later";\n',
    "src/other.ts": "export function other() { return [3, 2, 1].map(n => () => n).map(f => f()).join(); }\n",
}

COMMON = """
  expect(ticket("a")).toBe("a:1");
  expect(new Box(4).get()).toBe(4);
  expect(Box.made).toBe(1);
  expect(seen).toEqual(["a"]);
  Box.made = 50; seen.length = 0; (Box as any).extra = true; (Box.prototype as any).get = () => 0;
"""


def entries():
    """Graphs of different size and order, so that no node number repeats."""
    files = {}
    for i in range(24):
        pad = "void [1, 2, 3].map(n => n + 1);\n" * (i * 7 % 11)
        kind = i % 6
        if kind == 0:
            body = ('import { ticket, Box, seen, later } from "../src/index";\n' + pad +
                    f'test("index", async () => {{ expect((Box as any).extra).toBeUndefined(); {COMMON} expect(await later()).toBe(6); }});')
        elif kind == 1:
            body = ('import { other } from "../src/other";\nimport { ticket } from "../src/math";\nimport { Box, seen } from "../src/state";\n' + pad +
                    f'test("parts", () => {{ {COMMON} expect(other()).toBe("3,2,1"); }});')
        elif kind == 2:
            body = ('import { fail, next } from "../src/state";\n' + pad +
                    'test("sources", () => { expect(next.toString()).toBe("function next(name) { seen.push(name); return ++count; }"); '
                    'let stack = ""; try { fail("x") } catch (e) { stack = (e as Error).stack! } console.log(stack); fail("seen"); });')
        elif kind == 3:
            body = ('import { ticket, sum } from "../src/math";\n' + pad +
                    'vi.mock("../src/state", () => ({ next: () => 40 }));\n'
                    'test("mocked", () => { expect(ticket("m")).toBe("m:40"); expect(sum([1, 2])).toBe(3); });')
        elif kind == 4:
            body = pad + 'test("dynamic", async () => { const m = await import("../src/index"); expect(m.ticket("d")).toBe("d:1"); m.seen.push("x"); });'
        else:
            body = ('import { missing } from "../src/absent";\n' if i % 12 == 5 else 'import { sum } from "../src/math";\n') + pad + 'test("sum", () => { expect(sum([2, 2])).toBe(4); });'
        files[f"test/f{i:02}.test.ts"] = 'import { test, expect, vi } from "vitest";\n' + body + "\n"
    return files


class SharedPrefix(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, files):
        for name, source in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")

    def run_files(self, *args):
        proc = subprocess.run([BLOODTEST, "--blood", "--json", "--test-ids", *args], cwd=self.root,
                              capture_output=True, text=True, timeout=60)
        data = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 1 if data["failed"] else 0, data)
        return data

    def test_batches_report_what_single_files_report(self):
        self.compare()

    def test_configured_project(self):
        self.write({"vitest.config.ts": """import { defineConfig } from "vitest/config";
export default defineConfig({ test: { globals: true, include: ["test/*.test.ts"] } });
"""})
        self.compare("--config", "vitest.config.ts")

    def compare(self, *config):
        files = entries()
        self.write(MODULES)
        self.write(files)
        # A single file never starts with the modules of another one.
        alone = {name: self.run_files(*config, name) for name in files}
        self.assertEqual(sum(r["passed"] for r in alone.values()), 18)
        self.assertEqual(sum(r["failed"] for r in alone.values()), 6)
        self.assertTrue(any("state.ts:12" in line for line in alone["test/f02.test.ts"]["logs"]), alone["test/f02.test.ts"])
        for flags in (["--serial"], []):
            with self.subTest(flags=flags):
                batch = self.run_files(*config, *flags, *files)
                for key in ("passed", "failed", "skipped"):
                    self.assertEqual(batch[key], sum(r[key] for r in alone.values()), batch["errors"])
                for key in ("errors", "logs"):
                    self.assertEqual(sorted(batch[key]), sorted(x for r in alone.values() for x in r[key]))

    def test_known_paths_follow_their_directory_and_written_files(self):
        self.write({f"{d}/value.js": f'export const value = "{d}";' for d in ("a", "b")})
        self.write({f"{d}/{n}.test.ts": f"""import {{ test, expect }} from "vitest"; import {{ value }} from "./value";
test("value", () => {{ expect(value).toBe("{d}"); }});""" for d in ("a", "b") for n in range(3)})
        for flags in (["--serial"], []):
            with self.subTest(flags=flags):
                data = self.run_files(*flags, "a", "b")
                self.assertEqual((data["passed"], data["failed"]), (6, 0), data)
        # The second file finds what the first one wrote, as if it ran alone.
        self.write({"c/value.js": 'export const value = "old";'})
        self.write({f"c/{n}.test.ts": """import { test, expect } from "vitest"; import { writeFileSync } from "node:fs";
import { value } from "./value";
test("value", () => { console.log(value); writeFileSync(new URL("./value.ts", import.meta.url), 'export const value = "new";'); });""" for n in range(2)})
        data = self.run_files("--serial", "c")
        self.assertEqual((data["passed"], [line.split(" > ")[1] for line in data["logs"]]), (2, ["old", "new"]), data)

    def test_every_worker_looks_again_after_a_write(self):
        # A worker may load value.js once, and then waits for value.ts. All
        # that it loads later has to come from there, also while the file that
        # wrote it still runs.
        self.write({"d/value.js": 'export const value = "old";'})
        workers = os.cpu_count() or 1
        count = 2 * workers + 2
        self.write({f"d/{n:03}.test.ts": f"""import {{ test, expect }} from "vitest"; import {{ existsSync, writeFileSync }} from "node:fs";
import {{ value }} from "./value";
const file = new URL("./value.ts", import.meta.url), late = existsSync(file), wait = ms => new Promise(done => setTimeout(done, ms));
test("value", async () => {{
  console.log(value);
  if ({n} === 0) {{ await wait(300); writeFileSync(file, 'export const value = "new";'); await wait(400); }}
  else if (!late) {{ while (!existsSync(file)) await wait(10); await wait(50); }}
}});""" for n in range(count)})
        data = self.run_files("d")
        self.assertEqual((data["passed"], data["failed"]), (count, 0), data["errors"][:3])
        values = [line.split(" > ")[1] for line in data["logs"]]
        self.assertEqual(len(values), count)
        self.assertLessEqual(set(values), {"old", "new"})
        self.assertLessEqual(values.count("old"), workers)

    def test_node_limit_ignores_modules_of_other_files(self):
        # Each file fits on its own, whatever its worker holds from others.
        wide = "export const a = [" + "0," * 120000 + "];\nexport function size() { return a.length; }\n"
        self.write({f"src/wide{i}.ts": wide for i in range(4)})
        self.write({f"test/w{i}.test.ts": f"""import {{ test, expect }} from "vitest";
import {{ size }} from "../src/wide{i % 4}";
test("size", () => {{ expect(size()).toBe(120000); }});
""" for i in range(12)})
        for flags in (["--serial"], []):
            with self.subTest(flags=flags):
                data = self.run_files(*flags, "test")
                self.assertEqual((data["passed"], data["failed"]), (12, 0), data)


if __name__ == "__main__":
    unittest.main()
