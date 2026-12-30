"""Node and Bun behaviour that packages rely on, one test per cause."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class NodeGaps(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "HOME": tmp.name, "PATH": ""}

    def cli(self, *args, status=0):
        result = subprocess.run(args, cwd=self.root, env=self.env, text=True, capture_output=True,
                                timeout=30, check=False)
        self.assertEqual(result.returncode, status, result)
        return result.stdout

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        return path

    def parity(self, source):
        """BloodJS must print what Node prints, and must print something."""
        path = self.write("probe.mjs", source)
        actual = self.cli(ROOT / "bloodjs", path)
        self.assertTrue(actual.strip())
        if NODE:
            self.assertEqual(actual.splitlines(), self.cli(NODE, path).splitlines())

    def passes(self, name, source, count):
        report = json.loads(self.cli(ROOT / "bloodtest", "--blood", "--json", self.write(name, source)))
        self.assertEqual((report["passed"], report["failed"]), (count, 0), report)

    def test_parse_args(self):
        self.parity("""
            import { parseArgs } from "node:util";
            const options = { all: { type: "boolean", short: "a" }, name: { type: "string", short: "n" },
                list: { type: "string", multiple: true, short: "l" }, dir: { type: "string", default: "x" } };
            const show = config => {
                try { console.log(JSON.stringify(parseArgs(config))); }
                catch (error) { console.log(error.name, error.code, error.message); }
            };
            for (const args of [["-anv"], ["-n"], ["--name=v", "p"], ["--name", "-x"], ["-lx", "--list", "y"], ["--no-all"],
                ["--", "-a"], ["--all=1"], ["--what"], ["-"], ["--__proto__=1"]])
                for (const extra of [{}, { strict: false }, { allowPositionals: true, tokens: true }, { allowNegative: true }])
                    show({ args, options, ...extra });
            show({ args: "x" });
            show({ args: [], options: { a: { type: "x" } } });
            show({ args: [], options: { a: { type: "string", short: "ab" } } });
            show({ args: [], options: { a: { type: "boolean", multiple: true, default: [1] } } });
        """)

    def test_events_once_on_and_monitor(self):
        self.parity("""
            import EventEmitter, { once, on, errorMonitor } from "node:events";
            const caught = promise => promise.then(value => value, error => [error.name, error.code, error.message]);
            const show = (...values) => console.log(JSON.stringify(values));
            (async () => {
                const emitter = new EventEmitter();
                setTimeout(() => emitter.emit("a", 1, 2));
                show(await once(emitter, "a"), emitter.listenerCount("error"));
                const failed = caught(once(emitter, "b"));
                emitter.emit("error", new Error("bad"));
                show(await failed, emitter.listenerCount("b"));
                const controller = new AbortController();
                const aborted = caught(once(emitter, "c", { signal: controller.signal }));
                controller.abort();
                show(await aborted, emitter.listenerCount("c"));
                setTimeout(() => { emitter.emit("d", 1); emitter.emit("d", 2); });
                for await (const [value] of on(emitter, "d")) { show(value); if (value === 2) break; }
                emitter.on(errorMonitor, error => show("seen", error.message));
                try { emitter.emit("error", new Error("loud")); } catch (error) { show("thrown", error.message); }
                show(String(EventEmitter.errorMonitor), emitter.listenerCount("d"));
            })();
        """)

    def test_readline_over_a_live_stream(self):
        self.parity("""
            import { createInterface } from "node:readline";
            import { PassThrough } from "node:stream";
            const input = new PassThrough();
            const reader = createInterface({ input });
            reader.on("line", line => console.log("line", line)).on("close", () => console.log("closed"));
            input.write("a\\nb");
            setTimeout(() => {
                input.write("c\\r\\n\\n");
                setTimeout(() => input.end("tail"), 5);
            }, 5);
        """)

    def test_structured_clone(self):
        self.parity("""
            const caught = run => { try { return run(); } catch (error) { return error.name + " " + error.message; } };
            const show = (...values) => console.log(JSON.stringify(values));
            const list = [1];
            Object.defineProperty(list, 1, { get() { return 5; }, enumerable: true });
            const cause = new RangeError("a");
            cause.cause = cause;
            cause.code = "gone";
            const copy = structuredClone(cause);
            class Own extends Error { name = "Own"; }
            show(structuredClone({ get a() { return 3; } }), structuredClone(list));
            show(copy instanceof RangeError, copy.message, copy.cause === copy, copy.code, copy.stack === cause.stack);
            show(structuredClone(new Own("b")).name, typeof structuredClone(new String("s")), String(structuredClone(Object(2n)) + 1n));
            show(caught(() => structuredClone({ get a() { throw new Error("getter"); } })));
        """)

    def test_process_and_buffer_lookups(self):
        self.parity("""
            console.log(Object.prototype.toString.call(process));
            console.log(Buffer.from("a").pipe, typeof Buffer.from("a").on, new Uint8Array(1).then);
        """)

    def test_style_text_follows_the_stream(self):
        self.passes("style.test.js", """
            import { test, expect, vi } from "vitest";
            import { styleText } from "node:util";
            import { PassThrough } from "node:stream";
            test("stream", () => {
                const stream = new PassThrough();
                const colored = () => styleText("red", "x", { stream }) !== "x";
                vi.stubEnv("NO_COLOR", undefined);
                vi.stubEnv("FORCE_COLOR", undefined);
                expect(colored()).toBe(false);
                stream.isTTY = true;
                expect(colored()).toBe(true);
                vi.stubEnv("FORCE_COLOR", "0");
                expect(colored()).toBe(false);
                stream.isTTY = false;
                vi.stubEnv("FORCE_COLOR", "1");
                expect(colored()).toBe(true);
                expect(() => styleText("red", "x", { stream: {} })).toThrow("Stream");
                vi.unstubAllEnvs();
            });
        """, 1)

    def test_bun_titles(self):
        def titles(manager):
            self.write("package.json", json.dumps({"packageManager": manager} if manager else {}))
            path = self.write("title.test.ts", """
                import { test } from "bun:test";
                test.each([[false, null], [2, "b"], [3n, undefined]])("%s and %s", () => {});
                test.each([["7", "x"]])("%d %i 100%% %# %$ %s", () => {});
                test.each([[undefined, "q"]])("%j %p", () => {});
            """)
            report = json.loads(self.cli(ROOT / "bloodtest", "--blood", "--json", "--test-ids", path))
            return [case["titles"][-1] for case in report["tests"]]

        self.assertEqual(titles(None), ["false and null", "2 and b", "3n and undefined", "7 NaN 100% 0 1 %s", 'undefined "q"'])
        self.assertEqual(titles("bun@1.3.13")[:2], ["%s and %s", "%s and b"])

    def test_bun_dynamic_imports(self):
        self.write("lib.ts", "export const value = 3;")
        self.passes("dynamic.test.ts", """
            import { test, expect } from "bun:test";
            import { value } from "./lib";
            test("built-in", async () => {
                const vm = await import("node:vm");
                expect(vm.runInNewContext("1 + 1")).toBe(2);
            });
            test("already linked", async () => { expect((await import("./lib")).value).toBe(value); });
        """, 2)

    def test_vitest_dynamic_imports(self):
        self.write("package.json", '{"type": "module", "version": "1.2.3"}')
        self.write("config.cjs", "module.exports = { a: 1 };")
        self.passes("load.test.js", """
            import { test, expect } from "vitest";
            import path from "node:path";
            import { pathToFileURL } from "node:url";
            const load = file => import(pathToFileURL(file)).then(module => module.default);
            test("CommonJS", async () => { expect(await load("config.cjs")).toEqual({ a: 1 }); });
            test("missing", async () => { await expect(load("missing.js")).rejects.toThrow("Cannot find module"); });
            test("attributes", async () => {
                const module = await import(path.join(import.meta.dirname, "package.json"), { with: { as: "json" } });
                expect(module.default.version).toBe("1.2.3");
            });
        """, 3)

    def test_created_require_resolves_directories_and_temporary_files(self):
        self.write("package.json", '{"type": "module"}')
        self.write("pack/package.json", '{"main": "main.cjs"}')
        self.write("pack/main.cjs", "module.exports = 1;")
        self.passes("resolve.test.js", """
            import { test, expect } from "vitest";
            import fs from "node:fs";
            import os from "node:os";
            import path from "node:path";
            import { createRequire } from "node:module";
            const require = createRequire(import.meta.url);
            test("directory", () => { expect(path.basename(require.resolve(path.join(import.meta.dirname, "pack")))).toBe("main.cjs"); });
            test("temporary", () => {
                const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "x-")), "a.json");
                fs.writeFileSync(file, "{}");
                expect(require.resolve(file.slice(0, -5))).toBe(file);
                expect(() => require.resolve(file + ".none")).toThrow("Cannot find module");
            });
        """, 2)


if __name__ == "__main__":
    unittest.main()
