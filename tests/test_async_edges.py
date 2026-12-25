"""Async hook and assertion edge cases. Run after make on macOS ARM64."""

import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeAsyncEdges(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_failing_before_each_teardown_fails_its_test(self):
        errors = self.check(
            """
            beforeEach(() => async () => { await 0; throw Error("teardown") });
            test("body", () => {});
            """,
            failed=1,
        )
        self.assertIn("Error: teardown", errors[0])

    def test_failing_before_all_teardown_fails_the_run(self):
        errors = self.check(
            """
            beforeAll(async () => () => { throw Error("teardown") });
            test("body", () => {});
            """,
            passed=1,
            failed=1,
        )
        self.assertIn("Error: teardown", errors[0])

    def test_teardowns_run_in_reverse_after_after_hooks(self):
        # Same order as Vitest.
        self.check(
            """
            const log = [];
            describe("group", () => {
              beforeAll(() => () => { log.push("all") });
              afterAll(() => { log.push("afterAll") });
              beforeEach(() => () => { log.push("first") });
              beforeEach(async () => async () => { await 0; log.push("second") });
              afterEach(() => { log.push("afterEach") });
              test("body", () => { log.push("body") });
            });
            test("order", () => expect(log).toEqual(
              ["body", "afterEach", "second", "first", "afterAll", "all"]
            ));
            """,
            passed=2,
        )

    def test_handled_assertion_rejection_does_not_fail_the_test(self):
        self.check(
            """
            test("caught", async () => {
              let error;
              try { await expect(Promise.resolve(1)).resolves.toBe(2) }
              catch (e) { error = e }
              expect(error).toBeInstanceOf(Error);
            });
            """,
            passed=1,
        )

    def test_detached_webassembly_rejection_cannot_pass(self):
        self.check(
            """
            test("invalid module", () => { WebAssembly.compile(new Uint8Array([1])) });
            """,
            failed=1,
        )

    def test_promise_chain_and_handled_rejection(self):
        self.check(
            """
            test("chain", async () => {
              const bad = expect(Promise.resolve(1)).resolves.toBe(2);
              expect(bad).toBeInstanceOf(Promise);
              const error = await bad.catch(e => e);
              expect(error).toBeInstanceOf(Error);
              await expect(expect(Promise.resolve(3)).resolves.toBe(4)).rejects.toThrow("toBe");
            });
            test("ignored", () => { expect(Promise.resolve(0)).resolves.toBe(1) });
            """,
            passed=1,
            failed=1,
        )

    def test_wasm_byte_buffer_compilation_and_instantiation(self):
        self.check(
            """
            test("module", async () => {
              const bytes = new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0]);
              const module = await WebAssembly.compile(bytes);
              expect(module).toBeInstanceOf(WebAssembly.Module);
              expect(await WebAssembly.instantiate(module)).toBeInstanceOf(WebAssembly.Instance);
              const pair = await WebAssembly.instantiate(bytes);
              expect(pair.instance).toBeInstanceOf(WebAssembly.Instance);
              expect(pair.module).toBeInstanceOf(WebAssembly.Module);
              await expect(WebAssembly.compile(new Uint8Array([1]))).rejects.toThrow(WebAssembly.CompileError);
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
