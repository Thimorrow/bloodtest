"""Timer controls must share the Jest clock and restore host functions."""

import unittest

if __package__:
    from . import jest_native
else:
    import jest_native


class JestTimers(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_clock_marks_and_immediates_are_scoped_to_one_installation(self):
        self.write("clock.test.ts", """
            import {jest, expect, test} from "@jest/globals";
            const real = performance;
            test('monotonic', () => {
                jest.useFakeTimers({now:30});
                const start = performance.mark('start');
                expect(performance.now()).toBe(0);
                expect(start.startTime).toBe(0);
                expect(performance.timeOrigin).toBe(30);
                jest.advanceTimersByTime(4);
                jest.setSystemTime(12);
                expect(performance.now()).toBe(4);
                expect(Date.now()).toBe(12);
                performance.mark('end');
                expect(performance.getEntriesByName('end')[0].startTime).toBe(4);
                performance.clearMarks('start');
                expect(performance.getEntriesByType('mark')).toHaveLength(1);
                jest.useFakeTimers({doNotFake:['performance']});
                expect(performance).toBe(real);
                const f = jest.fn();
                const id = setImmediate(f, 1);
                clearImmediate(id);
                setImmediate(f,2);
                expect(jest.getTimerCount()).toBe(1);
                jest.runAllTimers();
                expect(f.mock.calls).toEqual([[2]]);
                jest.useRealTimers();
                expect(performance).toBe(real);
            });
        """)
        self.check(1, globals=False)

    def test_frame_boundaries_cancellation_and_restore(self):
        self.write("frames.test.js", """
            const real = globalThis.requestAnimationFrame = () => { throw Error('real clock'); };
            test('next frame', () => {
                jest.useFakeTimers({now:99});
                const frame = jest.fn();
                requestAnimationFrame(frame);
                cancelAnimationFrame(requestAnimationFrame(frame));
                jest.advanceTimersByTime(15);
                expect(frame).not.toHaveBeenCalled();
                jest.advanceTimersToNextFrame();
                requestAnimationFrame(frame);
                jest.advanceTimersToNextFrame();
                expect(frame.mock.calls).toEqual([[16],[32]]);
                expect(Date.now()).toBe(131);
                jest.useRealTimers();
                expect(requestAnimationFrame).toBe(real);
            });
        """)
        self.check(1)

    def test_automatic_driver_is_cancelled_and_manual_mode_stays_frozen(self):
        self.write("jest.config.cjs", "module.exports={fakeTimers:{enableGlobally:true,advanceTimers:5,now:100}};")
        self.write("tick.test.js", """
            test('interval', done => {
                setTimeout(() => {
                    expect(Date.now()).toBe(107);
                    done();
                },7);
            });
            test('manual then next', async () => {
                jest.setTimerTickMode({mode:'manual'});
                const start = performance.now();
                const result = new Promise(resolve => setTimeout(resolve,30000));
                jest.setTimerTickMode({mode:'nextAsync'});
                await result;
                expect(performance.now()-start).toBe(30000);
                jest.useRealTimers();
            });
            test('invalid', () => {
                expect(() => jest.useFakeTimers({advanceTimers:0})).toThrow();
                jest.useFakeTimers();
                expect(() => jest.setTimerTickMode({mode:'bogus'})).toThrow();
            });
        """)
        for args in [(), ("--stdin",)]:
            self.check(3, args=args)

    def test_timer_assertions_cannot_disappear(self):
        self.write("tick.test.js", """
            jest.useFakeTimers();
            test('immediate', () => {
                setImmediate(() => { expect(2).toBe(1); });
                jest.runAllTimers();
            });
            test('clock recovered', () => {
                jest.useRealTimers();
                expect(typeof Date.now()).toBe('number');
            });
        """)
        self.assertIn("immediate", self.check(1, 1)["errors"][0])


if __name__ == "__main__":
    unittest.main()
