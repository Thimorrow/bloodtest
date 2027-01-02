"""Exercise the batch CLI in a checkout with no compiled binaries."""
import json
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOL = Path(__file__).resolve().parents[1] / "tools/test_batch.py"


class TestBatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "tests").mkdir()
        self.report = self.root / "build/test-results.json"

    def invoke(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=self.root,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def test_batch_continues_and_reruns_only_failures(self):
        names = ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]
        for name in names:
            (self.root / name).write_text("raise RuntimeError('probe')\n")
        (self.root / names[1]).write_text("# no tests\n")
        result = self.invoke("affected", "--jobs", "1", *names)
        self.assertEqual(result.returncode, 1, result.stdout)
        statuses = json.loads(self.report.read_text())
        self.assertEqual([statuses[n]["status"] for n in names], ["failed", "empty", "failed"])
        for name in names:
            (self.root / name).write_text("import unittest\nclass Case(unittest.TestCase):\n"
                                          "    def test_ok(self): pass\n")
        result = self.invoke("failed")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(set(json.loads(self.report.read_text())), {names[0], names[2]})
        self.assertNotEqual(self.invoke("failed").returncode, 0)

    def test_legacy_empty_summary_is_specific_to_successful_discovery(self):
        run = runpy.run_path(str(TOOL))["run"]
        empty = b"---\r\nRan 0 tests in 0.000s\r\n\r\nOK\r\n"
        with patch("subprocess.run") as invoke:
            invoke.return_value = subprocess.CompletedProcess([], 0, stdout=empty)
            self.assertEqual(run("tests/test_empty.py")[1]["status"], "empty")
            self.assertEqual(run("go")[1]["status"], "passed")
            invoke.return_value = subprocess.CompletedProcess([], 1, stdout=empty)
            self.assertEqual(run("tests/test_bad.py")[1]["status"], "failed")
            invoke.return_value = subprocess.CompletedProcess([], 0, stdout=empty + b"Ran 1 test in 0.1s\n\nOK\n")
            self.assertEqual(run("tests/test_real.py")[1]["status"], "passed")

    def test_missing_selection_cannot_pass(self):
        (self.root / "tests/test_real.py").touch()
        self.assertNotEqual(self.invoke("affected", "tests/test_missing.py").returncode, 0)
        self.assertFalse(self.report.exists())
        result = self.invoke("failed")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No completed batch", result.stdout)

    def test_shared_helpers_include_transitive_consumers(self):
        dependents = runpy.run_path(str(TOOL))["dependent_files"]
        paths = {}
        for module, content in {
            "test_base": "import test_child",
            "test_child": "from tests.test_base import Base",
            "test_leaf": "import test_child as shared",
            "test_other": "import test_base_extra",
        }.items():
            path = self.root / "tests" / (module + ".py")
            path.write_text(content)
            paths[module] = str(path)
        self.assertEqual(dependents({paths["test_base"]}, set(paths.values())),
                         sorted(paths[n] for n in ("test_base", "test_child", "test_leaf")))
