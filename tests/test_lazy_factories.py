"""Cold and reused realms must see the same graph with lazy JSC factories."""

import json
import subprocess
import unittest

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject


class ModuleFactories(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")
        for i in range(24):
            self.write(f"part{i}.ts", f"export const value = {i}")
        self.write("bad.ts", "throw Error('untouched branch')")
        self.write("registry.ts", "export const parts = [\n" +
                   "".join(f'() => import("./part{i}"),\n' for i in range(24)) +
                   '() => import("./bad")]')
        self.source = """
          import {parts} from "./registry"
          import {AsyncLocalStorage} from "node:async_hooks"
          const s = new AsyncLocalStorage()
          test("deferred", () => s.run(7, async () => {
            await new Promise(resolve => setTimeout(resolve,1))
            for (let i of [23,1,16,5,0]) {
              const [a,b] = await Promise.all([parts[i](), parts[i]()])
              expect(a).toBe(b)
              expect(a.value).toBe(i)
              expect(s.getStore()).toBe(7)
            }
          }))
        """
        self.write("one.test.ts", self.source)

    def test_one_shot_transforms_only_the_lazy_leaves_that_run(self):
        def invoke(want_status=0):
            p = subprocess.run(
                [BIN, "--native", "--json"], cwd=self.root, env=self.env, check=False,
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(p.returncode, want_status, p)
            report = json.loads(p.stdout)
            self.assertEqual((report["engine"], report["passed"], report["failed"]),
                             ("blood", 1 - want_status, want_status), report)
            return report

        # Five unique imports, a registry and an entry, with two reads of
        # each namespace. Both the registry and entry always run.
        self.assertEqual(invoke()["compiled"], 7)
        self.write("part10.ts", "export const broken = ;")
        self.assertEqual(invoke()["compiled"], 7)
        self.write("one.test.ts", self.source.replace("[23,1,16,5,0]", "[10]"))
        self.assertIn("part10.ts", invoke(1)["errors"][0])
        self.write("part10.ts", "export const value = 10")
        self.assertEqual(invoke()["compiled"], 3)
        self.write("part10.ts", "export {value} from './shared'")
        self.write("shared.ts", "export const value = 10")
        self.assertEqual(invoke()["compiled"], 4)

    def test_change_failure_repair_and_registry_resize(self):
        self.cli()
        batch = self.session()
        batch()
        self.write("part23.ts", "export const value = 2")
        self.assertIn("deferred:", batch(0, 1)["errors"][0])
        self.write("part23.ts", "export const value = 23")
        batch()
        self.write("one.test.ts", "test('tiny', () => {})")
        batch()
        self.write("one.test.ts", self.source)
        batch()
        self.write("one.test.ts", self.source.replace("[23,1,16,5,0]", "[24]"))
        self.assertIn("untouched branch", batch(0, 1)["errors"][0])

    def test_lazy_leaf_later_reached_statically_waits_for_evaluation(self):
        self.write("part10.ts", "export const value = await Promise.resolve(10)")
        # registry is visited first, then middle and the delayed leaf. A
        # deeper static importer of the same URL is discovered afterwards.
        self.write("middle.ts", "export {value} from './deeper'")
        self.write("deeper.ts", "export {value} from './part10'")
        self.write("one.test.ts", """
          import {parts} from "./registry"
          import {value} from "./middle"
          test("ready", async () => {
            expect(value).toBe(10)
            expect(await parts[10]()).toEqual({value})
          })
        """)
        for module in ("middle", "registry"):
            proc = subprocess.run(
                [BIN, "--native", "--json"], cwd=self.root, env=self.env, check=False,
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc)
            self.assertEqual(json.loads(proc.stdout)["passed"], 1)
            if module == "middle":
                self.write("one.test.ts", """
                  import {parts} from "./registry"
                  test("lazy", async () => expect((await parts[10]()).value).toBe(10))
                """)

    def test_import_on_later_hot_run_and_cross_file_isolation(self):
        self.write("one.test.ts", """
          import {test, expect} from "vitest"
          import {parts} from "./registry"
          const i = globalThis.next ?? 0
          globalThis.next = i + 1
          test("later", async () => {
            const item = await parts[i]()
            expect(item.value).toBe(i)
            console.log("loaded " + i)
          })
        """)
        runs = 24
        proc = subprocess.run(
            [BIN, "--native", "--stdin", "--hot", "--json"], cwd=self.root, env=self.env,
            capture_output=True, input="\n" * runs, text=True, timeout=30, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc)
        rows = [json.loads(s) for s in proc.stdout.splitlines()]
        self.assertEqual(len(rows), runs)
        for i, row in enumerate(rows):
            self.assertEqual((row["passed"], row["failed"]), (1, 0), row)
            self.assertTrue(row["logs"][0].endswith(f"loaded {i}"), row)
        self.write("two.test.ts", self.source)
        for i in range(3):
            self.write(f"dup{i}.test.ts", self.source)
        self.cli(passed=5)
        self.cli("--serial", passed=5)
