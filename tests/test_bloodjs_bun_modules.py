"""Virtual Bun modules, with no external resolver on PATH."""

import unittest

if __package__:
    from . import test_bloodjs_bun
else:
    import test_bloodjs_bun


class VirtualModules(unittest.TestCase):
    setUp = test_bloodjs_bun.BloodBunMocks.setUp
    check = test_bloodjs_bun.BloodBunMocks.check

    def test_lazy_factory_live_namespace_and_lifetime(self):
        self.check("""
            const events = [];
            mock.module("virtual/api", () => {
                events.push("load");
                return {read: () => 11, version: 1, default: "one"};
            });
            let saved;
            test("initial", async () => {
                expect(events).toEqual([]);
                queueMicrotask(() => events.push("micro"));
                saved = await import("virtual/api");
                expect(events).toEqual(["load", "micro"]);
                expect(Object.keys(saved)).toEqual(["default", "read", "version"]);
                expect(saved.read()).toBe(11);
                expect(() => { saved.version = 3; }).toThrow();
                expect(await import("virtual/api")).toBe(saved);
            });
            test("replace", async () => {
                const state = {value: 23};
                mock.module("virtual/api", () => ({read: () => state.value, version: 2, extra: 99}));
                expect(saved.read()).toBe(23);
                expect(saved.version).toBe(2);
                expect(saved.extra).toBeUndefined();
                expect(saved.default).toBe("one");
                mock.restore();
                expect(await import("virtual/api")).toBe(saved);
            });
            test("retains callback closure", async () => {
                const {read} = await import("virtual/api");
                expect(read()).toBe(23);
                expect(events).toEqual(["load", "micro"]);
            });
        """, 3)

    def test_async_factory_and_repair(self):
        self.check("""
            test("factory", async () => {
                mock.module("virtual/data", async () => {
                    await Bun.sleep(1);
                    return {load: mock().mockResolvedValue(17)};
                });
                const data = await import("virtual/data");
                expect(await data.load()).toBe(17);
                expect(data.load).toHaveBeenCalledTimes(1);
                const reason = new Error("failed factory");
                mock.module("virtual/missing", () => { throw reason; });
                let caught;
                try { await import("virtual/missing"); } catch (e) { caught = e; }
                expect(caught).toBe(reason);
                mock.module("virtual/missing", () => ({version: 2}));
                expect((await import("virtual/missing")).version).toBe(2);
            });
        """, 1)

    def test_usage_errors_are_distinct_from_engine_limits(self):
        report = self.check("""
            test("usage", () => {
                expect(() => mock.module({}, () => ({}))).toThrow("module name string");
                expect(() => mock.module("virtual/read")).toThrow("requires a function");
            });
            test.failing("real path", () => mock.module("./missing", () => ({})));
            test.failing("missing", async () => { await import("not-registered"); });
            test.failing("detached", async () => { import("not-registered"); });
            test.failing("recursive", async () => {
                mock.module("loop", async () => await import("loop"));
                await import("loop");
            });
            test.failing("unsupported", async () => {
                mock.module("unsupported", () => unknownHostCall());
                await import("unsupported");
            });
            test("other", () => expect(true).toBe(true));
        """, 2, 5)
        for error, part in zip(report["errors"], ["bare", "No virtual module", "directly awaited",
                                                  "Recursive", "unknownHostCall"]):
            self.assertIn(part, error)
