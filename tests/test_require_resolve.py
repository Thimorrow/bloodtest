"""CommonJS path lookups in native modules and the offline DOM bundle."""

import json
import subprocess
import unittest

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject


class RequireResolve(ViteProject, unittest.TestCase):
    def test_importer_paths_and_missing_targets(self):
        self.write("vite.config.ts", "export default {test:{globals:true}}")
        worker = self.write("nested/worker.js", "throw Error('must not execute')")
        self.write("node_modules/dual/package.json", json.dumps({
            "exports": {"import": "./esm.js", "require": "./main.cjs"},
        }))
        self.write("node_modules/dual/esm.js", "export default 1")
        main = self.write("node_modules/dual/main.cjs", "not valid source!")
        self.write("nested/helper.cjs", """
          exports.worker = require.resolve("./worker.js")
          exports.lookup = name => require.resolve(name)
          exports.pkg = require.resolve("dual")
          exports.builtin = require.resolve("fs")
          exports.missing = () => require.resolve("./absent.js")
        """)
        self.write("lookup.test.js", """
          const helper = require("./nested/helper.cjs")
          test("paths", () => {
            expect(helper.worker).toBe(WORKER)
            expect(helper.lookup("./worker")).toBe(WORKER)
            expect(helper.pkg).toBe(MAIN)
            expect(helper.builtin).toBe("fs")
            let error
            try { helper.missing() } catch (e) { error = e }
            expect(error).toBeInstanceOf(Error)
            expect(error.code).toBe("MODULE_NOT_FOUND")
          })
        """.replace("WORKER", json.dumps(str(worker))).replace("MAIN", json.dumps(str(main))))
        self.cli()
        self.cli(stdin=True)
        worker.unlink()
        self.assertIn("worker.js", self.cli(passed=0, failed=1)["errors"][0])

    def test_watch_tracks_a_missing_file(self):
        self.write("vite.config.ts", "export default {test:{globals:true}}")
        self.write("lookup.test.js", """
          test("appears", () => expect(require.resolve("./worker.js")).toContain("worker.js"))
        """)
        report = self.session(watch=True)
        self.assertIn("worker.js", report(0, 1)["errors"][0])
        self.write("worker.js", "not valid source!")
        report()

    def test_dom_worker_uses_its_own_directory(self):
        self.write("vite.config.ts", 'export default {test:{environment:"jsdom",globals:true}}')
        self.write("node_modules/jsdom/package.json", '{"main":"index.js"}')
        self.write("node_modules/jsdom/index.js", """
          const worker = require("./living/xhr/impl.js")
          exports.VirtualConsole = class { on() {} }
          exports.JSDOM = class {
            constructor() { this.window = {document: {worker}} }
          }
        """)
        self.write("node_modules/jsdom/living/xhr/impl.js",
                   'module.exports = require.resolve("./xhr-sync-worker.js")')
        worker = self.write("node_modules/jsdom/living/xhr/xhr-sync-worker.js", "not valid source!")
        self.write("dom.test.ts", 'test("worker", () => expect(document.worker).toBe('
                   + json.dumps(str(worker)) + '))')
        self.cli()
        self.cli(stdin=True)

        (self.root / "vite.config.ts").unlink()
        self.write("package.json", '{"scripts":{"test":"jest"}}')
        self.write("jest.config.ts", 'export default {testEnvironment:"jsdom"}')
        proc = subprocess.run(
            [BIN, "--native", "--json", "--framework", "jest"], cwd=self.root, env=self.env,
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual(json.loads(proc.stdout)["passed"], 1)
