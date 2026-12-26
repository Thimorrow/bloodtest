"""Contract checks for the native node:test scheduler against node --test."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
NODE = shutil.which("node")
IMPORTS = """
import test, { describe, it, before, after, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
"""


def command(root, args, stdin=None):
    with TemporaryDirectory() as home:
        env = {"HOME": home, "XDG_CACHE_HOME": home, "PATH": "", "NO_COLOR": "1"}
        return subprocess.run(args, cwd=root, env=env, text=True, capture_output=True,
                              input=stdin, check=False, timeout=20)


class NodeContract(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "example.test.mjs"

    def native(self, *args, stdin=None, failed=0):
        proc = command(self.root, [BIN, "--native", "--serial", "--json", *args], stdin)
        self.assertEqual(proc.returncode, int(bool(failed)), proc)
        reports = list(map(json.loads, proc.stdout.splitlines()))
        self.assertTrue(reports, proc)
        for report in reports:
            self.assertEqual(report["engine"], "blood", report)
            self.assertEqual(report["failed"], failed, report)
            self.assertEqual(bool(report["errors"]), bool(failed), report)
        return reports

    def compare(self, source, passed, failed=0, skipped=0):
        if source is not None:
            self.file.write_text(IMPORTS + source)
        expected = (passed, failed, skipped)
        if NODE:
            proc = command(self.root, [NODE, "--test", "--test-reporter=tap", self.file])
            self.assertEqual(proc.returncode, int(bool(failed)), proc)
            counts = {name: int(n) for name, n in re.findall(
                r"^# (pass|fail|skipped|todo|cancelled) (\d+)$", proc.stdout, re.MULTILINE
            )}
            self.assertEqual(counts["cancelled"], 0, proc)
            self.assertEqual((counts["pass"], counts["fail"], counts["skipped"] + counts["todo"]),
                             expected, proc)
        [report] = self.native(self.file, failed=failed)
        self.assertEqual(tuple(report[k] for k in ("passed", "failed", "skipped")), expected, report)
        return report


class NodeContext(NodeContract):
    def test_subtest_names_hooks_and_context(self):
        self.compare("""
          const log = [];
          const mark = label => function(t) {
            assert.equal(t, this);
            log.push(label + " " + t.name);
          };
          beforeEach(mark('root before')); afterEach(mark('root after'));
          describe("shop", function(s) {
            assert.equal(this, s);
            assert.equal(s.name, 'shop');
            assert.equal(s.fullName, 'shop');
            before(mark('suite start')); after(mark('suite end'));
            beforeEach(mark('suite before')); afterEach(mark('suite after'));
            it("basket", async function(t) {
              assert.equal(this, t);
              assert.equal(t.fullName, "shop > basket");
              assert.equal(t.signal.aborted, false);
              assert.equal(Reflect.set(t, "name", "changed"), false);
              assert.ok('after' in t);
              t.plan(3);
              t.before(mark('setup'));
              t.beforeEach(mark('inner before')); t.afterEach(mark('inner after'));
              t.after(function(t) {
                assert.equal(this, t);
                assert.equal(t.passed, true);
                assert.equal(t.error, null);
                log.push("cleanup");
              });
              const result = await t.test("item", function(child) {
                child.plan(2);
                child.assert.strictEqual(child, this);
                child.assert.strictEqual(child.fullName, "shop > basket > item");
                log.push('body');
                child.after(mark('child done'));
              });
              t.assert.strictEqual(result, undefined);
              t.assert.deepEqual({ n: 1 }, { n: "1" });
            });
          });
          after(() => assert.deepStrictEqual(log, [
            "suite start shop", "root before basket", "suite before basket", "setup basket",
            "root before item", "suite before item", "inner before item", "body",
            "inner after item", "suite after item", "root after item", "child done item",
            "suite after basket", "root after basket", "cleanup", "suite end shop"
          ]));
        """, 2)

    def test_assertion_plan_wait_and_callbacks(self):
        self.compare("""
          test.assert.register("positive", function(value) {
            this.assert.ok(value > 0);
          });
          before((t, done) => done(), { timeout: 500 });
          describe("async suite", async s => {
            await Promise.resolve();
            it("call", { timeout: 500, plan: 2, concurrency: false }, (t, done) => {
              t.assert.positive(4);
              setTimeout(done, 2);
            });
            it("timer", t => {
              t.plan(1, { wait: 500 });
              setTimeout(() => t.assert.ok(true), 2);
            });
          });
          test("poll", async t => {
            let count = 0;
            const result = await t.waitFor(() => {
              if (++count < 2) throw Error("not yet");
              return false;
            }, {interval: 1, timeout: 500});
            t.assert.strictEqual(result, false);
            await t.assert.rejects(t.waitFor(() => { throw Error("absent") },
              {interval: 1, timeout: 5}), e => e.cause.message === "absent");
          });
        """, 3)

    def test_subtest_failure_and_repair_in_dependency(self):
        self.file.write_text(IMPORTS + """
          import { total } from './cart.mjs';
          test("checkout", async t => {
            t.plan(2);
            await t.test("price", child => child.assert.strictEqual(total([2,4]), 6));
            await t.test("empty", child => child.assert.strictEqual(total([]), 0));
          });
          test("unrelated", t => t.assert.ok(true));
        """)
        original = self.file.read_bytes()
        for broken in (False, True, False):
            with self.subTest(broken=broken):
                op = "-" if broken else "+"
                (self.root / "cart.mjs").write_text(
                    "export const total = prices => prices.reduce((a,b) => a " + op + " b, 0);"
                )
                report = self.compare(None, 2 if broken else 4, 2 if broken else 0)
                if broken:
                    self.assertIn("checkout > price: AssertionError", report["errors"][0])
                    self.assertIn("checkout: Error: 1 subtest failed", report["errors"][1])
                self.assertEqual(self.file.read_bytes(), original)

    def test_callbacks_hooks_and_plan_failures(self):
        report = self.compare("""
          test("no call", { plan: 1 }, t => {});
          test("overrun", t => { t.plan(0); t.assert.ok(1); });
          test("duplicate", (t, done) => { done(); done(); });
          test("both", async (t, done) => done());
          test("callback", (t, done) => done(Error("broken callback")));
          test("cleanup", t => t.after(() => { throw Error("broken cleanup") }));
          test("unrelated", t => t.assert.ok(true));
        """, 1, 6)
        for text, error in zip(("expected 1", "expected 0", "multiple times", "Promise",
                                "broken callback", "broken cleanup"), report["errors"]):
            self.assertIn(text, error)

    def test_dynamic_skip_and_todo_do_not_add_passes(self):
        self.compare("""
          test("parent", async t => {
            t.plan(4);
            await t.test("ignored", {skip:true}, () => assert.fail());
            await t.test("dynamic", child => child.skip("off"));
            await t.test("future", child => { child.todo(); throw Error("later") });
            await t.test("runs", child => child.assert.ok(true));
          });
          test.todo("to build", t => t.assert.fail());
        """, 2, 0, 4)

    def test_current_context_and_global_registration(self):
        self.file.write_text(IMPORTS + """
          assert.strictEqual(test.getTestContext(), undefined);
          let previous;
          test("outside", async t => {
            assert.strictEqual(test.getTestContext(), t);
            previous = t;
            await test("registered child", child => {
              child.assert.strictEqual(child.fullName, "outside > registered child");
              child.assert.strictEqual(test.getTestContext(), child);
            });
            assert.strictEqual(test.getTestContext(), t);
            after(mark => mark.assert.strictEqual(mark, t));
          });
          test.only("selected", t => {
            assert.equal(previous.signal.aborted, true);
            assert.equal(previous.passed, true);
            assert.equal(t.signal.aborted, false);
          });
          describe.only("group", s => it("explicit", {only:true}, t => {
            assert.equal(t.fullName, "group > explicit");
            assert.equal(s.name, "group");
          }));
        """)
        [report] = self.native(self.file)
        self.assertEqual((report["passed"], report["skipped"]), (4, 0), report)

    def test_async_suite_exception_and_failed_local_before(self):
        self.file.write_text(IMPORTS + """
          describe("async", async () => { await 0; throw Error("bad suite"); });
        """)
        [report] = self.native(self.file, failed=1)
        self.assertIn("bad suite", report["errors"][0])
        self.file.write_text(IMPORTS + """
          test("setup", async t => {
            t.before(() => { throw Error("bad setup"); });
            await t.test("not run", () => assert.fail("ran after failure"));
          });
          test("clean", t => t.assert.ok(true));
        """)
        [report] = self.native(self.file, failed=2)
        self.assertEqual(report["passed"], 1)
        self.assertIn("bad setup", report["errors"][0])
        self.assertNotIn("ran after failure", str(report["errors"]))

    def test_timeout_and_signal_are_failures(self):
        self.file.write_text(IMPORTS + """
          const controller = new AbortController();
          test("timeout", {timeout: 5}, () => new Promise(() => {}));
          test("signal", {signal: controller.signal}, () => {
            controller.abort(Error("stopped"));
            return new Promise(() => {});
          });
          test("after", t => t.assert.ok(true));
        """)
        [report] = self.native(self.file, failed=2)
        self.assertEqual(report["passed"], 1, report)
        self.assertIn("timeout: Error: test timed out", report["errors"][0])
        self.assertIn("signal: Error: stopped", report["errors"][1])

    def test_sequential_registration_filter_and_shared_state(self):
        source = """
          test("parent", async t => {
            let n = 0;
            const children = [1,2,3].map(i => t.test("part " + i, async child => {
              child.plan(1);
              await Promise.resolve();
              child.assert.strictEqual(++n, i);
            }));
            await Promise.all(children);
            t.diagnostic("ran " + n);
          });
          test("outside", () => {});
        """
        self.compare(source, 5)
        for args in (("--stdin",), ("--stdin", "--hot")):
            reports = self.native(*args, "-t", "parent", self.file, stdin="\n\n")
            self.assertEqual(len(reports), 2)
            for report in reports:
                self.assertEqual((report["passed"], report["skipped"]), (4, 1))
                self.assertEqual([s.partition(" > ")[2] for s in report["logs"]], ["ran 3"])
        (self.root / "next.test.mjs").write_text(IMPORTS + 'test("next", t => t.assert.ok(1));')
        [report] = self.native("--no-isolate")
        self.assertEqual((report["files"], report["passed"], report["skipped"]), (2, 6, 0))

    def test_unsupported_features_stay_fatal(self):
        for body in [
            "try { t.assert.fileSnapshot(1, 'x') } catch {}",
            "assert.throws(() => test.run())",
            "try { t.test('bad', {unknown:true}, () => {}) } catch {}",
        ]:
            with self.subTest(body=body):
                self.file.write_text(IMPORTS + 'test("guard", t => {' + body + '});')
                [report] = self.native(self.file, failed=1)
                self.assertIn("unsupported", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
