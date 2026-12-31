"""Host features that React, its test helpers and DOM packages rely on."""

import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]


class ReactHost(unittest.TestCase):
    def run_test(self, files, passed, failed=0):
        with tempfile.TemporaryDirectory() as directory:
            for name, text in files.items():
                path = pathlib.Path(directory, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            entry = next(name for name in files if ".test." in name)
            proc = subprocess.run([ROOT / "bloodjs", "--test", "--json", entry], cwd=directory,
                                  capture_output=True, text=True, timeout=60)
        data = json.loads(proc.stdout.splitlines()[-1])
        self.assertEqual((data["passed"], data["failed"], proc.returncode), (passed, failed, int(failed > 0)), proc.stdout + proc.stderr)
        return data

    def test_message_port_handler_property(self):
        self.run_test({"a.test.js": """
            import { expect, test } from "vitest";
            test("handler", async () => {
                const { port1, port2 } = new MessageChannel();
                const seen = [];
                expect(port1.onmessage).toBe(null);
                port2.postMessage("queued");
                await new Promise(done => setTimeout(done, 5));
                port1.onmessage = () => seen.push("replaced");
                await new Promise(done => {
                    port1.onmessage = event => { seen.push(event.type, event.data, event.target === port1); done(); };
                });
                port1.off("message", port1.onmessage);
                await new Promise(done => {
                    port1.on("message", value => { seen.push(value); done(); });
                    port2.postMessage("both");
                });
                port1.onmessage = null;
                expect(port1.onmessage).toBe(null);
                await new Promise(done => { port1.once("message", done); port2.postMessage("last"); });
                expect(seen).toEqual(["message", "queued", true, "message", "both", true, "both", "last"]);
                port1.close();
            });
        """}, 1)

    def test_module_object_has_require(self):
        self.run_test({
            "node_modules/old/package.json": '{"main": "index.js"}',
            "node_modules/old/other.js": "module.exports = 7;",
            "node_modules/old/index.js": """
                const name = ("require" + Math.random()).slice(0, 7);
                exports.later = (module && module[name]).call(module, "timers").setImmediate;
                exports.other = module.require("./other.js");
                exports.keys = Object.keys(module).includes("require");
            """,
            "a.test.js": """
                import { expect, test } from "vitest";
                import { keys, later, other } from "old";
                test("require", async () => {
                    expect([other, keys]).toEqual([7, false]);
                    expect(await new Promise(done => later(done, "ran"))).toBe("ran");
                });
            """}, 1)

    def test_performance_entry(self):
        self.run_test({"a.test.js": """
            import { expect, test } from "vitest";
            import { PerformanceEntry, performance } from "node:perf_hooks";
            test("entries", () => {
                expect(performance.mark("a")).toBeInstanceOf(PerformanceEntry);
                expect(performance.measure("b") instanceof PerformanceEntry).toBe(true);
                expect({} instanceof PerformanceEntry).toBe(false);
                expect([PerformanceEntry.name, PerformanceEntry.length]).toEqual(["PerformanceEntry", 0]);
                expect(() => new PerformanceEntry()).toThrow("Illegal constructor");
            });
        """}, 1)

    def test_bun_timers_outlive_a_synchronous_callback(self):
        data = self.run_test({"a.test.js": """
            import { afterEach, expect, test } from "bun:test";
            let fired = 0;
            afterEach(() => { setTimeout(() => { fired += 1; }, 1); });
            test("starts", () => { setTimeout(() => { fired += 10; }, 1); });
            test("sees both", async () => {
                await new Promise(done => setTimeout(done, 20));
                expect(fired).toBe(11);
                setTimeout(() => { throw new Error("from a timer"); }, 1);
            });
            test("fails", async () => { await new Promise(done => setTimeout(done, 20)); });
            test("leaves one behind", () => { setTimeout(() => { throw new Error("never"); }, 60000); });
        """}, 3, 1)
        self.assertIn("from a timer", data["errors"][0])

    def test_bun_compiles_jsx_with_the_automatic_runtime(self):
        react = {
            "node_modules/react/package.json": '{"main": "index.js"}',
            "node_modules/react/index.js": 'exports.createElement = type => "classic " + type;',
            "node_modules/react/jsx-runtime.js": 'exports.jsx = exports.jsxs = type => "automatic " + type;'}
        self.run_test({**react, "bare.js": "export const bare = () => <b/>;",
            "bound.js": 'import React from "react"; export const bound = () => <b/>;',
            "a.test.js": """
                import { expect, test } from "bun:test";
                import { bare } from "./bare.js";
                import { bound } from "./bound.js";
                test("runtime", () => {
                    expect([bare(), bound(), <i/>]).toEqual(["automatic b", "classic b", "automatic i"]);
                });
            """}, 1)
        self.run_test({**react, "a.test.jsx": """
            /** @jsxRuntime classic */
            import { expect, test } from "bun:test";
            test("pragma", () => expect(() => <i/>).toThrow("React"));
        """}, 1)


if __name__ == "__main__":
    unittest.main()
