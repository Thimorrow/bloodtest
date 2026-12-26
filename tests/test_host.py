"""Verify the host boundary through the native CLI, including negative cases."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class Host(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def check(self, source, *, reruns=0, failed=0, passed=0, logs=None):
        (self.root / "host.test.ts").write_text(source)
        args = [BIN, "--native", "--json"]
        if reruns:
            args += ["--stdin", "--hot"]
        proc = subprocess.run(
            args, cwd=self.root, capture_output=True, text=True, timeout=12, check=False,
            input="\n" * reruns, env={**os.environ, "PATH": ""},
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        rows = proc.stdout.splitlines()
        self.assertEqual(len(rows), reruns or 1)
        for line in rows:
            report = json.loads(line)
            if logs is not None:
                self.assertEqual(report["logs"], [f"{self.root / 'host.test.ts'} > {line}" for line in logs], report)
            self.assertEqual(
                (report["engine"], report["passed"], report["failed"], report["skipped"]),
                ("blood", passed, failed, 0), report,
            )
        return report["errors"]

    def test_reads_real_bytes_and_uses_each_modules_url(self):
        folder = self.root / "sub # ü"
        folder.mkdir()
        (folder / "input.txt").write_bytes(b"\xef\xbb\xbfA\x00B")
        (folder / "reader.ts").write_text(
            'export const file = new URL("input.txt", import.meta.url);'
        )
        self.check(
            r"""
            import { readFileSync } from 'node:fs';
            import { fileURLToPath } from 'node:url';
            import { file } from './sub # ü/reader';
            test('text and bytes', () => {
              const data = readFileSync(file);
              expect(Buffer.isBuffer(data)).toBe(true);
              expect([...data]).toEqual([239,187,191,65,0,66]);
              expect(readFileSync(fileURLToPath(file), {encoding:"utf8"})).toBe("\ufeffA\0B");
              expect(() => readFileSync("missing")).toThrow("ENOENT");
              expect(() => readFileSync("a\0b")).toThrow();
              expect(() => readFileSync(".")).toThrow();
              expect(() => readFileSync("host.test.ts", {flag:"w"})).toThrow();
            });
            """, passed=1,
        )

    def test_timer_order_cancellation_and_hot_reruns(self):
        self.check(
            """
            test("timers", async () => {
              const seen = [];
              clearTimeout(setTimeout(() => { throw Error('cancelled') }, 1));
              const n = await new Promise(resolve => {
                setTimeout((x) => { seen.push(x); queueMicrotask(() => seen.push(2)) }, 0, 1);
                setTimeout(() => resolve(3), 5);
              });
              seen.push(n);
              expect(seen).toEqual([1, 2, 3]);
              await new Promise(resolve => {
                const id = setInterval(() => {
                  clearInterval(id);
                  resolve();
                }, 1);
              });
            });
            """, reruns=3, passed=1,
        )

    def test_commonjs_paths_refer_to_the_imported_file(self):
        sub = self.root / "sub"
        sub.mkdir()
        (sub / "where.cjs").write_text("module.exports = [__dirname, __filename]")
        self.check("""
            const path = require("node:path")
            const [dir, name] = require("./sub/where.cjs")
            test("source paths", () => {
              expect(dir).toBe(path.join(process.cwd(), "sub"))
              expect(name).toBe(path.join(dir, "where.cjs"))
              expect(require("fs").existsSync(name)).toBe(true)
            })
        """, passed=1)

    def test_module_mock_precedes_transitive_imports_and_reruns(self):
        (self.root / "source.ts").write_text('throw Error("real module evaluated"); export const read = () => -1;')
        (self.root / "nested").mkdir()
        (self.root / "nested" / "client.ts").write_text(
            'import {read} from "../source"; export const loaded = read()'
        )
        source = """
          import { loaded } from "./nested/client";
          import { vi, test, expect } from "vitest";
          const { read } = vi.hoisted(() => ({ read: vi.fn(() => 41) }));
          vi.mock("./source", () => ({ read }));
          test("mock read", () => {
            expect(read).toHaveBeenCalledOnce();
            expect(loaded).toBe(41);
          });
        """
        self.check(source, passed=1)
        self.check(source, passed=1, reruns=2)
        errors = self.check(source.replace("toBe(41)", "toBe(42)"), failed=1)
        self.assertIn("expected 41 toBe 42", errors[0])

    def test_module_mock_errors_propagate(self):
        (self.root / "source.ts").write_text("export default 1")
        source = """
          import { vi, test } from "vitest";
          import "./source";
          vi.mock("./source", () => { throw Error("factory failed") });
          test("must not pass", () => {});
        """
        self.assertIn("factory failed", self.check(source, failed=1)[0])

    def test_urlencoded_request_and_redirect(self):
        self.check("""
          test("form", async () => {
            const body = new URLSearchParams([["t", "a +/b"], ["t", "second"]]);
            const request = new Request("https://example.test/", {method:"POST", body});
            const form = await request.formData();
            expect(form).toBeInstanceOf(FormData);
            expect(form.getAll("t")).toEqual(["a +/b", "second"]);
            const dest = new URL(request.url);
            dest.pathname = "/a b#c?d";
            dest.searchParams.set("t", form.get("t"));
            expect(dest.href).toBe("https://example.test/a%20b%23c%3Fd?t=a+%2B%2Fb");
          });
        """, passed=1)

    def test_timer_failures_propagate(self):
        for body, message in [
            ('setTimeout(() => { throw Error("bad timer") }, 1)', "bad timer"),
            ('setTimeout(() => { throw "" }, 1)', "empty message"),
            ('setTimeout(async () => { throw Error("bad") }, 1)', "Unhandled promise rejection"),
            ('return new Promise(ok => setTimeout(ok, 30000))', "five-second"),
            ('return new Promise(() => {})', "Promise did not settle"),
        ]:
            with self.subTest(body):
                errors = self.check('test("x", () => {' + body + '})', failed=1)
                self.assertIn(message, errors[0])

    def test_streams_preserve_chunks_errors_and_cancellation(self):
        self.check(
            """
            const make = source => new Request("https://example.test", {
              method:"POST", body:new ReadableStream(source), duplex:"half"
            });
            test("read", async () => {
              const req = make({start(c) {
                c.enqueue(Uint8Array.of(0xc3)); c.enqueue(Uint8Array.of(0xa9)); c.close()
              }});
              const copy = req.clone();
              expect(await req.text()).toBe('é');
              expect(req.bodyUsed).toBe(true);
              expect([...(await copy.bytes())]).toEqual([195,169]);
              await expect(req.text()).rejects.toThrow();
            });
            test("cancel", async () => {
              let reason;
              const req = make({pull(c) { c.enqueue(Uint8Array.of(7)) }, cancel(r) {
                reason=r; throw Error("cancelled");
              }});
              const reader = req.body.getReader();
              expect((await reader.read()).value[0]).toBe(7);
              await expect(reader.cancel("end")).rejects.toThrow("cancelled");
              expect(reason).toBe("end");
            });
            test("partial", async () => {
              let i=0;
              const req = make({pull(c) {
                if (i++) c.error(Error("disconnected")); else c.enqueue(Uint8Array.of(1));
              }});
              await expect(req.bytes()).rejects.toThrow("disconnected");
            });
            """, passed=3,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
