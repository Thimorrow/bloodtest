"""Mocha tests in the interpreter and in the embedded JavaScriptCore runner."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class InterpretedMocha(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="interpreted mocha ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "ledger.test.mjs"
        (self.root / "package.json").write_text('{"scripts":{"test":"mocha"}}')

    def report(self, passed=0, failed=0, skipped=0, *, mode="--blood", explicit=False, match=None):
        args = [ROOT / "bloodjs", "--test"] if mode == "standalone" else [ROOT / "bloodtest", mode]
        if explicit:
            args += ["--framework=mocha"]
        if match is not None:
            args += ["-t", match]
        with TemporaryDirectory() as home:
            p = subprocess.run(
                [*args, "--serial", "--json", self.case], cwd=self.root,
                env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                text=True, capture_output=True, timeout=12, check=False,
            )
        self.assertEqual(p.returncode, int(failed > 0), p)
        report = json.loads(p.stdout)
        self.assertEqual(
            [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
            ["blood" if mode == "--native" else "bloodjs", 1, passed, failed, skipped],
            report,
        )
        self.assertEqual(bool(report["errors"]), bool(failed), report)
        return report

    def test_same_test_source_baseline_failure_and_repair(self):
        dependency = self.root / "subtotal.mjs"
        self.case.write_text("""
            import { describe, it, before, after, beforeEach, afterEach } from "mocha";
            import assert from "node:assert/strict";
            import { subtotal } from "./subtotal.mjs";
            const trace = [];
            describe("ledger", function () {
              this.timeout("1s");
              before(function (done) {
                this.price = 3;
                done(null);
              });
              beforeEach(function () {
                this.price += 1;
                trace.push(this.currentTest.title);
                assert.equal(this.test.type, "hook");
                assert.equal(this.runnable(), this.test);
                return () => { throw Error("not a cleanup"); };
              });
              describe("child", () => {
                it("price", function () {
                  assert.equal(this.test.fullTitle(), "ledger child price");
                  assert.deepEqual(this.test.titlePath(), ["ledger","child","price"]);
                  assert.equal(this.test.parent.ctx, this);
                  assert.equal(this.currentTest, undefined);
                  assert.equal(this.timeout(), 1000);
                  assert.equal(this.price, 5);
                  this.price = 100;
                  assert.equal(subtotal(5, 2), 10, "bad subtotal");
                });
              });
              it("parent", function () { assert.equal(this.price, 4); });
              afterEach(function () { trace.push(this.currentTest.state); });
              after(function () {
                assert.equal(this.price, 5);
                console.log(trace.join("/"));
              });
            });
        """)
        source = self.case.read_bytes()
        for op in ("*", "+", "*"):
            dependency.write_text(f"export const subtotal = (p, n) => p {op} n;")
            faulty = op == "+"
            for mode in ("--native", "--blood", "standalone"):
                with self.subTest(op=op, mode=mode):
                    r = self.report(2 - int(faulty), int(faulty), mode=mode)
                    state = "failed" if faulty else "passed"
                    self.assertEqual(r["logs"], [f"{self.case} > parent/passed/price/{state}"])
                    if faulty:
                        self.assertIn("ledger > child > price", r["errors"][0])
                        self.assertIn("bad subtotal", r["errors"][0])
                    self.assertEqual(self.case.read_bytes(), source)

    def test_tdd_explicit_pending_focus_and_retry(self):
        self.case.write_text("""
            import { strictEqual as equal } from "node:assert/strict";
            const events = [];
            suite("outside", () => {
              suiteSetup(() => { throw Error("should not run"); });
              test("hidden", () => { throw Error("outside"); });
            });
            suite.only("chosen", function () {
              this.retries(1);
              setup(function (done) { events.push(this.currentTest.currentRetry()); done(); });
              test("second attempt", function () {
                if (this.test.currentRetry() === 0) throw Error("again");
                equal(this.test.retriedTest().currentRetry(), 0);
              });
              test.skip("pending");
              test("dynamic", function () { this.skip(); throw Error("after skip"); });
              teardown(function () { events.push("after"); });
              suiteTeardown(() => equal(events.join("/"), "0/after/1/after/0/after"));
            });
        """)
        for mode in ("--native", "--blood"):
            self.report(1, skipped=2, explicit=True, mode=mode)
        self.case.write_text('test.skip("pending");')
        self.report(skipped=1, explicit=True)
        self.report(failed=1, skipped=1, explicit=True, match="missing")
        self.case.write_text('test.only("pending");')
        self.report(failed=1, skipped=1, explicit=True)

    def test_timers_ticks_skips_and_hook_errors(self):
        self.case = self.root / "mocha.test.cjs"
        self.case.write_text("""
            const assert = require("assert");
            const { describe, it, beforeEach, afterEach, after } = require("mocha");
            const events = [];
            describe("broken", function () {
              beforeEach(function (done) {
                process.nextTick(() => { throw Error("offline"); });
              });
              afterEach(() => events.push("cleanup"));
              it("unreachable", () => { throw Error("body"); });
              it("blocked", () => { throw Error("body"); });
            });
            describe("other", function () {
              it("skip", function (done) { setTimeout(() => this.skip(), 1); });
              it("live", done => {
                const id = setTimeout(() => { throw Error("cancelled"); }, 20);
                clearTimeout(id);
                process.nextTick(name => events.push(name), "tick");
                setTimeout(done, 2);
              });
              after(() => assert.deepStrictEqual(events, ["cleanup", "tick"]));
            });
        """)
        for mode in ("--native", "--blood"):
            r = self.report(1, 1, 1, mode=mode, explicit=True)
            self.assertIn("offline", r["errors"][0])

    def test_errors_cannot_pass_or_hide_an_unsupported_operation(self):
        self.case.write_text("""
            import * as m from "mocha";
            m.it("ok", async function () { await Promise.resolve(1); });
            m.it("duplicate", done => { done(); done(); });
            m.it("error", done => { try { done(Error("broken")); } catch (e) {} });
            m.it("waiting", done => {});
            m.it("timeout", done => setTimeout(done, 40)).timeout(5);
            m.it("rejected", async () => { await Promise.reject("denied"); });
        """)
        report = self.report(1, 5)
        self.assertEqual(len(report["errors"]), 5)
        for error, part in zip(report["errors"], ["multiple times", "broken", "not called",
                                                   "Timeout of 5ms", "denied"]):
            self.assertIn(part, error)
        self.case = self.root / "unsupported.test.cjs"
        for code, expected in [
            ('require("assert").equal(1, "2")', "assertionerror"),
            ('require("./subtotal.js")', "unsupported"),
            ('const p = "node:inspector"; require(p)', "node:inspector"),
            ('it("bad", async done => done())', "promise"),
            ('it("bad", function (a, b) { a(); })', "done argument"),
            ('before(() => { it("late", () => {}); })', "after collection"),
        ]:
            with self.subTest(code=code):
                self.case.write_text('it("control", () => {});' + code)
                r = self.report(failed=1, explicit=True)
                self.assertIn(expected, r["errors"][0].lower())

    def test_hook_order_and_only_across_branches(self):
        self.case.write_text("""
            import { before, after, context, specify, xit, xdescribe } from "mocha";
            import { strictEqual } from "node:assert/strict";
            const log = [];
            before(() => log.push("root"));
            context.only("left", () => {
              before(() => log.push("left"));
              specify.only("one", () => log.push(1));
              context.only("ignored", () => specify("nested", () => log.push(0)));
            });
            context("right", () => {
              specify.only("two", () => log.push(2));
              specify("ordinary", () => log.push(3));
              xit("unused");
            });
            xdescribe("skip", () => specify("miss", () => log.push(4)));
            after(() => strictEqual(log.join("/"), "root/left/1/2"));
        """)
        for mode in ("--native", "--blood", "standalone"):
            self.report(2, mode=mode)

    def test_timer_exceptions_and_late_completions_are_observable(self):
        self.case.write_text("""
            import { it } from "mocha";
            it("clock", done => { setTimeout(() => { throw Error("clock broke"); }, 1); });
            it("next", done => process.nextTick(() => { throw Error("tick broke"); }));
            it("late", done => { done(); setTimeout(done, 2); });
            it("separate", done => setTimeout(done, 10));
        """)
        for mode in ("--native", "--blood", "standalone"):
            r = self.report(2, 3, mode=mode)
            self.assertEqual(len(r["errors"]), 3)
            for name, message in (("clock", "clock broke"), ("next", "tick broke"),
                                  ("late", "done() called multiple times")):
                self.assertTrue(any(name in e and message in e for e in r["errors"]), r)
        self.case.write_text('it("bounded", done => setTimeout(done, 60000)).timeout(0)')
        r = self.report(failed=1, explicit=True)
        self.assertIn("five-second limit", r["errors"][0])

    def test_explicit_mocha_is_per_file_and_never_uses_an_external_runner(self):
        self.case.unlink(missing_ok=True)
        for i in range(4):
            (self.root / f"{i}.test.js").write_text("""
                var n = 0;
                beforeEach(function () { this.n = ++n; });
                it("fresh", function () {
                  if (this.n !== 1) throw Error("shared counter");
                });
            """)
        p = subprocess.run(
            [ROOT / "bloodtest", "--blood", "--framework", "mocha", "--json"],
            cwd=self.root, env={"PATH": "", "HOME": str(self.root)}, capture_output=True,
            text=True, timeout=10, check=False,
        )
        self.assertEqual(p.returncode, 0, p)
        report = json.loads(p.stdout)
        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 4, 4, 0, 0], report)


if __name__ == "__main__":
    unittest.main()
