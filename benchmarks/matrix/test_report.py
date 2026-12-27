"""Exercise the offline CLI with isolated, synthetic results."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROW = dict(project="alpha", revision="abc", reference="node", engine="blood",
           status="match", tests=42, detail="first group")


class ReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "matrix"
        self.root.mkdir()
        shutil.copy(Path(__file__).with_name("report.py"), self.root)

    def write(self, name, rows):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        path = folder / "results.json"
        path.write_text(json.dumps(rows), encoding="utf-8")
        return path

    def cli(self, *args):
        return subprocess.run([sys.executable, "matrix/report.py", *args],
                              cwd=self.root.parent, capture_output=True, text=True)

    def test_mixed_projects(self):
        self.write("z", [dict(ROW, status="blocked", detail="other mode"),
                         dict(ROW, project="beta", status="mismatch"),
                         dict(ROW, project="beta", status="blocked")])
        self.write("a #1", [ROW, dict(ROW, project="gamma", extra=True),
                            dict(ROW, project="gamma", detail="a|b\r\n<x>")])
        result = self.cli("--expect-projects", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout
        self.assertEqual(output, self.cli().stdout)
        self.assertIn("Projects: 3. All rows match: 1. Partial: 1. No match: 1.", output)
        self.assertEqual(output.count("| 42 |"), 6)
        self.assertNotIn("252", output)
        self.assertIn(r"a\|b<br>&lt;x&gt;", output)
        self.assertIn("[results](a%20%231/results.json)", output)
        self.assertIn("[results](z/results.json)", output)
        self.assertLess(output.index("first group"), output.index("other mode"))

    def test_expected_projects(self):
        self.write("group", [dict(ROW, project=str(i)) for i in range(20)])
        self.assertEqual(self.cli("--expect-projects", "20").returncode, 0)
        result = self.cli("--expect-projects", "21")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("expected 21 projects, found 20", result.stderr)

    def test_invalid_input(self):
        self.assertNotEqual(self.cli().returncode, 0)
        self.write("valid", [ROW])
        invalid = [{}, [], [None], [{}], [dict(ROW, detail=None)],
                   [dict(ROW, project=" ")], [dict(ROW, status="pass")]]
        invalid.extend([dict(ROW, tests=n)] for n in (-1, True, 1.5, "1"))
        for data in invalid:
            with self.subTest(data=data):
                self.write("wrong", data)
                result = self.cli()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("wrong/results.json", result.stderr)
        self.write("wrong", []).write_text("{", encoding="utf-8")
        self.assertIn("wrong/results.json", self.cli().stderr)


if __name__ == "__main__":
    unittest.main()
