"""Conditional exports in the native per-module loader."""

import json
import unittest

if __package__:
    from . import integration
else:
    import integration


class ConditionalExports(unittest.TestCase):
    start = integration.Runner.start
    once = integration.Runner.once

    def setUp(self):
        integration.Runner.setUp(self)
        self.pkg = self.root / "node_modules" / "dual"
        self.pkg.mkdir(parents=True)
        (self.pkg / "esm.mjs").write_text("export const n = 1")
        (self.pkg / "one.cjs").write_text("module.exports = { n: 1 }")
        (self.pkg / "two.cjs").write_text("module.exports = { n: 2 }")
        self.target("two.cjs")
        self.src.write_text("export const offset = 1")
        self.test.write_text("""
            import { n } from "dual"
            import { n as sub } from "dual/sub"
            const cjs = require("dual")
            const other = require("dual/sub")
            const { offset } = require("./math")
            test("mixed exports", () => {
                expect([n, sub]).toEqual([1, 1])
                expect([cjs.n, other.n]).toEqual([n + offset, sub + offset])
            })
        """)

    def target(self, name):
        staged = self.root / ".next"
        exports = {
            ".": {"import": "./esm.mjs", "require": "./" + name},
            "./sub": {"import": "./esm.mjs", "require": "./two.cjs"},
        }
        staged.write_text(json.dumps({"exports": exports}))
        staged.replace(self.pkg / "package.json")

    def test_import_meta_fallback_rejects_wrong_expected_value(self):
        self.test.write_text("""
            test("uses require", () => {
                expect(import.meta.url.endsWith("case.test.ts")).toBe(true)
                expect(require("dual").n).toBe(1)
            })
        """)
        report = self.once("--native", status=1)
        self.assertIn("expected 2 toBe 1", report["errors"][0])

    def test_stdin_rechecks_both_conditions(self):
        read = self.start("--native", "--stdin")
        self.assertEqual(read()["passed"], 1)
        self.assertEqual(read()["compiled"], 0)
        self.target("one.cjs")
        self.assertEqual(read()["failed"], 1)
        self.target("two.cjs")
        self.assertEqual(read()["passed"], 1)

    def test_watch_tracks_require_target(self):
        read = self.start("--native", "--watch")
        self.assertEqual(read()["passed"], 1)
        self.target("one.cjs")
        self.assertEqual(read()["failed"], 1)
        self.target("two.cjs")
        self.assertEqual(read()["passed"], 1)


if __name__ == "__main__":
    unittest.main()
