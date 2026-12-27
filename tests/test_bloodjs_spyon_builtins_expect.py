"""Differential tests for vi.spyOn on builtins, URL.createObjectURL/revokeObjectURL,
Vitest expect(fn).resolves/.rejects, and Map/Set own-property reads.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")
VITEST_HEAD = 'import { expect, test, vi } from "vitest";\n'


class SpyOnBuiltinsExpect(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def run_js(self, binary, code, name="case.mjs", status=0):
        path = self.root / name
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [str(binary), path.name],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={"PATH": "", "HOME": str(self.root)},
            timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare_node(self, code):
        self.assertIsNotNone(NODE, "Node binary not found")
        expected = self.run_js(NODE, code)
        actual = self.run_js(BIN, code)
        self.assertEqual(actual.stdout, expected.stdout, (actual, expected))

    def run_vitest(self, source, name="case.test.ts"):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [str(BIN), "--test", "--json", path.name],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={**os.environ, "PATH": ""},
            timeout=20,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs")
        self.assertEqual(proc.returncode, int(data["failed"] > 0), proc)
        self.assertEqual(len(data["errors"]), data["failed"], data)
        return data

    def test_url_object_urls_match_node(self):
        self.compare_node(
            """
            const b = new Blob(["hi"], { type: "text/plain" });
            const f = new File(["abc"], "note.txt", { type: "text/plain" });
            const u1 = URL.createObjectURL(b);
            const u2 = URL.createObjectURL(f);
            console.log(
                typeof u1,
                u1.startsWith("blob:nodedata:"),
                u2.startsWith("blob:nodedata:"),
                u1 !== u2,
                URL.createObjectURL.length,
                URL.createObjectURL.name,
                URL.revokeObjectURL.length,
                URL.revokeObjectURL.name,
            );
            console.log(
                URL.revokeObjectURL(u1),
                URL.revokeObjectURL(u1),
                URL.revokeObjectURL("blob:nodedata:missing"),
                URL.revokeObjectURL(123),
                URL.revokeObjectURL(undefined),
            );
            const u3 = URL.createObjectURL(b);
            console.log(u3.startsWith("blob:nodedata:"), u3 !== u1);
            for (const bad of [undefined, null, "hi", 123, {}]) {
                try {
                    URL.createObjectURL(bad);
                    console.log("unexpected-ok");
                } catch (e) {
                    console.log(e.name, e.code);
                }
            }
            try {
                URL.revokeObjectURL();
                console.log("unexpected-revoke-ok");
            } catch (e) {
                console.log(e.name, e.code);
            }
            try {
                URL.revokeObjectURL(Symbol("x"));
                console.log("unexpected-sym-ok");
            } catch (e) {
                console.log(e.name);
            }
            """
        )

    def test_spyon_builtins_lifecycle(self):
        data = self.run_vitest(
            VITEST_HEAD
            + """
            test("Math.random spy, detached reference, double-spy identity, restore", () => {
                const spy = vi.spyOn(Math, "random").mockReturnValue(0.42);
                const again = vi.spyOn(Math, "random");
                expect(again).toBe(spy);
                expect(vi.isMockFunction(spy)).toBe(true);
                expect(typeof Math.random).toBe("function");
                expect(Math.random()).toBe(0.42);
                const detached = Math.random;
                expect(detached()).toBe(0.42);
                expect(spy).toHaveBeenCalledTimes(2);

                spy.mockRestore();
                const real = Math.random();
                expect(typeof real).toBe("number");
                expect(real >= 0 && real < 1).toBe(true);
                expect(spy).toHaveBeenCalledTimes(0);
            });

            test("Date.now spy and mockImplementation", () => {
                let tick = 1000;
                const spy = vi.spyOn(Date, "now").mockImplementation(() => tick++);
                expect(Date.now()).toBe(1000);
                expect(Date.now()).toBe(1001);
                expect(spy).toHaveBeenCalledTimes(2);

                vi.restoreAllMocks();
                expect(Date.now()).toBeGreaterThan(1_000_000_000_000);
            });

            test("URL.createObjectURL and URL.revokeObjectURL spies", () => {
                const blob = new Blob(["hello"]);
                const createSpy = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock/1");
                const revokeSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
                expect(URL.createObjectURL(blob)).toBe("blob:mock/1");
                expect(URL.revokeObjectURL("blob:mock/1")).toBeUndefined();
                expect(createSpy).toHaveBeenCalledWith(blob);
                expect(revokeSpy).toHaveBeenCalledWith("blob:mock/1");

                vi.restoreAllMocks();
                const realUrl = URL.createObjectURL(blob);
                expect(realUrl.startsWith("blob:nodedata:")).toBe(true);
                expect(URL.revokeObjectURL(realUrl)).toBeUndefined();
            });

            test("JSON.stringify and console.warn spies", () => {
                const jsonSpy = vi.spyOn(JSON, "stringify").mockReturnValue('{"mocked":true}');
                expect(JSON.stringify({ a: 1 })).toBe('{"mocked":true}');
                expect(jsonSpy).toHaveBeenCalledWith({ a: 1 });
                jsonSpy.mockRestore();
                expect(JSON.stringify({ a: 1 })).toBe('{"a":1}');

                const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
                console.warn("watch out", 7);
                expect(warnSpy).toHaveBeenCalledWith("watch out", 7);
                warnSpy.mockRestore();
            });

            test("re-spying after mockRestore creates a fresh spy", () => {
                const s1 = vi.spyOn(Math, "random").mockReturnValue(0.25);
                expect(Math.random()).toBe(0.25);
                s1.mockRestore();
                const s2 = vi.spyOn(Math, "random").mockReturnValue(0.75);
                expect(s2).not.toBe(s1);
                expect(Math.random()).toBe(0.75);
                s2.mockRestore();
            });

            test("URL.prototype and Date.prototype spies", () => {
                const u = new URL("https://example.test/a");
                const origUrl = URL.prototype.toString;
                const urlSpy = vi.spyOn(URL.prototype, "toString").mockReturnValue("mock-url");
                expect(URL.prototype.toString).toBe(urlSpy);
                expect(URL.prototype.toString()).toBe("mock-url");
                urlSpy.mockRestore();
                expect(URL.prototype.toString).toBe(origUrl);
                expect(u.toString()).toBe("https://example.test/a");

                const d = new Date(0);
                const origIso = Date.prototype.toISOString;
                const isoSpy = vi.spyOn(Date.prototype, "toISOString").mockReturnValue("mock-iso");
                expect(Date.prototype.toISOString).toBe(isoSpy);
                expect(Date.prototype.toISOString()).toBe("mock-iso");
                isoSpy.mockRestore();
                expect(Date.prototype.toISOString).toBe(origIso);
                expect(d.toISOString()).toBe("1970-01-01T00:00:00.000Z");
            });

            test("spy can wrap original builtin implementation without recursing", () => {
                const orig = JSON.stringify;
                const spy = vi.spyOn(JSON, "stringify").mockImplementation((v) => "wrapped:" + orig(v));
                expect(JSON.stringify({ ok: true })).toBe('wrapped:{"ok":true}');
                spy.mockRestore();
            });
            """
        )
        self.assertEqual((data["passed"], data["failed"]), (7, 0), data["errors"])

    def test_spyon_builtin_rejects_non_functions_and_vi(self):
        for body in [
            "vi.spyOn(Math, 'PI')",
            "vi.spyOn(vi, 'fn')",
            "vi.spyOn(JSON, 'missing')",
            "vi.spyOn(URL, 'missing')",
        ]:
            with self.subTest(body=body):
                data = self.run_vitest(
                    VITEST_HEAD
                    + f"""
                    test("rejected", () => {{ {body}; }});
                    test("sentinel", () => {{ expect(1).toBe(1); }});
                    """
                )
                self.assertEqual((data["passed"], data["failed"]), (1, 1), (body, data))

    def test_expect_callable_resolves_and_rejects(self):
        data = self.run_vitest(
            VITEST_HEAD
            + """
            test("async function rejects matches toThrow", async () => {
                await expect(async () => {
                    throw new Error("boom");
                }).rejects.toThrow("boom");
            });

            test("async function resolves matches toBe", async () => {
                await expect(async () => 42).resolves.toBe(42);
            });

            test("sync throwing function rejects matches toThrow", async () => {
                await expect(() => {
                    throw new Error("sync");
                }).rejects.toThrow("sync");
            });

            test("function returning promise works with resolves and rejects", async () => {
                await expect(() => Promise.resolve("ok")).resolves.toBe("ok");
                await expect(() => Promise.reject(new TypeError("bad"))).rejects.toThrow(TypeError);
            });

            test("function returning thenable works with resolves", async () => {
                await expect(() => ({ then(resolve) { resolve(7); } })).resolves.toBe(7);
            });

            test("fails when async function does not reject", async () => {
                await expect(async () => 42).rejects.toThrow("nope");
            });

            test("fails when sync function does not throw for rejects", async () => {
                await expect(() => 42).rejects.toThrow("nope");
            });

            test("fails when async function rejects for resolves", async () => {
                await expect(async () => {
                    throw new Error("boom");
                }).resolves.toBe(42);
            });

            test("fails when sync function throws for resolves", async () => {
                await expect(() => {
                    throw new Error("sync");
                }).resolves.toBe(42);
            });
            """
        )
        self.assertEqual((data["passed"], data["failed"]), (5, 4), data["errors"])
        joined = "\n".join(data["errors"])
        self.assertIn("Unexpected promise settlement", joined)
        self.assertIn("Expected a promise for resolves or rejects", joined)


if __name__ == "__main__":
    unittest.main()
