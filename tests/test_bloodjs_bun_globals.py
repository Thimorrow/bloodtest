"""The explicit Bun preset is isolated and must never start a project runner."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class BunGlobals(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "globals.test.ts"

    def cli(self, *args):
        return subprocess.run(
            [ROOT / "bloodtest", *args], cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            text=True, capture_output=True, timeout=12, check=False,
        )

    def test_explicit_preset_and_no_implicit_opt_in(self):
        self.case.write_text("""
            const calls = [];
            beforeEach(done => setImmediate(done));
            test.if(true)("first", () => {
                const f = vi.fn(() => 42);
                expect(jest.isMockFunction(f)).toBeTrue();
                expect(f()).toBe(42);
                calls.push(1);
            });
            test("next", () => expect(calls).toEqual([1]));
            test.failing("intentional", () => expect(false).toBeTrue());
        """)
        for flag in (("--framework=bun",), ("--framework", "bun")):
            r = self.cli("--blood", *flag, "--serial", "--json")
            self.assertEqual(r.returncode, 0, r)
            result = json.loads(r.stdout)
            self.assertEqual([result[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 1, 3, 0, 0], result)
        self.assertNotEqual(self.cli("--blood", "--json").returncode, 0)
        r = self.cli("--help")
        self.assertEqual(r.returncode, 0, r)
        self.assertIn("--framework bun", r.stdout)

    def test_negatives_keep_their_failure_and_filter(self):
        self.case.write_text("""
            test.failing("unexpected pass", () => expect(1).toBe(1));
            test("positive", () => expect(typeof setImmediate).toBe("function"));
        """)
        r = self.cli("--blood", "--framework=bun", "--json")
        self.assertEqual(r.returncode, 1, r)
        data = json.loads(r.stdout)
        self.assertEqual((data["passed"], data["failed"]), (1, 1), data)
        self.assertIn("marked as failing passed", data["errors"][0])
        r = self.cli("--blood", "--framework=bun", "--json", "-t", "positive")
        self.assertEqual(r.returncode, 0, r)
        data = json.loads(r.stdout)
        self.assertEqual((data["passed"], data["skipped"]), (1, 1), data)

    def test_mixing_frameworks_does_not_change_runtime(self):
        for other in ("mocha", "vitest", "@jest/globals"):
            self.case.write_text(f'import {{it}} from "{other}"; it("wrong", () => console.log("invalid"));')
            r = self.cli("--blood", "--framework=bun", "--json")
            self.assertEqual(r.returncode, 1, r)
            result = json.loads(r.stdout)
            self.assertEqual((result["engine"], result["logs"]), ("bloodjs", []), result)
            self.assertIn("Cannot mix", result["errors"][0])

    def test_conflicting_switches_are_rejected_before_registration(self):
        self.case.write_text('test("wrong", () => console.log("incorrect"));')
        for flags in (("--native",), ("--hybrid",), ("--project",), ("--parallel",),
                      ("--no-isolate",), ("--hot",), ("--config", "config.js"),
                      ("--framework=mocha",)):
            with self.subTest(flags=flags):
                r = self.cli("--blood", "--framework=bun", *flags)
                self.assertEqual(r.returncode, 2, r)
                self.assertNotIn("incorrect", r.stdout)
