"""Vitest toEqual on class instances. Run python3 tests/test_vitest_equality.py after make."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

# These bodies also pass unchanged in Vitest 3.2.4.
CASES = r"""
import { expect, it } from "vitest"

const same = (a, b) => { expect(a).toEqual(b); expect(b).toEqual(a) }
const differ = (a, b) => { expect(a).not.toEqual(b); expect(b).not.toEqual(a) }
class Box { constructor(value) { this.value = value } }
class Other { constructor(value) { this.value = value } }

it("instances and objects", () => {
  same(new Box(1), { value: 1 })
  same(new Box(1), new Box(1))
  same(new Box(1), new Other(1))
  same(new Box(1), Object.assign(Object.create(null), { value: 1 }))
  same({ list: [new Box(new Box(1))] }, { list: [{ value: { value: 1 } }] })
  same(new Map([["a", new Box(1)]]), new Map([["a", { value: 1 }]]))
  same(new Set([new Box(1)]), new Set([{ value: 1 }]))
  same(Object.create({ inherited: 1 }), {})
  expect(new Box(1)).toEqual({ value: expect.any(Number) })
})
it("differences", () => {
  differ(new Box(1), { value: 2 })
  differ(new Box(1), { value: "1" })
  differ(new Box(0), { value: -0 })
  differ(new Box(1), {})
  differ(new Box(1), { value: 1, extra: 1 })
  differ(new Box(1), [1])
  differ(new Box(new Box(1)), { value: { value: 2 } })
  differ(new Map([["a", new Box(1)]]), new Map([["a", { value: 2 }]]))
  expect(() => expect(new Box(1)).toEqual({ value: 2 })).toThrow()
  expect(() => expect(new Box(1)).not.toEqual({ value: 1 })).toThrow()
})
it("only enumerable own keys count", () => {
  class Hidden {
    #secret
    constructor(secret) { this.#secret = secret; this.id = 1 }
    get secret() { return this.#secret }
  }
  same(new Hidden(1), new Hidden(2))
  same(new Hidden(1), { id: 1 })
  differ(new Hidden(1), { id: 1, secret: 1 })
  differ(Object.defineProperty(new Box(1), "value", { enumerable: false }), { value: 1 })
})
it("undefined and symbol keys", () => {
  const key = Symbol("key")
  const keyed = (value) => Object.assign(new Box(1), { [key]: value })
  same(new Box(undefined), {})
  same(new Box(undefined), { other: undefined })
  same(keyed(1), { value: 1, [key]: 1 })
  differ(keyed(1), { value: 1, [key]: 2 })
  differ(keyed(1), { value: 1 })
  differ(keyed(undefined), { value: 1 })
  differ(keyed(undefined), keyed(undefined))
})
it("cycles", () => {
  const loop = (value) => { value.self = value; return value }
  same(loop(new Box(1)), loop({ value: 1 }))
  differ(loop(new Box(1)), loop({ value: 2 }))
  differ(loop(new Box(1)), { value: 1, self: { value: 1 } })
})
it("strict equality keeps the type", () => {
  expect(new Box(1)).not.toStrictEqual({ value: 1 })
  expect(new Box(1)).not.toStrictEqual(new Other(1))
})
it("promises and context", async ({ expect }) => {
  await expect(Promise.resolve(new Box(1))).resolves.toEqual({ value: 1 })
  await expect(Promise.resolve(new Box(1))).resolves.not.toEqual({ value: 2 })
  await expect(Promise.reject(new Box(1))).rejects.toEqual({ value: 1 })
  expect(new Box(1)).toEqual({ value: 1 })
})
"""

# Private state or special rules make a key comparison wrong for these pairs.
OPAQUE = r"""
import { expect, it } from "vitest"
import { AsyncResource } from "node:async_hooks"
import { readdirSync } from "node:fs"
import { BlockList } from "node:net"
import { StringDecoder } from "node:string_decoder"

class List { *[Symbol.iterator]() { yield 1 } }
class Matcher { asymmetricMatch() { return false } }
class Tagged { get [Symbol.toStringTag]() { return "Tagged" } }
const blocked = new BlockList()
blocked.addAddress("127.0.0.1")
const [entry] = readdirSync(".", { withFileTypes: true })
const pairs = {
  promise: [Promise.resolve(1), Promise.resolve(2)],
  weak: [new WeakMap(), new WeakMap()],
  boxed: [new Number(1), new Number(2)],
  iterable: [new List(), new List()],
  matcher: [new Matcher(), {}],
  tagged: [new Tagged(), {}],
  blocklist: [blocked, new BlockList()],
  subclass: [new (class extends BlockList {})(), {}],
  resource: [new AsyncResource("a"), {}],
  decoder: [new StringDecoder("utf8"), { encoding: "utf8" }],
  dirent: [entry, { ...entry }],
}
for (const [name, [a, b]] of Object.entries(pairs))
  it(name, () => {
    for (const check of [() => expect(a).toEqual(b), () => expect(a).not.toEqual(b)])
      expect(check).toThrow("Unsupported object in toEqual")
  })
"""

BOX = """
class Box { constructor(value) { this.value = value } }
const check = () => expect(new Box(1)).toEqual({ value: 1 });
"""


class VitestEquality(unittest.TestCase):
    def run_native(self, source, *args, config=None):
        with TemporaryDirectory() as root:
            if config:
                Path(root, "vitest.config.mjs").write_text(config)
            Path(root, "case.test.js").write_text(source)
            proc = subprocess.run(
                [BIN, "--native", "--json", *args],
                cwd=root, capture_output=True, text=True, timeout=12, check=False,
            )
        return proc.returncode, json.loads(proc.stdout)

    def passes(self, source, count):
        code, report = self.run_native(source)
        self.assertEqual(
            (code, report["passed"], report["failed"]), (0, count, 0), report
        )

    def test_matches_vitest(self):
        self.passes(CASES, 7)

    def test_opaque_values_stay_unsupported(self):
        self.passes(OPAQUE, 11)

    def test_mismatches_fail_the_run(self):
        head = 'import { expect, it } from "vitest"\n' + BOX
        for body in (
            "expect(new Box(1)).toEqual({ value: 2 })",
            "expect(new Box(1)).not.toEqual({ value: 1 })",
            "return expect(Promise.resolve(new Box(1))).resolves.toEqual({ value: 2 })",
        ):
            with self.subTest(body):
                code, report = self.run_native(head + 'it("x", () => {' + body + "})")
                self.assertEqual((code, report["passed"], report["failed"]), (1, 0, 1))
                self.assertIn("toEqual", report["errors"][0])
                self.assertNotIn("Unsupported", report["errors"][0])

    def test_configured_globals(self):
        code, report = self.run_native(
            BOX + 'test("x", check);', "--framework", "vitest",
            config="export default { test: { globals: true } }",
        )
        self.assertEqual((code, report["passed"], report["failed"]), (0, 1, 0), report)

    def test_other_frameworks_keep_their_comparison(self):
        unsupported = 'test("x", () => expect(check).toThrow("Unsupported object"));'
        self.passes(BOX + unsupported, 1)
        self.passes(
            'import { expect, test } from "@jest/globals";' + BOX + unsupported, 1
        )


if __name__ == "__main__":
    unittest.main()
