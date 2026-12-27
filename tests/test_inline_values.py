"""Check functions, Maps and errors in native Vitest inline snapshots.

Set BLOODTEST_RUNNERS to an npm project with Vitest to compare the same sources.
"""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

SETUP = r"""
import { expect, test, vi } from "vitest"
class Tagged {
  name = "ValidationError"
  message = "nest.num is bad"
  errors = [this.message]
  inner = [];
  [Symbol.toStringTag] = "Error"
}
class Failure extends Error {
  name = "ValidationError"
  errors = [];
  [Symbol.toStringTag] = "Error"
}
const frozen = map => Object.freeze(Object.defineProperties(map, {
  set: { value() { throw Error("frozen") } },
}))
"""

# Each body must pass here and in Vitest.
PASSING = [
    r"""expect({ params: [() => {}, function named() {}, class A {}], get: async () => {} })
    .toMatchInlineSnapshot(`
      {
        "get": [Function],
        "params": [
          [Function],
          [Function],
          [Function],
        ],
      }
    `)""",
    "expect(new Map()).toMatchInlineSnapshot(`Map {}`)",
    r"""expect(frozen(new Map([["z", { b: 1, a: new Map([[{ k: 1 }, [2]]]) }], ["a", undefined]])))
    .toMatchInlineSnapshot(`
      Map {
        "z" => {
          "a": Map {
            {
              "k": 1,
            } => [
              2,
            ],
          },
          "b": 1,
        },
        "a" => undefined,
      }
    `)""",
    r"""expect([new Tagged(), new Failure("oops"), Object.assign(Error("m"), { code: 1 })])
    .toMatchInlineSnapshot(`
      [
        [ValidationError: nest.num is bad],
        [ValidationError: oops],
        [Error: m],
      ]
    `)""",
]

# Each body must fail here and in Vitest.
MISMATCHES = [
    "expect(() => {}).toMatchInlineSnapshot(`[Function named]`)",
    "expect(new Map([[1, 2]])).toMatchInlineSnapshot(`Map {}`)",
    "expect(new Map([['b', 1], ['a', 2]])).toMatchInlineSnapshot(`\nMap {\n  \"a\" => 2,\n  \"b\" => 1,\n}\n`)",
    "expect(new Tagged()).toMatchInlineSnapshot(`[Error: nest.num is bad]`)",
    "expect(new Failure('a')).toMatchInlineSnapshot(`[ValidationError: b]`)",
]

# Vitest can print these. The native runner must say that it cannot.
UNSUPPORTED = [
    "vi.fn()",
    "Object.assign(() => {}, { $$typeof: Symbol.for('jest.asymmetricMatcher') })",
    "Object.assign(new Tagged(), { '@@__IMMUTABLE_RECORD__@@': true })",
    "Error('m', { cause: Error('c') })",
    "new AggregateError([1], 'm')",
    "Object.assign(new Map(), { extra: 1 })",
    "new (class Custom extends Map {})()",
    "(() => { const map = new Map(); return map.set('self', map) })()",
    "new Map([[Symbol('key'), 1]])",
    "new Set()",
    "new (class Custom {})()",
]


def source(bodies):
    return SETUP + "".join(
        f"test('case {i}', () => {{ {body} }})\n" for i, body in enumerate(bodies)
    )


class InlineValues(unittest.TestCase):
    def run_native(self, bodies):
        with TemporaryDirectory() as folder:
            Path(folder, "case.test.js").write_text(source(bodies))
            proc = subprocess.run(
                [BIN, "--native", "--json"], cwd=folder, env={**os.environ, "PATH": ""},
                capture_output=True, text=True, timeout=20, check=False,
            )
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "blood", report)
        self.assertEqual(proc.returncode, int(bool(report["failed"])), proc)
        return report

    def test_values(self):
        report = self.run_native(PASSING)
        self.assertEqual((report["passed"], report["failed"]), (len(PASSING), 0), report)

    def test_mismatches(self):
        report = self.run_native(MISMATCHES)
        self.assertEqual((report["passed"], report["failed"]), (0, len(MISMATCHES)), report)
        for error in report["errors"]:
            self.assertIn("Inline snapshot mismatch", error)

    def test_unsupported(self):
        report = self.run_native(
            [f"expect({value}).toMatchInlineSnapshot('x')" for value in UNSUPPORTED]
        )
        self.assertEqual((report["passed"], report["failed"]), (0, len(UNSUPPORTED)), report)
        for error in report["errors"]:
            self.assertIn("Unsupported value in inline snapshot", error)

    def test_vitest_agrees(self):
        runners = os.environ.get("BLOODTEST_RUNNERS")
        if not runners:
            self.skipTest("BLOODTEST_RUNNERS is not set")
        modules = Path(runners).resolve() / "node_modules"
        with TemporaryDirectory() as folder:
            Path(folder, "node_modules").symlink_to(modules)
            Path(folder, "case.test.js").write_text(source(PASSING + MISMATCHES))
            # Vitest 5 no longer writes the JSON report to stdout by default.
            output = Path(folder, "report.json")
            proc = subprocess.run(
                ["node", modules / "vitest/vitest.mjs", "run", "--reporter=json",
                 f"--outputFile={output}"],
                cwd=folder, env={**os.environ, "CI": "1"},
                capture_output=True, text=True, timeout=60, check=False,
            )
            self.assertTrue(output.exists(), proc)
            report = json.loads(output.read_text())
        states = [case["status"] for case in report["testResults"][0]["assertionResults"]]
        self.assertEqual(
            states, ["passed"] * len(PASSING) + ["failed"] * len(MISMATCHES), report
        )


if __name__ == "__main__":
    unittest.main()
