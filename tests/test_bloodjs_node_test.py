"""node:test contexts and assertion plans on the two explicit BloodJS paths."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODTEST = Path(os.environ.get("BLOODTEST_BIN") or ROOT / "bloodtest")
BLOODJS = Path(os.environ.get("BLOODJS_BIN") or ROOT / "bloodjs")
NODE = shutil.which("node")


class NodeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "node.test.mjs"

    def run_command(self, command, status):
        proc = subprocess.run(
            [*command, self.file.name], cwd=self.root, timeout=15, text=True,
            env={"PATH": "", "HOME": str(self.root)}, capture_output=True,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def check_cases(self, rows, error="", reference_order=None):
        counts = tuple(sum(state == s for _, state in rows) for s in ("passed", "failed", "skipped"))
        status = int(bool(counts[1]))
        if NODE:
            tap = self.run_command([NODE, "--test", "--test-reporter=tap"], status)
            totals = {k: int(v) for k, v in re.findall(
                r"^# (pass|fail|skipped|todo|cancelled) (\d+)$", tap, re.M
            )}
            self.assertEqual(totals["cancelled"], 0, tap)
            self.assertEqual((totals["pass"], totals["fail"], totals["skipped"] + totals["todo"]), counts, tap)
            leaves = [(name, "skipped" if directive else "failed" if failed else "passed")
                      for failed, name, directive in re.findall(
                          r"^ *(not )?ok \d+ - (.+?)(?: # (SKIP|TODO).*)?$", tap, re.M
                      ) if name != "shop"]
            # TAP reports each parent after its children. The native JSON uses registration order.
            expected = rows if reference_order is None else [rows[i] for i in reference_order]
            self.assertEqual(leaves, [(names[-1], state) for names, state in expected], tap)
        for command in ([BLOODTEST, "--blood", "--json", "--test-ids"],
                        [BLOODJS, "--test", "--vitest-cases"]):
            with self.subTest(binary=command[0]):
                output = json.loads(self.run_command(command, status))
                summary = output.get("summary", output)
                cases = output["reports"][0]["tests"] if "reports" in output else output["tests"]
                self.assertEqual((summary["engine"], summary["files"]), ("bloodjs", 1))
                self.assertEqual(tuple(summary[k] for k in ("passed", "failed", "skipped")), counts, output)
                self.assertEqual([(t["titles"], t["status"]) for t in cases], rows, output)
                self.assertEqual(len(summary["errors"]), counts[1], output)
                if error:
                    self.assertIn(error, "\n".join(summary["errors"]), output)

    def test_context_hooks_and_repair(self):
        self.file.write_text("""
            import test, { describe, it, beforeEach, afterEach } from "node:test";
            import assert from "node:assert/strict";
            import { total } from "./cart.mjs";
            let count = 0;
            describe("shop", () => {
                beforeEach(function(t) { assert.equal(t, this); count++; });
                afterEach(t => assert.ok(t.name));
                it("cart", function(t) {
                    t.plan(4);
                    t.assert.strictEqual(t, this);
                    t.assert.strictEqual(t.name, "cart");
                    t.assert.strictEqual(t.fullName, "shop > cart");
                    t.assert.strictEqual(total([2,4]), 6);
                });
                test("empty", {plan: 1}, t => t.assert.strictEqual(total([]), 0));
                test("ignored", {skip: "no DB"}, () => assert.fail("ran skipped body"));
                test("dynamic", t => { t.skip("off"); count += 4; });
                test.todo("pending", () => { count += 3; assert.fail("pending"); });
                test("hooks", () => assert.equal(count, 12));
            });
        """)
        original = self.file.read_bytes()
        for op in ("+", "-", "+"):
            with self.subTest(operator=op):
                (self.root / "cart.mjs").write_text(
                    f"export const total = a => a.reduce((x, y) => x {op} y, 0);"
                )
                self.check_cases([
                    (["shop", "cart"], "failed" if op == "-" else "passed"),
                    (["shop", "empty"], "passed"),
                    (["shop", "ignored"], "skipped"),
                    (["shop", "dynamic"], "skipped"),
                    (["shop", "pending"], "skipped"),
                    (["shop", "hooks"], "passed"),
                ], "AssertionError" if op == "-" else "")
                self.assertEqual(self.file.read_bytes(), original)

    def test_plans_are_local_and_only_count_context_assertions(self):
        self.file = self.root / "plans.test.cjs"
        self.file.write_text("""
            const test = require("node:test");
            const assert = require("node:assert/strict");
            test("early", t => { t.assert.ok(true); t.plan(1); });
            test("short", {plan: 1}, () => assert.ok(true));
            test("long", t => { t.plan(0); t.assert.ok(true); });
            test("twice", t => { t.plan(1); t.plan(0); });
            test("later", async t => {
                t.plan(2);
                t.assert.deepEqual({n:1}, {n:"1"});
                await t.assert.rejects(Promise.reject(Error("expected")), /expected/);
            });
            test.skip("ignored", () => assert.fail());
            test("todo", t => { t.todo(); t.assert.fail(); });
            test("unrelated", t => t.assert.ok(true));
        """)
        self.check_cases([([name], "failed") for name in ("early", "short", "long", "twice")] + [
            (["later"], "passed"), (["ignored"], "skipped"),
            (["todo"], "skipped"), (["unrelated"], "passed"),
        ], "plan expected 1 assertions but received 0")

    def test_awaited_children_fail_the_parent_and_allow_remaining_tests(self):
        self.file.write_text("""
            import test, {beforeEach, afterEach} from "node:test";
            import assert from "node:assert/strict";
            import {total} from "./cart.mjs";
            const seen = [];
            beforeEach(t => seen.push("+" + t.name));
            afterEach(t => seen.push("-" + t.name));
            test("checkout", async t => {
                t.plan(4);
                await t.test("price", child => {
                    child.plan(2);
                    child.assert.strictEqual(child.fullName, "checkout > price");
                    child.assert.strictEqual(total([2,4]), 6);
                });
                await t.test("ignored", {skip:true}, () => assert.fail());
                await t.test("future", child => { child.todo(); throw Error("later"); });
                await t.test("empty", child => child.assert.strictEqual(total([]), 0));
            });
            test("unrelated", t => t.assert.deepStrictEqual(seen, [
                "+checkout", "+price", "-price", "+future", "-future", "+empty", "-empty",
                "-checkout", "+unrelated",
            ]));
        """)
        original = self.file.read_bytes()
        for op in ("+", "-", "+"):
            (self.root / "cart.mjs").write_text(
                f"export const total = a => a.reduce((x, y) => x {op} y, 0);"
            )
            state = "failed" if op == "-" else "passed"
            self.check_cases([
                (["checkout"], state), (["checkout", "price"], state),
                (["checkout", "ignored"], "skipped"), (["checkout", "future"], "skipped"),
                (["checkout", "empty"], "passed"), (["unrelated"], "passed"),
            ], "1 subtest failed" if op == "-" else "", [1, 2, 3, 4, 0, 5])
            self.assertEqual(self.file.read_bytes(), original)

    def test_all_pending_and_filtered_runs(self):
        self.file.write_text("""
            import test, {describe, it} from "node:test";
            import assert from "node:assert/strict";
            test.skip("ignored", () => assert.fail());
            test.todo("future", () => assert.fail());
            test("dynamic", t => t.skip());
            describe.todo("shop", function(s) {
                assert.strictEqual(this, s);
                assert.strictEqual(s.fullName, "shop");
                it("later", () => assert.fail("not ready"));
            });
        """)
        self.check_cases([
            (["ignored"], "skipped"), (["future"], "skipped"),
            (["dynamic"], "skipped"), (["shop", "later"], "skipped"),
        ])
        for name in ("absent", "ignored"):
            output = json.loads(self.run_command([BLOODTEST, "--blood", "--json", "-t", name], 1))
            self.assertIn("No runnable tests matched", output["errors"])

    def test_callback_and_plan_wait_lifetimes(self):
        self.file.write_text("""
            import test from "node:test";
            test("callback", (t, done) => {
                t.plan(1)
                setTimeout(() => { t.assert.ok(true); done() }, 2)
            })
            test("deadline", async t => {
                t.plan(2, {wait: 500})
                setTimeout(() => t.assert.ok(true), 2)
                setTimeout(() => t.assert.ok(true), 4)
            })
            test("indefinite", t => {
                t.plan(1, {wait: true})
                setTimeout(() => t.assert.ok(true), 2)
            })
            test("reference", t => {
                const timer = setTimeout(() => t.assert.fail(), 30000)
                t.assert.ok(timer.hasRef())
                t.assert.strictEqual(timer.unref(), timer)
                t.assert.ok(!timer.hasRef())
                timer.ref()
                clearTimeout(timer)
            })
            test("no wait", t => {
                t.plan(1, {wait: false})
                setTimeout(() => t.assert.ok(true), 30000).unref()
            })
        """)
        self.check_cases([(["callback"], "passed"), (["deadline"], "passed"),
                          (["indefinite"], "passed"), (["reference"], "passed"),
                          (["no wait"], "failed")], "plan expected 1 assertions but received 0")

    def test_callback_errors_cannot_pass(self):
        self.file.write_text("""
            import test from "node:test";
            test("bad", (t, done) => setTimeout(() => done(Error("broken")), 2))
            test("control", (t, done) => done())
        """)
        self.check_cases([(["bad"], "failed"), (["control"], "passed")], "broken")

    def test_unsupported_features_are_not_disguised_as_skips(self):
        for body, message in [
            ('test.todo("unavailable", t => t.assert.snapshot({}))', "unsupported"),
            ('test("bad", t => { t.test("detached", () => {}); })', "direct await"),
            ('test("bad", {concurrency:true}, () => {})', "concurrency"),
            ('test("bad", (t, done) => {})', "done() was not called"),
            ('test("bad", (t, done) => {done(); done()})', "callback invoked multiple times"),
            ('test("bad", async (t, done) => done())', "passed a callback but also returned a Promise"),
            ('test("bad", t => t.plan(1, {wait:true}))', "plan expected 1 assertions but received 0"),
            ('test("bad", t => t.plan(1, {wait:"slow"}))', "plan wait"),
            ('test("bad", t => t.plan(1, {wait:0}))', "plan timed out after 0ms"),
        ]:
            with self.subTest(body=body):
                self.file.write_text('import test from "node:test"; ' + body)
                for command in ([BLOODTEST, "--blood", "--json"], [BLOODJS, "--test", "--json"]):
                    summary = json.loads(self.run_command(command, 1))
                    self.assertEqual([summary[k] for k in ("engine", "passed", "failed", "skipped")],
                                     ["bloodjs", 0, 1, 0], summary)
                    self.assertIn(message, summary["errors"][0], summary)


if __name__ == "__main__":
    unittest.main()
