"""The large profile can load wide dependency trees without dropping limits."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ModuleLimits(unittest.TestCase):
    def test_graph_node_budget_still_applies_in_large_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "graph.test.js"
            for i in range(21):
                (root / f"part{i}.js").write_text("0;\n" * 100000)
            for count, large, fail in [(3, False, 1), (3, True, 0), (21, True, 1)]:
                imports = "".join(f'import "./part{i}.js";\n' for i in range(count))
                path.write_text(imports + 'import {test, expect} from "vitest";\n'
                                'test("loaded", () => expect(true).toBe(true));')
                flags = ["--large"] if large else []
                proc = subprocess.run([ROOT / "bloodjs", "--test", "--json", "--serial", *flags, path.name],
                                      cwd=root, env={"PATH": "", "HOME": tmp},
                                      text=True, capture_output=True, timeout=30)
                data = json.loads(proc.stdout)
                self.assertEqual((proc.returncode, data["passed"], data["failed"]), (fail, 1-fail, fail), data)
                if fail:
                    self.assertIn("Program too large", data["errors"][0])

    def test_large_initializers_still_have_a_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "setup.test.js"
            for count, large, fail in [(500000, False, 1), (500000, True, 0), (1000000000, True, 1)]:
                path.write_text('import {test, expect} from "vitest";\n'
                                f'let n = 0; for (let i=0; i<{count}; i++) n += 1;\n'
                                f'test("count", () => expect(n).toBe({count}));')
                flags = ["--large"] if large else []
                proc = subprocess.run([ROOT / "bloodjs", "--test", "--json", *flags, path.name],
                                      cwd=root, env={"PATH": "", "HOME": tmp},
                                      text=True, capture_output=True, timeout=60)
                data = json.loads(proc.stdout)
                self.assertEqual((proc.returncode, data["passed"], data["failed"]), (fail, 1-fail, fail), data)
                if fail:
                    self.assertIn("execution limit exceeded", data["errors"][0])

    def test_graph_limits_and_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = root / "case.test.js"
            for i in range(513):
                (root / f"part{i}.js").write_text(f"export const n = {i};")
            imports = "".join(f'import "./part{i}.js";\n' for i in range(512))

            def check(tool, large, expected, error=None):
                entry.write_text(imports + 'import {n} from "./part512.js";\n'
                                 'import {test, expect} from "vitest";\n'
                                 f'test("last module", () => expect(n).toBe({expected}));')
                flags = ["--test"] if tool == "bloodjs" else ["--blood"]
                if large:
                    flags.append("--large")
                result = subprocess.run([ROOT / tool, *flags, "--serial", "--json", entry.name],
                                        cwd=root, env={"PATH": "", "HOME": tmp},
                                        text=True, capture_output=True, timeout=30)
                report = json.loads(result.stdout)
                failed = int(error is not None)
                self.assertEqual(result.returncode, failed, result)
                self.assertEqual((report["engine"], report["files"], report["passed"],
                                  report["failed"], report["skipped"]),
                                 ("bloodjs", 1, 1 - failed, failed, 0), report)
                if error:
                    self.assertIn(error, report["errors"][0])

            for tool in ("bloodjs", "bloodtest"):
                check(tool, False, 512, "Module graph too large")
                check(tool, True, 513, "last module")
                check(tool, True, 512)
