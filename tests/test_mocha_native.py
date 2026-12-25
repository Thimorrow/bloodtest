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
            failed=1,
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
            ('it.only("focus", () => {})', ".only"),
            ('describe.only("focus", () => {})', ".only"),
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
