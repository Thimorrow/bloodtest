"""Standalone Node imports, isolated file contexts and external Vitest controls."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"


class NodeContext(unittest.TestCase):
    def test_scopes_and_byte_views(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "context.test.js").write_text("""
                import { AsyncLocalStorage } from "node:async_hooks";
                import { test, expect, vi } from "vitest";

                test("snapshot restores all stores even through throws", () => {
                    const a = new AsyncLocalStorage(), b = new AsyncLocalStorage();
                    expect(a.getStore()).toBeUndefined();
                    const snap = a.run(42, () => b.run(5, () => AsyncLocalStorage.snapshot()));
                    expect(a.run(2, () => snap(v => [a.getStore(), b.getStore(), v], 6))).toEqual([42, 5, 6]);
                    expect(() => a.run(7, () => { throw new Error("marker"); })).toThrow("marker");
                    expect(a.getStore()).toBeUndefined();
                });

                test("promise reactions use the registration context", async () => {
                    const a = new AsyncLocalStorage();
                    const p = a.run(8, n => Promise.resolve(n).then(x => x + a.getStore()), 3);
                    expect(a.getStore()).toBeUndefined();
                    expect(await p).toBe(11);
                    expect(a.getStore()).toBeUndefined();
                });

                test("stubs are visible on the global object", () => {
                    expect(globalThis.Object).toBe(Object);
                    vi.stubGlobal("jobId", 42);
                    expect(globalThis.jobId).toBe(jobId);
                    expect("jobId" in globalThis).toBe(true);
                    vi.unstubAllGlobals();
                    expect("jobId" in globalThis).toBe(false);
                });
            """)
            checks = []
            for name in ("sha256", "sha512", "sha1", "md5"):
                expected = hashlib.new(name, "ébc".encode(), usedforsecurity=False).hexdigest()
                checks.append(f'expect(createHash("{name}").update("ébc").digest("hex")).toBe("{expected}");')
            (root / "bytes.test.js").write_text("""
                import crypto, { randomBytes, randomUUID, randomFillSync, createHash } from "node:crypto";
                import { Buffer } from "node:buffer";
                import { test, expect } from "vitest";

                test("randomness stays in the view", () => {
                    const block = randomBytes(32);
                    expect(Buffer.isBuffer(block)).toBe(true);
                    expect(ArrayBuffer.isView(block)).toBe(true);
                    expect(ArrayBuffer.isView(block.buffer)).toBe(false);
                    expect(ArrayBuffer.isView(new DataView(block.buffer))).toBe(true);
                    expect(ArrayBuffer.isView()).toBe(false);
                    expect(block.toString("hex")).toHaveLength(64);
                    expect(crypto.randomBytes(32).equals(block)).toBe(false);
                    expect(randomBytes(0).length).toBe(0);
                    expect(randomBytes(1.9).length).toBe(1);
                    for (const [size, code] of [[-1, "ERR_OUT_OF_RANGE"], [2147483648, "ERR_OUT_OF_RANGE"],
                                                ["4", "ERR_INVALID_ARG_TYPE"]]) {
                        let error;
                        try { randomBytes(size); } catch (e) { error = e; }
                        expect(error.code).toBe(code);
                    }
                    const bytes = new Uint8Array(24);
                    const view = bytes.subarray(2, 20);
                    expect(randomFillSync(view)).toBe(view);
                    expect(bytes[1]).toBe(0);
                    expect(bytes[20]).toBe(0);
                    expect(Array.from(view).some(x => x > 0)).toBe(true);
                    const id = randomUUID();
                    expect(id).toMatch(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
                    expect(randomUUID()).not.toBe(id);
                });

                test("hash input is copied and finalized only once", () => {
                    const h = createHash("sha256");
                    const input = new Uint8Array(4);
                    input[1] = 98;
                    input[2] = 99;
                    h.update("a").update(input.subarray(1, 3));
                    input[1] = 0;
                    expect(h.digest("hex")).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
                    expect(() => h.digest()).toThrow();
                    expect(createHash("sha1").update("abc").digest().length).toBe(20);
                """ + "\n".join(checks) + "});")
            files = ["context.test.js", "bytes.test.js"]
            for flags in ([], ["--serial"]):
                result = subprocess.run(
                    [BIN, "--test", "--json", *flags, *files], cwd=root,
                    env={"PATH": "", "HOME": tmp}, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, 0, result)
                data = json.loads(result.stdout)
                self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped", "errors")],
                                 ["bloodjs", 2, 5, 0, 0, []])
            runners = os.environ.get("BLOODTEST_RUNNERS")
            node = shutil.which("node")
            if runners and node:
                vitest = Path(runners).resolve() / "node_modules" / "vitest"
                (root / "node_modules").mkdir()
                (root / "node_modules/vitest").symlink_to(vitest, target_is_directory=True)
                result = subprocess.run(
                    [node, vitest / "vitest.mjs", "run", "--no-cache",
                     "--reporter=json", "--outputFile=report.json", *files],
                    cwd=root, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result)
                report = json.loads((root / "report.json").read_text())
                self.assertEqual([report[k] for k in ("numPassedTests", "numFailedTests",
                                                       "numPendingTests", "numTodoTests")], [5, 0, 0, 0])


if __name__ == "__main__":
    unittest.main()
