"""Differential checks for Node spies, property restoration and virtual time."""

import unittest

from node_test_context import IMPORTS, NodeContract


class NodeMocks(NodeContract):
    def test_function_calls_implementation_and_errors(self):
        self.compare("""
          test("spy", t => {
            const original = function add(a, b) { return a + b; };
            const fn = t.mock.fn(original, () => 10, {times: 2});
            assert.equal(fn.name, "add");
            assert.equal(fn.length, 2);
            fn.mock.mockImplementationOnce(() => 11, 1);
            const receiver = {};
            assert.equal(fn.call(receiver, 1, 2), 10);
            assert.equal(fn(3, 5), 11);
            assert.equal(fn(4, 6), 10);
            const calls = fn.mock.calls;
            assert.equal(calls[0].this, receiver);
            assert.deepEqual(calls[0].arguments, [1, 2]);
            assert.ok(calls[0].stack instanceof Error);
            assert.equal(Object.getPrototypeOf(calls[0]), null);
            assert.equal(calls[1].result, 11);
            assert.equal(calls[1].target, undefined);
            calls.length = 0;
            assert.equal(fn.mock.callCount(), 3);
            fn.mock.resetCalls();
            assert.equal(fn.mock.callCount(), 0);
            const error = Error("bad");
            fn.mock.mockImplementation(() => { throw error; });
            assert.throws(() => fn(), e => e === error);
            assert.equal(fn.mock.calls[0].error, error);
            fn.mock.restore();
            assert.equal(fn(2, 4), 6);
          });
          test("constructor", t => {
            class Item { constructor(price) { this.price = price; } }
            const Spy = t.mock.fn(Item);
            const obj = new Spy(7);
            assert.ok(obj instanceof Item && obj instanceof Spy);
            const [call] = Spy.mock.calls;
            assert.deepEqual(call.arguments, [7]);
            assert.equal(call.this, obj);
            assert.equal(call.target, Item);
            assert.equal(call.result, obj);
          });
        """, 2)

    def test_method_getter_setter_and_property(self):
        self.compare("""
          const key = "add";
          const symbol = Symbol("method");
          const obj = {
            [symbol]() { return 7; },
            n: 1, [key](initial) { return this.n + initial; },
            get doubled() { return this.n * 2; },
            set total(value) { this.n = value; }
          };
          const original = obj[key];
          test("method", t => {
            const spy = t.mock.method(obj, key, () => 9, {times:1});
            assert.equal(obj[key](2), 9);
            assert.equal(obj[key], original);
            assert.equal(spy.mock.callCount(), 1);
            const other = t.mock.method(obj, symbol);
            assert.equal(obj[symbol](), 7);
            assert.equal(other.mock.callCount(), 1);
            const getter = t.mock.getter(obj, "doubled", () => 14);
            const setter = t.mock.setter(obj, "total", function(value) { this.n = 2 * value; });
            obj.total = 3;
            assert.equal(obj.n, 6);
            assert.equal(obj.doubled, 14);
            assert.equal(getter.mock.calls[0].this, obj);
            assert.deepEqual(setter.mock.calls[0].arguments, [3]);
            t.after(() => assert.equal(obj.doubled, 14));
          });
          test("restored", t => {
            assert.equal(obj.doubled, 12);
            obj.total = 5;
            assert.equal(obj.n, 5);
            const alias = t.mock.property(obj, "n", 12);
            assert.equal(obj.n, 12);
            obj.n = 7;
            alias.mock.mockImplementationOnce(8);
            assert.equal(alias.n, 8);
            assert.equal(obj.n, 7);
            assert.deepEqual(alias.mock.accesses.map(a => [a.type, a.value]),
              [["get",12], ["set",7], ["get",8], ["get",7]]);
            alias.mock.resetAccesses();
            assert.equal(alias.mock.accessCount(), 0);
          });
          test("restored again", () => assert.equal(obj.n, 5));
        """, 3)

    def test_node_clock_deadlines_and_cleanup(self):
        self.compare("""
          const RealDate = Date, realTimeout = setTimeout;
          test("clock", t => {
            const {timers} = t.mock;
            timers.enable({now:new Date(30)});
            const calls = [];
            const note = name => (...args) => calls.push([name, Date.now(), args]);
            const dropped = setTimeout(note("lost"), 10);
            assert.equal(dropped.ref().unref().hasRef(), true);
            clearTimeout(dropped);
            setTimeout(note("later"), 20, 1);
            const repeat = setInterval(note("repeat"), 5, 2);
            setTimeout(note("early"), 8, 3);
            setImmediate(note("immediate"), 4);
            clearImmediate(setImmediate(note("dropped")));
            timers.tick(15);
            assert.deepStrictEqual(calls, [
              ["immediate",45,[4]],["repeat",45,[2]],["early",45,[3]],
              ["repeat",45,[2]],["repeat",45,[2]]
            ]);
            clearInterval(repeat);
            timers.runAll();
            assert.deepEqual(calls.at(-1), ["later", 50, [1]]);
            assert.equal(+new Date(), 50);
            assert.equal(+new Date(5), 5);
            assert.ok(new Date() instanceof RealDate);
            setTimeout(note("never"), 200);
            t.after(() => assert.equal(Date.now(), 50));
          });
          test("real", () => {
            assert.equal(Date, RealDate);
            assert.equal(setTimeout, realTimeout);
          });
        """, 2)

    def test_mock_date_identity_validation_and_saved_references(self):
        self.compare("""
          const Original = Date;
          test("mock clock", t => {
            const clock = t.mock.timers;
            assert.throws(() => clock.enable({now: NaN}), {code: "ERR_INVALID_ARG_VALUE"});
            assert.equal(Date, Original);
            clock.enable({now: 42, apis: ["Date"]});
            const MockDate = Date, now = Date.now;
            assert.equal(Date.isMock, true);
            assert.equal(Date.length, Original.length);
            assert.equal(Date.toString(), Original.toString());
            assert.deepEqual(Object.keys(Date), ["toString", "isMock"]);
            assert.ok(Object.hasOwn(Date, "parse"));
            assert.ok(Object.hasOwn(Date, "UTC"));
            assert.equal(Date.parse, Original.parse);
            assert.equal(Date.UTC, Original.UTC);
            assert.equal(now(), 42);
            assert.ok(new Original() instanceof MockDate);
            clock.reset();
            assert.equal(Date, Original);
            assert.equal(now(), 0);
            clock.enable({now: new Date(500), apis: ["Date"]});
            clock.tick(12);
            assert.equal(now(), 512);
            assert.equal(new MockDate().getTime(), 512);
            assert.equal(new MockDate(25).getTime(), 25);
          });
        """, 1)

    def test_partial_clock_jumps_and_horizon(self):
        self.compare("""
          test("clock", t => {
            const interval = setInterval;
            const timers = t.mock.timers;
            timers.enable({apis:["Date","setTimeout"], now:50});
            assert.equal(setInterval, interval);
            const calls = [];
            setTimeout(() => {
              calls.push(Date.now());
              setTimeout(() => calls.push(Date.now()), 50);
            }, 2);
            setTimeout(() => calls.push(Date.now()), 10);
            timers.runAll();
            assert.deepEqual(calls, [60,60]);
            timers.runAll();
            assert.deepEqual(calls, [60,60,110]);
            setTimeout(() => calls.push(Date.now()), 10);
            timers.setTime(300);
            assert.equal(calls.length, 3);
            timers.tick(0);
            assert.equal(calls.at(-1), 300);
            timers.reset();
            timers.enable({apis:["Date"]});
            timers.tick();
            assert.equal(Date.now(), 1);
          });
        """, 1)

    def test_invalid_operations_and_global_tracker(self):
        self.compare("""
          import { mock } from "node:test";
          test("arguments", t => {
            assert.throws(() => t.mock.fn(2), {code:"ERR_INVALID_ARG_TYPE"});
            assert.throws(() => t.mock.fn({times:0}), {code:"ERR_OUT_OF_RANGE"});
            assert.throws(() => t.mock.method({}, "x"), {code:"ERR_INVALID_ARG_VALUE"});
            const fn = t.mock.fn();
            fn();
            assert.throws(() => fn.mock.mockImplementationOnce(() => {}, 0),
              {code:"ERR_OUT_OF_RANGE"});
            assert.throws(() => t.mock.timers.tick(), {code:"ERR_INVALID_STATE"});
            assert.throws(() => t.mock.timers.enable({apis:["invalid"]}),
              {code:"ERR_INVALID_ARG_VALUE"});
            t.mock.timers.enable({apis:["Date"]});
            assert.throws(() => t.mock.timers.enable(), {code:"ERR_INVALID_STATE"});
            assert.throws(() => t.mock.timers.tick(-1), {code:"ERR_INVALID_ARG_VALUE"});
          });
          test("tracker", () => {
            const fn = mock.fn(() => 4, () => 5);
            assert.equal(fn(), 5);
            mock.restoreAll();
            assert.equal(fn(), 4);
            fn.mock.mockImplementation(() => 33);
            mock.reset();
            assert.equal(fn(), 4);
            assert.equal(fn.mock.callCount(), 3);
            fn.mock.mockImplementation(() => 88);
            mock.restoreAll();
            assert.equal(fn(), 88);
          });
        """, 2)

    def test_failure_does_not_leave_mock_globals_in_later_files(self):
        self.file.write_text(IMPORTS + """
          const obj = {name: () => "real"};
          const realDate = Date;
          test("fault", t => {
            t.mock.method(obj, "name", () => "fake");
            t.mock.timers.enable({now:30});
            t.mock.timers.tick(2);
            t.assert.strictEqual(Date.now(), 31);
          });
          test("cleanup", t => {
            t.assert.equal(obj.name(), "real");
            t.assert.equal(Date, realDate);
          });
          test("global", t => { test.mock.timers.enable({now:1}); });
        """)
        (self.root / "other.test.mjs").write_text(IMPORTS + """
          test("real", t => t.assert.ok(Date.now() > 1000));
        """)
        [report] = self.native("--no-isolate", failed=1)
        self.assertEqual((report["passed"], report["skipped"]), (3, 0), report)
        self.assertIn("fault: AssertionError", report["errors"][0])
        reports = self.native("--stdin", "--hot", stdin="\n\n", failed=1)
        self.assertEqual([r["passed"] for r in reports], [3, 3])

    def test_deadline_is_independent_of_virtual_clock(self):
        self.file.write_text(IMPORTS + """
          test("pending", {timeout: 10}, t => {
            t.mock.timers.enable();
            return new Promise(resolve => setTimeout(resolve, 2));
          });
          test("after", t => t.assert.ok(Date.now() > 1000));
        """)
        [report] = self.native(self.file, failed=1)
        self.assertEqual(report["passed"], 1)
        self.assertIn("pending: Error: test timed out", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
