"""Compare Promise methods with Node and exercise both BloodJS entry points."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class PromiseMethods(unittest.TestCase):
    def check(self, source, failure=None, large=False, framework="vitest"):
        with TemporaryDirectory() as root:
            case = Path(root) / "promise.test.mjs"
            case.write_text(f'import {{ test, expect }} from "{framework}";\n' + source,
                            encoding="utf-8")
            for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, large=large):
                    proc = subprocess.run(
                        [ROOT / binary, mode, "--serial", "--json",
                         *(["--large"] if large else []), case], cwd=root,
                        env={**os.environ, "PATH": "", "HOME": root},
                        capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(proc.returncode, int(bool(failure)), proc)
                    report = json.loads(proc.stdout)
                    self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                                     ["bloodjs", int(not failure), int(bool(failure)), 0], report)
                    if failure:
                        self.assertIn(failure, str(report["errors"]))

    def compare(self, body):
        if not NODE:
            self.skipTest("Node is required for differential tests")
        fn = "async function probe() {\n" + body + "\n}\n"
        result = subprocess.run(
            [NODE, "--input-type=module", "-e", fn + "console.log(JSON.stringify(await probe()))"],
            capture_output=True, text=True, timeout=10, check=True,
        )
        expected = json.dumps(json.loads(result.stdout))
        self.check(fn + 'test("Node parity", async () => { expect(await probe()).toEqual('
                   + expected + '); });')

    def test_metadata_and_invocation(self):
        self.compare("""
            const p = Promise.resolve(4);
            const proto = Promise.prototype;
            const {then, catch: recover, finally: cleanup} = proto;
            const bound = then.bind(p, n => n + 5);
            const events = [];
            const add = n => n + 1;
            const clean = () => events.push("cleanup");
            const values = [proto.constructor === Promise, proto[Symbol.toStringTag],
                p[Symbol.toStringTag], p.then === then, p.catch === recover, p.finally === cleanup,
                then.name, then.length, recover.name, recover.length, cleanup.name, cleanup.length,
                bound.name, bound.length];
            values.push(await p.then(add), await then.call(p, add), await then.apply(p, [add]),
                await bound(), await recover.call(Promise.reject(1), add),
                await recover.apply(Promise.reject(2), [add]),
                await recover.bind(Promise.reject(3))(add),
                await cleanup.call(p, clean), await cleanup.apply(p, [clean]),
                await cleanup.bind(p)(clean));
            return [values, events];
        """)

    def test_generic_receivers(self):
        self.compare("""
            const proto = Promise.prototype;
            const seen = [];
            const obj = {then(ok, bad) {
                seen.push(this === obj, typeof ok, typeof bad);
                return bad("reason");
            }};
            const caught = proto.catch.call(obj, x => x + "!");
            try { await proto.finally.apply(obj, [() => seen.push("done")]); }
            catch (e) { seen.push(e); }
            const value = await proto.finally.bind({then(ok) { return ok(9); }})(() => 2);
            const then = proto.then;
            try { then.call(obj); } catch (e) { seen.push(e.name, e.message); }
            try { then(); } catch (e) { seen.push(e.name, e.message); }
            try { proto.then(); } catch (e) { seen.push(e.name, e.message); }
            return [caught, value, seen];
        """)

    def test_try(self):
        if not NODE or subprocess.call([NODE, "-e", "process.exit(typeof Promise.try === 'function' ? 0 : 1)"]):
            self.skipTest("Node with Promise.try is required")
        self.compare("""
            const events = [Promise.try.name, Promise.try.length];
            const p = Promise.try((x, y) => { events.push("sync"); return x + y; }, 4, 7);
            events.push("after");
            events.push(await p);
            const inner = Promise.resolve(8);
            const outer = Promise.try(() => inner);
            events.push(inner !== outer, await outer);
            events.push(await Promise.try(() => ({then(resolve) { resolve(12); }})));
            const reason = new Error("original");
            const rejected = Promise.try(() => { throw reason; });
            const invalid = Promise.try(42);
            try { await rejected; } catch (e) { events.push(e === reason); }
            try { await invalid; } catch (e) { events.push(e.name); }
            try { Promise.try.call(null, () => 1); } catch (e) { events.push(e.name, e.message); }
            try { Promise.try.call({}, () => 1); } catch (e) { events.push(e.name); }
            class P extends Promise {}
            const sub = Promise.try.call(P, () => 42);
            events.push(sub instanceof P, await sub);
            function Custom(executor) {
                executor(x => this.result = x, e => this.failure = e);
            }
            events.push(Promise.try.call(Custom, () => 5).result);
            events.push(Promise.try.call(Custom, () => { throw reason; }).failure === reason);
            return events;
        """)

    def test_bun_non_callable_handlers(self):
        self.check("""
            test("pass through", async () => {
                const p = Promise.try(() => 5);
                expect(await Promise.prototype.then.call(p, null, () => 1)).toBe(5);
                expect(await p.finally(false)).toBe(5);
                expect(await p.finally(() => 9)).toBe(5);
            });
        """, framework="bun:test")

    def test_failure_propagation(self):
        self.check("""
            test("reject", async () => {
                await Promise.prototype.finally.call(Promise.try(() => 1), () => {
                    throw new Error("intentional cleanup failure");
                });
            });
        """, "intentional cleanup failure")

    def test_timer_budgets(self):
        source = 'test("timer", done => { setTimeout(done, 5100); }, 0);'
        self.check(source, "five-second file limit", framework="bun:test")
        self.check(source, large=True, framework="bun:test")
        self.check(source.replace("5100", "61000"), "sixty-second file limit",
                   large=True, framework="bun:test")
