"""Files of one run share parsed sources, but nothing else."""

import json
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODTEST = Path(__file__).resolve().parents[1] / "bloodtest"


class SharedSources(unittest.TestCase):
    def run_files(self, files, links=()):
        """Every mode must agree. Return the report and the exit status."""
        with TemporaryDirectory() as home:
            for name, source in files.items():
                path = Path(home, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source)
            for name, target in links:
                Path(home, name).symlink_to(target)
            tests = sorted(name for name in files if ".test." in name)
            reports = []
            for mode in (["--serial"], []):
                result = subprocess.run(
                    [BLOODTEST, "--blood", "--json", *mode, *tests], cwd=home,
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

    def test_a_source_rewritten_during_the_run_is_read_again(self):
        # The new text has the same length, so only the metadata tells. The
        # first file waits until this process has changed the source.
        files = {
            "a.test.ts": """
                import { test } from "vitest";
                import { existsSync } from "node:fs";
                import "./value";
                test("wait", async () => {
                    while (!existsSync("changed")) await new Promise(done => setTimeout(done, 5));
                });
            """,
            "b.test.ts": """
                import { test, expect } from "vitest";
                import { value } from "./value";
                test("value", () => expect(value).toBe(2));
            """,
            "value.ts": "export const value = 1;",
        }
        with TemporaryDirectory() as home:
            for name, source in files.items():
                Path(home, name).write_text(source)
            with subprocess.Popen(
                [BLOODTEST, "--blood", "--serial", "a.test.ts", "b.test.ts"], cwd=home,
                env={"HOME": home, "PATH": ""}, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            ) as process:
                time.sleep(0.5)  # An early write would only weaken the test, not break it.
                Path(home, "value.ts").write_text("export const value = 2;")
                Path(home, "changed").touch()
                output, _ = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, output)

    def test_linked_directories_resolve_to_one_module(self):
        # link/../ names the parent of the target, not the parent of the link.
        case = """
            import { test, expect } from "vitest";
            import { list } from "./src/list";
            import { list as linked } from "./link/list";
            import { list as file } from "./file";
            import { where } from "./link/../where";
            import { back } from "./link/deep/back";
            test("same", () => {
                list.push(1);
                expect(linked).toBe(list);
                expect(file).toBe(list);
                expect(back).toBe(list);
                expect(where).toBe("inside");
            });
        """
        files = {
            "a.test.ts": case, "b.test.ts": case,
            "where.ts": "export const where = 'outside';",
            "pkg/where.ts": "export const where = 'inside';",
            "pkg/src/list.ts": "export const list: number[] = [];",
            "pkg/src/deep/back.ts": "export { list as back } from '../../src/list';",
        }
        links = [("src", "pkg/src"), ("link", "pkg/src"), ("file.ts", "pkg/src/list.ts")]
        self.assertEqual(self.run_files(files, links), (2, 0, 0, []))


if __name__ == "__main__":
    unittest.main()
