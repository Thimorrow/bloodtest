"""Modules behind import() load when a test runs it, with the semantics of a complete graph."""

import json
import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class LazyGraph(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.config("")

    def config(self, extra):
        self.write("vitest.config.ts", "export default {test: {%s}}" % extra)

    def app(self, count=40):
        """An application of many modules, which a setup file could load."""
        self.config("setupFiles: './setup.ts'")
        self.write("setup.ts", "globalThis.loadApp = () => import('./app/index')")
        self.write("app/index.ts", "".join(f"import {{n as n{i}}} from './m{i}';\n" for i in range(count)) +
                   "export const sum = " + "+".join(f"n{i}" for i in range(count)))
        for i in range(count):
            self.write(f"app/m{i}.ts", f"export const n: number = {i}")
        return sum(range(count))

    def test_modules_behind_an_unused_import_are_not_compiled(self):
        total = self.app()
        self.write("small.test.ts", "import {test} from 'vitest'; test('small', () => {})")
        # The generated entry, the setup file and the test.
        self.assertEqual(self.cli()["compiled"], 3)
        self.assertEqual(self.cli(stdin=True)["compiled"], 3)
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          test('app', async () => { expect((await loadApp()).sum).toBe(%d) })
          test('again', async () => { expect(await loadApp()).toBe(await import('./app/index')) })
        """ % total)
        # One file needs the application, but no other file pays for it.
        self.assertEqual(self.cli(passed=3)["compiled"], 3 + 3 + 41)
        self.assertEqual(self.cli("-t", "small", skipped=2)["compiled"], 6)

    def test_only_certain_requires_of_a_package_load_with_it(self):
        self.write("node_modules/lib/package.json", '{"name": "lib", "main": "index.js"}')
        self.write("node_modules/lib/index.js", """
          const always = require('./always');
          if (always.never) require('./branch');
          exports.lazy = () => require('./lazy');
          exports.missing = () => require('./missing');
          exports.value = always.value;
        """)
        self.write("node_modules/lib/always.js", "exports.value = 1")
        self.write("node_modules/lib/branch.js", "this is a syntax error")
        self.write("node_modules/lib/lazy.js", "exports.late = require('./later').late")
        self.write("node_modules/lib/later.js", "exports.late = 2")
        test = """
          import {test, expect} from 'vitest'
          import lib from 'lib'
          test('value', () => { expect(lib.value).toBe(1); %s })
        """
        self.write("lib.test.ts", test % "")
        self.assertEqual(self.cli()["compiled"], 4)
        self.write("lib.test.ts", test % "expect(lib.lazy().late).toBe(2); expect(lib.lazy()).toBe(lib.lazy())")
        self.assertEqual(self.cli()["compiled"], 6)
        self.write("lib.test.ts", test % "expect(() => lib.missing()).toThrow('Cannot resolve ./missing')")
        self.cli()

    def test_late_modules_share_instances_cycles_and_evaluation_order(self):
        self.write("log.ts", "export const log: string[] = []")
        self.write("shared.ts", "import {log} from './log'; log.push('shared'); export const state = {n: 0}")
        self.write("late.ts", """
          import {log} from './log'
          import {state} from './shared'
          import {slow} from './slow'
          import {b} from './cycle-a'
          log.push('late'); state.n++
          export {state, slow}
          export const cycle = b()
        """)
        self.write("slow.ts", """
          import {log} from './log'
          log.push('slow starts'); await new Promise((done) => setTimeout(done, 5)); log.push('slow ends')
          export const slow = await Promise.resolve('ready')
        """)
        self.write("cycle-a.ts", "import {b} from './cycle-b'; export const a = () => 'a'; export {b}")
        self.write("cycle-b.ts", "import {a} from './cycle-a'; export const b = () => a() + 'b'")
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          import {log} from './log'
          import {state} from './shared'
          test('late', async () => {
            expect(log).toEqual(['shared'])
            const [one, two] = await Promise.all([import('./late'), import('./late')])
            expect(one).toBe(two)
            expect(one.state).toBe(state)
            expect(state.n).toBe(1)
            expect([one.slow, one.cycle]).toEqual(['ready', 'ab'])
            expect(log).toEqual(['shared', 'slow starts', 'slow ends', 'late'])
            // Reached first through the late module, then directly.
            expect((await import('./slow')).slow).toBe('ready')
            expect(log.length).toBe(4)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_mocks_reach_modules_that_only_a_late_import_loads(self):
        self.write("dep.ts", "globalThis.real = (globalThis.real ?? 0) + 1; export const name = () => 'real', other = 'kept'")
        self.write("auto.ts", "export const auto = () => 'real'")
        self.write("partial.ts", "import {name} from './dep'; export const partial = () => 'real', from = name()")
        self.write("later.ts", "export const later = () => 'real'")
        self.write("app.ts", """
          import {name} from './dep'
          import {auto} from './auto'
          import {partial, from} from './partial'
          export {later} from './later'
          export {auto}
          export const names = () => [name(), auto(), partial(), from]
        """)
        self.write("app.test.ts", """
          import {test, expect, vi} from 'vitest'
          vi.mock('./dep', () => ({name: () => 'mocked'}))
          vi.mock('./auto')
          vi.mock('./partial', async (original) => ({...await original(), partial: () => 'half'}))
          test('hoisted', async () => {
            const app = await import('./app')
            expect(app.names()).toEqual(['mocked', undefined, 'half', 'mocked'])
            expect(vi.isMockFunction(app.auto)).toBe(true)
            expect(globalThis.real).toBeUndefined()
          })
          test('actual', async () => {
            const actual = await vi.importActual('./dep')
            expect([actual.name(), actual.other, globalThis.real]).toEqual(['real', 'kept', 1])
            expect((await import('./dep')).name()).toBe('mocked')
          })
          test('doMock', async () => {
            vi.resetModules()
            vi.doMock('./later', () => ({later: () => 'late mock'}))
            expect((await import('./app')).later()).toBe('late mock')
            vi.doUnmock('./later')
            vi.resetModules()
            expect((await import('./app')).later()).toBe('real')
          })
        """)
        self.cli(passed=3)
        self.cli(stdin=True, passed=3)

    def test_spies_replace_exports_for_late_importers(self):
        self.write("dep.ts", "export const value = () => 'real'")
        self.write("late.ts", "import {value} from './dep'; export const read = () => value()")
        self.write("app.test.ts", """
          import {test, expect, vi} from 'vitest'
          test('spy', async () => {
            const dep = await import('./dep')
            vi.spyOn(dep, 'value').mockReturnValue('spy')
            const late = await import('./late')
            expect(late.read()).toBe('spy')
            vi.restoreAllMocks()
            expect(late.read()).toBe('real')
          })
        """)
        self.cli()

    def test_bun_mock_functions_work_in_late_modules_but_module_mocks_do_not(self):
        self.write("value.ts", "export const value = () => 1")
        self.write("fn.ts", "import {mock} from 'bun:test'; export const fn = mock(() => 7)")
        self.write("module.ts", "import {mock} from 'bun:test'; mock.module('./value', () => ({value: () => 2}))")
        self.write("spy.ts", """
          import {spyOn} from 'bun:test'
          import * as target from './value'
          spyOn(target, 'value').mockReturnValue(2)
        """)
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          test('late', async () => {
            const {fn} = await import('./fn')
            expect(fn()).toBe(7)
            expect(fn.mock.calls.length).toBe(1)
            await expect(import('./module')).rejects.toThrow('mock.module without a native module graph')
            await expect(import('./spy')).rejects.toThrow()
          })
        """)
        self.cli()

    def test_unresolved_and_broken_imports_reject_only_when_they_run(self):
        self.write("holes.ts", "import './not-there'; export {}")
        self.write("broken.ts", "export const = ;")
        self.write("good.ts", "export const good = 1")
        test = """
          import {test, expect} from 'vitest'
          const parts = {
            gone: () => import('./gone'), holes: () => import('./holes'),
            broken: () => import('./broken'), good: () => import('./good'),
          }
          test('parts', async () => { %s })
        """
        self.write("app.test.ts", test % "")
        self.assertEqual(self.cli()["compiled"], 2)
        self.write("app.test.ts", test % """
          await expect(parts.gone()).rejects.toMatchObject({message: 'Cannot resolve ./gone', code: 'ERR_MODULE_NOT_FOUND'})
          await expect(parts.holes()).rejects.toMatchObject({message: expect.stringContaining('Cannot resolve ./not-there from')})
          await expect(parts.broken()).rejects.toThrow('broken.ts')
          await expect(parts.holes()).rejects.toThrow('./not-there')
          expect((await parts.good()).good).toBe(1)
        """)
        self.cli()
        self.write("app.test.ts", test % "await parts.holes()")
        self.assertIn("Cannot resolve ./not-there from", self.cli(passed=0, failed=1)["errors"][0])

    def test_async_context_survives_when_only_a_late_module_uses_it(self):
        self.write("context.ts", """
          import {AsyncLocalStorage} from 'node:async_hooks'
          export const store = new AsyncLocalStorage<number>()
        """)
        self.write("wait.ts", "export async function wait() { await null; await new Promise((done) => setTimeout(done, 1)) }")
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          import {wait} from './wait'
          test('context', async () => {
            const {store} = await import('./context')
            await store.run(7, async () => {
              await wait()
              expect(store.getStore()).toBe(7)
              await import('./other')
              expect(store.getStore()).toBe(7)
            })
            expect(store.getStore()).toBeUndefined()
          })
        """)
        self.write("other.ts", "await Promise.resolve(); export {}")
        self.cli()

    def test_lazy_globs_load_the_files_that_run(self):
        for i in range(12):
            self.write(f"pages/p{i}.ts", f"export default {i}")
        self.write("pages/broken.ts", "export default = ;")
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          const pages = import.meta.glob('./pages/*.ts')
          test('page', async () => {
            expect(Object.keys(pages).length).toBe(13)
            expect((await pages['./pages/p7.ts']()).default).toBe(7)
          })
        """)
        self.assertEqual(self.cli()["compiled"], 3)

    def test_create_require_finds_a_file_that_only_a_late_module_imports(self):
        self.write("deep.cjs", "exports.deep = 'found'")
        self.write("late.ts", "import deep from './deep.cjs'; export {deep}")
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          import {createRequire} from 'node:module'
          const load = createRequire(import.meta.url)
          export const late = () => import('./late')
          test('computed', () => {
            const name = ['.', 'deep.cjs'].join('/')
            expect(load(name).deep).toBe('found')
          })
        """)
        self.cli()

    def test_isolated_files_load_their_own_late_modules(self):
        # Every VM collects garbage while its worker compiles for another one.
        self.write("counter.ts", "export const counter = {n: 0}")
        self.write("late.ts", "import {counter} from './counter'; counter.n++; export {counter}")
        for i in range(24):
            self.write(f"part{i}.ts", f"import {{counter}} from './counter'; export const part = counter.n + {i}")
            self.write(f"t{i}.test.ts", f"""
              import {{test, expect}} from 'vitest'
              test('isolated {i}', async () => {{
                const keep = []
                for (let k = 0; k < 60000; k++) keep.push({{k, text: 'x' + k}})
                expect((await import('./late')).counter.n).toBe(1)
                expect((await import('./part{i}')).part).toBe({i + 1})
                expect(keep.length).toBe(60000)
              }})
            """)
        self.cli(passed=24)
        self.cli("--serial", passed=24)

    def test_files_share_links_but_not_mocks_or_instances(self):
        # The helper has every kind of edge: static, optional, resolved for
        # its path only, missing, and the original of a module that others mock.
        self.write("dep.ts", "export const dep = () => 'real'")
        self.write("state.ts", "export const state = {n: 0}")
        self.write("page.ts", "import {dep} from './dep'; export const page = () => dep()")
        self.write("helper.ts", """
          import {vi} from 'vitest'
          import {dep} from './dep'
          import {state} from './state'
          state.n++
          export {state, dep}
          export const page = async () => (await import('./page')).page()
          export const missing = () => import('./missing')
          export const actual = async () => (await vi.importActual('./dep')).dep()
          export const path = () => require.resolve('./state')
        """)
        for i in range(12):
            mock = "vi.mock('./dep', () => ({dep: () => 'mock %d'}))" % i if i % 2 else ""
            want = f"mock {i}" if i % 2 else "real"
            self.write(f"f{i}.test.ts", f"""
              import {{test, expect, vi}} from 'vitest'
              import * as helper from './helper'
              {mock}
              test('file {i}', async () => {{
                expect([helper.dep(), await helper.page(), await helper.actual()]).toEqual(['{want}', '{want}', 'real'])
                expect(helper.state.n).toBe(1)
                expect(helper.path().endsWith('/state.ts')).toBe(true)
                await expect(helper.missing()).rejects.toThrow('Cannot resolve ./missing')
              }})
            """)
        self.cli(passed=12)
        self.cli("--serial", passed=12)

    def test_projects_that_compile_differently_do_not_share_modules(self):
        self.write("one.ts", "export const value = 'one'")
        self.write("two.ts", "export const value = 'two'")
        self.write("late.ts", "import {value} from 'chosen'; export {value}")
        project = "{resolve: {alias: {chosen: import.meta.dirname + '/%s.ts'}}, test: {name: '%s', include: ['%s.test.ts']}}"
        names = [("one", "a"), ("one", "b"), ("two", "c"), ("one", "d")]
        self.write("vitest.config.ts", "export default {test: {projects: [%s]}}" %
                   ",".join(project % (alias, name, name) for alias, name in names))
        for alias, name in names:
            self.write(f"{name}.test.ts", f"""
              import {{test, expect}} from 'vitest'
              test('alias', async () => {{ expect((await import('./late')).value).toBe('{alias}') }})
            """)
        self.cli(passed=4)

    def test_shared_environments_load_a_late_module_once(self):
        self.config("isolate: false, fileParallelism: false")
        self.write("late.ts", "globalThis.loads = (globalThis.loads ?? 0) + 1; export const late = 1")
        for name in ("a", "b"):
            self.write(f"{name}.test.ts", """
              import {test, expect} from 'vitest'
              test('late', async () => {
                expect((await import('./late')).late).toBe(1)
                expect(globalThis.loads).toBe(1)
              })
            """)
        self.cli(passed=2)

    def test_individual_results_and_selection(self):
        self.app(4)
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          test('app', async () => { expect((await loadApp()).sum).toBe(6) })
          test('fails', async () => { await import('./app/m1'); expect(1).toBe(2) })
        """)
        self.write("other.test.ts", "import {test} from 'vitest'; test('other', () => {})")
        report = self.cli("--test-ids", passed=2, failed=1)
        self.assertEqual({(t["titles"][-1], t["status"]) for t in report["tests"]},
                         {("app", "passed"), ("fails", "failed"), ("other", "passed")})
        # Selection still knows what a file could load.
        self.write("only.ts", "export const only = 1")
        self.write("app.test.ts", "import {test} from 'vitest'; const never = () => import('./only'); test('one', () => {})")
        self.assertEqual(self.cli("--related", "only.ts", "--why")["files"], 1)

    def test_global_teardown_can_import(self):
        self.config("globalSetup: './global.ts'")
        self.write("global.ts", "export default () => async () => { console.log((await import('./bye')).text) }")
        self.write("bye.ts", "import {name} from './name'; export const text = 'bye ' + name")
        self.write("name.ts", "export const name = 'late'")
        self.write("app.test.ts", "import {test} from 'vitest'; test('app', () => {})")
        self.assertIn("bye late", json.dumps(self.cli()["logs"]))

    def test_global_teardown_keeps_its_configuration(self):
        def config(name):
            self.config("globalSetup: './global.ts', alias: {'@name': import.meta.dirname + '/%s.ts'}" % name)
        self.write("global.ts", "export default () => async () => { console.log((await import('./bye')).text) }")
        self.write("bye.ts", "import {name} from '@name'; export const text = 'bye ' + name")
        for name in ("one", "two"):
            self.write(f"{name}.ts", f"export const name = '{name}'")
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          import {text} from './bye'
          test('app', () => { console.log('test ' + text) })
        """)
        config("one")
        run = self.session()
        self.assertIn("test bye one", json.dumps(run()["logs"]))
        config("two")
        logs = json.dumps(run()["logs"])
        self.assertIn("> bye one", logs)
        self.assertIn("test bye two", logs)
        # So does the teardown before a configuration that is not valid.
        self.write("vitest.config.ts", "export default {test: {globalSetup: 1}}")
        self.assertIn("> bye two", json.dumps(run(0, 1)["logs"]))

    def test_sessions_track_late_modules(self):
        self.write("deep.ts", "export const value = 1")
        self.write("late.ts", "export {value} from './deep'")
        self.write("unused.ts", "export const unused = 1")
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          export const never = () => import('./unused')
          test('late', async () => { expect((await import('./late')).value).toBe(1) })
        """)
        for watch in (True, False):
            run = self.session(watch=watch)
            self.assertEqual(run()["compiled"], 4)
            self.write("deep.ts", "export const value = 2")
            # Only the edited module compiles again, even behind an import().
            self.assertEqual(run(0, 1)["compiled"], 1)
            self.write("deep.ts", "export const value = await Promise.resolve(1)")
            # Its importers have to wait now.
            self.assertEqual(run()["compiled"], 1)
            self.write("deep.ts", "import './gone'; export const value = 1")
            self.assertIn("Cannot resolve ./gone", run(0, 1)["errors"][0])
            self.write("gone.ts", "export {}")
            run()
            self.write("deep.ts", "export const value = 1")
            run()
            (self.root / "gone.ts").unlink()


if __name__ == "__main__":
    unittest.main()
