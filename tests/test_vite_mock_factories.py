"""Module replacement is observable only after that import is reached."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class Factories(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Vitest 5 would otherwise forget the calls made while importing.
        self.write("vite.config.ts", "export default {test:{globals:true,clearMocks:false}}")
        self.write("source.ts", """
          globalThis.evaluations = (globalThis.evaluations ?? 0) + 1
          export let n = 2
          export function add(x) { n += x; return n }
          export {add as more}
        """)
        self.write("client.ts", "import {add} from './source'; export const initial=add(2)")

    def test_async_original_is_shared_and_repaired(self):
        self.write("replacement.ts", "export const offset=11")
        self.write("client.test.ts", """
          import {test, vi, expect} from "vitest"
          import {initial} from "./client"
          import {add} from "./source"
          vi.mock(import("./source"), async (importOriginal) => {
            const [a,b] = await Promise.all([importOriginal(),importOriginal()])
            if(a!==b) throw new Error('module evaluated twice')
            const {offset} = await import("./replacement")
            return {...a, add:vi.fn(x => a.add(x) + offset)}
          })
          test("offset", () => {
            expect(globalThis.evaluations).toBe(1)
            expect(add).toHaveBeenCalledOnce()
            expect(initial).toBe(15)
          })
        """)
        self.cli()
        report = self.session()
        report()
        self.write("replacement.ts", "export const offset=12")
        self.assertIn("offset:", report(0, 1)["errors"][0])
        self.write("replacement.ts", "export const offset=11")
        report()

    def test_spy_uses_one_function_and_live_values(self):
        self.write("spy.test.ts", """
          import {test, vi, expect} from "vitest"
          import {initial} from "./client"
          import {add, more, n} from "./source"
          vi.mock("./source", {spy:true})
          test("calls", () => {
            expect(globalThis.evaluations).toBe(1)
            expect(vi.isMockFunction(add)).toBe(true)
            expect(more).toBe(add)
            expect(more).toHaveBeenCalledWith(2)
            expect(initial).toBe(4)
            expect(more(3)).toBe(7)
            expect(n).toBe(7)
            expect(add).toHaveBeenCalledTimes(2)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_async_hooks_lowering_preserves_factory_kind(self):
        self.write("hooks.test.ts", """
          import {vi,test,expect} from 'vitest'
          import {initial} from './client'
          import {AsyncLocalStorage} from 'node:async_hooks'
          vi.mock('./source', async () => ({add: () => 77}))
          test('hooks', () => {
            expect(typeof AsyncLocalStorage).toBe('function')
            expect(initial).toBe(77)
          })
        """)
        self.cli()

    def test_unused_lazy_import_and_concurrent_dynamic_import(self):
        self.write("unused.ts", "throw Error('must stay unused')")
        self.write("lazy.ts", "export const later = () => import('./unused')")
        self.write("lazy.test.ts", """
          import {vi, test, expect} from "vitest"
          import {later} from "./lazy"
          const marker = vi.hoisted(() => ({count:0}))
          vi.mock("./unused", async () => { throw Error("not imported") })
          vi.mock("./source", async () => {
            marker.count++
            await new Promise(resolve => setTimeout(resolve,2))
            return {n:12}
          })
          test("once", async () => {
            expect(typeof later).toBe('function')
            expect(marker.count).toBe(0)
            const [a,b] = await Promise.all([import("./source"),import("./source")])
            expect(a).toBe(b)
            expect(a.n).toBe(12)
            expect(marker.count).toBe(1)
          })
        """)
        self.cli()

    def test_setup_and_failed_factory_are_observed_before_registration(self):
        self.write("vite.config.ts", "export default {test:{globals:true,setupFiles:['./setup.ts']}}")
        self.write("setup.ts", "vi.mock('./source', async () => { throw Error('failed factory') })")
        self.write("main.test.ts", """
          import { initial } from './client'
          test("registered", () => expect(initial).toBe(23))
        """)
        broken = self.cli(passed=0, failed=1)
        self.assertIn("failed factory", broken["errors"][0])
        self.write("setup.ts", "vi.mock('./source', async () => ({add:()=>23}))")
        self.cli()

    def test_factory_with_top_level_await(self):
        self.write("entry.test.ts", """
          import {vi, test, expect} from 'vitest'
          import {initial} from './client'
          vi.mock('./source', async () => ({add: () => 42}))
          const result = await Promise.resolve(initial)
          test('top-level', () => expect(result).toBe(42))
        """)
        self.cli()

    def test_bad_options_invalid_return_and_rejection_fail(self):
        for factory, reason in [
            ("{spy:false}", "spy: true"),
            ("async () => null", "exports object"),
            ("async () => {throw Error('reason')}", "reason"),
            ("async () => new Promise(()=>{})", "settle"),
        ]:
            with self.subTest(factory=factory):
                self.write("bad.test.ts", """
                    import { test,vi } from "vitest"
                    import "./source"
                    vi.mock("./source", FACTORY)
                    test('cannot pass', () => {})
                """.replace("FACTORY", factory))
                self.assertIn(reason, self.cli(passed=0, failed=1)["errors"][0])
