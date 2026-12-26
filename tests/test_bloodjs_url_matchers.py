"""Module paths and assertions used by tests that inspect adjacent resources."""

if __package__:
    from .test_bloodjs_url import URLCase
else:
    from test_bloodjs_url import URLCase


class FixturePaths(URLCase):
    def test_vitest_paths_are_per_module_and_can_be_shadowed(self):
        helper = self.entry.parent / "another" / "helper.ts"
        helper.parent.mkdir()
        (helper.parent / "fixture.txt").write_text("contents")
        helper.write_text("""
            import fs from "node:fs";
            import {resolve} from "node:path";
            export const read = () => fs.readFileSync(resolve(__dirname, "fixture.txt"), "utf8");
            export const name = () => __filename;
            export const shadow = (__dirname: string) => __dirname;
        """)
        (helper.parent / "custom.ts").write_text('export const __dirname = "custom"; export const local = __dirname;')
        self.entry.write_text("""
            import {test, expect} from "vitest";
            import {fileURLToPath} from "node:url";
            import {join, dirname} from "node:path";
            import {read, name, shadow} from "./another/helper";
            import {local} from "./another/custom";
            test("defining module", () => {
                expect(__filename).toBe(fileURLToPath(import.meta.url));
                expect(__dirname).toBe(dirname(__filename));
                expect(name()).toBe(join(__dirname, "another", "helper.ts"));
                expect(read()).toBe("contents");
            });
            test("lexical shadowing", () => {
                expect(shadow("mine")).toBe("mine");
                expect(local).toBe("custom");
            });
        """)
        for mode in ("--blood", "--hybrid"):
            self.report(mode, 2)

    def test_plain_es_modules_do_not_gain_commonjs_globals(self):
        self.entry.write_text("console.log(typeof __dirname, typeof __filename);")
        self.assertEqual(self.cli("bloodrun", self.entry).stdout, "undefined undefined\n")
        self.entry.write_text("""
            import test from "node:test";
            import assert from "node:assert/strict";
            test("plain", () => {
                assert.equal(typeof __dirname, "undefined");
                assert.equal(typeof __filename, "undefined");
            });
        """)
        self.report("--blood", 1)


class PropertyMatcher(URLCase):
    def test_named_imports_structures_and_missing_values(self):
        self.entry.write_text(r"""
            import url from "node:url";
            import {test, expect} from "vitest";
            test("module members", () => {
                expect(url).toHaveProperty("URL", URL);
                expect(url).toHaveProperty("URLSearchParams");
                expect(url).toHaveProperty("fileURLToPath");
                expect(new URL("https://a/?x=1")).toHaveProperty("searchParams.size", 1);
            });
            test("paths", () => {
                const obj = {a: [{item: {key: 1}, value: undefined}], "b.c": true,
                    d: {"e.f": "ok"}, empty: null};
                expect(obj).toHaveProperty("a[0].item", {key: 1});
                expect(obj).toHaveProperty(["a", 0, "value"], undefined);
                expect(obj).toHaveProperty(["d", "e.f"], "ok");
                expect(obj).toHaveProperty("b.c", true);
                expect(obj).not.toHaveProperty("a[1].item");
                expect(obj).not.toHaveProperty("a[0].missing", undefined);
                expect(obj).not.toHaveProperty("empty.x");
                expect(obj).not.toHaveProperty("a[0].item", {key: 2});
                expect([["✓"]]).toHaveProperty("[0][0]", "✓");
                expect("abc").toHaveProperty("length", 3);
            });
            test("text", () => {
                expect("abc.xyz").toMatch("c.");
                expect("abc.xyz").not.toMatch("a.");
                expect("abc.xyz").toMatch(/\w+\.xyz$/);
                const pattern = /a/g;
                pattern.lastIndex = 42;
                expect("aaa").toMatch(pattern);
                expect(pattern.lastIndex).toBe(0);
            });
        """)
        for mode in ("--blood", "--hybrid"):
            self.report(mode, 3)

    def test_message_and_negative_assertions_report_failures(self):
        self.entry.write_text("""
            import {test, expect} from "vitest";
            test("missing", () => expect({}, "readable context").toHaveProperty("x", undefined));
            test("wrong value", () => expect({x: 1}).toHaveProperty("x", 2));
            test("exists", () => expect({x: undefined}).not.toHaveProperty("x"));
            test("wrong pattern", () => expect("path", "filename").toMatch(/missing/));
            test("bad pattern type", () => expect(42).not.toMatch("4"));
            test("bad path", () => expect({}).not.toHaveProperty([]));
            test("final", () => expect(1, "preserved").toBe(1));
        """)
        for mode in ("--blood", "--hybrid"):
            report = self.report(mode, 1, 6)
            self.assertEqual(len(report["errors"]), 6)
            self.assertIn("readable context", report["errors"][0])
            self.assertIn("wrong value", report["errors"][1])
            self.assertIn("filename", report["errors"][3])
