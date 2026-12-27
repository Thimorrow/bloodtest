"""Strict mode of ES modules, and equality of boxed and binary values.

Run python3 tests/test_esm_strict_and_equality.py after make.
"""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

# Every form esbuild may move out of a module wrapper, and one it cannot.
STRICT = r"""
function hoisted(ignored = 1) { return this }
function* generator() { yield this }
export function strict() {
  function nested() { return this }
  return [hoisted(), nested(), generator().next().value]
}
export function rejected() {
  const errors = []
  for (const write of [
    () => { Object.freeze({ a: 1 }).a = 2 },
    () => { ({ get a() { return 1 } }).a = 2 },
    () => { undeclaredByAnyone = 1 },
  ]) {
    try { write(); errors.push(null) } catch (error) { errors.push(error.constructor.name) }
  }
  return errors
}
"""
CHECK = r"""
test("strict", () => {
  function f() { return this }
  expect(f()).toBe(undefined)
  expect(() => { Object.freeze({ a: 1 }).a = 2 }).toThrow(TypeError)
  expect(() => { ({ get a() { return 1 } }).a = 2 }).toThrow(TypeError)
})
"""
IMPORTED = r"""
test("imported", () => {
  expect(strict()).toEqual([undefined, undefined, undefined])
  expect(rejected()).toEqual(["TypeError", "TypeError", "ReferenceError"])
})
"""
SLOPPY = r"""
function hoisted() { return this }
exports.sloppy = () => {
  const frozen = Object.freeze({ a: 1 })
  frozen.a = 2
  return hoisted() === globalThis && frozen.a === 1
}
"""
VITEST = 'import { expect, test, vi } from "vitest"\n'
# A mock needs the per-module loader. The others can be bundled.
MOCK = 'vi.mock("./mocked.js", () => ({ mocked: 2 }))\nimport { mocked } from "./mocked.js"\ntest("mocked", () => { expect(mocked).toBe(2) })\n'


class Project(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.write({"package.json": "{}"})

    def write(self, files):
        for name, source in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source)

    def run_cli(self, *args, passed, failed=0):
        # The second run reads the compiled scripts from the disk cache.
        env = {"HOME": str(self.root), "XDG_CACHE_HOME": str(self.root / ".cache"), "PATH": os.defpath}
        for _ in range(2):
            run = subprocess.run([BIN, *args, "--json"], cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
            self.assertTrue(run.stdout, run.stderr)
            report = json.loads(run.stdout)
            self.assertEqual((report["passed"], report["failed"]), (passed, failed), report["errors"])
            self.assertEqual(run.returncode, 1 if failed else 0)
        return report

    def vitest(self, **counts):
        return self.run_cli("--framework", "vitest", **counts)


class StrictMode(Project):
    def test_module_syntax_and_extensions(self):
        for name in ("a.test.js", "b.test.mjs", "c.test.ts", "d.test.mts", "e.test.tsx", "f.test.jsx"):
            self.write({name: VITEST + CHECK})
        self.vitest(passed=6)

    def test_mode_without_module_syntax(self):
        self.write({"vitest.config.mjs": "export default { test: { globals: true } }",
                    "typed.test.ts": CHECK, "module/package.json": '{"type":"module"}', "module/plain.test.js": CHECK,
                    "plain.test.js": 'test("sloppy", () => { function f() { return this } expect(f()).toBe(globalThis) })'})
        self.vitest(passed=3)

    def test_bundled_and_separate_modules_agree(self):
        imports = 'import { strict, rejected } from "./lib.js"\nimport common from "./common.cjs"\nimport "./plain.js"\n'
        body = CHECK + IMPORTED + r"""
test("sloppy", () => {
  expect(common.sloppy()).toBe(true)
  expect(globalThis.plainMode).toBe("sloppy")
})
"""
        self.write({"lib.js": STRICT, "common.cjs": 'const data = require("./data.json")\nrequire("./typed.ts")\n' + SLOPPY,
                    "data.json": '{"a": 1}', "typed.ts": "function f(this: any) { return this }\nif (f() !== undefined) throw Error('sloppy')\nmodule.exports = 1",
                    "plain.js": "function f() { return this }\nglobalThis.plainMode = f() === globalThis ? 'sloppy' : 'strict'",
                    "mocked.js": "export const mocked = 1",
                    "bundled.test.js": VITEST + imports + body, "separate.test.js": VITEST + MOCK + imports + body})
        self.vitest(passed=7)

    def test_commonjs_can_load_an_es_module(self):
        self.write({"lib.js": STRICT, "old.cjs": 'const { strict } = require("./lib.js")\nexports.strict = strict\n' + SLOPPY,
                    "a.test.js": VITEST + 'import old from "./old.cjs"\ntest("both", () => { expect(old.sloppy()).toBe(true); expect(old.strict()).toEqual([undefined, undefined, undefined]) })'})
        self.vitest(passed=1)

    def test_directive_of_an_entry_stays_in_that_file(self):
        self.write({"common.cjs": SLOPPY, "a.test.js": '"use strict"\nconst { sloppy } = require("./common.cjs")\n' + CHECK
                    + 'test("sloppy", () => { expect(sloppy()).toBe(true) })'})
        self.run_cli("--native", "a.test.js", passed=2)

    def test_top_level_await_and_its_importers(self):
        self.write({"late.js": "await null\n" + STRICT,
                    "a.test.js": VITEST + 'import { strict, rejected } from "./late.js"\n' + CHECK + IMPORTED,
                    "b.test.js": VITEST + 'import { strict, rejected } from "./late.js"\nawait null\n' + CHECK + IMPORTED})
        self.vitest(passed=4)

    def test_default_native_runner(self):
        self.write({"lib.ts": STRICT,
                    "common.cjs": SLOPPY, "a.test.ts": 'import { strict, rejected } from "./lib"\nimport common from "./common.cjs"\n' + CHECK + IMPORTED
                    + 'test("sloppy", () => { expect(common.sloppy()).toBe(true) })'})
        self.run_cli("--native", "a.test.ts", passed=3)

    def test_error_locations_survive_the_split(self):
        self.write({"common.cjs": SLOPPY, "lib.js": "export function fail() {\n  throw Error('here')\n}\n",
                    "a.test.js": VITEST + 'import common from "./common.cjs"\nimport { fail } from "./lib.js"\ntest("fails", () => { common.sloppy(); fail() })'})
        report = self.vitest(passed=0, failed=1)
        self.assertIn(f"{self.root}/lib.js:", report["errors"][0])


# The first three bodies also pass unchanged in Vitest 3.2.4. It ignores the
# bytes in "contents", and its own assertions call the last test's spies.
EQUALITY = VITEST + r"""
const same = (a, b) => { expect(a).toEqual(b); expect(b).toEqual(a); expect({ a }).toEqual({ a: b }) }
const differ = (a, b) => { expect(a).not.toEqual(b); expect(b).not.toEqual(a); expect(() => expect(a).toEqual(b)).toThrow() }
const buffer = (...bytes) => new Uint8Array(bytes).buffer

test("boxed primitives", () => {
  same(new Number(1), new Number(1))
  same(new Number(NaN), new Number(NaN))
  same(new String("ab"), new String("ab"))
  same(new Boolean(false), new Boolean(false))
  same([].constructor(1), new Array().constructor(1))
  same({}.constructor(1), new Object().constructor(1))
  expect(new Number(1)).toStrictEqual(new Number(1))
  differ(new Number(1), new Number(2))
  differ(new Number(0), new Number(-0))
  differ(new String("ab"), new String("ac"))
  differ(new Boolean(false), new Boolean(true))
  differ(new Number(1), 1)
  differ(new Number(1), new String("1"))
  differ(new Number(1), {})
  same(Object.assign(new Number(1), { x: 1 }), new Number(1))
  class Count extends Number {}
  same(new Count(1), new Number(1))
  expect(new Count(1)).not.toStrictEqual(new Number(1))
})
test("array buffers", () => {
  same(buffer(1, 2), buffer(1, 2))
  same(new ArrayBuffer(0), new ArrayBuffer(0))
  expect(buffer(1, 2)).toStrictEqual(buffer(1, 2))
})
test("blobs", () => {
  same(new Blob(["a", "b"]), new Blob(["ab"]))
  same(new File(["a"], "n", { lastModified: 1 }), new File(["a"], "n", { lastModified: 1 }))
  differ(new File(["a"], "n", { lastModified: 1 }), new File(["a"], "n", { lastModified: 2 }))
  differ(new File(["a"], "n", { lastModified: 1 }), new File(["a"], "m", { lastModified: 1 }))
  differ(new Blob(["a"]), new Blob(["ab"]))
  differ(new Blob(["a"], { type: "text/plain" }), new Blob(["a"]))
  differ(new Blob(["a"]), new File(["a"], "n"))
  differ(new Blob(["a"]), {})
  differ(Object.assign(new Blob(["a"]), { x: 1 }), new Blob(["a"]))
})
test("contents", () => {
  differ(new Blob(["a"]), new Blob(["b"]))
  differ(buffer(1, 2), buffer(1, 3))
  differ(buffer(1), buffer(1, 0))
})
test("spies on built-ins", () => {
  const value = () => [{ a: [1, 2], b: new Map([[{}, { a: 1 }]]) }, [], Array(12).fill(0), { [Symbol.for("s")]: 1 }]
  const [left, right] = [value(), value()]
  const spies = [
    vi.spyOn(Object, "getOwnPropertyNames"), vi.spyOn(Object, "getOwnPropertySymbols"),
    vi.spyOn(Object, "getPrototypeOf"), vi.spyOn(Object, "hasOwn"), vi.spyOn(Object, "is"),
    vi.spyOn(Reflect, "ownKeys"), vi.spyOn(Array, "isArray"),
    vi.spyOn(Object, "keys"), // Last, because creating a spy also calls it.
  ]
  expect(left).toEqual(right)
  expect(left).toStrictEqual(right)
  const counts = spies.map((spy) => spy.mock.calls.length)
  expect(spies.at(-1)).toHaveBeenCalledTimes(0)
  Object.keys({})
  expect(spies.at(-1)).toHaveBeenCalledTimes(1)
  for (const spy of spies) spy.mockRestore()
  expect(counts).toEqual([0, 0, 0, 0, 0, 0, 0, 0])
})
"""


class Frames(Project):
    def test_returned_calls_keep_their_frames(self):
        self.write({"a.test.js": VITEST + r"""
function where() { return new Error("here").stack }
function outer() { return where() }
function endless(n) { return endless(n + 1) }
test("frames", () => { const stack = outer(); expect(stack).toContain("outer") })
test("overflow", () => { expect(() => endless(0)).toThrow(RangeError) })
"""})
        self.vitest(passed=2)


class Equality(Project):
    def test_values(self):
        self.write({"a.test.js": EQUALITY})
        self.vitest(passed=5)

    def test_bun(self):
        self.write({"a.test.js": r"""
import { expect, test } from "bun:test"
test("bun", () => {
  expect(new Number(1)).toEqual(new Number(1))
  expect(new Number(1)).not.toEqual(Object.assign(new Number(1), { x: 1 }))
  expect(new Number(1)).not.toEqual(new Number(2))
  expect(new Blob(["a"])).toEqual(new Blob(["a"]))
  expect(new Blob(["a"])).not.toEqual(new Blob(["ab"]))
  expect(new File(["a"], "n", { lastModified: 1 })).toEqual(new File(["a"], "n", { lastModified: 2 }))
})
"""})
        self.run_cli("--native", "a.test.js", passed=1)


if __name__ == "__main__":
    unittest.main()
