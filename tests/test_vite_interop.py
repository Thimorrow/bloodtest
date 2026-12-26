"""CommonJS defaults of external dependencies and Vite-transformed code."""

import unittest

from test_vite_native import ViteProject


class ViteInterop(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {}")
        self.write("node_modules/lib/package.json", '{"main":"modules/index.js"}')
        self.manifest = "node_modules/lib/modules/package.json"
        self.write(self.manifest, '{"type":"module"}')
        self.cjs = "node_modules/lib/legacy.js"
        self.write(self.cjs, 'Object.defineProperty(exports, "__esModule", {value: true}); exports.n = 7;')
        self.write("node_modules/lib/other.cjs", "exports.__esModule = true; exports.default = 11;")
        self.write("node_modules/lib/modules/esm.js", "export default 13;")
        self.write("node_modules/lib/modules/index.js", """
          import legacy from "../legacy.js";
          import other from "../other.cjs";
          import esm from "./esm.js";
          export const values = [legacy?.n, other?.default, esm];
        """)
        self.write("case.test.js", """
          import {test, expect} from "vitest";
          import {values} from "lib";
          test("default import", () => expect(values).toEqual([7, 11, 13]));
        """)

    def test_external_esm_receives_module_exports_in_both_loaders(self):
        self.cli()
        self.cli(stdin=True)
        self.write(self.cjs, "exports.__esModule = true; exports.n = 8;")
        for stdin in (False, True):
            self.assertIn("default import", self.cli(stdin=stdin, passed=0, failed=1)["errors"][0])
        self.write(self.cjs, "exports.__esModule = true; exports.n = 7;")
        self.cli()
        self.cli(stdin=True)

    def test_watch_tracks_module_type_and_target_source(self):
        report = self.session()
        report()
        self.assertEqual(report()["compiled"], 0)
        self.write(self.manifest, '{"type":"commonjs"}')
        self.assertIn("default import", report(0, 1)["errors"][0])
        self.write(self.manifest, '{"type":"module"}')
        report()
        # Syntax distinguishes a true ESM export from a Babel-style CJS marker.
        self.write(self.cjs, "export const __esModule = true; export default {n: 7};")
        report()
        self.write(self.cjs, "exports.__esModule = true; exports.n = 7;")
        report()

    def test_inlined_dependency_keeps_vite_defaults(self):
        self.write("vite.config.ts", 'export default {test:{server:{deps:{inline:["lib"]}}}}')
        self.write(self.cjs, "exports.__esModule = true; exports.default = {n: 7};")
        self.write("node_modules/lib/other.cjs", "exports.__esModule = true; exports.default = {default: 11};")
        self.cli()
        self.cli(stdin=True)


if __name__ == "__main__":
    unittest.main()
