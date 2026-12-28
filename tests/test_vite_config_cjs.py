"""Static CommonJS configurations use the native Vite settings reader."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class CommonConfig(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("app.test.ts", """
          test("config", () => expect(process.env.FROM).toBe("ok"))
        """)

    def test_assignment_in_commonjs_and_typescript(self):
        for name, config in [
            ("vitest.config.cjs", """'use strict'; module.exports={test:{globals:true, env:{FROM:"ok"}}}"""),
            ("vitest.config.cts", """
              const {defineConfig} = require("vitest/config")
              const value: string = "ok"
              module.exports = defineConfig({test:{globals:true, env:{FROM:value}}})
            """),
            ("vite.config.js", """
              module.exports = ({mode}) => ({test:{globals:mode==="test",env:{FROM:"ok"}}})
            """),
        ]:
            with self.subTest(name):
                file = self.write(name, config)
                try:
                    self.cli()
                    self.cli(stdin=True)
                finally:
                    file.unlink()

    def test_commonjs_local_config_json_and_alias_follow_edits(self):
        self.write("vitest.config.cjs", """
          const {defineConfig} = require('vitest/config')
          const path = require('node:path')
          const shared = require('./shared.cjs')
          module.exports = defineConfig({
            ...shared, resolve:{alias: {lib: path.resolve(__dirname, "lib")}}
          })
        """)
        self.write("shared.cjs", """
          const settings = require('./inputs.json')
          module.exports = {test:{globals:true,env:settings}}
        """)
        self.write("inputs.json", '{"FROM":"ok"}')
        self.write("lib/index.ts", 'export const value = "ok"')
        self.write("app.test.ts", """
          import {value} from "lib"
          test("config", () => expect(process.env.FROM).toBe(value))
        """)
        self.cli()
        report = self.session(watch=True)
        report()
        self.write("inputs.json", '{"FROM":"wrong"}')
        self.assertIn("wrong", report(0, 1)["errors"][0])
        self.write("inputs.json", '{"FROM":"ok"}')
        report()
        self.write("shared.cjs", 'module.exports = {test:{globals:true,env:{FROM:"changed"}}}')
        self.assertIn("changed", report(0, 1)["errors"][0])

    def test_package_type_and_dynamic_configuration_are_not_ignored(self):
        config = 'module.exports = {test:{globals:true,env:{FROM:"ok"}}}'
        self.write("vite.config.js", config)
        report = self.session()
        report()
        self.write("package.json", '{"type":"module"}')
        self.assertIn("ES module", report(0, 1)["errors"][0])
        self.write("package.json", '{"type":"commonjs"}')
        report()
        for source in ["console.log('runs'); " + config, "module.exports = {}; " + config]:
            self.write("vite.config.js", source)
            report()
        # This assigns to a local variable, so that the configuration is empty.
        self.write("vite.config.js", "const module = {}; " + config)
        self.assertIn("globalThis.test", report(0, 1)["errors"][0])
        for source in [
            "const plugin = require('unknown-package'); " + config,
            "const file = './shared'; const data = require(file); " + config,
            "const data = require('./shared.mjs'); " + config,
        ]:
            self.write("vite.config.js", source)
            broken = report(0, 1)
            self.assertEqual((broken["files"], broken["logs"]), (0, []))


if __name__ == "__main__":
    unittest.main()
