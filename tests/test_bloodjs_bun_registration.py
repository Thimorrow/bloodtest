"""Bun registrations and attempt lifecycle in the interpreter and standalone CLI."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HEADER = """import {test as check, it, describe, expect, beforeAll, afterAll, beforeEach,
    afterEach, onTestFinished as finish, setDefaultTimeout, jest} from "bun:test";
"""


class BloodBunRegistration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "example.test.ts"
        self.env = {**os.environ, "PATH": "", "HOME": str(self.root),
                    "XDG_CACHE_HOME": str(self.root / ".cache"), "BLOODTEST_NO_CACHE": "1"}

    def check(self, code, passed, failed=0, skipped=0, match=None, ids=False):
        self.case.write_text(HEADER + code)
        for binary, mode in (("bloodtest", "--blood"), ("bloodjs", "--test")):
            if (match or ids) and binary == "bloodjs":
                continue
            args = (["-t", match] if match else []) + ["--test-ids"] * ids
            proc = subprocess.run(
                [ROOT / binary, mode, "--serial", "--json", *args, self.case], cwd=self.root,
                env=self.env, text=True, capture_output=True, timeout=12, check=False,
            )
            self.assertEqual(proc.returncode, int(failed > 0), proc)
            data = json.loads(proc.stdout)
            self.assertEqual(
                tuple(data[k] for k in ("engine", "files", "passed", "failed", "skipped")),
                ("bloodjs", 1, passed, failed, skipped), data,
            )
            self.assertEqual(len(data["errors"]), failed, data)
        return data

    def test_deferred_suites_table_arguments_and_filter(self):
        code = """
            let registered = false;
            describe.each(["red", "green"])("%s", color => {
                expect(registered).toBe(true);
                beforeAll(done => done());
                beforeEach(done => done());
                afterEach(done => done());
                afterAll(done => done());
                it.each([[1, 2], [2, 4]])("row %# / %i -> %d", (n, expected, done) => {
                    expect.assertions(1);
                    expect(n * 2).toBe(expected);
                    console.log(color, n);
                    done();
                });
            });
            registered = true;
            check.each([{user: {id: 42}}])("user $user.id", ({user}, cb) => {
                expect(user.id).toBe(42);
                cb();
            });
            check("each returns a registrar", () => expect(it.each([])).toBeTypeOf("function"));
        """
        self.assertEqual([x.split(" > ")[-1] for x in self.check(code, 6)["logs"]],
                         ["red 1", "red 2", "green 1", "green 2"])
        self.assertEqual(self.check(code, 1, skipped=5, match="green > row 1 / 2 -> 4")["logs"],
                         [f"{self.case} > green 2"])
        self.check(code, 1, skipped=5, match="user 42")

    def test_table_titles_follow_the_target_version(self):
        # Compared with the JUnit reports of Bun 1.4.5 and 1.5.0.
        code = 'for (const s of ["%s", "%i", "%d", "%f", "%j", "%o"]) it.each([[false], [undefined], [1.5], ["x"], [{a: 1}]])(s, () => {});'
        expected = {
            "bun@1.4.5": ["%s", "%s", "%s", "x", "%s", "%i", "%i", "%i", "%i", "%i", "%d", "%d", "1.5", "%d", "%d",
                          "%f", "%f", "1.5", "%f", "%f", "false", "", "1.5", '"x"', '{"a":1}', "false", "", "1.5", '"x"', '{"a":1}'],
            "bun@1.5.0": ["false", "undefined", "1.5", "x", "{ a: 1 }", "NaN", "NaN", "1", "NaN", "NaN", "0", "NaN", "1.5", "NaN", "NaN",
                          "NaN", "NaN", "1.5", "NaN", "NaN", "false", "undefined", "1.5", '"x"', '{"a":1}', "false", "undefined", "1.5", '"x"', "{ a: 1 }"],
        }
        for manager, titles in expected.items():
            with self.subTest(manager=manager):
                (self.root / "package.json").write_text(json.dumps({"packageManager": manager}))
                self.assertEqual([t["titles"][-1] for t in self.check(code, 30, ids=True)["tests"]], titles)

    def test_retry_repeats_cleanup_ownership_order_and_assertion_plans(self):
        self.check("""
            let attempts = 0;
            let order = [];
            jest.setTimeout(300);
            setDefaultTimeout(200);
            describe("isolated", () => {
                beforeEach(() => order.push("before"));
                afterEach(() => order.push("after"));
                check("retry", () => {
                    attempts++;
                    const local = { attempt: attempts };
                    afterAll(() => order.push("inner" + local.attempt));
                    afterEach(() => order.push("next" + local.attempt));
                    finish(() => order.push("finish" + local.attempt));
                    finish(() => order.push("end"));
                    expect.assertions(1);
                    expect(attempts).toBe(2);
                }, {retry: 2, timeout: 100});
            });
            check("order", () => {
                expect(order).toEqual(["before", "inner1", "next1", "after", "finish1", "end",
                                       "before", "inner2", "next2", "after", "finish2", "end"]);
                expect(attempts).toBe(2);
            });
            let repeats = 0;
            check("repeat", () => { repeats++; finish(() => { repeats++; }); }, {repeats: 2});
            check("count", () => expect(repeats).toBe(6));
            expect(() => check("bad", () => {}, {retry: 1, repeats: 1})).toThrow(/Cannot set both retry and repeats/);
        """, 4)

    def test_expected_failure_cannot_mask_an_engine_problem_or_failed_cleanup(self):
        result = self.check("""
            check.failing("intentional", done => done(new Error("expected")));
            check.failingIf(true)("throw", () => { throw "expected"; });
            check.failing("unexpected pass", done => done());
            check.failing("unsupported", () => { missingOperation(); });
            check.failing("pending", done => {});
            check("error", done => done(new Error("failed on purpose")));
            check("throw after done", done => { done(); throw new Error("after done"); });
            check.failing("cleanup", () => {
                finish(() => { throw new Error("failed cleanup"); });
                throw new Error("expected");
            });
            check("no assertions", () => { expect.hasAssertions(); });
            check("plan", () => { expect.assertions(2); expect(1).toBe(1); });
            check("control", () => expect(1).toBe(1));
        """, 3, 8)
        text = "\n".join(result["errors"])
        for message in ("marked as failing passed", "missingOperation", "done()", "failed on purpose",
                        "after done", "failed cleanup", "at least one assertion", "Expected 2 assertions"):
            self.assertIn(message, text)

    def test_hook_failure_runs_teardowns_but_does_not_run_body(self):
        result = self.check("""
            describe("suite", () => {
                beforeEach(() => { throw new Error("blocked"); });
                afterEach(() => console.log("after"));
                check("case", () => console.log("must not run"));
            });
            check("sibling", () => console.log("ok"));
        """, 1, 1)
        self.assertIn("case (beforeEach)", result["errors"][0])
        self.assertEqual(result["logs"], [f"{self.case} > after", f"{self.case} > ok"])

    def test_conditions_focused_suites_and_skip_counts(self):
        self.check("""
            it("sibling", () => { throw "unfocused"; });
            describe.only("focus", () => {
                it.if(true)("yes", () => expect(true).toBeTrue());
                it.if(false)("no", () => { throw "disabled"; });
                it.skipIf(true)("skipped", () => { throw "disabled"; });
                it.todo("todo");
                it.serial("serial", () => expect(1).toBe(1));
                it.failingIf(false)("normal", () => expect(false).toBeFalse());
            });
        """, 3, skipped=3)

    def test_stale_done_cannot_complete_a_sibling_and_retry_cannot_hide_unsupported(self):
        result = self.check("""
            let stale;
            it("save", done => { stale = done; done(); });
            it("wrong", done => { stale(); done(); });
            let n = 0;
            it("error", () => { n++; if (n === 1) missingFeature(); }, {retry: 5});
            it("check attempts", () => expect(n).toBe(1));
        """, 2, 2)
        self.assertIn("Inactive Bun done callback", result["errors"][0])
        self.assertIn("missingFeature", result["errors"][1])

    def test_unsupported_options_and_late_hooks_fail_explicitly(self):
        for source in ('it("bad", () => {}, {unknown: true})', 'finish(() => {})',
                       'it.concurrent("concurrent", () => {})', 'it.each("bad")("bad", () => {})',
                       'it("bad", () => {}, -2)'):
            with self.subTest(source=source):
                self.check(source, 0, 1)
