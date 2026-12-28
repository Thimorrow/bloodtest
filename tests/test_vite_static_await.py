"""Transitive ESM evaluation in the native graph, with no executable search path."""

import json
import subprocess
import unittest

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject


class StaticAwait(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")

    def raw(self, failed=0):
        proc = subprocess.run(
            [BIN, "--native", "--json"], env=self.env, cwd=self.root, capture_output=True, timeout=20, check=False
        )
        self.assertEqual(proc.returncode, failed, proc)
        report = json.loads(proc.stdout)
        self.assertEqual(
            (report["engine"], report["passed"], report["failed"], report["skipped"]),
            ("blood", 1 - failed, failed, 0),
            report,
        )
        return report

    def test_shared_async_leaf_reexports_live_bindings_and_hoisting(self):
        self.write(
            "step.ts",
            """
           globalThis.calls = (globalThis.calls ?? 0)+1
           export let x = await new Promise(resolve => setTimeout(()=>resolve(2),2))
           export const inc = () => x++
        """,
        )
        self.write("barrel.ts", "export {x, inc} from './step'")
        self.write("derived.ts", "import {x} from './barrel'; export const value=await Promise.resolve(x*2)")
        self.write("other.ts", "throw Error('real module ran')")
        self.write(
            "order.test.ts",
            """
          import {test, expect, vi} from 'vitest'
          import {x, inc} from './barrel'
          import {value} from './derived'
          import {fake} from './other'
          const f=vi.hoisted(()=>({n:3}))
          vi.mock('./other',()=>({fake:f.n}))
          test('bindings',async()=>{
            expect([x, value, fake, globalThis.calls]).toEqual([2,4,3,1])
            inc()
            expect(x).toBe(3)
            expect((await import('./step')).x).toBe(3)
            expect(globalThis.calls).toBe(1)
          })
        """,
        )
        self.raw()
        self.cli()
        self.cli(stdin=True)

    def test_setup_order_and_sibling_modules_start_before_a_suspended_sibling_finishes(self):
        self.write(
            "vite.config.ts", "export default {test:{globals:true,setupFiles:['./before.ts','./after.ts']}}"
        )
        self.write("before.ts", "import {label} from './load'; globalThis.order.push(label)")
        self.write("load.ts", "globalThis.order=['start'];export const label=await Promise.resolve('ready')")
        self.write("after.ts", "globalThis.order.push('after')")
        self.write(
            "a.ts",
            """
          globalThis.order.push('a start')
          await new Promise(done=>{globalThis.done=done})
          globalThis.order.push('a end')
        """,
        )
        self.write("b.ts", "globalThis.order.push('b');globalThis.done()")
        self.write(
            "index.test.ts",
            """
          import './a'
          import './b'
          test('order',()=>expect(globalThis.order).toEqual(['start','ready','after','a start','b','a end']))
        """,
        )
        self.cli()
        self.cli(stdin=True)

    def test_lazy_imports_and_commonjs_are_not_eager(self):
        self.write("bad.ts", "throw Error('should stay lazy');export const n=await Promise.resolve(0)")
        self.write("leaf.ts", "export const n=await Promise.resolve(7)")
        self.write(
            "index.test.ts",
            """
          import {n} from './leaf'
          export const later=()=>import('./bad')
          const thenable = require('./plain.cjs')
          test('late',()=>expect([n,thenable.ok]).toEqual([7,true]))
        """,
        )
        self.write("plain.cjs", "module.exports={ok:true,then(){throw Error('unexpected then')}}")
        self.cli()
        self.raw()
        self.write("index.test.ts", "const n=require('./leaf'); test('should fail',()=>{})")
        self.assertIn("synchronously", self.cli(passed=0, failed=1)["errors"][0])

    def test_async_mock_partial_original_and_storage(self):
        self.write("leaf.ts", "export const n=await Promise.resolve(7)")
        self.write("middle.ts", "import {n} from './leaf'; export const twice=2*n")
        self.write(
            "index.test.ts",
            """
          import {test, expect, vi} from 'vitest'
          import {AsyncLocalStorage} from 'node:async_hooks'
          import {twice} from './middle'
          import {n} from './leaf'
          vi.mock('./middle', async original=>({twice:(await original()).twice+1}))
          test('storage',async()=>{
            expect([n,twice]).toEqual([7,15])
            const storage=new AsyncLocalStorage()
            await storage.run(4,async()=>{
              await Promise.resolve()
              expect(storage.getStore()).toBe(4)
            })
          })
        """,
        )
        self.cli()
        self.cli(stdin=True)

    def test_watch_add_remove_rejection_and_repair(self):
        self.write("leaf.ts", "export const value = 2")
        self.write("barrel.ts", "export * from './leaf'")
        self.write(
            "index.test.ts",
            """
          import {value} from './barrel'
          console.log('collected')
          test('value',()=>expect(value).toBe(2))
        """,
        )
        report = self.session(watch=True)
        report()
        self.write("leaf.ts", "export const value=await Promise.resolve(2)")
        report()
        self.write("leaf.ts", "export const value=await Promise.reject(Error('broken dependency'))")
        failure = report(0, 1)
        self.assertEqual(failure["logs"], [])
        self.assertIn("broken dependency", failure["errors"][0])
        self.assertIn("broken dependency", self.raw(failed=1)["errors"][0])
        self.write("leaf.ts", "export const value=await Promise.resolve(2)")
        report()
        self.write("leaf.ts", "export const value=1")
        self.assertIn("value:", report(0, 1)["errors"][0])
        self.write("leaf.ts", "export const value=2")
        report()

    def test_cycles_load_and_unsettled_static_dependencies_fail(self):
        self.write("index.test.ts", "import {both} from './x'; test('live',()=>expect(both()).toBe('xyx'))")
        self.write("x.ts", "import {back} from './y'; await Promise.resolve(); export const x='x', both=()=>x+back()")
        self.write("y.ts", "import {x} from './x'; export const back=()=>'y'+x")
        self.cli()
        self.write("y.ts", "import {x} from './x'; export const back=()=>'n'+x")
        self.assertIn("live:", self.cli(passed=0, failed=1)["errors"][0])
        self.write("x.ts", "await new Promise(()=>{})")
        self.assertIn("settle", self.cli(passed=0, failed=1)["errors"][0])
        self.write("x.ts", "import {back} from './y'; export const x='x', both=()=>x+back()")
        self.write("y.ts", "import {x} from './x'; export const back=()=>'y'+x")
        self.cli()
