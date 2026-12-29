"""Files of one run share parsed sources, but nothing else."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class SharedSources(unittest.TestCase):
    def run_files(self, files, *options, tool="bloodtest"):
        """Serial and parallel runs must agree. Return the report and the exit status."""
        with TemporaryDirectory() as home:
            for name, source in files.items():
                path = Path(home, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source)
            tests = sorted(name for name in files if ".test." in name)
            command = [ROOT / "bloodtest", "--blood"] if tool == "bloodtest" else [ROOT / "bloodjs", "--test"]
            reports = []
            for mode in (["--serial"], []):
                result = subprocess.run(
                    [*command, "--json", *mode, *options, *tests], cwd=home,
                    env={"HOME": home, "PATH": ""}, text=True, capture_output=True, timeout=60,
                )
                self.assertTrue(result.stdout, result)
                report = json.loads(result.stdout)
                reports.append((report["passed"], report["failed"], result.returncode, sorted(map(str, report.get("errors", [])))))
        self.assertEqual(reports[0], reports[1])
        return reports[0]

    def test_module_state_stays_private_to_each_file(self):
        case = """
            import { test, expect } from "vitest";
            import { next, list } from "./counter";
            test("starts fresh", () => {
                expect(next()).toBe(1);
                expect(next()).toBe(2);
                list.push(1);
                expect(list).toEqual([1]);
            });
        """
        files = {f"case{i}.test.ts": case for i in range(12)}
        files["counter.ts"] = "let count = 0; export const list: number[] = []; export const next = () => ++count;"
        self.assertEqual(self.run_files(files)[:3], (12, 0, 0))

    def test_each_file_links_its_own_mocks(self):
        plain = """
            import { test, expect } from "vitest";
            import { twice } from "./middle";
            test("real", () => expect(twice()).toBe(2));
        """
        mocked = """
            import { test, expect, vi } from "vitest";
            import { twice } from "./middle";
            vi.mock("./value", () => ({ value: () => 21 }));
            test("mocked", () => expect(twice()).toBe(42));
        """
        files = {"a.test.ts": plain, "b.test.ts": mocked, "c.test.ts": plain, "d.test.ts": mocked}
        files["middle.ts"] = "import { value } from './value'; export const twice = () => value() * 2;"
        files["value.ts"] = "export const value = () => 1;"
        self.assertEqual(self.run_files(files)[:3], (4, 0, 0))

    def test_a_syntax_error_fails_every_importer(self):
        case = "import { test } from 'vitest'; import './broken'; test('never', () => {});"
        files = {"a.test.ts": case, "b.test.ts": case, "broken.ts": "export const = 1;"}
        passed, failed, status, errors = self.run_files(files)
        self.assertEqual((passed, failed, len(errors)), (0, 2, 2))
        self.assertNotEqual(status, 0)
        self.assertTrue(all("broken.ts" in error for error in errors), errors)

    def test_commonjs_exports_stay_private_to_each_file(self):
        # The CommonJS sources are read by both import and require. The first
        # file imports nothing, and empty.js takes the empty export shortcut.
        files = {
            "a.test.mjs": "import { test, expect } from 'vitest'; export const ready = 1; test('entry', () => expect(ready).toBe(1));",
            "b.test.mjs": "import { test, expect } from 'vitest'; import empty from './empty.js'; import value from './value.js';"
                          "test('cjs', () => { expect(empty).toEqual({}); expect(value.n).toBe(3); });",
            "c.test.mjs": "import { test, expect } from 'vitest'; import value from './value.js'; import empty from './empty.js';"
                          "test('cjs', () => { value.n++; expect(value.n).toBe(4); expect(empty).toEqual({}); });",
            "empty.js": "module.exports = {};",
            "value.js": "const empty = require('./empty.js'); module.exports = { n: 3, empty };",
        }
        self.assertEqual(self.run_files(files), (3, 0, 0, []))


if __name__ == "__main__":
    unittest.main()
