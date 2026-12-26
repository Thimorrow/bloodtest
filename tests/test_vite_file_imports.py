"""Filesystem discovery followed by native dynamic imports in Vitest projects."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class FileImports(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default { test: { globals: true } }")

    def test_discovered_url_shares_lazy_module_with_literal_import(self):
        self.write("src/modules/not used.ts", "throw Error('must stay lazy')")
        self.write("src/modules/ü one.ts", """
          globalThis.starts = (globalThis.starts ?? 0) + 1
          export const value = await Promise.resolve(42)
        """)
        self.write("src/checks/load.test.ts", """
          import { globSync as discover } from 'node:fs'
          import path from 'node:path'
          import { fileURLToPath, pathToFileURL } from 'node:url'
          const folder = path.join(path.dirname(fileURLToPath(import.meta.url)), '../modules')
          const pattern = '*.ts'
          const files = discover(pattern, {cwd: folder})
          async function read(file: string) {
            const url = pathToFileURL(path.join(folder, file)).href
            return import(/* @vite-ignore */ url)
          }
          test('lazy', async () => {
            expect(globalThis.starts).toBeUndefined()
            expect(files).toEqual(['not used.ts', 'ü one.ts'])
            const [a,b] = await Promise.all([read(files[1]), import('../modules/ü one.ts')])
            expect(a).toBe(b)
            expect(a.value).toBe(42)
            expect(globalThis.starts).toBe(1)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_bad_glob_base_is_handled_at_runtime(self):
        self.write("regular", "not a directory")
        self.write("check.test.ts", """
          import {globSync} from "node:fs"
          const load = (name: string) => import(name)
          function unused() { return globSync("*.ts", {cwd: "regular"}) }
          test("runtime glob", async () => {
            expect(globSync("regular/*.ts")).toEqual([])
            expect((await load("node:path")).join("a", "b")).toBe("a/b")
          })
        """)
        self.cli()
        self.write("plugins/one.ts", "export const n = 42")
        self.write("mixed.test.ts", """
          import fs from "node:fs"
          const load = name => import(name)
          test("another glob can still load", async () => {
            const names = fs.globSync("plugins/*.ts")
            expect(fs.globSync("regular/*.ts")).toEqual([])
            expect((await load("./" + names[0])).n).toBe(42)
          })
        """)
        self.cli(passed=2)

    def test_computed_import_without_literal_dynamic_edges(self):
        self.write("value.ts", "export const n = 42")
        self.write("other.ts", "throw Error('must not discover unrelated files')")
        self.write("computed.test.ts", """
          import * as value from "./value"
          const load = name => import(name)
          test("linked targets only", async () => {
            expect((await load("./value")).n).toBe(value.n)
            await expect(load("./other")).rejects.toThrow("Unsupported import ./other")
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_growth_removal_failure_and_repair(self):
        self.write("test.test.ts", """
          import fs from 'fs'
          import {pathToFileURL} from 'url'
          import {join} from 'path'
          const dir = join(import.meta.dirname, 'plugins')
          const files = fs.globSync('plugin-*.ts', {cwd: dir})
          test('contents', async () => {
            const values = []
            for (const file of files) {
              const url = pathToFileURL(join(dir, file))
              values.push((await import(url)).value)
            }
            console.log(values.join(',') || 'empty')
            expect(values).not.toContain('wrong')
          })
        """)
        report = self.session(watch=True)
        self.assertIn("empty", report()["logs"][0])
        first = self.write("plugins/plugin-a.ts", "export const value = 'a'")
        self.assertIn(" > a", report()["logs"][0])
        second = self.write("plugins/plugin-b.ts", "export const value = 'wrong'")
        self.assertIn("wrong", report(0, 1)["errors"][0])
        self.write("plugins/plugin-b.ts", "throw Error('plugin failed')")
        self.assertIn("plugin failed", report(0, 1)["errors"][0])
        self.write("plugins/plugin-b.ts", "export const value = 'b'")
        self.assertIn("a,b", report()["logs"][0])
        first.unlink()
        self.assertIn(" > b", report()["logs"][0])
        second.unlink()
        self.assertIn("empty", report()["logs"][0])

    def test_only_discovered_paths_can_load_and_mocks_apply(self):
        self.write("plugins/one.js", "throw Error('mock must replace this')")
        self.write("plugins/two.ts", "throw Error('wrong extension')")
        self.write("plugins/.hidden.js", "throw Error('hidden')")
        self.write("app.test.ts", """
          import * as fs from 'node:fs'
          import {vi} from 'vitest'
          vi.mock('./plugins/one.js', async () => ({n: 7}))
          const files = fs.globSync('plugins/*.js')
          const load = name => import(name)
          test('limited', async () => {
            expect(files).toEqual(['plugins/one.js'])
            expect((await load('./' + files[0])).n).toBe(7)
            for (const missing of ['./plugins/two.ts', './plugins/.hidden.js', './plugins/one.js?bad'])
              await expect(load(missing)).rejects.toThrow('Unsupported import ' + missing)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_computed_imports_keep_other_linked_targets_and_builtins(self):
        self.write("plugins/one.ts", "export const value = 7")
        self.write("other.ts", "export const value = 42")
        self.write("load.test.ts", """
          import {globSync} from "node:fs"
          const files = globSync("plugins/*.ts")
          const load = name => import(name)
          test("other targets", async () => {
            const other = await import("./other")
            expect(await load("./other")).toBe(other)
            expect((await load("node:path")).join("a", "b")).toBe("a/b")
            expect((await load("./" + files[0])).value).toBe(7)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_bundle_without_import_meta_uses_module_loader(self):
        self.write("modules/a.js", "export const name = 'first'")
        self.write("main.test.ts", """
          import {globSync} from "node:fs"
          const names = globSync("modules/*.js")
          test("load", async () => {
            const target = "./" + names[0]
            expect((await import(target)).name).toBe("first")
          })
        """)
        self.cli()
        self.write("modules/a.js", "export const name = 'second'")
        self.assertIn("second", self.cli(passed=0, failed=1)["errors"][0])
        self.write("modules/a.js", "export const name = 'first'")
        self.cli()

    def test_global_console_exposes_group_methods_without_node_import(self):
        self.write("group.test.ts", """
          const logger = globalThis.console
          test("group", () => {
            logger.groupCollapsed("details")
            logger.warn("inside")
            logger.groupEnd()
          })
        """)
        logs = self.cli()["logs"]
        self.assertEqual([line.split(" > ")[-1] for line in logs], ["details", "inside"])

    def test_logger_captured_in_setup_observes_spy_and_restore(self):
        self.write("vite.config.ts", "export default {test:{globals:true,setupFiles:['./setup.ts']}}")
        self.write("setup.ts", "globalThis.logger = globalThis.console")
        self.write("log.test.ts", """
          import reporter from 'node:console'
          test('shared', () => {
            expect(logger).toBe(console)
            expect(logger).toBe(reporter)
            const spy = vi.spyOn(console,'warn').mockImplementation(() => {})
            logger.warn('captured')
            expect(spy).toHaveBeenCalledExactlyOnceWith('captured')
            spy.mockRestore()
            logger.warn('visible')
          })
        """)
        for stdin in (False, True):
            logs = self.cli(stdin=stdin)["logs"]
            self.assertEqual(len(logs), 1)
            self.assertTrue(logs[0].endswith(" > visible"), logs)
