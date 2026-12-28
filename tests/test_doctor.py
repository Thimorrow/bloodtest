"""bloodtest doctor through the compiled CLI. No test or runner is executed.

A Vitest configuration runs only if it cannot be read statically, as in a real run."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
# A test file with a visible effect in every framework, if anything ran it.
TEST = 'throw new Error("doctor executed a test");\n'


class Doctor(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood doctor ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.home = Path(tmp.name).resolve() / "home"
        self.root.mkdir()
        self.home.mkdir()

    def write(self, name, text=TEST):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def script(self, command, **extra):
        self.write("package.json", json.dumps({"scripts": {"test": command}, **extra}))

    def runner(self, tool):
        path = self.write(
            f"node_modules/.bin/{tool}", f'#!/bin/sh\necho ran > "{self.root}/ran"\n'
        )
        path.chmod(0o755)
        return path

    def cli(self, *args, cwd=None):
        proc = subprocess.run(
            [BIN, *args],
            cwd=cwd or self.root,
            # No global runner can be found.
            env={"PATH": str(self.home), "HOME": str(self.home)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertFalse((self.root / "ran").exists(), "doctor started a runner")
        self.assertNotIn("doctor executed a test", proc.stdout + proc.stderr)
        return proc

    def doctor(self, *args, code=0, cwd=None):
        proc = self.cli("doctor", *args, "--json", cwd=cwd)
        self.assertEqual(proc.returncode, code, proc)
        self.assertEqual(proc.stderr, "", proc)
        report = json.loads(proc.stdout)  # Nothing else may be on stdout.
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(
            set(report),
            {"schema_version", "status", "target", "errors", "observed", "predicted"},
        )
        self.assertEqual(
            set(report["observed"]),
            {
                "package_root",
                "config_files",
                "test_command",
                "test_files",
                "runner",
                "parse_errors",
            },
        )
        self.assertEqual(
            set(report["predicted"]),
            {
                "engine",
                "mode",
                "reason",
                "runner_command",
                "native",
                "supported_options",
                "not_applied_options",
                "incompatible",
                "unknowns",
                "recommended",
            },
        )
        return report

    def options(self, report, field, framework):
        return {
            item.get("option")
            for item in report["predicted"][field]
            if item.get("framework") == framework
        }

    def command(self, report):
        advice = report["predicted"]["recommended"]
        return advice and advice["command"]

    def test_supported_vitest(self):
        self.script("vitest run")
        self.write("setup.ts", "")
        self.write("src/a.test.ts")
        self.write(
            "vitest.config.ts",
            """import { defineConfig } from "vitest/config";
            export default defineConfig({ test: {
              globals: true, setupFiles: ["./setup.ts"], retry: 1, bail: 1 } });""",
        )
        report = self.doctor()
        config = report["observed"]["config_files"]
        self.assertEqual(
            [(Path(c["path"]).name, c["framework"], c["syntax"]) for c in config],
            [("vitest.config.ts", "vitest", "ok")],
        )
        self.assertEqual(
            report["observed"]["test_command"],
            {"command": "vitest run", "source": "package.json scripts.test"},
        )
        self.assertEqual(report["observed"]["test_files"]["count"], 1)
        self.assertEqual(report["predicted"]["native"][0]["status"], "supported")
        self.assertLessEqual(
            {"test.globals", "test.setupFiles", "test.retry"},
            self.options(report, "supported_options", "vitest"),
        )
        self.assertEqual(
            self.options(report, "not_applied_options", "vitest"), {"test.bail"}
        )
        self.assertEqual(self.command(report), "bloodtest --framework vitest")

    def test_unsupported_vitest(self):
        self.script("vitest run")
        runner = self.runner("vitest")
        self.write("a.test.ts")
        self.write(
            "vitest.config.ts",
            """import custom from "vite-plugin-custom";
            export default { plugins: [custom()], test: { globals: true,
              browser: { enabled: true }, coverage: { enabled: true } } };""",
        )
        report = self.doctor()
        self.assertLessEqual(
            {"plugins", "test.browser", "test.coverage"},
            self.options(report, "incompatible", "vitest"),
        )
        self.assertIn("test.globals", self.options(report, "supported_options", "vitest"))
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["predicted"]["engine"], "vitest")
        self.assertEqual(report["predicted"]["mode"], "project")
        self.assertEqual(report["predicted"]["runner_command"], ["vitest", "--run"])
        self.assertEqual(
            report["observed"]["runner"], {"tool": "vitest", "executable": str(runner)}
        )
        self.assertEqual(self.command(report), "bloodtest")

    def test_jest(self):
        self.script("jest")
        self.write("__tests__/plain.js")
        self.write("jest.config.js", "module.exports = { clearMocks: true };")
        report = self.doctor()
        self.assertEqual(self.options(report, "supported_options", "jest"), {"clearMocks"})
        self.assertEqual(self.command(report), "bloodtest --framework jest")
        self.write("jest.config.js", 'module.exports = { preset: "ts-jest", automock: false };')
        report = self.doctor()
        self.assertIn("preset", self.options(report, "incompatible", "jest"))
        self.assertIsNone(report["predicted"]["recommended"])

    def test_rstest(self):
        self.script("rstest run")
        self.write("a.test.ts")
        self.write("rstest.config.ts", "export default { globals: true };")
        report = self.doctor()
        self.assertEqual(self.options(report, "supported_options", "rstest"), {"globals"})
        self.assertEqual(self.command(report), "bloodtest --rstest-config .")
        self.write("rstest.config.ts", "export default { browser: { enabled: true } };")
        report = self.doctor()
        self.assertEqual(self.options(report, "incompatible", "rstest") & {"browser"}, {"browser"})

    def test_package_runners(self):
        self.write("a.test.js")
        for command in ["bun test", "node --test", "mocha", "ava", "deno test"]:
            tool = command.split()[0]
            with self.subTest(tool):
                self.script(command)
                report = self.doctor()
                self.assertEqual(report["status"], "attention")
                self.assertEqual(report["observed"]["runner"]["executable"], "")
                self.runner(tool)
                report = self.doctor()
                self.assertEqual(report["status"], "ready")
                self.assertEqual(report["predicted"]["engine"], tool)
                self.assertEqual(report["predicted"]["mode"], "project")
                self.assertEqual(report["predicted"]["native"][0]["status"], "unknown")
                self.assertIn(tool, {u.get("framework") for u in report["predicted"]["unknowns"]})
                self.assertEqual(self.command(report), "bloodtest")

    def test_bare_directory(self):
        self.write("tests/one.test.ts")
        self.write("tests/two_test.js")
        self.write("node_modules/dep/skip.test.js")
        report = self.doctor("tests")
        self.assertEqual(report["target"], str(self.root / "tests"))
        self.assertEqual(report["observed"]["package_root"], "")
        self.assertEqual(report["observed"]["config_files"], [])
        self.assertIsNone(report["observed"]["test_command"])
        self.assertEqual(
            [Path(p).name for p in report["observed"]["test_files"]["sample"]],
            ["one.test.ts", "two_test.js"],
        )
        self.assertEqual(
            (report["predicted"]["engine"], report["predicted"]["mode"]), ("blood", "native")
        )

    def test_recommendation_and_prediction_match_a_real_run(self):
        self.write("a.test.ts", 'import { test, expect } from "vitest"; test("a", () => { expect(1).toBe(1) });')
        self.write("setup.ts", "globalThis.ready = true;")
        self.write("vitest.config.ts", 'export default { test: { setupFiles: "./setup.ts" } };')
        self.script("vitest run")
        report = self.doctor()
        advice = report["predicted"]["recommended"]
        self.assertEqual(advice["args"][0], "bloodtest")
        proc = self.cli(*advice["args"][1:], "--json", cwd=advice["cwd"])
        self.assertEqual(proc.returncode, 0, proc)
        result = json.loads(proc.stdout)
        self.assertEqual((result["engine"], result["passed"]), ("blood", 1))
        self.assertEqual(result["files"], report["observed"]["test_files"]["count"])

    def test_malformed_configurations(self):
        self.write("a.test.js")
        for name, text, command in [
            ("vitest.config.ts", "export default { test: {", "vitest run"),
            ("jest.config.json", '{"clearMocks":}', "jest"),
            ("jest.config.js", "module.exports = {", "jest"),
            ("rstest.config.ts", "export default {{}", "rstest run"),
            (".mocharc.json", '{"spec"', "mocha"),
            ("package.json", '{"scripts": {', None),
        ]:
            with self.subTest(name):
                if command:
                    self.script(command)
                path = self.write(name, text)
                report = self.doctor(code=1)
                self.assertEqual(report["status"], "error")
                self.assertTrue(report["errors"])
                self.assertEqual(
                    [e["path"] for e in report["observed"]["parse_errors"]], [str(path)]
                )
                self.assertEqual(report["predicted"]["mode"], "none")
                self.assertIsNone(report["predicted"]["recommended"])
                proc = self.cli("doctor")
                self.assertEqual(proc.returncode, 1, proc)
                self.assertIn("parse errors", proc.stdout)
                self.assertIn("Status: error", proc.stdout)
                path.unlink()

    def test_text(self):
        self.script("vitest run")
        self.runner("vitest")
        self.write("a.test.ts")
        self.write("vitest.config.ts", "export default { test: { globals: true, browser: { enabled: true } } };")
        proc = self.cli("doctor", str(self.root), cwd=self.home)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""), proc)
        observed, predicted = proc.stdout.split("\nPredicted (no tests were run)\n")
        for text in ["Observed", "vitest run", "vitest.config.ts", "a.test.ts"]:
            self.assertIn(text, observed)
        for text in ["vitest (project)", "test.globals", "test.browser", "unknown", "recommended"]:
            self.assertIn(text, predicted)
            self.assertNotIn(text, observed)

    def test_arguments(self):
        for args in [["--watch"], ["a", "b"], ["absent"]]:
            with self.subTest(args):
                report = self.doctor(*args, code=2)
                self.assertEqual((report["status"], len(report["errors"])), ("error", 1))
                proc = self.cli("doctor", *args)
                self.assertEqual((proc.returncode, proc.stdout), (2, ""), proc)
                self.assertTrue(proc.stderr)
        proc = self.cli("doctor", "--help")
        self.assertEqual(proc.returncode, 0, proc)
        self.assertIn("schema_version", proc.stdout)

    def test_other_commands_keep_their_meaning(self):
        self.write("doctor/a.test.ts", 'import { test } from "vitest"; test("a", () => {});')
        proc = self.cli("--native", "--json", "doctor")
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual(json.loads(proc.stdout)["passed"], 1)


if __name__ == "__main__":
    unittest.main()
