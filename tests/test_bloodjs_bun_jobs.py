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
