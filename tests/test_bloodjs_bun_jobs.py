"""Bun promise jobs are scoped to one callback and its existing deadline."""

import json
import subprocess
import unittest

if __package__:
    from . import test_bloodjs_bun
else:
    import test_bloodjs_bun


class BunJobs(unittest.TestCase):
    setUp = test_bloodjs_bun.BloodBunMocks.setUp
    check = test_bloodjs_bun.BloodBunMocks.check

    def test_recycled_heap_slots_do_not_discard_setup_spies_before_teardown(self):
        # The first body leaves free slots below a live object. A later
        # beforeEach can allocate two spies without growing the heap.
        self.check("""
const source = { read() { return 7 }, write(x) { return x }, close() { return true } };
let a, b, c;
beforeEach(() => {
    a = spyOn(source, "read");
    b = spyOn(source, "write");
    c = spyOn(source, "close");
});
afterEach(() => {
    a.mockRestore();
    b.mockRestore();
    c.mockRestore();
});
for (let i=0; i<32; i++) {
    test("round "+i, () => {
        if (i%2===0) {
            for (let j=0; j<3200; j++) { const temp={i,j,pair:[j,j+1]}; if (j % 125 === 0) globalThis.last=temp; }
        }
        expect(i).toBe(i);
    });
}
        """, 32, header='import {test, expect, spyOn, beforeEach, afterEach} from "bun:test";\n')

    def test_bun_object_and_string_matchers(self):
        self.check(r"""
            test("keys", () => {
                const proto = {inherited: 4};
                const x = Object.create(proto);
                x.one = 1; x.two = 2;
                Object.defineProperty(x,"hidden",{value:3});
                const k = Symbol("id");
                x[k] = 4;
                expect(x).toContainKey("one");
                expect(x).toContainKey(k);
                expect(x).toContainKey("hidden");
                expect(x).not.toContainKey("inherited");
                expect(x).toContainKeys(["one"]);
                expect(x).toContainAnyKeys(["two","other"]);
                expect(x).not.toContainAllKeys(["one"]);
                expect(x).toContainAllKeys(["two","one"]);
                expect(x).not.toContainAllKeys(["one","one"]);
                expect([2,4]).toContainKey(0);
            });
            test("values", () => {
                const x = {one: {v:3}, two: NaN};
                expect(x).toContainValue({v:3});
                expect(x).toContainValue(NaN);
                expect(x).toContainValues([{v:3}]);
                expect(x).toContainAnyValues([0, {v:3}]);
                expect(x).toContainAllValues([NaN,{v:3}]);
                expect(x).not.toContainAllValues([NaN]);
                expect({n:4}).toContainValue(expect.any(Number));
                expect({a:1,b:2}).toContainAllValues([1,1]);
                expect({n:1}).not.toContainAnyValues([]);
            });
            test("empty", () => {
                expect({}).toBeEmptyObject();
                expect([]).toBeEmptyObject();
                expect(new Map()).not.toBeEmptyObject();
                expect(null).not.toBeEmptyObject();
                expect({x:undefined}).not.toBeEmptyObject();
                expect(Object.create({n:1})).toBeEmptyObject();
            });
            test("string counts", () => {
                expect("ababab").toIncludeRepeated("ab",3);
                expect("ababab").not.toIncludeRepeated("ab",2);
                expect("aaa").toIncludeRepeated("aa",1);
                expect("ab").toIncludeRepeated("x",0);
                expect("a\t b\n").toEqualIgnoringWhitespace("ab");
                expect("a\u00a0b").not.toEqualIgnoringWhitespace("ab");
            });
        """, 4)

    def test_bun_collection_mismatches_are_observable(self):
        data = self.check("""
            test("wrong key", () => expect({x:1}).toContainKey("y"));
            test("wrong value", () => expect({x:1}).toContainAnyValues([2,3]));
            test("extra key", () => expect({x:1,y:2}).toContainAllKeys(["x"]));
            test("repeat count", () => expect("aaa").toIncludeRepeated("aa",2));
            test("content", () => expect("a b").toEqualIgnoringWhitespace("a c"));
            test("wrong empty", () => expect({x:0}).toBeEmptyObject());
        """, 0, 6)
        for actual, name in zip(data["errors"], ["toContainKey", "toContainAnyValues",
                "toContainAllKeys", "toIncludeRepeated", "toEqualIgnoringWhitespace", "toBeEmptyObject"]):
            self.assertIn(name, actual)
            self.assertNotIn("Unsupported", actual)

    def test_preset_is_explicit(self):
        self.case.write_text("""
            test.failing("intentional", async () => {
                await new Promise(resolve => process.nextTick(resolve));
                expect(false).toBeTrue();
            });
            test("ordinary", async () => { await Bun.sleep(0); });
        """)
        for flags, status in [([], 1), (["--framework=bun"], 0), (["--framework", "bun"], 0)]:
            proc = subprocess.run([test_bloodjs_bun.ROOT / "bloodjs", "--test", "--json",
                                   *flags, self.case], cwd=self.root, env=self.env,
                                  text=True, capture_output=True, timeout=10)
            self.assertEqual(proc.returncode, status, proc)
            data = json.loads(proc.stdout)
            self.assertEqual(data["engine"], "bloodjs")
            self.assertEqual(data["passed"], 0 if status else 2, data)

    def test_executor_reaction_order_and_shared_identity(self):
        self.check("""
            test("await", async () => {
                const trace = [];
                const p = new Promise((resolve, reject) => {
                    trace.push("executor");
                    setImmediate(() => {
                        trace.push("job");
                        resolve(7);
                        reject(99);
                        queueMicrotask(() => trace.push("late"));
                    });
                });
                p.then(n => trace.push(n));
                expect(Promise.resolve(p)).toBe(p);
                expect(trace).toEqual(["executor"]);
                expect(await p).toBe(7);
                expect(trace).toEqual(["executor", "job", 7]);
                await Bun.sleep(1);
                expect(trace).toEqual(["executor", "job", 7, "late"]);
                const f = mock().mockResolvedValue(8);
                expect(await f().then(n => n + 1).then(n => n * 2)).toBe(18);
                expect(await f.mock.results[0].value).toBe(8);
            });
            test("returned", () => new Promise(resolve => setTimeout(resolve, 1, 23))
                .then(n => expect(n).toBe(23)));
            test("done", done => { Promise.resolve().then(() => done()); });
        """, 3)

    def test_unreturned_promise_matchers_hold_only_their_own_case(self):
        data = self.check("""
            test("unreturned resolves", () => {
                let ready = false;
                const actual = new Promise(resolve => setTimeout(() => {
                    ready = true;
                    resolve(7);
                }, 1));
                const result = expect(actual).resolves.toBe(7);
                expect(result).toBeInstanceOf(Promise);
                expect(ready).toBe(false);
            });
            test("unreturned rejects", () => {
                const actual = new Promise((_, reject) => {
                    setTimeout(() => reject({code: "timeout"}), 1);
                });
                expect(actual).rejects.toMatchObject({code: "timeout"});
            });
            test("several", async () => {
                expect(Bun.sleep(1).then(() => "early")).resolves.toBe("early");
                expect(Bun.sleep(3).then(() => "late")).resolves.toBe("late");
            });
            test("wrong value", () => {
                expect(Bun.sleep(1).then(() => 4)).resolves.toBe(5);
            });
            test("recovered", async () => {
                const check = expect(Bun.sleep(1).then(() => 1)).resolves.toBe(2);
                const x = await check.catch(() => "caught");
                expect(x).toBe("caught");
            });
            test("following", () => expect(true).toBe(true));
        """, 5, 1)
        self.assertIn("wrong value", data["errors"][0])
        self.assertIn("toBe", data["errors"][0])
        self.assertNotIn("pending Bun timer", data["errors"][0])

    def test_package_manager_pin_selects_the_bun_matcher_contract(self):
        code = """
            test("nested failure", () => {
                let ready = false;
                const actual = new Promise((_, reject) => setTimeout(() => {
                    ready = true;
                    reject(new Error("delayed"));
                }, 1));
                const result = expect(actual).rejects.toThrow("delayed");
                expect(ready).toBe(true);
                expect(result).toBeUndefined();
            });
            test("bad", () => {
                const actual = new Promise(resolve => setTimeout(() => resolve(3), 1));
                expect(actual).resolves.toBe(4);
            });
            test("after", () => expect(true).toBe(true));
        """
        for manager, bad in [("bun@1.3.6", 1), ("bun@1.4.5", 1), ("bun@1.5.0", 2),
                             ("bun@1.4.x", 2), ("pnpm@1.4.5", 2)]:
            with self.subTest(manager=manager):
                (self.root / "package.json").write_text(json.dumps({"packageManager": manager}))
                data = self.check(code, 3-bad, bad)
                self.assertIn("bad", data["errors"][-1])

    def test_losing_promise_does_not_invalidate_a_completed_matcher(self):
        code = """
            function finished(outcome) {
                const abandoned = new Promise(() => {});
                const timeout = new Promise((_, reject) => {
                    setTimeout(() => reject({code:outcome}), 1);
                });
                return Promise.race([abandoned, timeout]);
            }
            test("deadline", () => {
                expect(finished("timeout")).rejects.toMatchObject({code:"timeout"});
            });
            test("wrong reason", () => {
                expect(finished("other")).rejects.toMatchObject({code:"timeout"});
            });
            test("later", () => expect(1).toBe(1));
        """
        for manager in ("bun@1.4.5", "bun@1.5.0"):
            with self.subTest(manager=manager):
                (self.root / "package.json").write_text(json.dumps({"packageManager": manager}))
                data = self.check(code, 2, 1)
                self.assertIn("wrong reason", data["errors"][0])
                self.assertIn("toMatchObject", data["errors"][0])

    def test_dangling_promise_matcher_cannot_pass(self):
        data = self.check("""
            test("unresolved", async () => {
                expect(new Promise(() => {})).resolves.toBe(7);
            });
            test("other timer", () => {
                expect(Promise.resolve(2)).resolves.toBe(2);
                setTimeout(() => {}, 30);
            });
            test("after", () => expect(1).toBe(1));
        """, 1, 2)
        self.assertIn("did not settle", data["errors"][0])
        self.assertIn("pending Bun timer", data["errors"][1])

    def test_rejections_reach_the_observer(self):
        data = self.check("""
            test("recover", async () => {
                const reason = new Error("planned");
                const failed = new Promise(() => { throw reason; });
                const value = await failed.catch(error => {
                    expect(error).toBe(reason);
                    return "recovered";
                });
                expect(value).toBe("recovered");
                expect(await Promise.reject(reason).then(undefined, e => e)).toBe(reason);
            });
            test("reject", () => new Promise((resolve, reject) => process.nextTick(reject, "tick error")));
            test("assertion", () => Promise.resolve(7).then(n => expect(n).toBe(8)));
            test("unhandled", () => { Promise.resolve().then(() => { throw "unobserved"; }); });
            test("done error", done => {
                setImmediate(() => { Promise.resolve().then(() => done(Error("from job"))); });
            });
            test("after", () => expect(1).toBe(1));
        """, 2, 4)
        for error, part in zip(data["errors"], ["tick error", "toBe", "unobserved", "from job"]):
            self.assertIn(part, error)

    def test_limits_and_unsupported_jobs_cannot_be_expected_failures(self):
        data = self.check("""
            let touched = false;
            test.failing("deadline", async () => {
                await new Promise(resolve => setTimeout(() => { touched = true; resolve(); }, 100));
            }, 3);
            test.failing("no events", () => new Promise(() => {}));
            test.failing("executor", () => new Promise(resolve => { missingHost(); resolve(); }));
            test.failing("handler", () => Promise.resolve(1).then(() => missingHost()));
            test.failing("thenable", () => new Promise(resolve => resolve({then: () => {}})));
            test.failing("dropped", () => { new Promise(() => {}); });
            test("after", () => expect(touched).toBe(false));
        """, 1, 6)
        for error, part in zip(data["errors"], ["timed out", "did not settle", "missingHost",
                                                "missingHost", "did not settle", "Unsettled"]):
            self.assertIn(part, error)
