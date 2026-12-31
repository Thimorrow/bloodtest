"""Individual JavaScriptCore results across all native test adapters."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
IDS = ["--native", "--json", "--test-ids"]


class NativeIds(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.write_text(source)
        return path

    def cli(self, *args):
        return subprocess.run([ROOT / "bloodtest", *args], cwd=self.root,
                              capture_output=True, text=True, timeout=20)

    def run_ids(self, status, *args, flags=IDS):
        proc = self.cli(*flags, *args)
        self.assertEqual(proc.returncode, status, proc)
        result = json.loads(proc.stdout)
        for test in result["tests"]:
            self.assertIn(test["status"], ("passed", "failed", "skipped"))
        return result

    def cases(self, result, path=None):
        return [(t["titles"], t["status"]) for t in result["tests"]
                if path is None or t["file"] == str(path)]

    def assert_totals(self, result):
        for status in ("passed", "failed", "skipped"):
            self.assertEqual(sum(t["status"] == status for t in result["tests"]), result[status], result)

    def test_tagged_rows_and_runtime_skips(self):
        self.write("table.test.js", """
            import {test, expect} from "vitest"
            test.each`
                n | omit
                ${1} | ${false}
                ${2} | ${true}
            `("row $n", ({n, omit}) => expect(n).toBe(omit ? 2 : 1))
            test("later", ({skip}) => skip())
            test("later", () => { throw Error("failed") })
        """)
        result = self.run_ids(1)
        self.assert_totals(result)
        self.assertEqual(self.cases(result), [
            (["row 1"], "passed"), (["row 2"], "passed"),
            (["later"], "skipped"), (["later"], "failed"),
        ])

    def test_incomplete_tagged_table(self):
        self.write("bad.test.js", """
            import {test} from "vitest"
            test("control", () => {})
            test.each`a | b
              ${1} | ${2}
              ${3}
            `("row $a", () => {})
        """)
        self.assertIn("Invalid Vitest each table", self.run_ids(1)["errors"][0])

    def test_titles_repeats_failure_and_repair(self):
        body = """
            test.skip("single", () => {});
            describe("outer > part", () => {
                test("same", () => expect(1).toBe(1));
                test("same", () => expect(2).toBe(EXPECTED));
                describe.skip("group", () => { it("nested", () => { throw Error("no") }) });
                test.todo("later");
                test.each([1, 1])("n=%i", n => expect(n).toBe(1));
            });
            test('quote " \\\\ \\n é :12: > ', () => {});
        """
        for package in ("vitest", "@jest/globals"):
            source = 'import {test, it, describe, expect} from "%s";' % package + body
            left = self.write("left.test.ts", source.replace("EXPECTED", "2"))
            right = self.root / "right.test.ts"
            for status, value in ((0, "2"), (1, "3"), (0, "2")):
                right.write_text(source.replace("EXPECTED", value))
                for flags in ([], ["--serial"]):
                    with self.subTest(package=package, value=value, flags=flags):
                        result = self.run_ids(status, *flags, left, right)
                        self.assertEqual([t["file"] for t in result["tests"]], [str(left)] * 8 + [str(right)] * 8)
                        for path in (left, right):
                            bad = "failed" if status and path == right else "passed"
                            self.assertEqual(self.cases(result, path), [
                                (["single"], "skipped"),
                                (["outer > part", "same"], "passed"),
                                (["outer > part", "same"], bad),
                                (["outer > part", "group", "nested"], "skipped"),
                                (["outer > part", "later"], "skipped"),
                                (["outer > part", "n=1"], "passed"),
                                (["outer > part", "n=1"], "passed"),
                                (['quote " \\ \n é :12: > '], "passed"),
                            ])
                        self.assert_totals(result)

    def test_title_with_own_source_location(self):
        path = self.root / "where.test.ts"
        title = "%s:9: works" % path
        self.write(path.name, 'import {test} from "vitest"; test(%s, () => {});' % json.dumps(title))
        self.assertEqual(self.cases(self.run_ids(0, path)), [([title], "passed")])

    def test_hook_failures_focus_and_filter(self):
        path = self.write("hooks.test.ts", """
            import {test, describe, beforeAll, afterEach} from "vitest";
            describe("blocked", () => {
                beforeAll(() => { throw Error("setup") });
                test("a", () => {});
                describe("deep", () => { test("b", () => {}) });
                test.skip("c", () => {});
            });
            describe("after", () => {
                afterEach(() => { throw Error("teardown") });
                test("d", () => {});
            });
            test("e", async () => { await null });
        """)
        result = self.run_ids(1, path)
        self.assertEqual(self.cases(result), [
            (["blocked", "a"], "failed"), (["blocked", "deep", "b"], "failed"),
            (["blocked", "c"], "skipped"), (["after", "d"], "failed"), (["e"], "passed")])
        self.assert_totals(result)
        result = self.run_ids(0, "-t", "e", self.write("filter.test.ts", """
            import {test} from "vitest";
            test("yes", () => {}); test("no", () => { throw Error("filtered") });
        """))
        self.assertEqual(self.cases(result), [(["yes"], "passed"), (["no"], "skipped")])
        for package in ("vitest", "@jest/globals"):
            result = self.run_ids(0, self.write("only.test.ts", """
                import {test} from "%s";
                test("first", () => { throw Error("unfocused") }); test.only("second", () => {});
            """ % package))
            self.assertEqual(self.cases(result), [(["first"], "skipped"), (["second"], "passed")])
            self.assert_totals(result)

    def test_configured_frameworks(self):
        source = 'test("global", () => expect(1).toBe(1)); test("bad", () => expect(1).toBe(2));'
        path = self.write("case.test.js", source)
        self.write("package.json", '{"jest": {}}')
        expected = [(["global"], "passed"), (["bad"], "failed")]
        flags = ["--json", "--test-ids"]
        self.assertEqual(self.cases(self.run_ids(1, "--framework", "jest", flags=flags), path), expected)
        self.write("vitest.config.mjs", "export default {test: {globals: true}};")
        self.assertEqual(self.cases(self.run_ids(1, "--config", "vitest.config.mjs", flags=flags), path), expected)

    def test_forbidden_focus(self):
        self.write("focus.test.js", """
            import {test} from "vitest";
            test("plain", () => {}); test.only("focused", () => {});
        """)
        self.write("vitest.config.mjs", "export default {test: {allowOnly: false}};")
        result = self.run_ids(1, "--config", "vitest.config.mjs", flags=["--json", "--test-ids"])
        self.assertEqual(self.cases(result), [(["plain"], "skipped"), (["focused"], "failed")])
        self.assert_totals(result)

    def test_files_have_fresh_globals(self):
        source = """
            import {test, expect} from "vitest";
            globalThis.count = (globalThis.count ?? 0) + 1;
            test("fresh", () => expect(globalThis.count).toBe(1));
        """
        paths = [self.write(name, source) for name in ("a.test.js", "b.test.js", "c.test.js")]
        result = self.run_ids(0, "--serial", *paths)
        self.assertEqual([(t["file"], t["status"]) for t in result["tests"]], [(str(p), "passed") for p in paths])

    def test_load_failures_have_no_partial_results(self):
        good = self.write("good.test.js", 'import {test} from "vitest"; test("ok", () => {});')
        for source in ('import {test} from "vitest"; test("lost", () => {}); throw Error("load");',
                       'import {test} from "vitest"; import "./missing.js"; test("lost", () => {});',
                       'import {test} from "vitest"; test("hangs", () => new Promise(() => {}));'):
            bad = self.write("bad.test.js", source)
            result = self.run_ids(1, bad, good)
            self.assertEqual(self.cases(result, bad), [])
            self.assertEqual(self.cases(result, good), [(["ok"], "passed")])
            self.assertTrue(any(str(bad) in e for e in result["errors"]), result)
        self.assertEqual(self.run_ids(1, self.root / "absent.test.js")["tests"], [])

    def test_invalid_describe_callback_still_fails(self):
        path = self.write("arity.test.js", """
            import {test, describe} from "vitest";
            describe("x", function* () { test("y", () => {}) });
        """)
        self.assertEqual(self.cli("--native", "--json", path).returncode, 1)
        self.assertEqual(self.run_ids(1, path)["tests"], [])

    def test_all_native_adapters(self):
        cases = [
            ("bun:test", [], """
                import {test, describe, expect} from "bun:test";
                describe("math", () => {
                    test("pass", () => expect(1).toBe(1));
                    test("fail", () => expect(1).toBe(2));
                    test.skip("skip", () => {});
                });
            """, [(["math", "pass"], "passed"), (["math", "fail"], "failed"), (["math", "skip"], "skipped")]),
            ("bun-globals", ["--framework", "bun"], """
                test("g1", () => expect(2).toBe(2));
                test.todo("g2");
            """, [(["g1"], "passed"), (["g2"], "skipped")]),
            ("node:test", [], """
                import {test, describe} from "node:test";
                import assert from "node:assert/strict";
                describe("suite", () => {
                    test("ok", async (t) => {
                        await t.test("sub", () => assert.equal(1, 1));
                    });
                    test("bad", () => assert.equal(1, 2));
                    test.skip("skipped", () => {});
                });
            """, [
                (["suite", "ok"], "passed"),
                (["suite", "ok", "sub"], "passed"),
                (["suite", "bad"], "failed"),
                (["suite", "skipped"], "skipped"),
            ]),
            ("mocha", [], """
                import {describe, it} from "mocha";
                describe("outer", () => {
                    it("passes", () => {});
                    it("fails", () => { throw Error("nope") });
                    it.skip("skipped", () => {});
                    it("runtime skip", function () { this.skip(); });
                });
            """, [
                (["outer", "passes"], "passed"),
                (["outer", "fails"], "failed"),
                (["outer", "skipped"], "skipped"),
                (["outer", "runtime skip"], "skipped"),
            ]),
            ("mocha-globals", ["--framework", "mocha"], """
                describe("g", () => { it("ok", () => {}); it("pending"); });
            """, [(["g", "ok"], "passed"), (["g", "pending"], "skipped")]),
            ("ava", [], """
                import test from "ava";
                test("first", async t => {
                    await new Promise(r => setTimeout(r, 10));
                    t.pass();
                });
                test.serial("second", t => t.is(1, 2));
                test.skip("third", t => t.pass());
                test.todo("fourth");
            """, [
                (["first"], "passed"),
                (["second"], "failed"),
                (["third"], "skipped"),
                (["fourth"], "skipped"),
            ]),
            ("deno", ["--framework", "deno"], """
                Deno.test("steps", async (t) => {
                    await t.step("s1", () => {});
                    await t.step({ name: "s2", ignore: true, fn: () => {} });
                });
                Deno.test("broken", () => { throw Error("boom") });
                Deno.test({ name: "ignored", ignore: true, fn: () => {} });
            """, [
                (["steps", "s1"], "passed"),
                (["steps", "s2"], "skipped"),
                (["steps"], "passed"),
                (["broken"], "failed"),
                (["ignored"], "skipped"),
            ]),
            ("@rstest/core", [], """
                import {describe, test, expect} from "@rstest/core";
                describe("rs", () => {
                    test("ok", () => expect(3).toBe(3));
                    test("bad", () => expect(3).toBe(4));
                    test.skip("skip", () => {});
                });
            """, [
                (["rs", "ok"], "passed"),
                (["rs", "bad"], "failed"),
                (["rs", "skip"], "skipped"),
            ]),
            ("rstest-globals", ["--framework", "rstest"], """
                test("ok", () => expect(1).toBe(1));
                test.todo("later");
            """, [(["ok"], "passed"), (["later"], "skipped")]),
        ]
        for name, extra_flags, source, expected in cases:
            with self.subTest(name):
                path = self.write("adapter.test.js", source)
                want_status = 1 if any(s == "failed" for _, s in expected) else 0
                flags = ["--json", "--test-ids", *extra_flags] if extra_flags else IDS
                result = self.run_ids(want_status, path, flags=flags)
                self.assertEqual(self.cases(result, path), expected, result)
                self.assert_totals(result)

    def test_rstest_config_ids(self):
        path = self.write("cfg.test.js", """
            test("cfg pass", () => expect(1).toBe(1));
            test("cfg fail", () => expect(1).toBe(2));
        """)
        self.write("rstest.config.mjs", "export default { globals: true };")
        result = self.run_ids(1, "--rstest-config", "rstest.config.mjs", flags=["--json", "--test-ids"])
        self.assertEqual(self.cases(result, path), [(["cfg pass"], "passed"), (["cfg fail"], "failed")])
        self.assert_totals(result)

    def test_mocha_late_duplicate_done_reports_failed(self):
        path = self.write("late.test.js", """
            import {it} from "mocha";
            it("late", (done) => {
                done();
                setTimeout(done, 2);
            });
        """)
        result = self.run_ids(1, path)
        self.assertEqual(self.cases(result, path), [(["late"], "failed")])

    def test_deno_concurrent_steps_keep_registration_order(self):
        path = self.write("concurrent.test.js", """
            Deno.test({ name: "parent", sanitizeOps: false, sanitizeResources: false }, async (t) => {
                const first = t.step({
                    name: "dup",
                    sanitizeOps: false,
                    sanitizeResources: false,
                    fn: async () => { await new Promise((r) => setTimeout(r, 25)); },
                });
                const second = t.step({
                    name: "dup",
                    sanitizeOps: false,
                    sanitizeResources: false,
                    fn: () => { throw Error("fast fail"); },
                });
                await Promise.all([first, second]);
            });
        """)
        result = self.run_ids(1, path, flags=["--json", "--test-ids", "--framework", "deno"])
        self.assertEqual(self.cases(result, path), [
            (["parent", "dup"], "passed"),
            (["parent", "dup"], "failed"),
            (["parent"], "failed"),
        ])
        self.assert_totals(result)

    def test_unsupported_modes_never_run_tests(self):
        path = self.write("marker.test.js", """
            import {test} from "vitest"; import {writeFileSync} from "node:fs";
            test("x", () => writeFileSync("ran", ""));
        """)
        for args in (["--test-ids"], ["--test-ids", "--json"], ["--test-ids", "--native"],
                     *([*IDS, flag] for flag in ("--watch", "--stdin", "--hot", "--no-isolate")),
                     ["--test-ids", "--json", "--project"]):
            with self.subTest(args):
                proc = self.cli(*args, path)
                self.assertEqual((proc.returncode, proc.stdout), (2, ""), proc)
                self.assertIn("--test-ids", proc.stderr)
        self.assertFalse((self.root / "ran").exists())

    # On a busy machine, only the second run might read the bundle cache.
    @patch.dict(os.environ, BLOODTEST_NO_CACHE="1")
    def test_default_report_is_unchanged(self):
        path = self.write("plain.test.js", 'import {test} from "vitest"; test("x", () => {});')
        proc = self.cli("--native", "--json", path)
        self.assertEqual(proc.returncode, 0, proc)
        plain = json.loads(proc.stdout)
        result = self.run_ids(0, path)
        self.assertNotIn("tests", plain)
        self.assertEqual(set(result) - set(plain), {"tests"})
        self.assertEqual({k: v for k, v in plain.items() if k != "elapsed_us"},
                         {k: v for k, v in result.items() if k not in ("elapsed_us", "tests")})


if __name__ == "__main__":
    unittest.main()
