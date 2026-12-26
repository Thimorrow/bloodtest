"""Global bindings, Error properties, promise matchers and factory defaults."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
HEADER = 'import {test, expect, vi} from "vitest";\n'


class GlobalAndMatcherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def check(self, source, error=None):
        (self.root / "case.test.js").write_text(HEADER + source, encoding="utf-8")
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = subprocess.run(
                    [ROOT / binary, mode, "--json", "case.test.js"],
                    cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                    capture_output=True, text=True, timeout=20)
                self.assertEqual(proc.returncode, int(error is not None), proc)
                data = json.loads(proc.stdout)
                self.assertEqual(data["engine"], "bloodjs")
                self.assertEqual((data["passed"], data["failed"], data["skipped"]),
                                 (1, 0, 0) if error is None else (0, 1, 0), data)
                if error is not None:
                    self.assertIn(error, data["errors"][0])

    def differential(self, body):
        if not NODE:
            self.skipTest("Node required for differential check")
        probe = "function probe() {\n" + body + "\n}\n"
        proc = subprocess.run([NODE, "--input-type=module"], cwd=self.root,
                              input=probe + "console.log(JSON.stringify(probe()))",
                              text=True, capture_output=True, timeout=15, check=True)
        expected = json.dumps(json.loads(proc.stdout))
        self.check(probe + f'test("probe", () => expect(probe()).toEqual({expected}))')

    def test_dynamic_globals(self):
        self.differential("""
            delete globalThis.WebSocket;
            const read = () => typeof WebSocket;
            const before = read();
            class Fake { static OPEN = 1 }
            global["WebSocket"] = Fake;
            const active = read();
            const open = WebSocket.OPEN;
            const shadow = (WebSocket) => WebSocket;
            const local = shadow(42);
            delete globalThis.WebSocket;
            let missing;
            try { missing = WebSocket; } catch (e) { missing = e.name; }
            globalThis.window = 2;
            window++;
            const count = global.window;
            delete global.window;
            return [before, active, open, local, read(), missing, count,
                    typeof window, "window" in globalThis];
        """)

    def test_stub_and_cached_builtin(self):
        self.check("""
            test("restore", () => {
                const read = () => process;
                const original = read();
                globalThis.process = 12;
                expect(read()).toBe(12);
                delete global.process;
                expect(read()).toBe(original);
                vi.stubGlobal("window", 23);
                expect(window).toBe(globalThis.window);
                vi.unstubAllGlobals();
                expect(typeof window).toBe("undefined");
                globalThis.window = 3;
                vi.stubGlobal("window", 4);
                vi.stubGlobal("window", 5);
                expect(window).toBe(5);
                expect(global.window).toBe(5);
                vi.unstubAllGlobals();
                expect(window).toBe(3);
            });
        """)

    def test_error_fields(self):
        self.differential("""
            const err = new Error("broken");
            const alias = err;
            const initial = err.stack.includes("Error: broken");
            err.stack = "custom";
            err.code = "EFAIL";
            alias.status = 503;
            err.response = {ok: false};
            const stack = alias.stack;
            alias.stack = undefined;
            const other = new Error("cause", {cause: err});
            other.stack = 17;
            return [initial, stack, err.stack === undefined, alias.code,
                    Object.hasOwn(err, "code"), Object.keys(err),
                    err.status, alias.response.ok, other.stack, other.cause === err];
        """)

    def test_resolved_throw(self):
        self.check("""
            test("fulfilled", async () => {
                await expect(Promise.resolve(undefined)).resolves.not.toThrow();
                await expect(Promise.resolve({})).resolves.not.toThrowError();
                await expect(Promise.resolve(() => { throw new Error("x") }))
                    .resolves.toThrow("x");
                await expect(Promise.resolve(() => 1)).resolves.not.toThrowError();
                await expect(Promise.reject(new Error("boom"))).rejects.toThrow("boom");
            });
        """)

    def test_matcher_failures(self):
        for expression, error in [
            ("expect(123).toThrow()", "toThrow expects a function"),
            ("expect(Promise.resolve(undefined)).resolves.toThrow()", "toThrow"),
            ('expect(Promise.reject(new Error("boom"))).resolves.not.toThrow()',
             "Unexpected promise settlement"),
            ('expect(Promise.resolve(() => {throw Error("x")})).resolves.not.toThrowError()',
             "toThrow"),
        ]:
            with self.subTest(expression=expression):
                self.check('test("fails", async () => { await ' + expression + '; })', error)

    def test_mock_default(self):
        (self.root / "driver.js").write_text(
            'import pg from "pg"; export const pool = pg.Pool;', encoding="utf-8")
        self.check("""
            vi.mock("pg", () => ({Pool: class FakePool {}}));
            import {pool} from "./driver.js";
            import pg, {Pool} from "pg";
            test("driver", () => {
                expect(pool).toBe(Pool);
                expect(pg.Pool).toBe(Pool);
            });
        """)

    def test_explicit_and_missing_defaults(self):
        self.check("""
            vi.mock("pg", () => ({default: 7, Pool: 2}));
            import pg from "pg";
            test("explicit", () => expect(pg).toBe(7));
        """)
        self.check("""
            vi.mock("pg", () => ({__esModule: false, Pool: 2}));
            import pg from "pg";
            test("commonjs", () => expect(pg.Pool).toBe(2));
        """)
        self.check("""
            vi.mock("pg", () => ({__esModule: true, Pool: 2}));
            import pg from "pg";
            test("missing", () => expect(pg).toBeDefined());
        """, "does not export 'default'")
        (self.root / "real.js").write_text("export const Pool = 2;", encoding="utf-8")
        self.check("""
            import pg from "./real.js";
            test("missing", () => expect(pg).toBeDefined());
        """, "does not export 'default'")
