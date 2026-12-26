"""Restrict primitive await to immediate values without pending host jobs."""
import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class AwaitValue(unittest.TestCase):
    def run_source(self, source, passed, failed):
        with TemporaryDirectory() as root:
            case = Path(root) / "immediate.test.ts"
            case.write_text(source)
            for binary, mode in (("bloodtest", "--blood"), ("bloodjs", "--test")):
                proc = subprocess.run(
                    [ROOT / binary, mode, "--serial", "--json", case], check=False, cwd=root,
                    env={**os.environ, "PATH": "", "HOME": root}, text=True,
                    capture_output=True, timeout=10,
                )
                data = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, int(failed > 0), proc)
                self.assertEqual([data[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", passed, failed, 0], data)
            return data

    def test_primitive_literals_and_bindings(self):
        self.run_source("""
            let called = 0;
            beforeEach(async () => { called += await 1; });
            test("primitives", async () => {
                const greeting = "abc";
                expect(called).toBe(1);
                expect(await greeting).toBe("abc");
                expect(await "hi").toBe("hi");
                expect(await undefined).toBeUndefined();
                expect(await true).toBe(true);
                expect(await null).toBe(null);
            });
        """, 1, 0)

    def test_objects_and_thenables_are_not_unwrapped(self):
        result = self.run_source("""
            test("object", async () => { const x = {}; await x; });
            test("thenable", async () => { const x = { then: () => console.log("invalid") }; await x; });
        """, 0, 2)
        self.assertEqual(result["logs"], [])
        self.assertTrue(all("primitive" in e for e in result["errors"]), result)

    def test_pending_mocha_next_tick_is_not_resumed_out_of_order(self):
        result = self.run_source("""
            import { it } from "mocha";
            it("queued job", async () => {
                process.nextTick(() => console.log("tick"));
                await 1;
                console.log("incorrect synchronous resumption");
            });
        """, 0, 1)
        self.assertIn("nextTick", result["errors"][0])
        self.assertNotIn("incorrect synchronous", str(result["logs"]))
