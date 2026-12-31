"""Run one probe in Node and in the native runtime and compare the results."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

# Describe values that JSON would lose, in the same way on both sides.
SHOW = r"""
function show(value) {
  if (value instanceof Error) return {error: value.name, code: value.code, message: value.message};
  if (typeof value === "bigint") return value + "n";
  if (typeof value === "undefined" || typeof value === "symbol") return String(value);
  if (typeof value === "function") return "function " + value.name;
  if (typeof value === "number" && (!Number.isFinite(value) || Object.is(value, -0)))
    return "number " + (Object.is(value, -0) ? "-0" : value);
  if (value === null || typeof value !== "object") return value;
  if (ArrayBuffer.isView(value) || value instanceof ArrayBuffer) {
    const bytes = value instanceof ArrayBuffer ? new Uint8Array(value)
      : new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
    return {type: value.constructor.name, bytes: [...bytes]};
  }
  if (value instanceof Date) return {date: value.getTime()};
  if (value instanceof Map) return {map: [...value].map(show)};
  if (value instanceof Set) return {set: [...value].map(show)};
  if (Array.isArray(value)) return Array.from(value, show);
  return Object.fromEntries(Object.keys(value).map(key => [key, show(value[key])]));
}
function attempt(fn) {
  try { return show(fn()); } catch (error) { return show(error); }
}
async function settle(value) {
  try { return show(await (typeof value === "function" ? value() : value)); }
  catch (error) { return show(error); }
}
"""


class NodeAPI(unittest.TestCase):
    maxDiff = None

    def run_native(self, source, files=(), mode=("--framework", "vitest")):
        with TemporaryDirectory() as root:
            for name, text in dict(files).items():
                path = Path(root, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            Path(root, "case.test.mjs").write_text(source)
            proc = subprocess.run(
                [BIN, *mode, "--json"], cwd=root, capture_output=True, text=True,
                timeout=30, check=False,
            )
        try:
            report = json.loads(proc.stdout)
        except json.JSONDecodeError:
            self.fail(proc)
        self.assertEqual(proc.returncode, int(report["failed"] > 0), proc)
        return report

    def check(self, source, passed=1, failed=0, **options):
        report = self.run_native('import {test, expect, vi} from "vitest";\n' + source, **options)
        self.assertEqual((report["passed"], report["failed"]), (passed, failed), report)
        return report

    def compare(self, source, files=(), mode=("--framework", "vitest")):
        """`source` defines `async function probe()`, which returns a list."""
        with TemporaryDirectory() as root:
            for name, text in dict(files).items():
                path = Path(root, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            script = Path(root, "reference.mjs")
            script.write_text(
                SHOW + source + "\nprocess.stdout.write(JSON.stringify(show(await probe())));"
            )
            proc = subprocess.run(
                ["node", "--no-warnings", script], cwd=root, capture_output=True, text=True,
                timeout=30, check=False,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected = json.loads(proc.stdout)
        self.assertTrue(expected)
        # Parse a string, so that neither engine's formatter can hide a change.
        report = self.run_native(
            ('import {test} from "vitest";\n' if "vitest" in mode else "") + SHOW + source + """
            test("probe", async () => {
              const text = JSON.stringify(show(await probe()));
              throw Error("<<" + encodeURIComponent(text) + ">>");
            });""", files, mode)
        from urllib.parse import unquote
        self.assertEqual(len(report["errors"]), 1, report)
        error = report["errors"][0]
        self.assertIn("<<", error)
        actual = json.loads(unquote(error.split("<<", 1)[1].split(">>", 1)[0]))
        if isinstance(expected, list):
            for i, (want, got) in enumerate(zip(expected, actual)):
                self.assertEqual(got, want, f"entry {i}")
        self.assertEqual(actual, expected)
