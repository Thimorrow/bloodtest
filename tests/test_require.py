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

    def test_dynamic_namespaces_are_live_lazy_and_cached(self):
        self.src.write_text("""
          globalThis.loaded = (globalThis.loaded || 0) + 1;
          export let n = 2; export function inc() { n++; }
        """)
        self.test.write_text("""
          import {test, expect} from "vitest";
          const __bloodImport = 12;
          const read = require => import("./math");
          test("lazy", async () => {
            const first = read(null);
            expect(globalThis.loaded).toBeUndefined();
            const [a, b] = await Promise.all([first, import("./math.ts")]);
            expect(__bloodImport).toBe(12);
            expect(globalThis.loaded).toBe(1);
            expect(a).toBe(b);
            expect(Object.getPrototypeOf(a)).toBeNull();
            expect(Object.keys(a)).toEqual(["inc", "n"]);
            expect(Object.isExtensible(a)).toBe(false);
            expect(Object.prototype.toString.call(a)).toBe("[object Module]");
            expect(Reflect.set(a, "n", 8)).toBe(false);
            a.inc();
            expect(b.n).toBe(3);
            expect((await import("dual")).n).toBe(1);
            expect(require("dual").n).toBe(2);
            expect(await import("node:path")).toBe(await import("path"));
          });
        """)
        self.assertEqual(self.once("--native")["passed"], 1)
        read = self.start("--native", "--stdin")
        self.assertEqual(read()["passed"], 1)
        self.assertEqual(read()["passed"], 1)
        self.src.write_text(self.src.read_text().replace("n = 2", "n = 5"))
        self.assertIn("expected 6 toBe 3", read()["errors"][0])
        self.src.write_text(self.src.read_text().replace("n = 5", "n = 2"))
        self.assertEqual(read()["passed"], 1)

    def test_missing_optional_dependencies_fail_on_use(self):
        self.test.write_text("""
          function optional() { return require("not-installed"); }
          function relative() { return require("./not-yet"); }
          const late = () => import("missing-lazy");
          test("unrelated", () => expect(1).toBe(1));
          test("optional", async () => {
            for (const load of [optional, relative]) {
              let code;
              try { load(); } catch (e) { code = e.code; }
              expect(code).toBe("MODULE_NOT_FOUND");
            }
            const rejected = late();
            expect(typeof rejected.then).toBe("function");
            expect(await rejected.catch(e => e.code)).toBe("ERR_MODULE_NOT_FOUND");
          });
          test("actually missing", () => optional());
          test("missing import", () => late());
        """)
        report = self.once("--native", status=1)
        self.assertEqual((report["passed"], report["failed"]), (2, 2), report)
        self.assertIn("Cannot resolve not-installed", report["errors"][0])
        self.assertIn("Cannot resolve missing-lazy", report["errors"][1])
        self.test.write_text('import "./not-yet";\n' + self.test.read_text())
        report = self.once("--native", status=1)
        self.assertEqual((report["passed"], report["failed"]), (0, 1), report)
        self.assertIn("Cannot resolve ./not-yet", report["errors"][0])

    def test_errors_are_cached_for_import_but_commonjs_retries(self):
        (self.root / "bad.cjs").write_text("""
          globalThis.attempt = (globalThis.attempt || 0) + 1;
          exports.partial = true;
          throw Error("broke " + globalThis.attempt);
        """)
        self.test.write_text("""
          test("call again", async () => {
            const a = await import("./bad.cjs").catch(e => e);
            const b = await import("./bad.cjs").catch(e => e);
            expect(a.message).toBe("broke 1");
            expect(a).toBe(b);
            expect(() => require("./bad.cjs")).toThrow("broke 2");
            expect(() => require("./bad.cjs")).toThrow("broke 3");
          });
        """)
        self.assertEqual(self.once("--native")["passed"], 1)

    def test_dynamic_repair_without_touching_importer(self):
        self.test.write_text("""
          const load = () => import("./later");
          test("later", async () => expect((await load()).default).toBe(5));
        """)
        read = self.start("--native", "--stdin")
        self.assertIn("Cannot resolve ./later", read()["errors"][0])
        later = self.root / "later.cjs"
        later.write_text("module.exports = 5;")
        self.assertEqual(read()["passed"], 1)
        later.unlink()
        self.assertIn("Cannot resolve ./later", read()["errors"][0])

    def test_computed_requires_are_lazy_and_track_nested_matches(self):
        self.test.write_text("""
          import { n } from "dual"
          const other = require("dual")
          function pick(version: string) { return require(`./versions/${version}/build/lib.js`) }
          test("version", () => {
            expect([n, other.n]).toEqual([1, 2])
            expect(pick("one").value).toBe(11)
            expect(pick("one")).toBe(pick("one"))
            expect(pick("two").value).toBe(22)
          })
        """)
        for version in ("one", "unused"):
            directory = self.root / "versions" / version / "build"
            directory.mkdir(parents=True)
            (directory / "lib.js").write_text(
                "exports.value = 11" if version == "one" else "throw Error('unused loaded')"
            )
        read = self.start("--native", "--stdin")
        self.assertIn("two", read()["errors"][0])
        selected = self.root / "versions/two/build/lib.js"
        selected.parent.mkdir(parents=True)
        selected.write_text("exports.value = 22")
        self.assertEqual(read()["passed"], 1)
        self.assertEqual(read()["compiled"], 0)
        self.assertEqual(self.once("--native")["passed"], 1)
        selected.write_text("exports.value = 21")
        self.assertIn("expected 21 toBe 22", read()["errors"][0])
        selected.unlink()
        self.assertIn("two", read()["errors"][0])
        selected.write_text("exports.value = 22")
        self.assertEqual(read()["passed"], 1)


if __name__ == "__main__":
    unittest.main()
