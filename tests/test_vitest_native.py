"""Exercise Vitest imports on the compiled JavaScriptCore runner with an empty PATH."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

# This fixture can also run unchanged in Vitest.
CASES = r"""
import { test, it, suite, beforeEach, afterEach, onTestFinished, expect, vi } from "vitest"
import { isDeepStrictEqual as same } from "node:util"
const actual = 7
const order = []
suite("contexts", () => {
  let saved
  beforeEach(ctx => {
    saved = ctx
    ctx.onTestFinished(() => { order.push("outer") })
    return () => { order.push("cleanup") }
  })
  afterEach(ctx => { expect(ctx).toBe(saved); order.push("after") })
  it("body", async ({ task, expect, onTestFinished, onTestFailed }) => {
    expect.assertions(2)
    expect(task.name).toBe("body")
    onTestFailed(() => { order.push("failure") })
    onTestFinished(async ctx => {
      await Promise.resolve()
      expect(ctx).toBe(saved)
      order.push("inner")
    })
    await expect(Promise.resolve(actual)).resolves.toSatisfy(x => x === 7, "seven")
  })
})
test("order", () => {
  expect(order).toEqual(["after", "cleanup", "inner", "outer", ...(actual === 7 ? [] : ["failure"])])
})
test("finish", () => onTestFinished(async () => {
  await expect(Promise.resolve(actual)).resolves.toBe(7)
}))
test.for([[3, 4]])("row %i + %i", ([a, b], { expect }) => {
  expect.hasAssertions()
  expect(a + b).toBe(actual)
})
test.each([[3, 4]])("spread %i + %i", (a, b) => expect(a + b).toBe(7))
test.skipIf(true)("skip", () => { throw Error("skipped") })
test.runIf(true)("values", () => {
  expect(null).toBeNullable()
  expect(3).not.toSatisfy(x => x === 2)
  expect(1).toBeOneOf([])
  expect(undefined).toBeNullable()
  expect(0).not.toBeNullable()
  expect(1n).toBeTypeOf("bigint")
  expect({ n: actual }).toBeOneOf(new Set([{ n: 7 }]))
  expect([{ n: 7 }]).toContainEqual({ n: expect.toSatisfy(n => n > 0) })
  expect([3.001, 4]).toEqual([expect.closeTo(3), expect.not.toBeOneOf([1, 2])])
})
test("rejects", async () => {
  const fn = vi.fn(async () => { throw new TypeError("bad " + actual) })
  await expect(fn).rejects.toThrowError(/bad 7/)
  expect(fn).toHaveBeenCalledExactlyOnceWith()
  expect(() => { throw Error("no") }).toThrowError(expect.objectContaining({message: "no"}))
  await expect(() => Promise.reject("no")).rejects.not.toBe("yes")
})
test("mock", async () => {
  const first = vi.fn(x => ({ x }))
  const last = vi.fn()
  first(actual)
  last({ id: actual }, undefined)
  await expect(Promise.resolve(last)).resolves.toHaveBeenCalledExactlyOnceWith(
    {id: expect.toSatisfy(n => n === 7)}, undefined)
  expect(last).not.toHaveBeenCalledExactlyOnceWith({id: 7})
  expect(last).toHaveBeenCalledAfter(first)
  expect(first).toHaveBeenCalledBefore(last)
  first.mockImplementationOnce(() => { throw Error("stop") })
  expect(() => first()).toThrowError("stop")
  expect(first).toHaveReturnedTimes(1)
  expect(first).toHaveNthReturnedWith(1, {x: 7})
  expect(first).not.toHaveLastReturnedWith(undefined)
  expect(first).toReturnWith({ x: expect.any(Number) })
  expect(first).toBeCalledTimes(2)
})
test("snapshot", () => {
  expect("hello").toMatchInlineSnapshot(`"hello"`)
  expect(() => { throw TypeError("bad") }).toThrowErrorMatchingInlineSnapshot(`[TypeError: bad]`)
  expect({ z: actual, a: [1n, null] }).toMatchInlineSnapshot(`
    {
      "a": [
        1n,
        null,
      ],
      "z": 7,
    }
  `)
})
test("strict", () => expect(same({ n: [actual] }, { n: [7] })).toBe(true))
"""

EQUALITY = """
import { test, expect } from "vitest"
import { isDeepStrictEqual as same } from "node:util"
import util from "util"
test("equality", () => {
  class A { constructor() { this.x = 1 } }
  class B extends A {}
  const a = new A(), b = new B()
  const one = {}, two = {}
  one.self = one; two.self = two
  const key = Symbol()
  const regexp = /x/g; regexp.lastIndex = 1
  const view = x => new DataView(Uint8Array.of(123, x).buffer, 1)
  const map = x => new Map([[new A(), new Set([x, { y: NaN }])]])
  for (const [left, right] of [
    [one, two], [a, new A()], [map(3), map(3)], [view(2), view(2)],
    [new TypeError("x"), new TypeError("x")], [Object(2n), Object(2n)],
    [{ [key]: 2 }, { [key]: 2 }], [/x/g, /x/g], [new Date(4), new Date(4)]
  ]) expect(same(left, right)).toBe(true)
  for (const [left, right] of [
    [{ a }, { a: b }], [a, { x: 1 }], [{}, Object.create(null)], [0, -0],
    [{ x: undefined }, {}], [[, 1], [undefined, 1]], [map(3), map(4)],
    [view(1), view(2)], [new Uint8Array([1]), new Int8Array([1])],
    [{ [key]: 2 }, {}], [regexp, /x/g], [new Date(1), new Date(2)],
    [new Error("a"), new Error("b")], [Object(1), Object(2)],
    [new Error("a", { cause: 0 }), new Error("a", { cause: 1 })],
    [new WeakSet(), new WeakSet()], [Promise.resolve(1), Promise.resolve(1)],
    [expect.any(Number), 1], [one, { self: {} }]
  ]) {
    expect(same(left, right)).toBe(false)
    expect(util.isDeepStrictEqual(right, left)).toBe(false)
  }
  expect(same({ a }, { a: b }, true)).toBe(true)
  expect(same({ a }, { a: { x: 2 } }, true)).toBe(false)
})
"""


class NativeVitest(unittest.TestCase):
    def run_native(self, folder, *options, runs=1):
        proc = subprocess.run(
            [BIN, "--native", "--json", *options],
            cwd=folder, env={**os.environ, "PATH": ""},
            input="\n" * runs, capture_output=True, text=True, timeout=20, check=False,
        )
        reports = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(reports), runs, proc)
        for report in reports:
            self.assertEqual(report["engine"], "blood", report)
        self.assertEqual(proc.returncode, int(bool(reports[-1]["failed"])), proc)
        return reports

    def test_fault_and_repair(self):
        with TemporaryDirectory() as folder:
            path = Path(folder, "case.test.js")
            for n in (7, 8, 7):
                path.write_text(CASES.replace("const actual = 7", f"const actual = {n}"))
                [report] = self.run_native(folder)
                failed = 8 if n == 8 else 0
                self.assertEqual((report["passed"], report["failed"], report["skipped"]),
                                 (10 - failed, failed, 1), report)
                self.assertEqual(len(report["errors"]), failed, report)
                if failed:
                    for name in ("body", "finish (onTestFinished)", "row 3 + 4", "values",
                                 "rejects", "mock", "snapshot", "strict"):
                        self.assertTrue(any(f" > {name}: " in e for e in report["errors"]), report)

    def test_suite_hierarchy_for_conditional_skip(self):
        with TemporaryDirectory() as folder:
            Path(folder, "case.test.js").write_text("""
                import {test, expect, describe, beforeEach} from "vitest"
                beforeEach(({task, skip}) => skip(task.suite?.name === "ignore"))
                test("root", ({task}) => expect(task.suite).toBeUndefined())
                describe("outer > title", () => {
                    describe("ignore", () => test("skip", () => { throw Error("ran") }))
                    describe("inner", () => test("run", ({task}) => {
                        expect(task.suite.name).toBe("inner")
                        expect(task.suite.suite.name).toBe("outer > title")
                        expect(task.suite.suite.suite).toBeUndefined()
                    }))
                })
            """)
            [report] = self.run_native(folder)
            self.assertEqual((report["passed"], report["failed"], report["skipped"]),
                             (2, 0, 1), report)

    def test_runtime_skip_and_instance_of(self):
        with TemporaryDirectory() as folder:
            Path(folder, "case.test.js").write_text("""
                import {test, expect, beforeEach, afterEach} from "vitest"
                let cleaned = 0, stale
                beforeEach(({task, skip}) => { if (task.name === "setup") skip() })
                afterEach(() => { cleaned++ })
                test("setup", () => { throw Error("unreachable") })
                test("async", async ({skip}) => {
                    stale = skip
                    await Promise.resolve()
                    skip(true, "reason")
                    throw Error("unreachable")
                })
                test("normal", ({skip}) => {
                    skip(false)
                    expect(cleaned).toBe(2)
                    expect(stale).toThrow()
                    expect(new TypeError()).instanceOf(Error)
                    expect({}).not.instanceOf(Error)
                })
                test("bad instance", () => expect({}).instanceOf(Error))
                test("bad cleanup", ({skip, onTestFinished}) => {
                    onTestFinished(() => { throw Error("cleanup failed") })
                    skip("reason")
                })
                test("unobserved", ({skip}) => {
                    expect(Promise.resolve(1)).resolves.toBe(2)
                    skip()
                })
            """)
            [report] = self.run_native(folder)
            self.assertEqual((report["passed"], report["failed"], report["skipped"]),
                             (1, 3, 2), report)
            for title in ("bad instance", "bad cleanup", "unobserved"):
                self.assertTrue(any(" > " + title in e for e in report["errors"]), report)

    def test_strict_equality(self):
        with TemporaryDirectory() as folder:
            Path(folder, "case.test.js").write_text(EQUALITY)
            [report] = self.run_native(folder)
            self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_lazy_import_and_rejection_factory(self):
        with TemporaryDirectory() as folder:
            Path(folder, "case.test.js").write_text("""
                test("lazy", async () => {
                  const { expect, onTestFinished } = require("vitest")
                  let calls = 0
                  const rejected = expect(() => {
                    calls++
                    return Promise.reject(new TypeError("bad"))
                  }).rejects
                  await rejected.toThrowError("bad")
                  await rejected.toEqual(new TypeError("bad"))
                  await expect(Promise.resolve(1)).resolves.not.toThrowError()
                  onTestFinished(() => expect(calls).toBe(1))
                })
            """)
            [report] = self.run_native(folder)
            self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_hooks_do_not_swallow_errors_or_leak(self):
        source = """
        import { it, expect, onTestFailed } from "vitest"
        const log = []
        let old
        it("broken", ctx => {
          old = ctx
          onTestFailed(({ task }) => { log.push(task.result.state) })
          ctx.onTestFinished(() => { log.push("finish") })
          ctx.onTestFinished(() => { expect(() => Promise.reject(2)).rejects.toBe(3) })
          throw Error("original")
        })
        it("sibling", ctx => {
          expect(ctx).not.toBe(old)
          expect(log).toEqual(["finish", "fail"])
          expect(() => old.onTestFinished(() => {})).toThrow()
          expect(() => old.expect(1)).toThrow()
        })
        """
        with TemporaryDirectory() as folder:
            for name in ("a", "b"):
                Path(folder, name + ".test.js").write_text(source)
            for flags in (("--serial", "--no-isolate"), ("--hot", "--stdin")):
                for report in self.run_native(folder, *flags, runs=3 if "--hot" in flags else 1):
                    self.assertEqual((report["passed"], report["failed"]), (2, 2), report)
                    self.assertEqual(len(report["errors"]), 4, report)
                    for name in ("a", "b"):
                        self.assertIn(name + ".test.js > broken: Error: original", str(report))
                        self.assertIn(name + ".test.js > broken (onTestFinished): Error: expected", str(report))

    def test_invalid_uses_fail_even_under_negation(self):
        cases = [
            "ctx.missing()", "ctx.bench?.()", "ctx.onTestFinished(42)", "ctx.onTestFailed(function* () {})",
            "ctx.onTestFinished(() => ctx.onTestFinished(() => {}))",
            "ctx.expect.assertions(2); ctx.expect(1).toBe(1)", "expect.hasAssertions()",
            "expect(1).not.toSatisfy(null)", "expect(1).toSatisfy(async () => false)",
            "expect(1).not.toSatisfy(() => { throw Error('predicate') })",
            ("const f = vi.fn(); f(1); f(2); expect(f).toHaveBeenCalledWith("
             "expect.toSatisfy(x => { if (x === 1) throw Error('predicate'); return true }))"),
            "expect(1).not.toBeOneOf(1)", "expect(1).not.toBeTypeOf('integer')",
            "expect({}).not.toContainEqual(1)", "expect(() => 4).rejects.not.toBe(5)",
            "expect(() => { throw Error('sync') }).rejects.toThrowError('sync')",
            "expect(() => Promise.resolve(3)).rejects.not.toThrowError()",
            "expect(() => Promise.reject(Error('a'))).rejects.not.toThrowError('a')",
            "expect(() => {}).not.toHaveBeenCalledExactlyOnceWith()",
            "const f = vi.fn(); f(1); f(1); expect(f).toHaveBeenCalledExactlyOnceWith(1)",
            "expect(vi.fn()).not.toHaveBeenCalledAfter(() => {})",
            "expect(vi.fn()).not.toHaveNthReturnedWith(0, 1)",
            "expect(1).toSatisfy(function* () { yield true })",
            "expect(same(new URLSearchParams('a'), new URLSearchParams('b'))).toBe(false)",
            "expect(same(new DataView(new ArrayBuffer(1)), new ArrayBuffer(1), true)).toBe(false)",
            "expect(1).toMatchInlineSnapshot()", "expect(1).not.toMatchInlineSnapshot('2')",
            "expect(new Map()).toMatchInlineSnapshot('{}')", "expect({}).toMatchInlineSnapshot({}, '{}')",
            "expect(1).unknown()", "expect.soft(1).toBe(2)", "expect.toBeFasterThan?.(1)", "expect(1).not.unknown?.()",
            "expect(Promise.resolve(1)).resolves.unknown?.()",
        ]
        source = 'import {test, expect, vi} from "vitest";\n'
        source += 'import {isDeepStrictEqual as same} from "node:util";\n'
        source += "".join(
            f"test('case {i}', ctx => {{ {case} }});\n" for i, case in enumerate(cases)
        )
        with TemporaryDirectory() as folder:
            Path(folder, "case.test.js").write_text(source)
            [report] = self.run_native(folder)
            self.assertEqual((report["passed"], report["failed"]), (0, len(cases)), report)
            self.assertEqual(len(report["errors"]), len(cases), report)
            for i, error in enumerate(report["errors"]):
                self.assertRegex(error, rf"case {i}(?: \(onTestFinished\))?: ")

    def test_callback_arity_stays_adapter_specific(self):
        with TemporaryDirectory() as folder:
            for i, case in enumerate((
                'import {test} from "bun:test"; test("bun", done => {})',
                'import {test} from "vitest"; test("too many", (ctx, done) => {})',
                'import {test} from "vitest"; test("generator", function* (ctx) {})',
                'import {onTestFinished} from "vitest"; onTestFinished(() => {})',
            )):
                Path(folder, f"{i}.test.js").write_text(case)
            [report] = self.run_native(folder)
            self.assertEqual((report["passed"], report["failed"]), (0, 4), report)
            self.assertIn("zero-argument", str(report))
            self.assertIn("Generator", str(report))


if __name__ == "__main__":
    unittest.main()
