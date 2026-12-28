"""Vitest runtime behavior through the compiled CLI with no runner in PATH."""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class RuntimeCalls(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")

    def test_test_and_hook_deadlines(self):
        self.write("vite.config.ts", "export default {test:{globals:true,testTimeout:2,hookTimeout:2}}")
        self.write("time.test.ts", """
          const wait = () => new Promise(resolve => setTimeout(resolve, 15))
          beforeAll(wait, 1000)
          beforeEach(wait, 1000)
          afterEach(wait, 1000)
          afterAll(wait, 1000)
          test("options", {timeout: 1000}, wait)
          it("numeric", wait, 1000)
          test("timeout", wait, 3)
          test("default", wait)
          describe("hook failure", () => {
            beforeEach(wait, 3)
            test("unreachable", () => { throw Error("body ran") })
          })
        """)
        errors = self.cli(passed=2, failed=3)["errors"]
        for error, message in zip(errors, ["Test timed out in 3ms", "Test timed out in 2ms", "Hook timed out in 3ms"]):
            self.assertIn(message, error)
        for option in ("-1", "{timeout:NaN}"):
            self.write("time.test.ts", f'test("bad options", {option}, () => {{}})')
            self.assertIn("timeout", self.cli(passed=0, failed=1)["errors"][0])

    def test_each_spreads_only_uniform_tuple_tables(self):
        self.write("rows.test.ts", """
          test.each([1, null, ["coach"]])("mixed %j", value => {
            if (value) expect(value === 1 || Array.isArray(value)).toBe(true)
          })
          test.each([[1, 2], [2, 1]])("tuple %i", (a,b) => expect(a+b).toBe(3))
        """)
        self.cli(passed=5)

    def test_abort_signal_deadline_and_immediate_jobs(self):
        self.write("signal.test.ts", """
          test("deadline", async () => {
            expect(() => AbortSignal.timeout(-1)).toThrow()
            expect(() => AbortSignal.timeout("2")).toThrow()
            const unused = AbortSignal.timeout(60000)
            const long = [0x80000000, 0xffffffff].map(ms => AbortSignal.timeout(ms))
            expect(() => AbortSignal.timeout(0x100000000)).toThrow()
            const signal = AbortSignal.timeout(5)
            await new Promise(resolve => signal.addEventListener("abort", resolve))
            expect(signal.aborted).toBe(true)
            expect(signal.reason.name).toBe("TimeoutError")
            expect(unused.aborted).toBe(false)
            expect(long.map(s => s.aborted)).toEqual([false, false])
            let n = 0
            clearImmediate(setImmediate(() => n++))
            await new Promise(resolve => setImmediate(resolve))
            expect(n).toBe(0)
          })
        """)
        self.cli()

    def test_assert_and_raw_file_snapshot(self):
        self.write("src/a.test.ts", """
          import {assert, expect, test} from "vitest"
          test("direct key", () => {
            assert.ok(1)
            assert(true)
            expect({"x.y":3,x:{y:4}}).toHaveProperty("x.y",3)
            expect({x:{y:4}}).toHaveProperty("x.y",4)
          })
          test("text", async () => { await expect("first\\nsecond").toMatchFileSnapshot("./value.txt") })
          test("returned", () => expect("first\\nsecond").toMatchFileSnapshot("./value.txt"))
          test("unawaited", () => { expect("first\\nsecond").toMatchFileSnapshot("./value.txt") })
          test("fail", () => assert.fail("forced failure"))
          test("falsy", () => assert.ok(false, "not true"))
        """)
        self.write("src/value.txt", b"first\r\nsecond")
        report = self.session()
        errors = report(3, 3)["errors"]
        self.assertIn("was not awaited", errors[0])
        self.assertIn("forced failure", errors[1])
        self.assertIn("not true", errors[2])
        self.write("src/value.txt", "first\nsecond\n")
        self.assertIn("snapshot mismatch", report(1, 5)["errors"][0])
        self.write("src/value.txt", "first\nsecond")
        report(3, 3)
        (self.root / "src/value.txt").unlink()
        self.assertIn("ENOENT", self.cli(passed=1, failed=5)["errors"][0])

    def test_file_snapshots_through_promise_matchers(self):
        self.write("src/value.txt", "expected")
        self.write("src/promise.test.ts", """
          test("resolved", async () => {
            await expect(Promise.resolve("expected")).resolves.toMatchFileSnapshot("./value.txt")
          })
          test("rejected", async () => {
            await expect(Promise.reject("expected")).rejects.toMatchFileSnapshot("./value.txt")
          })
          test("unawaited mismatch", () => {
            expect(Promise.resolve("wrong")).resolves.toMatchFileSnapshot("./value.txt")
          })
          test("wrong settlement", async () => {
            await expect(Promise.reject("expected")).resolves.toMatchFileSnapshot("./value.txt")
          })
        """)
        errors = self.cli(passed=2, failed=2)["errors"]
        self.assertIn("File snapshot mismatch", errors[0])
        self.assertIn("expected promise to resolve", errors[1])

    def test_literal_calls_follow_importer_and_preserve_original(self):
        self.write("lib/source.ts", """
          globalThis.starts = (globalThis.starts ?? 0) + 1
          export const value = await Promise.resolve(globalThis.starts)
        """)
        self.write("lib/helper.ts", """
          import {vi as tool} from 'vitest'
          export const original = () => tool.importActual('./source')
          export const unmock = () => tool.doUnmock('./source')
          export const change = () => tool.doMock('./source', async () => ({value: 9}))
        """)
        self.write("a.test.ts", """
          import {vi, test, expect} from 'vitest'
          import {original, unmock, change} from './lib/helper'
          import {value} from './lib/source'
          vi.mock('./lib/source', async () => {
            const real = await vi.importActual<typeof import('./lib/source')>('./lib/source')
            return {...real, value: real.value + 3}
          })
          test("partial", async () => {
            expect(value).toBe(4)
            expect((await original()).value).toBe(1)
            expect(globalThis.starts).toBe(1)
            expect((await import('./lib/source')).value).toBe(4)
            change()
            expect((await import('./lib/source')).value).toBe(9)
            expect(value).toBe(4)
            unmock()
            expect((await import('./lib/source')).value).toBe(1)
            vi.resetModules()
            expect((await import('./lib/source')).value).toBe(2)
            expect((await original()).value).toBe(2)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_mock_registry_and_import_returning_factory(self):
        self.write("source.ts", "export const n = 1")
        self.write("fake.ts", "export const n = 7")
        self.write("consumer.ts", "import {n} from './source'; export const value = n")
        self.write("a.test.ts", """
          import {value} from './consumer'
          vi.mock('./source', () => import('./fake'))
          test('mock', async () => {
            expect(value).toBe(7)
            vi.resetModules()
            expect((await import('./consumer')).value).toBe(7)
            vi.doUnmock('./source')
            vi.resetModules()
            expect((await import('./consumer')).value).toBe(1)
            vi.doMock('./source', async () => { throw Error('factory rejected') })
            await expect(import('./source')).rejects.toThrow('factory rejected')
            await expect(import('./source')).rejects.toThrow('factory rejected')
            vi.doUnmock('./source')
            vi.resetModules()
            expect((await import('./source')).n).toBe(1)
            await expect(vi.importActual('./missing')).rejects.toThrow('Cannot resolve')
          })
        """)
        self.cli()
        self.write("fake.ts", "throw Error('fake failed')")
        self.assertIn("fake failed", self.cli(passed=0, failed=1)["errors"][0])

    def test_nested_async_partial_mock_and_shadowed_binding(self):
        self.write("dep.ts", "export const n = 3")
        self.write("real.ts", "import {n} from './dep'; export const v = n + 4")
        self.write("case.test.ts", """
          import {vi} from 'vitest'
          import {v} from './real'
          vi.mock('./real', async actual => ({...await actual()}))
          vi.mock('./dep', async () => ({n:8}))
          test('nested', async () => {
            expect(v).toBe(12)
            function local(vi) { return vi.doMock('not-a-module') }
            expect(local({doMock: x => x})).toBe('not-a-module')
          })
        """)
        self.cli()

    @unittest.skipUnless(os.environ.get("BLOODTEST_JSDOM"), "requires installed jsdom")
    def test_dom_spy_restore_and_object_url(self):
        (self.root / "node_modules").symlink_to(Path(os.environ["BLOODTEST_JSDOM"]).resolve())
        self.write("dom.test.ts", """
          // @vitest-environment jsdom
          import {resolveObjectURL} from 'node:buffer'
          test("methods", () => {
            const old = window.scrollTo
            const spy = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
            scrollTo(1,2)
            expect(spy).toHaveBeenCalledWith(1,2)
            spy.mockRestore()
            expect(window.scrollTo).toBe(old)
            const url = URL.createObjectURL(new Blob(['hello']))
            expect(resolveObjectURL(url).size).toBe(5)
            URL.revokeObjectURL(url)
            expect(resolveObjectURL(url)).toBeUndefined()
          })
        """)
        self.cli()

    def test_buffer_wrappers_can_copy_static_methods(self):
        self.write("wrapper.test.ts", """
          import {Buffer} from "node:buffer"
          test("enumerable Buffer methods", () => {
            const api = {...Buffer}
            const bytes = api.from("ü")
            expect(api.isBuffer(bytes)).toBe(true)
            expect(api.isBuffer(new Uint8Array(2))).toBe(false)
            expect(api.concat([bytes,api.alloc(1)]).length).toBe(3)
            expect(api.byteLength("ü")).toBe(2)
            expect(api.isEncoding("utf8")).toBe(true)
          })
        """)
        self.cli()

    @unittest.skipUnless(os.environ.get("BLOODTEST_JSDOM"), "requires installed jsdom")
    def test_file_reader_decodes_utf8(self):
        self.write("reader.test.ts", """
          // @vitest-environment jsdom
          test("reader", async () => {
            const reader = new FileReader()
            const text = new Promise((resolve, reject) => {
              reader.onload = () => resolve(reader.result)
              reader.onerror = () => reject(reader.error)
            })
            reader.readAsText(new Blob(["Grüße 🌍"]))
            expect(await text).toBe("Grüße 🌍")
          })
        """)
        (self.root / "node_modules").symlink_to(Path(os.environ["BLOODTEST_JSDOM"]).resolve())
        self.cli()
