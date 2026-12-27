import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"


class ProcessNextTickVitestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_nexttick_in_vitest_async_and_loopback_close(self):
        path = self.root / "nexttick.test.ts"
        path.write_text("""
            import { expect, test } from "vitest";
            import net from "node:net";

            test("process.nextTick fires inside async vitest test and loopback close handler", async () => {
                const events: string[] = [];
                await new Promise<void>((resolve) => {
                    const sock = new net.Socket();
                    sock.on("error", (err: any) => {
                        events.push("error:" + err.code);
                    });
                    sock.once("close", () => {
                        events.push("close");
                        process.nextTick(() => {
                            events.push("nextTick");
                            resolve();
                        });
                    });
                    sock.connect(1, "127.0.0.1");
                });
                expect(events).toEqual(["error:ECONNREFUSED", "close", "nextTick"]);
            });

            test("sync test preserves existing typeof process.nextTick === undefined", () => {
                expect(typeof process.nextTick).toBe("undefined");
            });
        """, encoding="utf-8")
        proc = subprocess.run(
            [str(BLOODJS), "--test", "--json", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (2, 0), report)

    def test_nexttick_failure_propagates(self):
        path = self.root / "nexttick_fail.test.ts"
        path.write_text("""
            import { expect, test } from "vitest";
            test("assertion inside nextTick fails the test", async () => {
                await new Promise<void>((resolve) => {
                    process.nextTick(() => {
                        resolve();
                    });
                });
                expect(1).toBe(2);
            });
        """, encoding="utf-8")
        proc = subprocess.run(
            [str(BLOODJS), "--test", "--json", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1), report)


if __name__ == "__main__":
    unittest.main()
