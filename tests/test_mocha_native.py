"""Mocha interfaces on the native CLI, without an installed Mocha package."""

import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeMocha(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_named_bdd_hooks_and_context(self):
        self.check(
            """
            import { describe, context, it, specify, before, after,
                     beforeEach, afterEach } from "mocha";
            const log = [];
            describe("outer", function () {
              before("initialise", function (done) {
                this.value = 2;
                log.push("before");
                done();
              });
              beforeEach(function () {
                log.push("outer setup");
                return () => { throw Error("not a Mocha cleanup") };
              });
              afterEach(() => log.push("outer teardown"));
              context("inner", () => {
                beforeEach("prepare", async function () {
                  await 0;
                  this.local = this.value + 1;
                  log.push("inner setup");
                });
                specify("body", function () {
                  expect(this.test.fullTitle()).toBe("outer inner body");
                  expect(this.local).toBe(3);
                  log.push("body");
                });
                afterEach("clean", done => {
                  Promise.resolve().then(() => { log.push("inner teardown"); done() });
                });
              });
              after(function () {
                expect(this.local).toBeUndefined();
                expect(log).toEqual(["before", "outer setup", "inner setup",
                                     "body", "inner teardown", "outer teardown"]);
              });
              it("pending");
            });
            """,
            passed=1,
            skipped=1,
        )

    def test_tdd_and_commonjs_share_the_suite(self):
        self.check(
            """
            import { suite, test, suiteSetup, suiteTeardown, setup, teardown } from "mocha";
            const mocha = require("mocha");
            const log = [];
            suite("tdd", () => {
              suiteSetup("first", () => log.push("suite"));
              setup(() => log.push("setup"));
              test("one", done => { log.push(1); done(null) });
              mocha.test("two", done => {
                Promise.resolve().then(() => 2).then(n => { log.push(n); done() });
              });
              test.skip("pending");
              teardown(() => log.push("teardown"));
              suiteTeardown(() => expect(log).toEqual(
                ["suite", "setup", 1, "teardown", "setup", 2, "teardown"]
              ));
            });
            """,
            passed=2,
            skipped=1,
        )

    def test_global_aliases_skips_and_filter(self):
        self.check(
            """
            const fail = () => { throw Error("unexpected execution") };
            xdescribe("pick", () => { before(fail); it("a", fail) });
            xcontext("pick", () => specify("b", fail));
            context("group", () => {
              xit("pick c", fail);
              xspecify("pick d", fail);
              specify.skip("pick e", fail);
              specify("filtered", fail);
              let n = 0;
              before(() => { n++ });
              specify("pick", () => expect(n).toBe(1));
              after(() => expect(n).toBe(1));
            });
            """,
            passed=1,
            skipped=6,
            match="pick",
        )

    def test_global_tdd_hooks(self):
        self.check(
            """
            suite("global", () => {
              const log = [];
              suiteSetup(() => log.push("first"));
              setup(done => { log.push("setup"); done() });
              test("body", () => log.push("body"));
              teardown(() => log.push("teardown"));
              suiteTeardown(() => expect(log).toEqual(
                ["first", "setup", "body", "teardown"]
              ));
            });
            """,
            passed=1,
        )

    def test_done_and_promise_errors_are_attributed_to_the_body(self):
        errors = self.check(
            """
            const { it } = require("mocha");
            it("sync", done => done(Error("bad sync")));
            it("later", done => { Promise.resolve().then(() => done(Error("bad later"))) });
            it("twice", done => { done(); done() });
            it("duplicate", done => { done(); Promise.resolve().then(done) });
            it("after done", done => { done(); throw Error("still failed") });
            it("mixed", async done => { done() });
            it("returned", done => { done(); return Promise.reject(Error("oops")) });
            it("non-error", done => done("invalid"));
            it("promise", () => Promise.reject(Error("bad promise")));
            it("sibling", () => {});
            """,
            passed=1,
            failed=9,
        )
        expected = [
            "sync: Error: bad sync",
            "later: Error: bad later",
            "twice: Error: done() called multiple times",
            "duplicate: Error: done() called multiple times",
            "after done: Error: still failed",
            "mixed: Error: Mocha callback cannot use done() and return a promise",
            "returned: Error: Mocha callback cannot use done() and return a promise",
            "non-error: Error: done() called with non-Error: invalid",
            "promise: Error: bad promise",
        ]
        self.assertEqual(len(errors), len(expected))
        for error, part in zip(errors, expected):
            self.assertIn(part, error)

    def test_failed_hooks_cannot_pass_or_run_the_blocked_body(self):
        errors = self.check(
            """
            const { describe, beforeEach, it, afterEach, after } = require("mocha");
            let ran = false;
            describe("group", () => {
              beforeEach(done => { Promise.resolve().then(() => done(Error("setup"))) });
              it("blocked", () => { ran = true });
              afterEach(done => done(Error("teardown")));
              after(() => expect(ran).toBe(false));
            });
            """,
            # Mocha reports the two failing hooks independently.
            failed=2,
        )
        self.assertEqual(len(errors), 2)
        self.assertIn("blocked (beforeEach): Error: setup", errors[0])
        self.assertIn("blocked (afterEach): Error: teardown", errors[1])

    def test_missing_done_cannot_pass(self):
        errors = self.check(
            'require("mocha").it("forgot", done => {});', failed=1
        )
        self.assertIn("Promise did not settle", errors[0])

    def test_unsupported_registration_cannot_hide_behind_a_pass(self):
        for code, message in [
            ('it.only("focus", function* () {})', "Generator"),
            ('describe.only("focus", async () => {})', "async describe"),
            ('it("bad", function* () {})', "Generator"),
            ('before(async function* () {})', "Generator"),
            ('it("bad", (done, extra) => done())', "done argument"),
            ('describe("bad", async () => {})', "async describe"),
        ]:
            with self.subTest(code=code):
                errors = self.check(
                    'const { it, describe, before } = require("mocha");'
                    'it("ok", () => {});' + code,
                    failed=1,
                )
                self.assertIn(message, errors[0])

    def test_only_selects_before_hooks_and_keeps_failures_visible(self):
        errors = self.check(
            """
            import { it, describe, suite, test, before, after } from "mocha";
            let calls = [];
            const fail = () => { throw Error("not selected") };
            describe("outside", () => { before(fail); it("ignored", fail); });
            describe.only("branch", () => {
              before(() => calls.push("start"));
              it("ordinary", fail);
              it.only("active", () => calls.push("body"));
              describe.only("descendant", () => it("ignored", fail));
              after(() => expect(calls).toEqual(["start", "body"]));
            });
            suite("second", () => {
              test.only("real failure", () => { throw Error("detected") });
              test("not focused", fail);
            });
            """,
            passed=1,
            failed=1,
        )
        self.assertIn("second > real failure: Error: detected", errors[0])

    def test_only_selects_descendants_and_keeps_declared_skips(self):
        self.check(
            """
            const { context, specify, suite, test } = require("mocha");
            context.only("focused", () => {
              specify.skip("one");
              suite("nested", () => test("two", done => done()));
              specify("three", () => {});
            });
            specify("outside", () => { throw Error("unexpected") });
            """,
            passed=2, skipped=1,
        )

    def test_hook_context_order_and_timeout_inheritance(self):
        self.check(
            """
            const { suite, test, suiteSetup, suiteTeardown, setup, teardown } = require("mocha");
            const events = [];
            const group = suite("ledger", function () {
              expect(this.parent.root).toBe(true);
              expect(this.fullTitle()).toBe("ledger");
              this.timeout("1s").slow("50ms");
              suiteSetup(function () {
                expect(this.currentTest.title).toBe("direct");
                this.total = 3;
              });
              setup("start", function () {
                expect(this.test.type).toBe("hook");
                expect(this.test.title).toContain("start");
                expect(this.test.file).toBe(this.currentTest.file);
                expect(this.runnable()).toBe(this.test);
                events.push("start " + this.currentTest.title);
              });
              suite("child", () => {
                test("nested", function () {
                  expect(this.currentTest).toBeUndefined();
                  expect(this.test.parent.ctx).toBe(this);
                  expect(this.test.titlePath()).toEqual(["ledger", "child", "nested"]);
                  expect(this.slow()).toBe(50);
                  expect(this.timeout()).toBe(800);
                  expect(this.total).toBe(3);
                  this.total++;
                }).timeout("3s");
              });
              test("direct", function () {
                expect(group.tests[0]).toBe(this.test);
                expect(group.total()).toBe(2);
                expect(this.test.type).toBe("test");
                expect(this.timeout()).toBe(800);
              });
              teardown(function () {
                expect(this.currentTest.isPassed()).toBe(true);
                events.push("end " + this.currentTest.title);
              });
              suiteTeardown(function () {
                expect(this.total).toBe(3);
                expect(this.currentTest.title).toBe("direct");
                expect(events).toEqual(["start direct","end direct","start nested","end nested"]);
              });
            }).timeout("800ms");
            """,
            passed=2,
        )

    def test_async_skip_boundaries_and_partial_setup_unwind(self):
        self.check(
            """
            const { describe, before, beforeEach, afterEach, after, it } = require("mocha");
            const events = [];
            const fail = () => { throw Error("must not run") };
            describe("blocked suite", () => {
              before(function (done) { setTimeout(() => this.skip(), 2) });
              before(fail);
              it("blocked", fail);
              describe("inner", () => { before(fail); after(fail); it("blocked", fail) });
              after(() => events.push("owner cleanup"));
            });
            describe("allowed", () => {
              beforeEach(function () {
                if (this.currentTest.title === "not ready") this.skip();
              });
              afterEach(function () { events.push(this.currentTest.state) });
              describe("inner", () => {
                beforeEach(() => events.push("enter"));
                afterEach(() => events.push("leave"));
                it("not ready", fail);
                it("pending", async function () { await 0; this.skip(); fail() });
                it("runs", done => setTimeout(done, 1));
              });
            });
            after(() => expect(events).toEqual(["owner cleanup", "pending",
              "enter", "leave", "pending", "enter", "leave", "passed"]));
            """,
            passed=1, skipped=4,
        )

    def test_timeout_and_retry_apply_per_attempt(self):
        errors = self.check(
            """
            const { describe, it, beforeEach, afterEach, after } = require("mocha");
            let setups = 0, cleanups = 0;
            describe("attempt", function () {
              this.retries(1);
              beforeEach(() => { setups++ });
              afterEach(() => { cleanups++ });
              it("retry", function (done) {
                if (!this.test.currentRetry()) { this.timeout(10); return; }
                this.timeout(0);
                expect(this.test.retriedTest().currentRetry()).toBe(0);
                done();
              });
              after(() => expect([setups, cleanups]).toEqual([2, 2]));
            });
            it("missing callback", done => {}).timeout(10);
            it("stuck promise", () => new Promise(() => {})).timeout("10ms");
            it("runs after errors", done => setTimeout(done, 1));
            """,
            passed=2, failed=2,
        )
        self.assertIn("missing callback: Error: Timeout of 10ms exceeded", errors[0])
        self.assertIn("stuck promise: Error: Timeout of 10ms exceeded", errors[1])

    def test_hook_throw_from_tick_stops_only_its_scope(self):
        errors = self.check(
            """
            const { describe, it, beforeEach, afterEach, after } = require("mocha");
            const order = [];
            describe("unavailable", () => {
              beforeEach(done => {
                process.nextTick(() => {
                  process.nextTick(() => order.push("nested"));
                  throw Error("tick failure");
                });
                process.nextTick(() => order.push("existing"));
              });
              afterEach(() => order.push("teardown"));
              it("blocked", () => order.push("wrong"));
              it("also blocked", () => order.push("wrong"));
            });
            describe("other", () => {
              it("still runs", done => setTimeout(done, 2));
              after(() => expect(order).toEqual(["teardown", "existing", "nested"]));
            });
            """,
            passed=1, failed=1,
        )
        self.assertIn("blocked (beforeEach): Error: tick failure", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
