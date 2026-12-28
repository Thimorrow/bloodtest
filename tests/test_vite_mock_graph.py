"""Only complete hoisted factories can replace a module's original graph."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class CompleteMocks(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write(
            "vite.config.ts",
            """
          export default { resolve: {alias:{target:import.meta.dirname+'/original.ts'}}, test:{globals:true} }
        """,
        )
        self.write("facade.ts", 'export {n} from "./original"')
        self.write("original.ts", 'import "$app/navigation"; export const n=1')

    def test_only_the_factory_runs_through_alias_static_and_dynamic_imports(self):
        code = """
          import {vi, test, expect} from "vitest"
          import {n} from "./facade"
          const calls = vi.hoisted(()=>({n:0}))
          vi.mock(import("target"), async () => ({n: ++calls.n}))
          test("same module", async () => {
            const a = await import("./original.ts")
            const b = await import("target")
            expect(a).toBe(b)
            expect(n).toBe(1)
            expect(b.n).toBe(n)
            expect(calls.n).toBe(1)
          })
        """
        self.write("app.test.ts", code)
        for stdin in (False, True):
            report = self.cli(stdin=stdin)
            # Generated entry, test, facade. No placeholder compilation.
            self.assertEqual(report["compiled"], 3)
        self.write("original.ts", "this is a syntax error")
        self.cli()
        self.write("original.ts", 'import "$app/navigation"; export const n=1')
        run = self.session()
        run()
        self.write("app.test.ts", code.replace('vi.mock(import("target"), async () => ({n: ++calls.n}))', ""))
        self.assertIn("$app/navigation", run(0, 1)["errors"][0])
        self.write("app.test.ts", code)
        run()

    def test_setup_transitive_import_must_reach_the_real_module(self):
        self.write("vite.config.ts", "export default {test:{globals:true,setupFiles:['./setup.ts']}}")
        self.write("setup.ts", "import './early'")
        self.write("early.ts", "import './facade'")
        self.write(
            "app.test.ts",
            """
           import {vi,test} from 'vitest'
           vi.mock('./original',()=>({n:3}))
           test('never',()=>{})
        """,
        )
        run = self.session()
        self.write("original.ts", "throw Error('real module ran'); export const n=1")
        self.assertIn("real module ran", run(0, 1)["errors"][0])
        self.write("original.ts", "export const n=1")
        self.assertIn("already loaded before vi.mock", run(0, 1)["errors"][0])
        self.assertIn("already loaded before vi.mock", self.cli(passed=0, failed=1)["errors"][0])
        self.write("early.ts", "globalThis.setupRan=true")
        self.write("original.ts", 'import "$app/navigation"; export const n=1')
        run()
        self.cli()

    def test_async_setup_can_prepare_an_entry_with_its_own_full_replacement(self):
        self.write("vite.config.ts", "export default {test:{globals:true,setupFiles:['./before.ts']}}")
        self.write("before.ts", "vi.mock('./first', async () => ({status:'ready'}))")
        self.write("first.ts", "throw Error('wrong setup dependency')")
        self.write("app.test.ts", """
           import {status} from './first'
           import {n} from './facade'
           vi.mock('./original',()=>({n:3}))
           test('both',()=>expect([status,n]).toEqual(['ready',3]))
        """)
        self.cli()
        self.cli(stdin=True)

    def test_setup_factories_replace_dependencies_for_later_files(self):
        self.write("vite.config.ts", """
           export default {test:{globals:true, setupFiles:["./early.ts","./setup.ts"]}}
        """)
        self.write("early.ts", "globalThis.order = ['first']")
        self.write("setup.ts", """
          vi.mock('./original', async () => {
            const {value} = await import('./data')
            globalThis.order.push('factory')
            return {n:value}
          })
          globalThis.order.push('second')
        """)
        self.write("data.ts", "export const value = 5")
        self.write("app.test.ts", """
          import {n} from './facade'
          test("setup", () => {
            expect(globalThis.order).toEqual(['first','second','factory'])
            expect(n).toBe(5)
          })
        """)
        # No attempt to load the real module or its unsupported dependency.
        self.assertEqual(self.cli()["compiled"], 6)
        run = self.session()
        run()
        self.write("data.ts", "export const value = 6")
        self.assertIn("setup:", run(0, 1)["errors"][0])
        self.write("data.ts", "export const value = 5")
        run()
        self.write("early.ts", "import './facade'")
        self.assertIn("$app/navigation", run(0, 1)["errors"][0])
        self.write("early.ts", "globalThis.order = ['first']")
        run()

    def test_override_registers_before_an_async_setup_factory_runs(self):
        self.write("vite.config.ts", """
          export default {resolve:{alias:{target:import.meta.dirname+'/original.ts'}},
            test:{globals:true,setupFiles:['./before.ts']}}
        """)
        self.write("before.ts", "vi.mock('target', async () => { throw Error('too early') })")
        self.write("original.ts", """
          export const n = await Promise.resolve(40)
          export function add(x) { return x + n }
        """)
        test = """
          import {n} from './facade'
          vi.mock('./original', FACTORY)
          test('override', () => expect(n).toBe(42))
        """
        run = self.session()
        for factory in ["() => ({n:42})", "async () => ({n:42})",
                        "async original => ({n:(await original()).n + 2})"]:
            self.write("app.test.ts", test.replace("FACTORY", factory))
            run()
            self.cli()
        self.write("original.ts", "throw Error('real module failed'); export const n = 0")
        self.assertIn("real module failed", run(0, 1)["errors"][0])
        self.write("original.ts", "export const n = 40")
        run()
        self.write("app.test.ts", """
          import {add} from './original'
          vi.mock('./original', {spy:true})
          test('spy', () => { expect(add(2)).toBe(42); expect(add).toHaveBeenCalledOnce() })
        """)
        self.write("original.ts", "export function add(x) {return 40 + x}")
        run()

    def test_an_unused_setup_factory_is_lazy_even_with_a_later_replacement(self):
        self.write("vite.config.ts", """
          export default {test:{globals:true,setupFiles:['./a.ts', './b.ts']}}
        """)
        self.write("a.ts", "vi.mock('./original', async () => {throw Error('unused')})")
        self.write("b.ts", """
          vi.mock('./original', () => ({n: 9}))
          import {n} from './facade'
          globalThis.observed = n
        """)
        self.write("app.test.ts", """
          import {n} from './original'
          test("both", () => expect([globalThis.observed,n]).toEqual([9,9]))
        """)
        self.cli()
        self.cli(stdin=True)

    def test_partial_spy_or_ambiguous_mocks_keep_original(self):
        for factory in [
            "async (original)=>({...await original(),n:4})",
            "{spy:true}",
            "async function(){ return await arguments[0]() }",
            "async (...args)=>args[0]()",
        ]:
            with self.subTest(factory=factory):
                self.write(
                    "app.test.ts",
                    """
                  import {vi,test} from 'vitest'
                  import './facade'
                  vi.mock('target', FACTORY)
                  test('never',()=>{})
                """.replace("FACTORY", factory),
                )
                for stdin in (False, True):
                    err = self.cli(passed=0, failed=1, stdin=stdin)["errors"][0]
                    self.assertIn("$app/navigation", err)
        self.write(
            "app.test.ts",
            """
          import {vi,test} from 'vitest'
          import './facade'
          vi.mock('./original',()=>({n:1}))
          vi.mock('target', {spy:true})
          test('never',()=>{})
        """,
        )
        self.assertIn("$app/navigation", self.cli(passed=0, failed=1)["errors"][0])

    def test_parallel_graphs_keep_real_and_mocked_imports_separate(self):
        self.write("original.ts", "export const n=41")
        self.write(
            "a.test.ts",
            """
          import {n} from './facade'
          vi.mock('./original', () => ({n:42}))
          test('replaced',()=>expect(n).toBe(42))
        """,
        )
        self.write(
            "b.test.ts",
            """
          import {n} from './facade'
          test('real',()=>expect(n).toBe(41))
        """,
        )
        for stdin in (False, True):
            self.cli(passed=2, stdin=stdin)
        self.write("original.ts", "export const n=40")
        for stdin in (False, True):
            report = self.cli(passed=1, failed=1, stdin=stdin)
            self.assertIn("b.test.ts", report["errors"][0])
        self.write("original.ts", "export const n=41")
        self.cli(passed=2)

    def test_unused_throwing_factory_and_missing_mock_target(self):
        self.write(
            "app.test.ts",
            """
          import {vi, test} from 'vitest'
          vi.mock('target', () => {throw Error('not loaded')})
          test('no imports',()=>{})
        """,
        )
        self.cli()
        self.write(
            "app.test.ts",
            """
          import {vi, test} from 'vitest'
          vi.mock('missing-target', () => ({ n:1 }))
          test('never',()=>{})
        """,
        )
        # Vitest accepts a mock for a module that isn't installed.
        self.cli()
        self.write("app.test.ts", "import 'missing-target'; import {test} from 'vitest'; test('never',()=>{})")
        self.assertIn("missing-target", self.cli(passed=0, failed=1)["errors"][0])
