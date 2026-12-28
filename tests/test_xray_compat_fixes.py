"""Regression tests for ESM interop, module.require, Jest timers/URL, vm DONT_CONTEXTIFY, and iterator disposal."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_runtime
else:
    import test_runtime


class XRayCompatFixes(unittest.TestCase):
    def run_bt(self, cwd, *args):
        proc = subprocess.run(
            [test_runtime.BIN, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_mjs_to_mjs_default_interop_in_jest_mode(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jest.config.js").write_text(
                'module.exports = { testMatch: ["**/*.test.js"], testURL: "http://example.test/app" };\n'
            )
            (root / "helper.mjs").write_text(
                "export function named() { return 10; }\nexport default function def(x) { return x * 2; }\n"
            )
            (root / "cjs.cjs").write_text(
                "Object.defineProperty(exports, '__esModule', { value: true });\n"
                "exports.default = function wrong() { return -1; };\n"
                "exports.tag = 'cjs';\n"
            )
            (root / "consumer.mjs").write_text(
                "import def, { named } from './helper.mjs';\n"
                "import cjs from './cjs.cjs';\n"
                "export const run = () => [def(21), named(), cjs.tag];\n"
            )
            (root / "interop.test.js").write_text(
                "import { run } from './consumer.mjs';\n"
                "test('mjs default and cjs default', () => {\n"
                "  expect(run()).toEqual([42, 10, 'cjs']);\n"
                "});\n"
            )
            code, rep = self.run_bt(root, "--native", "--framework", "jest", "--json")
            self.assertEqual((code, rep["passed"], rep["failed"]), (0, 1, 0), rep)
            # Confirm failure propagates when the default export changes.
            (root / "helper.mjs").write_text(
                "export function named() { return 10; }\nexport default function def(x) { return x * 3; }\n"
            )
            code, rep = self.run_bt(root, "--native", "--framework", "jest", "--json")
            self.assertEqual((code, rep["passed"], rep["failed"]), (1, 0, 1), rep)

    def test_module_require_alias_and_error_spy_safety(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jest.config.js").write_text(
                'module.exports = {\n'
                '  testMatch: ["**/*.test.js"],\n'
                '  moduleNameMapper: { "^@app/(.*)$": "<rootDir>/mapped/$1" },\n'
                '};\n'
            )
            (root / "dep.js").write_text("module.exports = { answer: 7 };\n")
            (root / "dep2.js").write_text("module.exports = { answer: 9 };\n")
            (root / "dep3.js").write_text("module.exports = { answer: 11 };\n")
            (root / "dep4.js").write_text("module.exports = { answer: 13 };\n")
            (root / "dep5.js").write_text("module.exports = { answer: 17 };\n")
            (root / "dep6.js").write_text("module.exports = { answer: 19 };\n")
            (root / "invalid-fixture.js").write_text("const = ;\n")
            (root / "mapped").mkdir()
            (root / "mapped" / "helper.js").write_text("module.exports = { tag: 'mapped-ok' };\n")
            (root / "loader.js").write_text(
                "const nodeRequire = module && module.require;\n"
                "const dep = nodeRequire.call(module, './dep');\n"
                "const withProp = module.require;\n"
                "withProp.customProp = {};\n"
                "const dep2 = withProp('./dep2');\n"
                "const mapped = withProp('@app/helper');\n"
                "const fs = nodeRequire.call(module, 'fs');\n"
                "let reassigned = module.require;\n"
                "const beforeReassign = reassigned('./dep3');\n"
                "reassigned = (x) => x;\n"
                "let fnScoped = module.require;\n"
                "export function resetUnused() { fnScoped = (x) => x; return fnScoped('./invalid-fixture.js'); }\n"
                "export function loadAfterUnusedReset() { return fnScoped('./dep4').answer; }\n"
                "let loopReq = module.require;\n"
                "let loopVal = 0;\n"
                "for (loopReq of [loopReq('./dep5')]) { loopVal = loopReq.answer; }\n"
                "if (module.require) { var condReq = module.require; }\n"
                "const condVal = condReq('./dep6').answer;\n"
                "export function readVal() {\n"
                "  return [dep.answer, dep2.answer, beforeReassign.answer, loadAfterUnusedReset(), loopVal, condVal, mapped.tag, fs.readFileSync('x'), reassigned('@app/helper'), reassigned('./invalid-fixture.js')].join(':');\n"
                "}\n"
            )
            (root / "loader.test.js").write_text(
                "import { readVal } from './loader';\n"
                "jest.mock('fs', () => ({ readFileSync: jest.fn(() => 'mocked') }));\n"
                "test('module.require alias respects moduleNameMapper, property writes, branches, loops, and reassignment', () => {\n"
                "  expect(readVal()).toBe('7:9:11:13:17:19:mapped-ok:mocked:@app/helper:./invalid-fixture.js');\n"
                "});\n"
            )
            code, rep = self.run_bt(root, "--native", "--framework", "jest", "--json")
            self.assertEqual((code, rep["passed"], rep["failed"]), (0, 1, 0), rep)
            # Snapshot mismatch must report a real Error even when global.Error is spied on.
            (root / "spy.test.js").write_text(
                "test('snapshot mismatch survives Error spy', () => {\n"
                "  const spy = jest.spyOn(global, 'Error').mockImplementationOnce(() => ({ fake: true }));\n"
                "  try {\n"
                "    expect('actual').toMatchInlineSnapshot('\"expected\"');\n"
                "  } finally {\n"
                "    spy.mockRestore();\n"
                "  }\n"
                "});\n"
            )
            code, rep = self.run_bt(root, "--native", "--framework", "jest", "--json", "spy.test.js")
            self.assertEqual((code, rep["passed"], rep["failed"]), (1, 0, 1), rep)
            self.assertIn("Jest snapshot mismatch", rep["errors"][0])
            self.assertNotIn("[object Object]", rep["errors"][0])

    def test_jest_fake_timers_clock_marker_and_legacy_mode(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jest.config.js").write_text('module.exports = { testMatch: ["**/*.test.js"] };\n')
            (root / "timers.test.js").write_text(
                "afterEach(() => jest.useRealTimers());\n"
                "test('modern fake timers expose clock property', () => {\n"
                "  jest.useFakeTimers('modern');\n"
                "  expect(Object.prototype.hasOwnProperty.call(setTimeout, 'clock')).toBe(true);\n"
                "  let ran = false;\n"
                "  setTimeout(() => { ran = true; }, 50);\n"
                "  jest.advanceTimersByTime(50);\n"
                "  expect(ran).toBe(true);\n"
                "});\n"
                "test('legacy fake timers are Jest mocks and runAllImmediates drains only immediates', () => {\n"
                "  jest.useFakeTimers('legacy');\n"
                "  expect(setTimeout._isMockFunction).toBe(true);\n"
                "  expect(jest.isMockFunction(setTimeout)).toBe(true);\n"
                "  expect(jest.isMockFunction(setImmediate)).toBe(true);\n"
                "  expect(Object.prototype.hasOwnProperty.call(setTimeout, 'clock')).toBe(false);\n"
                "  const events = [];\n"
                "  const cb0 = () => events.push('timeout0');\n"
                "  setTimeout(cb0, 0);\n"
                "  expect(setTimeout).toHaveBeenCalledWith(cb0, 0);\n"
                "  setTimeout.mockClear();\n"
                "  expect(setTimeout).not.toHaveBeenCalled();\n"
                "  setTimeout(() => events.push('timeout'), 1000);\n"
                "  setInterval(() => events.push('interval'), 100);\n"
                "  setImmediate(() => events.push('immediate'));\n"
                "  jest.runAllImmediates();\n"
                "  expect(events).toEqual(['immediate']);\n"
                "  expect(jest.getTimerCount()).toBe(3);\n"
                "});\n"
                "test('node:timers respects ordinary jest.spyOn on globalThis.setTimeout', () => {\n"
                "  const calls = [];\n"
                "  const spy = jest.spyOn(globalThis, 'setTimeout').mockImplementation((fn, ms) => {\n"
                "    calls.push(ms);\n"
                "    return 12345;\n"
                "  });\n"
                "  try {\n"
                "    const id = require('node:timers').setTimeout(() => {}, 77);\n"
                "    expect(id).toBe(12345);\n"
                "    expect(calls).toEqual([77]);\n"
                "  } finally {\n"
                "    spy.mockRestore();\n"
                "  }\n"
                "});\n"
                "test('toMatchObject and inline snapshot match Jest 29 RegExp semantics', () => {\n"
                "  expect({ args: [/hello/i] }).toMatchObject({ args: [/hello/] });\n"
                "  expect({ args: [/hello/i], name: 'x' }).toMatchInlineSnapshot(\n"
                "    { args: [/hello/i], name: 'x' },\n"
                "    `\n"
                "    {\n"
                '      "args": [\n'
                "        {},\n"
                "      ],\n"
                '      "name": "x",\n'
                "    }\n"
                "  `,\n"
                "  );\n"
                "});\n"
            )
            code, rep = self.run_bt(root, "--native", "--framework", "jest", "--json")
            self.assertEqual((code, rep["passed"], rep["failed"]), (0, 4, 0), rep)

    def test_iterator_dispose_and_vm_dont_contextify(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "native.test.js").write_text(
                "import vm from 'node:vm';\n"
                "test('async and sync generator prototypes support Symbol.dispose/asyncDispose including null return', async () => {\n"
                "  let closedSync = false, closedAsync = false;\n"
                "  function* syncGen() { try { yield 1; } finally { closedSync = true; } }\n"
                "  async function* asyncGen() { try { yield 1; } finally { closedAsync = true; } }\n"
                "  const sg = syncGen();\n"
                "  expect(typeof sg[Symbol.dispose]).toBe('function');\n"
                "  sg.next();\n"
                "  sg[Symbol.dispose]();\n"
                "  expect(closedSync).toBe(true);\n"
                "  const ag = asyncGen();\n"
                "  expect(typeof ag[Symbol.asyncDispose]).toBe('function');\n"
                "  await ag.next();\n"
                "  await ag[Symbol.asyncDispose]();\n"
                "  expect(closedAsync).toBe(true);\n"
                "  const iterProto = Object.getPrototypeOf(Object.getPrototypeOf([][Symbol.iterator]()));\n"
                "  const asyncIterProto = Object.getPrototypeOf(Object.getPrototypeOf(Object.getPrototypeOf((async function* () {})())));\n"
                "  const nullSync = Object.assign(Object.create(iterProto), { return: null });\n"
                "  expect(() => nullSync[Symbol.dispose]()).not.toThrow();\n"
                "  const nullAsync = Object.assign(Object.create(asyncIterProto), { return: null });\n"
                "  await expect(nullAsync[Symbol.asyncDispose]()).resolves.toBeUndefined();\n"
                "});\n"
                "test('vm.constants.DONT_CONTEXTIFY, lineOffset, and columnOffset validation', () => {\n"
                "  const ctx = vm.createContext(vm.constants.DONT_CONTEXTIFY);\n"
                "  expect(vm.isContext(ctx)).toBe(true);\n"
                "  const OtherDate = vm.runInContext('Date', ctx, { filename: 'f.js', lineOffset: 0, columnOffset: 0, displayErrors: false });\n"
                "  const d = new OtherDate(NaN);\n"
                "  expect(d instanceof Date).toBe(false);\n"
                "  expect(d instanceof OtherDate).toBe(true);\n"
                "  const shifted = vm.runInContext('new Error().stack', ctx, { filename: 'shifted.js', lineOffset: 10 });\n"
                "  expect(shifted).toContain('shifted.js:11:');\n"
                "  let colErr;\n"
                "  try { vm.runInContext('1', ctx, { columnOffset: 4 }); } catch (e) { colErr = e; }\n"
                "  expect(colErr?.code).toBe('ERR_NOT_IMPLEMENTED');\n"
                "  let negErr;\n"
                "  try { vm.runInContext('1', ctx, { lineOffset: -1 }); } catch (e) { negErr = e; }\n"
                "  expect(negErr?.code).toBe('ERR_NOT_IMPLEMENTED');\n"
                "});\n"
                "test('node:timers setImmediate stays real under vi.useFakeTimers', async () => {\n"
                "  const { vi } = require('vitest');\n"
                "  vi.useFakeTimers();\n"
                "  try {\n"
                "    const realSetImmediate = module.require('timers').setImmediate;\n"
                "    let ran = false;\n"
                "    await new Promise(resolve => realSetImmediate(() => { ran = true; resolve(); }));\n"
                "    expect(ran).toBe(true);\n"
                "  } finally {\n"
                "    vi.useRealTimers();\n"
                "  }\n"
                "});\n"
                "test('vitest toMatchObject still compares RegExp pattern and flags', () => {\n"
                "  const { expect: vExpect } = require('vitest');\n"
                "  vExpect({ pattern: /expected/i }).toMatchObject({ pattern: /expected/i });\n"
                "  vExpect({ pattern: /wrong/ }).not.toMatchObject({ pattern: /expected/ });\n"
                "  vExpect({ pattern: /expected/i }).not.toMatchObject({ pattern: /expected/ });\n"
                "});\n"
            )
            code, rep = self.run_bt(root, "--native", "--json", "native.test.js")
            self.assertEqual((code, rep["passed"], rep["failed"]), (0, 4, 0), rep)


if __name__ == "__main__":
    unittest.main(verbosity=2)
