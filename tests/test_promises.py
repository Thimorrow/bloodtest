"""Native promise matcher regressions. Run after make on macOS ARM64."""

import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativePromises(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_settled_values_use_existing_matchers(self):
        self.check(
            """
            const { expect, test } = require("vitest");
            test("awaited", async () => {
              await expect(Promise.resolve({x: [1]})).resolves.toEqual({x: [1]});
              await expect(Promise.resolve(2)).resolves.not.toBe(3);
              await expect(Promise.reject("no")).rejects.not.toBe("yes");
              await expect(Promise.reject(undefined)).rejects.toBeUndefined();
              await expect(Promise.reject(TypeError("bad"))).rejects.toThrow(TypeError);
              await expect(Promise.reject(Error("bad"))).rejects.toThrow(/bad/);
              await expect(Promise.reject(Error("bad"))).rejects.not.toThrow("other");
            });
            test("returned", () => expect(Promise.resolve([1])).resolves.toHaveLength(1));
            test("thenable", () => {
              let reads = 0;
              const value = { get then() {
                if (++reads !== 1) throw Error("read twice");
                return (resolve, reject) => { resolve(3); reject(4) };
              }};
              return expect(value).resolves.toBe(3);
            });
            """,
            passed=3,
        )

    def test_wrong_settlement_and_failed_matchers(self):
        errors = self.check(
            """
            test("resolved", () => expect(Promise.resolve(1)).rejects.not.toBe(2));
            test("rejected", async () => {
              await expect(Promise.reject("bad")).resolves.not.toBe(2);
            });
            test("message", () => expect(Promise.reject(Error("bad"))).rejects.toThrow("ok"));
            test("negated", () => expect(Promise.resolve(3)).resolves.not.toBe(3));
            test("invalid", () => expect(1).resolves.not.toBe(2));
            test("invalid rejection", () => expect({then: 1}).rejects.toThrow());
            """,
            failed=6,
        )
        self.assertEqual(len(errors), 6)
        expected = [
            "resolved: Error: expected promise to reject",
            "rejected: Error: expected promise to resolve",
            "message: Error: expected",
            "negated: Error: expected 3 not toBe 3",
            "invalid: TypeError",
            "invalid rejection: TypeError",
        ]
        for error, part in zip(errors, expected):
            self.assertIn(part, error)

    def test_unawaited_assertions_finish_in_their_own_callback(self):
        errors = self.check(
            """
            let ran = 0;
            const later = x => Promise.resolve().then(() => x).then(x => x);
            test("forgot", () => {
              expect(later(1)).resolves.toBe(1);
              expect(later(2)).resolves.toBe(3);
              expect(later(4)).resolves.toBe(4);
            });
            test("async", async () => {
              await 0;
              expect(later(5)).rejects.toThrow();
            });
            test("reason", () => {
              expect(Promise.reject(Error("oops"))).rejects.not.toThrow("oops");
            });
            test("side effect", () => {
              expect(later({ get x() { ran++; return 1 } })).resolves.toHaveProperty("x", 1);
            });
            test("sibling", () => expect(ran).toBe(1));
            """,
            passed=2,
            failed=3,
        )
        self.assertEqual(len(errors), 3)
        self.assertIn("forgot: Error: expected 2 toBe 3", errors[0])
        self.assertIn("async: Error: expected promise to reject", errors[1])
        self.assertIn("reason: Error: expected", errors[2])

    def test_unawaited_hook_failure_blocks_body_and_runs_cleanup(self):
        errors = self.check(
            """
            let state = 0;
            describe("group", () => {
              beforeEach(() => { expect(Promise.reject("bad")).resolves.toBe(1) });
              afterEach(() => { state++ });
              test("blocked", () => { state = 10 });
            });
            test("sibling", () => expect(state).toBe(1));
            """,
            passed=1,
            failed=1,
        )
        self.assertIn(
            "blocked (beforeEach): Error: expected promise to resolve", errors[0]
        )

    def test_callback_error_drains_assertions_before_cleanup(self):
        errors = self.check(
            """
            let reads = 0;
            afterEach(() => expect(reads).toBe(1));
            test("body", () => {
              const value = Object.defineProperty({}, "x", { get() { reads++; return 0 } });
              expect(Promise.resolve(value)).resolves.toHaveProperty("x", 1);
              throw Error("original");
            });
            test("next", () => expect(reads).toBe(1));
            """,
            passed=1,
            failed=1,
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("body: Error: original", errors[0])

    def test_unsettled_assertion_cannot_pass(self):
        errors = self.check(
            'test("pending", () => { expect(new Promise(() => {})).resolves.toBe(1) });',
            failed=1,
        )
        self.assertIn("Promise did not settle", errors[0])

    def test_detached_assertion_after_the_callback_cannot_pass(self):
        errors = self.check(
            """
            test("late", () => {
              Promise.resolve().then(() => {}).then(() => {
                expect(Promise.resolve(2)).resolves.toBe(3);
              });
            });
            """,
            failed=1,
        )
        self.assertIn("Unhandled promise rejection", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
