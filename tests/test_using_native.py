"""Explicit resource management on the native JavaScriptCore paths."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class NativeUsing(unittest.TestCase):
    def test_leaf_imports_and_async_hooks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "leaf.test.ts").write_text("""
                test("synchronous lifetime", () => {
                    const log = [];
                    {
                        using first = { [Symbol.dispose]() { log.push(1); } };
                        using second = { [Symbol.dispose]() { log.push(2); } };
                        expect(log).toEqual([]);
                    }
                    expect(log).toEqual([2, 1]);
                });
                test("disposal error", () => {
                    using bad = { [Symbol.dispose]() { throw Error("cannot close"); } };
                });
            """)
            (root / "use.ts").write_text("""
                export async function withResource(read) {
                    const log = [];
                    {
                        await using entry = {
                            async [Symbol.asyncDispose]() {
                                await Promise.resolve();
                                log.push(read());
                            }
                        };
                        log.push(read());
                    }
                    return log;
                }
            """)
            (root / "linked.test.ts").write_text("""
                import { withResource } from "./use";
                test("module", async () => {
                    expect(await withResource(() => 4)).toEqual([4, 4]);
                });
            """)
            (root / "tracked.test.ts").write_text("""
                import { AsyncLocalStorage } from "node:async_hooks";
                import { withResource } from "./use";
                const storage = new AsyncLocalStorage();
                test("context survives disposal", async () => {
                    const log = await storage.run(7, () => withResource(() => storage.getStore()));
                    expect(log).toEqual([7, 7]);
                });
            """)
            for mode in ([], ["--stdin"]):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [BIN, "--native", "--serial", "--json", *mode],
                        cwd=root, env={**os.environ, "PATH": "", "HOME": tmp,
                                       "BLOODTEST_NO_CACHE": "1"},
                        input="\n", capture_output=True, text=True, timeout=15, check=False,
                    )
                    self.assertEqual(result.returncode, 1, result)
                    report = json.loads(result.stdout)
                    self.assertEqual(
                        tuple(report[k] for k in ("engine", "files", "passed", "failed", "skipped")),
                        ("blood", 3, 3, 1, 0), report,
                    )
                    self.assertEqual(len(report["errors"]), 1, report)
                    self.assertIn("disposal error: Error: cannot close", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
