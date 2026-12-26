"""Jest-specific completion and failure behavior with native scheduling."""

import unittest

if __package__:
    from . import jest_native
else:
    import jest_native


class JestLifecycle(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_deadlines_cover_done_and_assertions_with_a_frozen_clock(self):
        self.write("clock.test.js", """
            jest.useFakeTimers({now:1234});
            let cleanups = 0;
            afterEach(() => { cleanups++; });
            test('no done', done => {}, 10);
            test('never resolves', () => new Promise(()=>{}), 10);
            test('pending assertion', () => {
                expect(new Promise(()=>{})).resolves.toBe(1);
            }, 10);
            test('pending return', () => expect(new Promise(()=>{})).resolves.toBe(1), 10);
            test('independent', () => {
                expect(cleanups).toBe(4);
                expect(Date.now()).toBe(1234);
                expect(jest.getTimerCount()).toBe(0);
            });
        """)
        for args in [(), ("--stdin",)]:
            report = self.check(1, 4, args=args)
            for message, name in zip(report["errors"], ["no done", "never resolves", "pending assertion", "pending return"]):
                self.assertIn(name, message)
                self.assertIn("timed out in 10ms", message)

    def test_hook_deadline_and_failure_expectations_are_independent(self):
        self.write("hook.test.ts", """
            import {test, expect, describe, beforeEach} from "@jest/globals";
            let ran = false;
            describe('group', () => {
                beforeEach(done => {}, 10);
                test.failing('setup failure', () => { ran = true; expect(1).toBe(2); });
            });
            test('cleanup', () => expect(ran).toBe(false));
        """)
        self.assertIn("hook timed out", self.check(1, 1, globals=False)["errors"][0])

    def test_failing_requires_a_real_mismatch(self):
        self.write("failure.test.js", """
            const f = jest.fn();
            test.failing.each([[1],[2]])('mismatch %i', n => {
                f(n);
                expect(n).toBe(3);
            });
            test.failing('promise', () => expect(Promise.resolve(2)).resolves.toBe(3));
            test.failing('history', () => expect(f).toHaveBeenCalledTimes(3));
            test.failing('snapshot', () => expect('a').toMatchInlineSnapshot('"b"'));
            test.failing('unexpected pass', () => expect(1).toBe(1));
            test.failing('unsupported', () => expect(2).toUnknownMethod());
            test.failing('api', () => jest.unknown());
            test.failing('timeout', done => {}, 10);
            test.failing('missing baseline', () => expect(4).toMatchSnapshot());
            test.failing('unsupported comparison', () => expect(new WeakMap()).toEqual(new WeakMap()));
            test('all callbacks ran', () => expect(f.mock.calls).toEqual([[1],[2]]));
        """)
        for args in [(), ("--stdin",)]:
            report = self.check(6, 6, args=args)
            for message, part in zip(report["errors"], ["unexpected pass", "Unsupported Jest matcher", "unsupported",
                                                         "timed out", "Missing Jest snapshot", "Unsupported"]):
                self.assertIn(part, message)

    def test_inherited_accessors_restore_in_either_order(self):
        self.write("properties.test.js", """
            test.each(['get', 'set'])('restore %s first', side => {
                const proto = { get key() { return this.value; }, set key(n) { this.value = n; } };
                const obj = Object.create(proto);
                const spies = {get:jest.spyOn(obj,'key','get'), set:jest.spyOn(obj,'key','set')};
                obj.key=4;
                expect(obj.key).toBe(4);
                spies[side].mockRestore();
                obj.key=5;
                expect(obj.key).toBe(5);
                expect(spies[side === 'get' ? 'set' : 'get']).toHaveBeenCalledTimes(2);
                jest.restoreAllMocks();
                expect(Object.hasOwn(obj,'key')).toBe(false);
                expect(obj.key).toBe(5);
            });
            test('mock identity', () => {
                const obj={method(x){return x}};
                const spy=jest.spyOn(obj,'method');
                expect(spy.name).toBe('mockConstructor');
                expect(spy.getMockName()).toBe('jest.fn()');
                spy.mockName('custom').mockReset();
                expect(spy.getMockName()).toBe('jest.fn()');
            });
        """)
        self.check(3)

    def test_snapshot_keys_and_template_variables(self):
        self.write("names.test.js", """
            test.each([{'count(*)':1,count:0,child:null}])('row $count(*) $child.id $#', row => {
                expect(expect.getState().currentTestName).toBe('row 1 null 0');
            });
            test.each([[{z:{value:1},a:2}]])('%p', row => {
                expect(expect.getState().currentTestName).toBe('{"a": 2, "z": [Object]}');
            });
            test.each([[[1n,2]]])('json %j', row => {
                expect(expect.getState().currentTestName).toBe('json ["1n",2]');
            });
            test('asymmetric snapshots', () => {
                expect(expect.arrayOf(expect.any(Number))).toMatchInlineSnapshot("ArrayOf Any<Number>");
                expect(expect.not.closeTo(3,4)).toMatchInlineSnapshot("NumberNotCloseTo 3 (4 digits)");
            });
        """)
        self.check(4)

    def test_real_timer_controls_warn_and_do_not_fake_the_clock(self):
        self.write("warn.test.js", """
            test('warn', () => {
                jest.useRealTimers();
                expect(jest.runAllTimers()).toBe(jest);
                expect(jest.getTimerCount()).toBe(0);
                expect(() => jest.runAllImmediates()).toThrow('legacy fake timers');
                expect(null).toEqual(expect.any(Object));
                expect('str').toEqual(expect.arrayContaining([]));
                expect({}).not.toEqual(expect.arrayContaining(['missing']));
            });
        """)
        report = self.check(1)
        self.assertIn("without fake timers", " ".join(report["logs"]))


if __name__ == "__main__":
    unittest.main()
