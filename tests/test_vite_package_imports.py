"""Vite asset queries and framework imports through installed packages."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class PackageImports(ViteProject, unittest.TestCase):
    def test_hash_imports_preserve_asset_identity_across_changes(self):
        self.write("vite.config.ts", "export default {test:{globals:true}}")
        self.write("package.json", '{"imports":{"#lib/*":"./src/*"}}')
        self.write("src/Dialog.svelte", "<div>original</div>")
        self.write("src/styles.css", ".nav { color: red }")
        self.write("app.test.ts", """
          import raw from "#lib/Dialog.svelte?raw"
          import same from "./src/Dialog.svelte?raw"
          import "#lib/styles.css"
          import style from "#lib/styles.css?raw"
          test("source", () => {
            expect(raw).toBe("<div>original</div>")
            expect(same).toBe(raw)
            expect(style).toContain(".nav")
          })
        """)
        self.cli()
        report = self.session()
        report()
        self.assertEqual(report()["compiled"], 0)
        self.write("src/Dialog.svelte", "<div>changed</div>")
        self.assertIn("changed", report(0, 1)["errors"][0])
        self.write("src/Dialog.svelte", "<div>original</div>")
        report()
        self.write("shadow/Dialog.svelte", "<div>remapped</div>")
        self.write("shadow/styles.css", ".nav {}")
        self.write("package.json", '{"imports":{"#lib/*":"./shadow/*"}}')
        self.assertIn("remapped", report(0, 1)["errors"][0])
        self.write("package.json", '{"imports":{"#lib/*":"./src/*"}}')
        report()

    def test_kit_virtual_imports_inside_installed_integrations(self):
        self.write("vite.config.js", """
          import {sveltekit} from "@sveltejs/kit/vite"
          export default {plugins:[sveltekit()], test:{globals:true}}
        """)
        self.write("node_modules/@sveltejs/kit/package.json", '{"version":"3.0.0","type":"module"}')
        self.write("node_modules/@sveltejs/kit/src/runtime/app/stores.js", "export const page = 42")
        self.write("node_modules/adapter/package.json", '{"type":"module","main":"index.js"}')
        self.write("node_modules/adapter/index.js", 'export {page} from "$app/stores"')
        self.write("app.test.js", 'import {page} from "adapter"; test("page",()=>expect(page).toBe(42))')
        self.cli()
        report = self.session()
        report()
        self.write("node_modules/adapter/index.js", 'export {page} from "$app/env/private"')
        self.assertIn("private SvelteKit", report(0, 1)["errors"][0])
        self.write("node_modules/adapter/index.js", 'export {page} from "$app/stores"')
        report()
