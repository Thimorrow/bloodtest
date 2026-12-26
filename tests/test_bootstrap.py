"""Public matcher identity and failure tracking across native VM reuse."""

import unittest

if __package__:
    from . import test_mocks
else:
    import test_mocks


class NativeBootstrap(unittest.TestCase):
    execute = test_mocks.NativeMocks.execute

    def test_first_use_after_changes_to_prototypes_and_globals(self):
        proc, [report] = self.execute(
            {"case.test.js": """
                test("first use", async () => {
                  Object.defineProperty(Object.prototype, "toBe", {value: null});
                  Object.getPrototypeOf(expect(1)).toExtra = () => {};
                  globalThis.WeakMap = undefined;
                  globalThis.Function = undefined;
                  const f = vi.fn(() => 3);
                  const result = expect(Promise.resolve(f())).resolves;
                  expect(result.toExtra).toBeUndefined();
                  await result.toBe(3);
                  expect(f).toHaveBeenCalledOnce();
                });
            """}
        )
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_promise_matchers_survive_hot_runs_with_current_tracking(self):
        source = """
            import { vi as vitest } from "vitest";
            import { jest as bunJest, spyOn } from "bun:test";
            test("handles", async () => {
              expect(vitest).toBe(vi);
              expect(bunJest).toBe(jest);
              expect(spyOn).toBe(jest.spyOn);
              const f = vi.fn();
              f(7);
              const result = expect(Promise.resolve(f)).resolves;
              const method = result.toHaveBeenCalledWith;
              globalThis.saved ??= { method, vi, f };
              expect(method).toBe(saved.method);
              expect(vi).toBe(saved.vi);
              expect(jest.isMockFunction(saved.f)).toBe(true);
              await result.toHaveBeenCalledWith(7);
              await expect(Promise.reject(f)).rejects.not.toHaveBeenCalledWith(8);
            });
            test("unawaited failure", () => {
              expect(Promise.resolve(saved.f)).resolves.toHaveBeenCalledWith(8);
            });
        """
        proc, reports = self.execute(
            {"case.test.js": source}, "--hot", "--stdin", runs=3
        )
        self.assertEqual(proc.returncode, 1, proc)
        for report in reports:
            self.assertEqual((report["passed"], report["failed"]), (1, 1), report)
            self.assertEqual(len(report["errors"]), 1, report)
            self.assertIn("unawaited failure: Error: expected", report["errors"][0])
            self.assertIn("to have been called with", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
