"""File-local matcher definitions and Bun's omitted-return-value semantics."""

import json
import subprocess
import unittest

if __package__:
    from . import bun_test
else:
    import bun_test


class BunExtensions(unittest.TestCase):
    setUp = bun_test.NativeBun.setUp
    check = bun_test.NativeBun.check

    def test_symmetric_asymmetric_and_negated_matchers(self):
        self.check("""
            import {expect as other} from "vitest";
            expect.extend({
                same(actual, expected) {
                    return { pass: this.equals(actual, expected),
                             message: () => "difference: " + this.utils.printReceived(actual) };
                },
                multiple(actual, n) {
                    return { pass: actual % n === 0, message: () => "multiple negated " + this.isNot };
                },
            });
            test("local", () => {
                expect({items: [1, 2]}).same({items: [1, 2]});
                expect({a: 1}).not.same({b: 1});
                expect(() => expect(9).not.multiple(3)).toThrow("multiple negated true");
                expect(() => expect(5).multiple(2)).toThrow("multiple negated false");
                expect({a: 9}).toEqual({a: expect.multiple(3)});
                const f = jest.fn();
                f({a: 10}, 9);
                expect(f).toHaveBeenCalledWith({a: expect.multiple(2)}, expect.not.multiple(2));
                expect(Object.hasOwn(other, "multiple")).toBeFalse();
                expect(Object.hasOwn(other.not, "multiple")).toBeFalse();
            });
            test("replacement", () => {
                expect.extend({ multiple: () => ({ pass: false, message: "replaced" }) });
                expect(() => expect(4).multiple(2)).toThrow("replaced");
                expect(1).not.toEqual(expect.multiple(1));
            });
        """, 2, runs=2)

    def test_async_context_and_unobserved_failures(self):
        data = self.check("""
            expect.extend({
                async mode(value, expected, direction) {
                    await Bun.sleep(1);
                    return { pass: value === expected && this.promise === direction,
                             message: () => "custom result mismatch" };
                },
            });
            test("await", async () => {
                expect.assertions(3);
                await expect(4).mode(4, "");
                await expect(Promise.resolve(2)).resolves.mode(2, "resolves");
                await expect(Promise.reject("bad")).rejects.mode("bad", "rejects");
            });
            test("unobserved", () => { expect(1).mode(3, ""); });
            test("next", () => expect(3).toBe(3));
        """, 2, 1)
        self.assertIn("custom result mismatch", data["errors"][0])

    def test_invalid_results_and_unsupported_matchers_never_pass(self):
        data = self.check("""
            expect.extend({
                invalid: () => ({}),
                failure: () => { throw Error("extension threw"); },
                async late() { return {pass: true}; },
            });
            test("invalid", () => expect(1).not.invalid());
            test("thrown", () => expect(1).failure());
            test.failing("unsupported", () => expect(1).unknownMatcher());
            test("async asymmetric", () => expect(1).toEqual(expect.late()));
            test("malformed", () => expect(() => expect.extend({ wrong: 42 })).toThrow());
        """, 1, 4)
        for error, part in zip(data["errors"], ["Unexpected return", "extension threw", "unknownMatcher", "async asymmetric"]):
            self.assertIn(part, error)

    def test_omitted_expected_value_means_undefined_on_both_engines(self):
        source = """
            import {test, expect, jest} from "bun:test";
            test("history", () => {
                const f = jest.fn();
                expect(f).not.toHaveReturnedWith();
                f();
                expect(f).toHaveReturnedWith();
                expect(f).toHaveNthReturnedWith(1);
                expect(f).toHaveLastReturnedWith();
                f.mockReturnValue(3);
                f();
                expect(f).not.toHaveLastReturnedWith();
                expect(f).not.toHaveNthReturnedWith(2);
                expect(() => expect(f).toHaveNthReturnedWith(2)).toThrow();
            });
        """
        self.check(source, 1, header="")
        for mode, binary in (("--blood", bun_test.BIN), ("--test", bun_test.BIN.with_name("bloodjs"))):
            run = subprocess.run([binary, mode, "--serial", "--json", self.case], check=False, cwd=self.root, env=self.env,
                                 text=True, capture_output=True, timeout=10)
            result = json.loads(run.stdout)
            self.assertEqual((run.returncode, result["engine"], result["passed"], result["failed"]),
                             (0, "bloodjs", 1, 0), result)
