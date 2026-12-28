"""DOM packages that load node:async_hooks themselves, as jsdom 28 does with undici."""

import json
import os
import subprocess
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject

JSDOM = os.environ.get("BLOODTEST_JSDOM")

# The application never imports async_hooks in most of these tests. Its awaits
# must still carry the context that a resource in the DOM bundle observes.
HOOKED = """
  const {AsyncResource, AsyncLocalStorage} = require("node:async_hooks")
  const store = new AsyncLocalStorage()
  class Request extends AsyncResource { constructor() { super("DOM_REQUEST") } }
  exports.VirtualConsole = class { on() {} }
  exports.JSDOM = class {
    constructor() {
      this.window = {document: {store, resource: () => new Request()}}
    }
  }
"""
PLAIN = """
  exports.VirtualConsole = class { on() {} }
  exports.JSDOM = class { constructor() { this.window = {document: {plain: true}} } }
"""
CONTEXT = """
  const pause = async () => { await null }
  test("context", async () => {
    const {store, resource} = document
    let job
    const seen = []
    await Promise.all(["a", "b"].map(id => store.run(id, async () => {
      await pause()
      if (id === "a") job = resource()
      await new Promise(done => setTimeout(done, 1))
      seen.push(id + store.getStore())
    })))
    expect(seen.sort()).toEqual(["aa", "bb"])
    expect(store.getStore()).toBeUndefined()
    expect(job.runInAsyncScope(() => store.getStore())).toBe("a")
  })
"""


class DOMAsyncHooks(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("node_modules/jsdom/package.json", '{"main":"index.js"}')
        self.write("node_modules/jsdom/index.js", HOOKED)
        self.write("vite.config.ts", 'export default {test:{environment:"jsdom",globals:true}}')

    def test_context_in_bundles_cache_and_sessions(self):
        for name in "abcde":
            self.write(name + ".test.ts", CONTEXT)
        self.cli(passed=5)
        self.cli(passed=5)
        self.cli("--serial", passed=5)
        report = self.session()
        report(passed=5)
        self.write("a.test.ts", CONTEXT.replace('["aa", "bb"]', '["wrong"]'))
        self.assertIn("context", report(4, 1)["errors"][0])
        self.write("a.test.ts", CONTEXT)
        report(passed=5)

    def test_context_in_the_module_loader(self):
        self.write("dep.ts", "export const value = 1")
        self.write("mock.test.ts", """
          import {value} from "./dep"
          vi.mock("./dep", () => ({value: 2}))
          test("mock", () => expect(value).toBe(2))
        """ + CONTEXT)
        self.cli(passed=2)
        self.cli(passed=2, stdin=True)

    def test_replacing_the_dom_does_not_reuse_untracked_scripts(self):
        source = 'test("loads", () => expect(document.plain).toBe(true))'
        self.write("node_modules/jsdom/index.js", PLAIN)
        self.write("a.test.ts", source)
        self.cli()
        report = self.session()
        report()
        self.write("node_modules/jsdom/index.js", HOOKED)
        self.write("a.test.ts", CONTEXT)
        self.cli()
        report()
        self.write("node_modules/jsdom/index.js", PLAIN)
        self.write("a.test.ts", source)
        self.cli()
        report()

    def test_only_files_with_the_dom_are_tracked(self):
        native = """
          test("native", () => {
            const lowered = String(async () => {}).includes("__async")
            expect(lowered).toBe(KIND)
            expect((async () => {}).constructor.name).toBe("AsyncFunction")
          })
        """
        self.write("dom.test.ts", native.replace("KIND", "true"))
        self.write("node.test.ts", "// @vitest-environment node\n" + native.replace("KIND", "false"))
        self.cli(passed=2)
        self.cli(passed=2, stdin=True)
        self.write("node_modules/jsdom/index.js", PLAIN)
        self.write("dom.test.ts", native.replace("KIND", "false"))
        self.cli(passed=2)

    def test_jest_environment(self):
        (self.root / "vite.config.ts").unlink()
        self.write("package.json", '{"scripts":{"test":"jest"}}')
        self.write("jest.config.ts", 'export default {testEnvironment:"jsdom"}')
        self.write("a.test.ts", CONTEXT)
        self.jest()
        self.write("a.test.ts", CONTEXT.replace('["aa", "bb"]', '["wrong"]'))
        self.assertIn("context", self.jest(0, 1)["errors"][0])

    def jest(self, passed=1, failed=0):
        proc = subprocess.run(
            [BIN, "--native", "--serial", "--json", "--framework", "jest"], cwd=self.root,
            env=self.env, capture_output=True, text=True, check=False, timeout=60,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"]),
                         ("blood", passed, failed), report)
        return report


@unittest.skipUnless(JSDOM and (Path(JSDOM) / "zustand").is_dir(),
                     "BLOODTEST_JSDOM must point to a node_modules directory with jsdom and zustand")
class RealDOM(ViteProject, unittest.TestCase):
    def test_zustand_store_updates_the_document(self):
        (self.root / "node_modules").symlink_to(Path(JSDOM).resolve())
        self.write("vite.config.ts", 'export default {test:{environment:"jsdom",globals:true}}')
        source = """
          import {createStore} from "zustand/vanilla"
          import {persist} from "zustand/middleware"
          test("store", async () => {
            const store = createStore()(persist(() => ({n: 1}), {name: "count"}))
            store.subscribe(({n}) => { document.body.textContent = String(n) })
            await Promise.resolve()
            store.setState({n: 2})
            expect(document.body.textContent).toBe("2")
            expect(localStorage.getItem("count")).toContain('"n":2')
          })
        """
        self.write("store.test.ts", source)
        self.cli()
        self.cli(stdin=True)
        self.write("store.test.ts", source.replace('toBe("2")', 'toBe("3")'))
        self.assertIn("store", self.cli(passed=0, failed=1)["errors"][0])


if __name__ == "__main__":
    unittest.main()
