"""Large trusted files opt into the bounded test initialization budget."""

from pathlib import Path
import subprocess
import tempfile
import unittest

JS = Path(__file__).resolve().parents[1] / "bloodjs"


class LargeScript(unittest.TestCase):
    def invoke(self, directory, *args):
        return subprocess.run([JS, *args], cwd=directory, text=True, capture_output=True, timeout=30)

    def test_graph_and_runtime_are_opt_in(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "main.js"
            script.write_text('import {ok} from "./dep.mjs"; console.log(ok);')
            dep = Path(root) / "dep.mjs"
            dep.write_text("export const ok = /" + "a" * 4097 + '/.test("a".repeat(4097));')
            limited = self.invoke(root, "main.js")
            self.assertEqual((limited.returncode, limited.stdout), (1, ""))
            self.assertIn("Regular expression too long", limited.stderr)
            expanded = self.invoke(root, "--large", "main.js")
            self.assertEqual((expanded.returncode, expanded.stdout), (0, "true\n"), expanded.stderr)
            script.write_text('let n=0; for(let i=0;i<1100000;i++) n++; console.log(n);')
            expanded = self.invoke(root, "--large", "main.js")
            self.assertEqual((expanded.returncode, expanded.stdout), (0, "1100000\n"), expanded.stderr)
            limited = self.invoke(root, "main.js")
            self.assertEqual((limited.returncode, limited.stdout), (1, ""))
            self.assertIn("execution limit exceeded", limited.stderr)

    def test_large_still_rejects_bad_inputs_and_reports_real_errors(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "bad.js"
            for source, reason in [
                ('new RegExp("a".repeat(131073))', "Regular expression too long"),
                ('throw new Error("propagated")', "propagated"),
                ('import "./missing.mjs";', "missing.mjs"),
            ]:
                with self.subTest(source=source):
                    script.write_text(source)
                    result = self.invoke(root, "--large", "bad.js")
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertIn(reason, result.stderr)
            for args in [(), ("--test",), ("-e", "1"), ("bad.js", "extra")]:
                with self.subTest(args=args):
                    result = self.invoke(root, "--large", *args)
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertIn("Expected a file", result.stderr)
