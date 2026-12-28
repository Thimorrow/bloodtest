"""Bun mock promises through both interpreter entry points."""

import unittest

if __package__:
    from . import test_bloodjs_bun
else:
    import test_bloodjs_bun


class BunPromises(unittest.TestCase):
    setUp = test_bloodjs_bun.BloodBunMocks.setUp
    check = test_bloodjs_bun.BloodBunMocks.check

    def test_return_identity_resolution_order_and_typed_history(self):
        self.check("""
            test("immediate", async () => {
                const order = [];
                const handler = async (n) => { order.push(n); return n + 4; };
                const f = jest.fn(handler);
                expect(f.getMockImplementation()).toBe(handler);
                const first = f(3);
                expect(order).toEqual([3]);
                expect(typeof first).toBe("object");
                expect(f.mock.results[0].value).toBe(first);
                expect(f.mock.results[0].type).toBe("return");
                expect(f).toHaveReturnedWith(expect.any(Promise));
                expect(f).not.toHaveReturnedWith(7);
                queueMicrotask(() => order.push("checkpoint"));
                expect(await first).toBe(7);
                expect(order).toEqual([3, "checkpoint"]);
                expect(await first).toBe(7);
                expect(await f(4)).toBe(8);
                expect(order).toEqual([3, "checkpoint", 4]);
                expect(f.mock.results[1].value).not.toBe(first);
                expect(await f.mock.results[0].value).toBe(7);
                expect(f).toHaveReturnedTimes(2);
            });
        """, 1)

    def test_once_queue_rejection_and_reset(self):
        self.check("""
            test("queue", async () => {
                const problem = new Error("planned");
                const f = mock().mockResolvedValue(17)
                    .mockRejectedValueOnce(problem)
                    .mockResolvedValueOnce({n: 5});
                let result = null;
                try { await f(); } catch (e) { result = e; }
                expect(result).toBe(problem);
                expect(f.mock.results[0].type).toBe("return");
                expect(f).toHaveReturnedWith(expect.any(Promise));
                expect(await f()).toEqual({n: 5});
                expect(await f()).toBe(17);
                expect(f).toHaveReturnedTimes(3);
                f.mockImplementationOnce(async () => { throw "original"; });
                try { await f(); expect.unreachable(); } catch (e) { expect(e).toBe("original"); }
                expect(await f()).toBe(17);
                const p = f();
                f.mockClear();
                expect(await p).toBe(17);
                expect(f.mock.calls).toEqual([]);
                f.mockReset();
                expect(f()).toBeUndefined();
            });
            test("returned", () => mock().mockResolvedValue(27)());
            test.failing("intentional rejection", () => mock().mockRejectedValue("known")());
        """, 3)

    def test_spy_receiver_and_returned_promise_adoption(self):
        self.check("""
            test("receiver", async () => {
                const obj = {n: 3, read: async function (delta) { return this.n + delta; }};
                const original = obj.read;
                const f = spyOn(obj, "read");
                expect(await obj.read(4)).toBe(7);
                expect(f.mock.contexts[0]).toBe(obj);
                f.mockRestore();
                expect(obj.read).toBe(original);
                const first = mock().mockResolvedValue(11)();
                const same = mock().mockResolvedValue(first)();
                const adopted = mock(async () => first)();
                expect(same).toBe(first);
                expect(adopted).not.toBe(first);
                expect(await adopted).toBe(11);
            });
        """, 1)

    def test_unobserved_rejections_and_capability_errors_cannot_pass(self):
        report = self.check("""
            test("unobserved", () => { mock().mockRejectedValue("ignored")(); });
            test("returned", () => mock(async () => { throw Error("returned rejection"); })());
            test.failing("unhandled", () => { mock().mockRejectedValue("lost")(); });
            test.failing("not JS", async () => { await mock(async () => missingBuiltIn())(); });
            test.failing("thenable", async () => { await mock().mockResolvedValue({then: () => {}})(); });
            test.failing("suspends", () => mock(async () => { await 1; return missingBuiltIn(); })());
            test("clean", async () => { const f = mock(async () => 3); expect(await f()).toBe(3); });
        """, 1, 6)
        for error, part in zip(report["errors"], ["ignored", "returned rejection", "lost", "missingBuiltIn",
                                                  "did not settle", "missingBuiltIn"]):
            self.assertIn(part, error)

    def test_every_mock_owner_can_suspend(self):
        header = 'import {test, expect, vi} from "vitest";\n'
        source = """
            test("other", async () => {
                const f = vi.fn(async () => await 5);
                expect(await f()).toBe(5);
            });
        """
        self.check(source, 1, header=header)
        report = self.check(source.replace("toBe(5)", "toBe(6)"), 0, 1, header=header)
        self.assertIn("expected 5 toBe 6", report["errors"][0])
        header = 'import {test, expect, jest} from "@jest/globals";\n'
        self.check(source.replace("vi.fn", "jest.fn"), 1, header=header)
        report = self.check(source.replace("vi.fn", "jest.fn").replace("toBe(5)", "toBe(6)"), 0, 1, header=header)
        self.assertIn("expected 5 toBe 6", report["errors"][0])
