"""Bun's clock retains the identity of Date, its methods and formatters."""

import unittest

if __package__:
    from . import bun_test
else:
    import bun_test


class BunClock(unittest.TestCase):
    setUp = bun_test.NativeBun.setUp
    check = bun_test.NativeBun.check

    def test_clock_switches_preserve_constructor_and_preexisting_references(self):
        self.check("""
            const InitialDate = Date, now = Date.now, original = new Date();
            const formatter = new Intl.DateTimeFormat("en-US", { timeZone: "UTC" });
            const format = formatter.format;
            test("references", () => {
                const start = Date.UTC(1995, 11, 19);
                expect(original.constructor).toBe(InitialDate);
                jest.useFakeTimers();
                jest.setSystemTime(start);
                expect(Date).toBe(InitialDate);
                expect(now).toBe(Date.now);
                expect(now()).toBe(start);
                expect(new InitialDate().getTime()).toBe(start);
                expect(new Date(47).getTime()).toBe(47);
                expect(format).toBe(formatter.format);
                expect(format()).toBe(format(start));
                expect(format(undefined)).toBe(format(start));
                expect(formatter.formatToParts()).toEqual(formatter.formatToParts(start));
                expect(format(0)).not.toBe(format(start));
                expect(typeof Date()).toBe("string");
                class Extended extends Date {}
                expect(new Extended()).toBeInstanceOf(Date);
                expect(new Extended().getTime()).toBe(start);
                jest.advanceTimersByTime(23);
                expect(now()).toBe(start + 23);
                jest.useRealTimers();
                expect(Date).toBe(InitialDate);
                expect(now()).toBeGreaterThan(start);
            });
        """, 1, runs=3, args=("--hot",))

    def test_datetime_spy_and_timer_restoration_are_independent(self):
        self.check("""
            test("spy", () => {
                const Original = Date;
                const f = spyOn(Date, "now").mockReturnValue(15);
                expect(Date.now()).toBe(15);
                jest.useFakeTimers();
                jest.setSystemTime(30);
                expect(Date.now()).toBe(15);
                f.mockRestore();
                expect(Date.now()).toBe(30);
                expect(new Date().getTime()).toBe(30);
                expect(Date).toBe(Original);
                jest.useRealTimers();
                expect(Date.now()).toBeGreaterThan(30);
            });
            test("only system time", () => {
                const now = Date.now;
                setSystemTime(100);
                expect(now()).toBe(100);
                expect(jest.isFakeTimers()).toBeFalse();
                setSystemTime();
                expect(now()).toBeGreaterThan(100);
            });
        """, 2)

    def test_error_or_timer_reconfiguration_does_not_leak_into_a_hot_run(self):
        report = self.check("""
            test("clock", () => {
                expect(Date.now()).toBeGreaterThan(1000);
                vi.useFakeTimers({now: 10});
                expect(Date.now()).toBe(10);
                vi.useFakeTimers({now: 20});
                expect(Date.now()).toBe(20);
                vi.useFakeTimers({toFake: ["setTimeout"]});
                expect(Date.now()).toBeGreaterThan(1000);
                vi.useRealTimers();
                setSystemTime(100);
                throw new Error("deliberate clock failure");
            });
        """, 0, 1, args=("--hot",), runs=3)
        self.assertIn("deliberate clock failure", report["errors"][0])
