"""The isolated DOM bundle keeps each dependency's own CommonJS semantics."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class DOMBundle(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", 'export default {test:{globals:true,environment:"jsdom"}}')
        self.write("node_modules/jsdom/package.json", '{"main":"lib/api.js"}')

    def test_only_the_dom_bundle_receives_an_available_shared_buffer_constructor(self):
        self.write("node_modules/jsdom/lib/api.js", """
          const local = typeof SharedArrayBuffer === "function" ? SharedArrayBuffer : undefined;
          const original = globalThis.SharedArrayBuffer;
          exports.VirtualConsole = class { on() {} };
          exports.JSDOM = class {
            constructor() { this.window = {document: {}, capabilities:{local, original}} }
          };
        """)
        self.write("capability.test.js", """
          test("do not install a global or substitute a normal buffer", () => {
            const {local, original} = capabilities;
            expect(globalThis.SharedArrayBuffer).toBe(original);
            let C = original;
            if (!C) {
              try {
                const b = new WebAssembly.Memory({initial:0, maximum:1, shared:true}).buffer;
                if (Object.prototype.toString.call(b) === "[object SharedArrayBuffer]") C = b.constructor;
              } catch {}
            }
            expect(local).toBe(C);
            if (C) {
              const b = new local(4);
              expect(Object.prototype.toString.call(b)).toBe("[object SharedArrayBuffer]");
              expect(b instanceof ArrayBuffer).toBe(false);
              const a = new Uint8Array(b);
              a[0] = 123;
              expect(new Uint8Array(b)[0]).toBe(123);
            }
          });
        """)
        self.cli()

    def test_dom_module_paths_exports_and_stylesheet_reload(self):
        self.write("node_modules/jsdom/lib/api.js", """
          "use strict";
          const support = require("./jsdom/living/helpers/support");
          const strict = (function() { return this === undefined })();
          exports.VirtualConsole = class { on() {} };
          exports.JSDOM = class {
            constructor() { this.window = {document: {}, support, strict} }
          };
        """)
        self.write("node_modules/jsdom/lib/jsdom/living/helpers/support.js", """
          const fs = require("node:fs");
          const path = require("node:path");
          const filename = path.resolve(__dirname, "../../browser/default-stylesheet.css");
          const item = Object.freeze({value: 1});
          item.value = 2;
          const shadow = (__dirname, __filename) => __dirname + __filename;
          module.exports = {
            value: item.value, shadow: shadow("a", "b"), name: path.basename(__filename),
            sheet: fs.readFileSync(filename, "utf8"), variant: require("variant")
          };
        """)
        self.write("node_modules/variant/package.json",
                   '{"exports":{"browser":"./browser.js","node":"./node.js","default":"./node.js"}}')
        self.write("node_modules/variant/browser.js", 'module.exports = "browser"')
        self.write("node_modules/variant/node.js", 'module.exports = "node"')
        sheet = "node_modules/jsdom/lib/jsdom/browser/default-stylesheet.css"
        self.write(sheet, "initial")
        self.write("styles.test.js", """
          test("separate modules", () => {
            expect(strict).toBe(true);
            expect(support).toEqual({ value:1, shadow:"ab", name:"support.js",
                                      sheet:"initial", variant:"browser" });
          });
        """)
        report = self.session(watch=True)
        report()
        self.write(sheet, "different")
        self.assertIn("different", report(passed=0, failed=1)["errors"][0])
        self.write(sheet, "initial")
        report()


if __name__ == "__main__":
    unittest.main(verbosity=2)
