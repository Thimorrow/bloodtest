"""Express dependencies exercised through the isolated JavaScriptCore CLI."""

import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class ExpressBlockers(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_structured_stack(self):
        self.check(
            """
            function capture() {
              const target = {};
              Error.captureStackTrace(target, capture);
              return target.stack;
            }
            function caller() {
              const error = new Error("example");
              return [error, error.stack, capture()];
            }
            test("depd call sites", () => {
              const original = Error;
              const previous = Error.prepareStackTrace;
              try {
                let formatted;
                Error.prepareStackTrace = (error, stack) => {
                  if (error.message) formatted = error;
                  return stack;
                };
                const limit = Error.stackTraceLimit;
                try {
                  Error.stackTraceLimit = 0;
                  expect(Error().stack).toEqual([]);
                } finally {
                  Error.stackTraceLimit = limit;
                }
                const [error, stack, captured] = caller();
                expect(formatted).toBe(error);
                expect(error.stack).toBe(stack);
                for (const site of [stack[0], captured[0]]) {
                  expect(site.getFunctionName()).toBe("caller");
                  expect(site.getMethodName()).toBe("caller");
                  expect(site.getTypeName()).toBeNull();
                  expect(site.getFileName()).toContain("case.test.js");
                  expect(site.getLineNumber()).toBeGreaterThan(0);
                  expect(site.getColumnNumber()).toBeGreaterThan(0);
                  expect(site.isNative()).toBe(false);
                  expect(site.isEval()).toBe(false);
                  expect(site.getEvalOrigin()).toBeUndefined();
                  expect(site.isConstructor()).toBe(false);
                  expect(site.isToplevel()).toBe(true);
                  expect(site.toString()).toContain("case.test.js");
                }
              } finally {
                Error.prepareStackTrace = previous;
              }
              expect(Error).toBe(original);
              expect(typeof new Error().stack).toBe("string");
            });
            """,
            passed=1,
        )

    def test_immediates(self):
        self.check(
            """
            const { it } = require("mocha");
            it("defers, cancels and forwards arguments", done => {
              const log = [];
              clearImmediate(setImmediate(() => log.push("cancelled")));
              setImmediate((a, b) => {
                expect(log).toEqual(["sync", "tick"]);
                expect(a + b).toBe(42);
                done();
              }, 40, 2);
              process.nextTick(() => log.push("tick"));
              log.push("sync");
            });
            """,
            passed=1,
        )

    def test_callback_reads(self):
        self.check(
            r"""
            const fs = require("node:fs");
            const { it } = require("mocha");
            it("validates immediately and delivers results later", done => {
              const file = "case.test.js";
              expect(() => fs.readFile(file, "utf8")).toThrow();
              expect(() => fs.readFile("bad\0path", done)).toThrow();
              expect(() => fs.readFile(file, "bogus", done)).toThrow();
              let sync = true;
              fs.readFile(file, "utf8", (err, text) => {
                expect(sync).toBe(false);
                expect(err).toBeNull();
                expect(text).toBe(fs.readFileSync(file, "utf8"));
                fs.stat(file, (err, info) => {
                  expect(err).toBeNull();
                  expect(info.isFile()).toBe(true);
                  fs.readdir(".", (err, names) => {
                    expect(err).toBeNull();
                    expect(names).toContain(file);
                    fs.realpath(file, (err, path) => {
                      expect(err).toBeNull();
                      expect(path).toBe(fs.realpathSync(file));
                      done();
                    });
                  });
                });
              });
              sync = false;
            });
            it("reports missing files asynchronously", done => {
              let sync = true;
              fs.readFile("missing", (err, data) => {
                expect(sync).toBe(false);
                expect(err.code).toBe("ENOENT");
                expect(err.path).toBe("missing");
                expect(data).toBeUndefined();
                done();
              });
              sync = false;
            });
            """,
            passed=2,
        )

    def test_request_targets(self):
        self.check(
            """
            const { parse } = require("url");
            test("router request paths", () => {
              const parsed = parse("http://example.com/a/../foo?x=1#top");
              expect(parsed.pathname).toBe("/a/../foo");
              expect(parsed.path).toBe("/a/../foo?x=1");
              expect(parsed.query).toBe("x=1");
              expect(parsed.host).toBe("example.com");
              expect(parse("foo").pathname).toBe("foo");
              expect(parse("*").pathname).toBe("*");
            });
            """,
            passed=1,
        )

    def test_fake_immediates(self):
        self.check(
            """
            import { vi, test, expect } from "vitest";
            import timers from "node:timers";
            test("shared fake queue", () => {
              vi.useFakeTimers();
              try {
                const seen = [];
                clearImmediate(timers.setImmediate(() => seen.push("cancelled")));
                setImmediate(value => seen.push(value), "ok");
                expect(seen).toEqual([]);
                vi.runAllTimers();
                expect(seen).toEqual(["ok"]);
              } finally {
                vi.useRealTimers();
              }
            });
            """,
            passed=1,
        )

    def test_callback_failure_reaches_mocha(self):
        errors = self.check(
            """
            const { it } = require("mocha");
            it("propagates the error", done => require("fs").readFile("missing", done));
            """,
            failed=1,
        )
        self.assertIn("ENOENT", str(errors))
