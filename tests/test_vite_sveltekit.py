"""Kit module resolution, including failures and opt-in real runtime checks."""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject

KIT = os.environ.get("BLOODTEST_SVELTEKIT")
CONFIG = """
  import { sveltekit } from "@sveltejs/kit/vite"
  export default {plugins: [sveltekit({
    paths: {base: "/base"}, version: {name: "specimen"},
    alias: {"@model": "./src/model.ts", "@model/*": "./src/lib/*"}
  })], test: {globals: true}}
"""


class KitConfig(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", CONFIG)
        self.write("app.test.ts", 'test("never", () => { throw Error("unexpected execution") })')

    def test_requires_an_installed_runtime_and_rejects_unknown_options(self):
        error = self.cli(passed=0, failed=1)
        self.assertEqual(error["files"], 0)
        self.assertIn("requires @sveltejs/kit", error["errors"][0])
        self.write("node_modules/@sveltejs/kit/package.json", '{"version":"2.1.0"}')
        self.assertIn("SvelteKit 3", self.cli(passed=0, failed=1)["errors"][0])
        self.write("vite.config.ts", CONFIG.replace("paths:", "someOption: true, paths:"))
        self.assertIn("sveltekit.someOption", self.cli(passed=0, failed=1)["errors"][0])

    def test_runtime_changes_are_observable_and_aliases_do_not_overlap(self):
        # The fixture checks loader behavior only. The real package runs below.
        self.write("node_modules/@sveltejs/kit/package.json", '{"version":"3.0.0", "type":"module"}')
        path = "node_modules/@sveltejs/kit/src/runtime/app/sample/index.js"
        self.write(path, 'export const item = "first"')
        self.write("src/model.ts", "export const exact = 1")
        self.write("src/lib/child.ts", "export const nested = 2")
        self.write("app.test.ts", """
          import {item} from "$app/sample"
          import {exact} from "@model"
          import {nested} from "@model/child"
          test("loaded", () => expect([item, exact, nested]).toEqual(["first", 1, 2]))
        """)
        self.cli()
        report = self.session()
        report()
        self.write(path, 'export const item = "changed"')
        self.assertIn("changed", report(0, 1)["errors"][0])
        self.write(path, 'export const item = "first"')
        report()
        for name in ("$app/env/private", "$env/static/private", "$env/dynamic/private"):
            self.write("app.test.ts", f'import "{name}"; test("private", () => {{}})')
            self.assertIn("private SvelteKit", report(0, 1)["errors"][0])

    def test_css_and_catalog_boundaries(self):
        self.write("lingui.config.js", "export default {}")
        self.write("vite.config.ts", """
          import tailwindcss from "@tailwindcss/vite"
          import {lingui} from "@lingui/vite-plugin"
          export default {plugins:[tailwindcss(),lingui({configPath:"./lingui.config.js"})],
            test:{globals:true}}
        """)
        self.write("src/messages.po", "plain")
        self.write("src/styles.css", '@import "tailwindcss";')
        self.write("app.test.ts", """
          import "./src/styles.css"
          import text from "./src/messages.po?raw"
          test("plain text", () => expect(text).toBe("plain"))
        """)
        self.cli()
        self.write("app.test.ts", 'import "./src/messages.po"; test("catalog", () => {})')
        self.assertIn("Lingui catalog", self.cli(passed=0, failed=1)["errors"][0])
        (self.root / "lingui.config.js").unlink()
        self.assertIn("Lingui configuration", self.cli(passed=0, failed=1)["errors"][0])

    def test_external_package_takes_precedence_over_inlining(self):
        self.write("vite.config.ts", """
          export default {test:{globals:true}, ssr:{external:["external"], noExternal:true},
            resolve:{alias:{"swap":import.meta.dirname + "/local.js"}}}
        """)
        self.write("local.js", 'export default "mapped"')
        for package in ("external", "inlined"):
            self.write(f"node_modules/{package}/package.json", '{"type":"module","main":"index.js"}')
            self.write(f"node_modules/{package}/index.js", 'export {default} from "swap"')
        self.write("node_modules/swap/package.json", '{"type":"module","main":"index.js"}')
        self.write("node_modules/swap/index.js", 'export default "package"')
        self.write("app.test.ts", """
          import external from "external"
          import inlined from "inlined"
          test("order", () => expect([external, inlined]).toEqual(["package", "mapped"]))
        """)
        self.cli()
        self.cli(stdin=True)


@unittest.skipUnless(KIT, "BLOODTEST_SVELTEKIT requires SvelteKit 3, Svelte 5 and jsdom in node_modules")
class InstalledKit(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        (self.root / "node_modules").symlink_to(Path(KIT).resolve())
        self.write("package.json", '{"type":"module","imports":{"#lib/*":"./src/lib/*.ts"}}')
        self.write("src/lib/model.ts", "export const n: number = 3")
        self.write("vite.config.ts", CONFIG)

    def test_server_uses_kit_runtime(self):
        self.write("src/app.test.ts", """
          import {browser, dev, version, building} from "$app/env"
          import {goto} from "$app/navigation"
          import {page} from "$app/state"
          import {n} from "#lib/model"
          test("SSR", () => {
            expect([n, browser, dev, version, building]).toEqual([3, false, true, "specimen", false])
            expect(typeof page).toBe("object")
            expect(() => goto("/")).toThrow("goto")
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_client_conditions_and_server_only_modules(self):
        self.write("vite.config.ts", """
          import { svelteTesting } from "@testing-library/svelte/vite"
        """ + CONFIG.replace("plugins: [", "plugins: [svelteTesting(), ")
                    .replace("globals: true", 'globals: true, environment: "jsdom"'))
        self.write("src/app.test.ts", """
          import {browser, dev, building} from "$app/env"
          import {resolve} from "$app/paths"
          import {page} from "$app/state"
          test("client", () => {
            expect([browser, dev, building]).toEqual([true, true, false])
            expect(typeof page).toBe("object")
            expect(resolve("/post/[id]", {id:"42"})).toBe("/base/post/42")
          })
        """)
        self.cli()
        self.write("src/app.test.ts", 'import "$app/server"; test("unexpected", () => {})')
        self.assertIn("server-only SvelteKit", self.cli(passed=0, failed=1)["errors"][0])

    def test_jsdom_alone_keeps_the_default_kit_condition(self):
        self.write("vite.config.ts", CONFIG.replace("globals: true", 'globals: true, environment: "jsdom"'))
        self.write("src/app.test.ts", """
          import {browser, version} from "$app/env"
          test("default", () => {
            expect(document.body).toBeInstanceOf(HTMLElement)
            expect([browser, version]).toEqual([false, "specimen"])
          })
        """)
        self.cli()


if __name__ == "__main__":
    unittest.main()
