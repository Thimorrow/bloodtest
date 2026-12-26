"""Glob compilation, lazy execution and watch invalidation in JavaScriptCore."""

import json
import subprocess
import time
import unittest

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject


class ViteGlob(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", """
          export default {resolve:{alias:{"@":import.meta.dirname+"/src"}},test:{globals:true}}
        """)

    def test_patterns_aliases_base_and_queries(self):
        for name in ("a.ts", "b.ts", "x.js", ".hidden.ts", "sub/deep.ts", "node_modules/local/other.ts"):
            self.write("src/" + name, f"export const label = {json.dumps(name)}; export default label")
        self.write("src/file one.md", 'throw Error("data")')
        self.write("src/de.md", "hallo")
        self.write("src/other.png", b"\x00\xff")
        self.write("glob.test.ts", """
          import {test, expect} from "vitest"
          const rel = import.meta.glob(["./src/**/*.{js,ts}","!./src/b.ts"], { eager:true, import:"label" })
          const abs = import.meta.glob("/src/*.ts", {eager:true,import:"default"})
          const alias = import.meta.glob("@/sub/*.ts", {eager:true,import:"default"})
          const scoped = import.meta.glob("./**/*.ts", {base:"./src",eager:true,import:"label"})
          const lazy = import.meta.glob("./src/*.md", {query:"?raw",import:"default"})
          const urls = import.meta.glob("./src/*.png", {query:"?url",import:"default",eager:true})
          const exhaustive = import.meta.glob("./src/**/*.ts", {exhaustive:true})
          test("paths", async () => {
            expect(rel).toEqual({"./src/a.ts":"a.ts","./src/sub/deep.ts":"sub/deep.ts","./src/x.js":"x.js"})
            expect(abs).toEqual({"/src/a.ts":"a.ts","/src/b.ts":"b.ts"})
            expect(alias).toEqual({"/src/sub/deep.ts":"sub/deep.ts"})
            expect(scoped).toEqual({"./a.ts":"a.ts","./b.ts":"b.ts","./sub/deep.ts":"sub/deep.ts"})
            expect(await lazy["./src/file one.md"]()).toBe('throw Error("data")')
            expect(await lazy["./src/de.md"]()).toBe("hallo")
            expect(urls["./src/other.png"]).toBe("/src/other.png")
            expect(Object.keys(exhaustive)).toContain("./src/.hidden.ts")
            expect(Object.keys(exhaustive)).toContain("./src/node_modules/local/other.ts")
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_lazy_imports_share_one_module_and_preserve_rejections(self):
        self.write("locales/de/messages.js", 'globalThis.runs = (globalThis.runs ?? 0) + 1;export default "hello"')
        self.write("locales/en/messages.ts", 'throw Error("unavailable locale")')
        self.write("src/load.ts", """
          export const loaded = import.meta.glob("../locales/*/messages.{ts,js}")
          export const label = "import.meta.glob(bad)"
          // import.meta.glob(dynamic)
        """)
        self.write("a.test.ts", """
          import {test,expect} from "vitest"
          import {loaded,label} from "./src/load"
          test("modules",async()=>{
            expect(label).toBe("import.meta.glob(bad)")
            expect(globalThis.runs).toBeUndefined()
            expect(Object.keys(loaded)).toEqual(["../locales/de/messages.js","../locales/en/messages.ts"])
            const load = loaded["../locales/de/messages.js"]
            const m = await load()
            expect(await load()).toBe(m)
            expect(m.default).toBe("hello")
            expect(globalThis.runs).toBe(1)
            const first = await loaded["../locales/en/messages.ts"]().catch(e=>e)
            const second = await loaded["../locales/en/messages.ts"]().catch(e=>e)
            expect(first).toBe(second)
            expect(first.message).toBe("unavailable locale")
            await expect(loaded["../locales/en/messages.ts"]()).rejects.toThrow("unavailable locale")
          })
        """)
        self.cli()
        self.cli(stdin=True)
        for args in (["--native"], ["--native", "--stdin"]):
            p = subprocess.run([BIN, "--json", *args], input="\n", env=self.env, cwd=self.root,
                               capture_output=True, check=False, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p)
            r = json.loads(p.stdout)
            self.assertEqual((r["engine"], r["passed"], r["failed"], r["skipped"]), ("blood", 1, 0, 0))

    def test_watch_new_locale_deletion_changes_and_repair_are_scoped(self):
        self.write("src/index.ts", """
          export const fonts = import.meta.glob("./locales/*/messages.{ts,js}",{eager:true,import:"label"})
        """)
        self.write("a.test.ts", """
          import {fonts} from "./src/index"
          test("available",()=>expect(Object.values(fonts)).toEqual(["de"]))
        """)
        self.write("b.test.ts", 'test("independent",()=>expect(1).toBe(1))')
        report = self.session(watch=True)
        self.assertEqual(report(passed=1, failed=1)["files"], 2)
        de = self.write("src/locales/de/messages.ts", 'export const label="de"')
        self.assertEqual(report()["unchanged_files"], 1)
        # A slow editor creates the directory and writes a temporary file
        # before the rename. Neither step changes the expanded glob. Wait
        # across a rescan so a stale passing report cannot hide in the pipe.
        staged = self.write("src/locales/en/messages.js.tmp", 'export const label="en"')
        time.sleep(0.65)
        en = staged.rename(staged.with_suffix(""))
        self.assertIn("available", report(0, 1)["errors"][0])
        en.unlink()
        self.assertEqual(report()["files"], 1)
        self.write("src/locales/de/messages.ts", 'export const label="fr"')
        self.assertIn("fr", report(0, 1)["errors"][0])
        de.unlink()
        self.assertIn("expected []", report(0, 1)["errors"][0])
        self.write("src/locales/de/messages.ts", 'export const label="de"')
        self.assertEqual(report()["unchanged_files"], 1)

    def test_empty_globs_self_exclusion_and_static_arguments(self):
        self.write("a.test.ts", """
          const __bloodGlob1_0 = "local"
          const first = import.meta.glob("./**/*.test.ts")
          const missing = import.meta.glob("./empty/*.ts", {eager:true})
          test("empty",()=>expect([first,missing,__bloodGlob1_0]).toEqual([{},{},"local"]))
        """)
        self.cli()
        for value in ("pattern", "['./foo',pattern]", "'foo/**/*.ts'", "'./**/*', {eager:enabled}",
                      "'./*.ts', {bogus:true}", "'./*.ts', {query:'?worker'}", "'./**/*.js', options"):
            with self.subTest(value):
                self.write("a.test.ts", f"""
                  const pattern="./src/*.ts",enabled=true,options={{eager:true}}
                  const glob = import.meta.glob({value})
                  test("invalid",()=>{{}})
                """)
                self.assertIn("import.meta.glob", self.cli(passed=0, failed=1)["errors"][0])

    def test_bundle_cache_sees_new_and_removed_matches(self):
        self.write("src/files/de/msg.ts", 'export const label = "de"')
        self.write("src/cache.test.ts", """
          const files = import.meta.glob("./files/*/msg.ts")
          test("cache",async()=>{
            const codes = await Promise.all(Object.values(files).map(load=>load().then(m=>m.label)))
            expect(codes).toEqual(["de"])
          })
        """)
        (self.root / "src/files/en").mkdir()
        time.sleep(0.06)
        self.assertGreater(self.cli()["compiled"], 0)
        self.assertEqual(self.cli()["compiled"], 0)
        en = self.write("src/files/en/msg.ts", 'export const label = "en"')
        self.assertIn("cache:", self.cli(passed=0, failed=1)["errors"][0])
        en.unlink()
        self.cli()
        self.write("src/files/de/msg.ts", 'export const label = "other"')
        self.assertIn("other", self.cli(passed=0, failed=1)["errors"][0])

    def test_discarded_import_and_active_optional_dependency(self):
        self.write("src/optional.ts", """
          export const load = () => import("./feature")
          export const value = 2
        """)
        self.write("src/feature.ts", 'throw Error("optional dependency failed")')
        self.write("a.test.ts", """
          import {value} from "./src/optional"
          test("regular", () => expect(value).toBe(2))
        """)
        time.sleep(0.06)
        self.cli()
        self.assertEqual(self.cli()["compiled"], 0)
        self.write("a.test.ts", """
          import {load} from "./src/optional"
          test("activated", async () => expect((await load()).n).toBe(4))
        """)
        for stdin in (False, True):
            self.assertIn("optional dependency failed", self.cli(stdin=stdin, passed=0, failed=1)["errors"][0])
        self.write("src/feature.ts", "export const n = 4")
        self.cli()

    def test_linked_workspace_asset_uses_vite_filesystem_url(self):
        self.write("vite.config.ts", 'export default {root:"pkg",test:{globals:true}}')
        self.write("outside ü.png", b"\xff")
        self.write("outside.svg", "<svg></svg>")
        self.write("pkg/a.test.ts", """
          import url from "../outside ü.png?url"
          import svg from "../outside.svg"
          test("linked",()=>{
            expect(url.startsWith("/@fs/")).toBe(true)
            expect(url.endsWith("/outside%20%C3%BC.png")).toBe(true)
            expect(svg).toBe("data:image/svg+xml,%3csvg%3e%3c/svg%3e")
          })
        """)
        self.cli()
        self.cli(stdin=True)


if __name__ == "__main__":
    unittest.main()
