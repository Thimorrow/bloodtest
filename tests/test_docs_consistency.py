"""Exercise the documented CLI contract and the release version sources."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
CLI = ROOT / "bloodtest"
SCRIPT = Path("tools/release_version.py")


def output(*args, cwd=ROOT):
    return subprocess.check_output(args, cwd=cwd, text=True, timeout=20).strip()


class Documentation(unittest.TestCase):
    def test_package_descriptions(self):
        description = json.loads((ROOT / "npm/package.json").read_text())["description"]
        self.assertIn(f"Summary: {description}\n", (ROOT / "tools/pypi_package.py").read_text())
        self.assertNotIn("experimental", description.lower())
        self.assertNotIn("Experimental JavaScript", (ROOT / "npm/README.md").read_text())

    def test_documented_options(self):
        commands = re.findall(r"(?:^|`)(?:\./)?bloodtest [^`\n]+", README, re.M)
        flags = set(re.findall(r"--[\w-]+", "\n".join(commands)))
        self.assertTrue({"--blood", "--hybrid", "--native", "--project"} <= flags)
        self.assertFalse(flags - set(re.findall(r"--[\w-]+", output(CLI, "--help"))))

    def test_readme_examples(self):
        commands = re.findall(r"^\./bloodtest (.* examples)$", README, re.M)
        self.assertEqual(len(commands), 2)
        for flag, engine in [("--native", "blood"), ("--blood", "bloodjs")]:
            self.assertIn(f"{flag} --json examples", commands)
            report = json.loads(output(CLI, flag, "--json", "examples"))
            self.assertEqual(report["engine"], engine)
            self.assertEqual((report["files"], report["passed"], report["failed"]), (2, 3, 0))

    def test_default_engine(self):
        self.assertIn("isolated built-in runs try BloodJS first", README)
        with tempfile.TemporaryDirectory() as directory:
            test = Path(directory, "simple.test.js")
            test.write_text('test("simple", () => expect(1).toBe(1))')
            report = json.loads(output(CLI, "--json", cwd=directory))
            self.assertEqual(report["bloodjs_files"], [str(test.resolve())])
            self.assertEqual(report["passed"], 1)
            test.write_text('test("broken", () => expect(1).toBe(2))')
            failure = subprocess.run([CLI, "--json"], cwd=directory, text=True,
                                     capture_output=True, timeout=20)
            self.assertEqual(failure.returncode, 1, failure)
            report = json.loads(failure.stdout)
            self.assertEqual(report["failed"], 1)
            self.assertEqual(report["bloodjs_files"], [str(test.resolve())])
            self.assertFalse(report.get("jsc_files"))

    def test_release_versions(self):
        version = output(sys.executable, SCRIPT, "--check")
        for tool in ("bloodtest", "bloodjs", "bloodrun", "bloodpack"):
            self.assertEqual(output(ROOT / tool, "--version"), f"{tool} {version}")

    def test_version_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (SCRIPT, "npm/package.json", "package.blood", "engine/package.blood",
                         "standalone/package.blood", "main.blood", "engine/pack.blood",
                         "engine/node_globals.blood"):
                (root / path).parent.mkdir(exist_ok=True)
                shutil.copyfile(ROOT / path, root / path)
            output(sys.executable, SCRIPT, "99.2.3", cwd=root)
            self.assertEqual(output(sys.executable, SCRIPT, "--check", cwd=root), "99.2.3")
            shutil.copyfile(ROOT / "main.blood", root / "main.blood")
            result = subprocess.run([sys.executable, SCRIPT, "--check"], cwd=root,
                                    text=True, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("main.blood", result.stderr)
