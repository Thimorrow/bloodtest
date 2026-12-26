"""Async module instantiation must finish before registration closes."""

import json
import subprocess
import unittest

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject


class TopLevelAwait(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")

    def native(self, failed=0, passed=1):
        p = subprocess.run([BIN, "--native", "--json"], cwd=self.root, env=self.env, check=False,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, int(failed > 0), p)
        r = json.loads(p.stdout)
        self.assertEqual((r["engine"], r["passed"], r["failed"], r["skipped"]),
                         ("blood", passed, failed, 0), r)
        return r

    def test_module_scope_awaits_and_hoisted_mock(self):
        self.write("name.ts", 'throw Error("real module should not be evaluated")')
        self.write("counter.ts", 'export const start = () => Promise.resolve({n:3})')
        self.write("demo.test.ts", """
          import { test, expect, vi } from "vitest"
          import { start } from "./counter"
          const f = vi.hoisted(() => ({ value:vi.fn(() => "mock") }))
          vi.mock("./name", () => f)
          const { value } = await import("./name")
          const a: number = (await start()).n
          const b = await Promise.resolve(await Promise.resolve(4))
          const local = async () => await Promise.resolve("inner")
          const text = "await __bloodAwaitValue(works)"
          const numbers: number[] = []
          for await (const n of [Promise.resolve(2),3]) numbers.push(n)
          const count = true ? await Promise.resolve(a + b) : await Promise.reject("never")
          test("all", async () => {
            expect(value()).toBe("mock")
            expect(f.value).toHaveBeenCalledOnce()
            expect([a,b,count]).toEqual([3,4,7])
            expect(numbers).toEqual([2,3])
            expect(await local()).toBe("inner")
            expect(text).toBe("await __bloodAwaitValue(works)")
          })
        """)
        self.native()
        self.cli()
        self.cli(stdin=True)
        self.write("counter.ts", 'export const start = () => Promise.resolve({n:5})')
        self.assertIn("all:", self.native(failed=1, passed=0)["errors"][0])
        self.assertIn("all:", self.cli(failed=1, passed=0)["errors"][0])
        self.write("counter.ts", 'export const start = () => Promise.resolve({n:3})')
        self.cli()

    def test_setup_stays_ordered_and_failure_prevents_collection(self):
        self.write("vite.config.ts", """
          export default {test:{globals:true,setupFiles:["first.ts","second.ts"],sequence:{setupFiles:"list"}}}
        """)
        first = """
          globalThis.order = ["start"]
          await new Promise(resolve => setTimeout(resolve,2))
          globalThis.order.push("after")
          export const tag = "ready"
        """
        self.write("first.ts", first)
        self.write("second.ts", """
          const {tag} = await import("./first")
          globalThis.order.push(tag)
          await Promise.resolve()
          beforeEach(() => globalThis.order.push("hook"))
        """)
        self.write("a.test.ts", """
          console.log("loaded")
          test("order",()=>expect(globalThis.order).toEqual(["start","after","ready","hook"]))
        """)
        self.cli()
        report = self.session()
        report()
        self.write("first.ts", 'await Promise.reject(new Error("broken async setup"))')
        r = report(0, 1)
        self.assertEqual(r["logs"], [])
        self.assertIn("broken async setup", r["errors"][0])
        self.write("first.ts", first)
        report()

    def test_concurrent_dynamic_imports_wait_for_the_same_module(self):
        self.write("module.ts", """
          globalThis.n = (globalThis.n ?? 0) + 1
          export let ready = false
          export const number = await new Promise(resolve => setTimeout(() => resolve(7), 2))
          ready = true
        """)
        self.write("failure.ts", """
          globalThis.attempt = (globalThis.attempt ?? 0) + 1
          await Promise.reject(Error("module error"))
        """)
        self.write("instance.test.ts", """
          import {test, expect} from "vitest"
          const [a,b] = await Promise.all([import("./module"),import("./module.ts")])
          const [f,g] = await Promise.all([import("./failure").catch(e=>e),import("./failure.ts").catch(e=>e)])
          test("shared", async () => {
            expect(a).toBe(b)
            expect(a.ready).toBe(true)
            expect(a.number).toBe(7)
            expect(a).toBe(await import("./module"))
            expect(globalThis.n).toBe(1)
            expect(globalThis.attempt).toBe(1)
            expect(f).toBe(g)
            expect(f.message).toBe("module error")
          })
        """)
        self.native()
        self.cli()
        self.cli(stdin=True)

    def test_rejection_and_unsettled_promises_are_failures(self):
        for statement, reason in (
            ('await Promise.reject(new Error("no load"))', "no load"),
            ('await import("./not-installed")', "not-installed"),
            ('await new Promise(() => {})', "settle"),
            ('await import("./broken")', "broken"),
        ):
            self.write("broken.ts", 'await Promise.reject(Error("broken"))')
            self.write("a.test.ts", 'test("must not pass",()=>{});' + statement)
            with self.subTest(statement):
                for run in (self.cli, self.native):
                    r = run(passed=0, failed=1)
                    self.assertIn(reason, r["errors"][0])

    def test_thenable_exports_do_not_start_or_suspend_a_normal_module(self):
        self.write("setup.cjs", 'module.exports = {then(){throw Error("not a promise")}}')
        self.write("vite.config.ts", 'export default { test: {globals:true,setupFiles:["setup.cjs"]} }')
        self.write("a.test.ts", 'await Promise.resolve(); test("normal",()=>expect(1).toBe(1))')
        self.cli()
        self.cli(stdin=True)


if __name__ == "__main__":
    unittest.main()
