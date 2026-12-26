"""Vitest host behavior with isolated JavaScriptCore globals and an empty PATH."""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class VitestHost(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")

    def test_suite_deadline_inheritance_and_overrides(self):
        self.write("suite.test.ts", """
          const wait = () => new Promise(resolve => setTimeout(resolve, 15))
          describe("outer", {timeout: 2}, () => {
            beforeEach(wait)
            describe("inner", () => test("inherited", wait))
            describe("longer", {timeout: 1000}, () => test("overridden", wait))
            test("disabled", wait, 0)
            test("restored", wait)
          })
          test("outside", wait)
          describe.skip("skip", {timeout: 2}, () => test("ignored", wait))
        """)
        errors = self.cli(passed=3, failed=2, skipped=1)["errors"]
        for name, error in zip(["inherited", "restored"], errors):
            self.assertIn(name, error)
            self.assertIn("Test timed out in 2ms", error)
        for option in ("{timeout:-1}", "{timeout:5,retry:1}"):
            self.write("suite.test.ts", f'describe("bad", {option}, () => {{}})')
            self.assertIn("timeout", self.cli(passed=0, failed=1)["errors"][0])

    def test_rejection_event_identity_and_listener_order(self):
        self.write("events.test.ts", """
          test("rejection event", async () => {
            const event = "unhandledRejection", reason = Error("boom"), calls = []
            const last = () => calls.push("last")
            function first(error, promise) { calls.push(this, error, promise) }
            process.on(event, last)
            process.prependOnceListener(event, first)
            expect(process.eventNames()).toContain(event)
            expect(process.listeners(event)).toEqual([first, last])
            expect(process.rawListeners(event)[0].listener).toBe(first)
            const rejected = Promise.reject(reason)
            await new Promise(resolve => setTimeout(resolve, 2))
            expect(calls.length).toBe(4)
            expect(calls[0]).toBe(process)
            expect(calls[1]).toBe(reason)
            expect(calls[2]).toBe(rejected)
            expect(calls[3]).toBe("last")
            expect(process.listeners(event)).toEqual([last])
            process.removeAllListeners(event)
            expect(process.listenerCount(event)).toBe(0)
          })
        """)
        self.cli()

    def test_rejection_without_a_working_listener_fails_the_file(self):
        for setup in (
            'process.on("unhandledRejection", () => {}); process.removeAllListeners()',
            'process.once("unhandledRejection", () => { throw Error("listener failed") })',
            'process.once("unhandledRejection", () => {}); Promise.reject("first")',
        ):
            self.write("events.test.ts", f"""
              test("uncaught", () => {{
                {setup}
                Promise.reject("unhandled")
              }})
            """)
            self.assertIn("Unhandled promise rejection", self.cli(passed=0, failed=1)["errors"][0])

    def test_error_without_frames_keeps_its_description(self):
        self.write("stack.test.ts", """
          test("disabled frame capture", () => {
            const limit = Error.stackTraceLimit
            Error.stackTraceLimit = 0
            const error = new TypeError("invalid input")
            Error.stackTraceLimit = limit
            expect(error.stack).toBe("TypeError: invalid input")
            expect(Object.keys(error)).not.toContain("stack")
            error.stack = "custom"
            expect(error.stack).toBe("custom")
            expect(Error("normal").stack).toContain("stack.test.ts")
          })
        """)
        self.cli()

    def test_spy_compares_normalized_urls(self):
        self.write("url.test.ts", """
          test("same URL", () => {
            const go = vi.fn()
            go(new URL("/a/../b?q=1", "https://example.org"))
            expect(go).toHaveBeenCalledWith(new URL("https://example.org/b?q=1"))
            expect(go).not.toHaveBeenCalledWith(new URL("https://example.org/b?q=2"))
          })
          test("different fragment", () => {
            expect(new URL("https://example.org/#a")).toEqual(new URL("https://example.org/#b"))
          })
        """)
        errors = self.cli(passed=1, failed=1)["errors"]
        self.assertIn("different fragment", errors[0])
        self.assertNotIn("Unsupported object", errors[0])

    @unittest.skipUnless(os.environ.get("BLOODTEST_JSDOM"), "requires installed jsdom")
    def test_node_buffer_constructors_survive_dom_installation(self):
        (self.root / "node_modules").symlink_to(Path(os.environ["BLOODTEST_JSDOM"]).resolve())
        self.write("dom.test.ts", """
          // @vitest-environment jsdom
          import {Blob as NodeBlob, File as NodeFile, resolveObjectURL} from "node:buffer"
          test("host files and DOM globals", async () => {
            expect(Blob).not.toBe(NodeBlob)
            expect(File).not.toBe(NodeFile)
            const file = new NodeFile(["text"], "test.txt")
            expect(file).toBeInstanceOf(NodeBlob)
            const id = URL.createObjectURL(file)
            expect(await resolveObjectURL(id).text()).toBe("text")
            URL.revokeObjectURL(id)
            expect(resolveObjectURL(id)).toBeUndefined()
            expect(new URL("/b", "https://example.org")).toEqual(new URL("https://example.org/b"))
            expect(new URL("https://example.org")).not.toEqual(new URL("https://example.net"))
          })
        """)
        self.cli()
