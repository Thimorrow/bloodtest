"""Native listener limits and Vitest 3.2.4 parameterized titles."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class EventsAndEach(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {}")

    def test_listener_limits(self):
        self.write("events.test.ts", """
          import { test, expect } from "vitest"
          import { EventEmitter, getMaxListeners, setMaxListeners } from "node:events"

          test("independent limits", () => {
            const controller = new AbortController()
            const { signal } = controller
            const target = new EventTarget()
            const emitter = new EventEmitter()
            setMaxListeners(17)
            expect(getMaxListeners(signal)).toBe(17)
            expect(getMaxListeners(target)).toBe(17)
            setMaxListeners(4, signal, emitter, target)
            expect(emitter.getMaxListeners()).toBe(4)
            expect(getMaxListeners(signal)).toBe(4)
            setMaxListeners(0, signal)
            controller.abort()
            expect(getMaxListeners(signal)).toBe(0)
            expect(getMaxListeners(target)).toBe(4)
            expect(getMaxListeners(emitter)).toBe(4)
            expect(getMaxListeners(new AbortController().signal)).toBe(17)
          })

          test("invalid targets", () => {
            for (const value of [{}, null, { on() {} }]) {
              for (const call of [() => getMaxListeners(value), () => setMaxListeners(1, value)]) {
                let error
                try { call() } catch (e) { error = e }
                expect(error).toBeInstanceOf(TypeError)
                expect(error.code).toBe("ERR_INVALID_ARG_TYPE")
              }
            }
          })

          test("getEventListeners and listenerCount on AbortSignal", () => {
            const { getEventListeners, listenerCount } = require("node:events")
            const controller = new AbortController()
            const { signal } = controller
            const onAbort = () => {}
            expect(getEventListeners(signal, "abort")).toEqual([])
            expect(listenerCount(signal, "abort")).toBe(0)
            signal.addEventListener("abort", onAbort)
            expect(getEventListeners(signal, "abort")).toEqual([onAbort])
            expect(listenerCount(signal, "abort")).toBe(1)
            signal.removeEventListener("abort", onAbort)
            expect(getEventListeners(signal, "abort")).toEqual([])
            expect(listenerCount(signal, "abort")).toBe(0)
          })

          test("Request referrer, referrerPolicy, and toMatchObject", () => {
            const a = new Request("http://localhost", {
              method: "POST",
              body: "hi",
              referrer: "http://example.com",
              referrerPolicy: "no-referrer",
            })
            const b = new Request("http://localhost", {
              method: "POST",
              body: "hi",
              referrer: "http://example.com",
              referrerPolicy: "no-referrer",
            })
            expect(a.referrer).toBe("http://example.com/")
            expect(a.referrerPolicy).toBe("no-referrer")
            expect(a).toMatchObject(b)
          })
        """)
        self.cli("--native", passed=4)

    def test_yup_titles(self):
        self.write("node_modules/vitest/package.json", '{"version":"3.2.4"}')
        self.write("rows.test.ts", """
          import { test, expect } from "vitest"
          const schema = { validate() { return true } }
          const check = (_, value, received) => expect(received).toBe(schema)
          test.each([
            ["length", [1, 2, 3], schema],
            ["null", null, schema],
            ["required", undefined, schema],
          ])("Basic validations fail: %s %p", check)
          test.each([["required", [], schema], ["required", ["any"], schema]])
            ("Basic validations pass: %s %p", check)
          test.each([["first", "second", schema]])("%# %p then %s", check)
          test.each([["only"]])("%s %p", () => {})
        """)
        result = self.cli("--native", "--test-ids", passed=7)
        self.assertEqual([case["titles"] for case in result["tests"]], [
            ["Basic validations fail: length %p [ 1, 2, 3 ]"],
            ["Basic validations fail: null %p null"],
            ["Basic validations fail: required %p undefined"],
            ["Basic validations pass: required %p []"],
            ["Basic validations pass: required %p [ 'any' ]"],
            ["0 %p then first second"],
            ["only %p"],
        ])
