"""Self-contained differential tests for Vitest API, Error cause, async timers,
Web Storage, sv-SE Intl formatting, hoisted mock helpers, spy mocks, and stubEnv."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
HEADER = "import { afterEach, describe, expect, it, test, vi } from 'vitest';\n"


class BloodjsVitestApiBatchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, source):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def run_bjs(self, files, expected_counts, extra=()):
        result = subprocess.run(
            [str(BLOODJS), "--test", "--json", *extra, *files],
            cwd=self.dir,
            capture_output=True,
            text=True,
            timeout=30,
        )
        summary = json.loads(result.stdout)
        self.assertEqual(
            (summary["passed"], summary["failed"], summary["skipped"]),
            expected_counts,
            summary,
        )
        self.assertEqual(result.returncode, 0 if expected_counts[1] == 0 else 1, summary)
        return summary

    def test_expect_type_of_and_assert_type(self):
        self.write(
            "types.test.ts",
            """
            import { assertType, expect, expectTypeOf, test } from 'vitest';
            test('expectTypeOf chain and terminal return values', () => {
                expect(expectTypeOf(3).toBeNumber()).toBe(true);
                expect(expectTypeOf('a').toEqualTypeOf('b')).toBe(true);
                expect(expectTypeOf(1).not.toBeString()).toBe(true);
                expect(expectTypeOf(() => 'hi').returns.toBeString()).toBe(true);
                expect(expectTypeOf((x: number) => x).parameter(0).toBeNumber()).toBe(true);
                expect(expectTypeOf({ a: 1 }).toHaveProperty('a').toBeNumber()).toBe(true);
                expect(expectTypeOf({ a: 1 }).toMatchObjectType().toBeObject()).toBe(true);
                expect(expectTypeOf(1).branded.toEqualTypeOf(1)).toBe(true);
                expect(expectTypeOf(1).extract().toBeNumber()).toBe(true);
                expect(expectTypeOf(1).exclude().toBeNumber()).toBe(true);
                expect(expectTypeOf(1).resolves.toBeNumber()).toBe(true);
                expect(expectTypeOf([1]).items.toBeNumber()).toBe(true);
                expect(expectTypeOf(1).guards.toBeNumber()).toBe(true);
                expect(expectTypeOf(1).asserts.toBeNumber()).toBe(true);
                expect(expectTypeOf(1).then).toBeUndefined();
                expect(assertType(123)).toBeUndefined();
            });
            """,
        )
        self.run_bjs(["types.test.ts"], (1, 0, 0))

    def test_error_cause_matches_node(self):
        script = """
        const root = new TypeError('inner');
        const err = new Error('outer', { cause: root });
        const withUndef = new Error('u', { cause: undefined });
        const plain = new Error('plain');
        const nonObj = new RangeError('r', 'ignored');
        class CustomError extends Error {
            constructor(msg, opts) { super(msg, opts); }
        }
        const sub = new CustomError('sub', { cause: 99 });
        const out = [
            err.message,
            err.cause === root,
            Object.hasOwn(err, 'cause'),
            'cause' in err,
            Object.keys(err),
            Object.hasOwn(withUndef, 'cause'),
            withUndef.cause === undefined,
            Object.hasOwn(plain, 'cause'),
            'cause' in plain,
            Object.hasOwn(nonObj, 'cause'),
            sub.message,
            sub.cause,
            Object.hasOwn(sub, 'cause'),
            Object.keys(sub),
        ];
        console.log(JSON.stringify(out));
        """
        node = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        bjs = subprocess.run([str(BLOODJS), "-e", script], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(bjs.stdout), json.loads(node.stdout))

    def test_hanging_promise_vs_real_failures(self):
        self.write(
            "hanging.test.ts",
            HEADER
            + """
            it('allows deliberately hanging promise when callback returns', () => {
                const p = new Promise(() => {});
                expect(typeof p.then).toBe('function');
            });
            it('allows Promise.race losing cleared timeout', async () => {
                let timer;
                const result = await Promise.race([
                    Promise.resolve('fast'),
                    new Promise((resolve) => { timer = setTimeout(() => resolve('slow'), 10000); }),
                ]);
                clearTimeout(timer);
                expect(result).toBe('fast');
            });
            it('still fails on awaited hanging promise', async () => {
                await new Promise(() => {});
            });
            it('still fails on unhandled rejection', async () => {
                Promise.reject(new Error('boom'));
                await Promise.resolve();
            });
            """,
        )
        summary = self.run_bjs(["hanging.test.ts"], (2, 2, 0))
        self.assertIn("did not settle", summary["errors"][0])
        self.assertIn("boom", summary["errors"][1])

    def test_hoisted_function_and_pure_container_in_vi_mock(self):
        self.write("dep.ts", "export const register = (_cb: any) => 'real';\n")
        self.write(
            "hoist.test.ts",
            HEADER
            + """
            import { register } from './dep';
            const captured = { fn: null as any };
            function makeRegister(key: 'fn') {
                return (cb: any) => { captured[key] = cb; return 'mocked'; };
            }
            vi.mock('./dep', () => ({
                register: makeRegister('fn'),
            }));
            test('mock helper shares live container', () => {
                const cb = () => 42;
                expect(register(cb)).toBe('mocked');
                expect(captured.fn).toBe(cb);
                expect(captured.fn()).toBe(42);
            });
            """,
        )
        self.run_bjs(["hoist.test.ts"], (1, 0, 0))

    def test_advance_timers_by_time_async_and_unawaited_real_timer(self):
        self.write(
            "timers.test.ts",
            HEADER
            + """
            afterEach(() => { vi.useRealTimers(); });
            it('flushes microtasks between timer ticks', async () => {
                vi.useFakeTimers();
                const log: string[] = [];
                const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));
                const work = (async () => {
                    log.push('start');
                    await delay(100);
                    log.push('t1');
                    await delay(200);
                    log.push('t2');
                    return 'done';
                })();
                const ret = await vi.advanceTimersByTimeAsync(100);
                expect(ret).toBe(vi);
                expect(log).toEqual(['start', 't1']);
                await vi.advanceTimersByTimeAsync(200);
                expect(await work).toBe('done');
                expect(log).toEqual(['start', 't1', 't2']);
            });
            it('runAllTimersAsync drains chained async timers', async () => {
                vi.useFakeTimers();
                let count = 0;
                const step = async (n: number) => {
                    await new Promise((r) => setTimeout(r, 50));
                    count++;
                    if (n > 1) await step(n - 1);
                };
                const p = step(3);
                await vi.runAllTimersAsync();
                await p;
                expect(count).toBe(3);
            });
            it('does not hang on unawaited long real timer canceled in afterEach', () => {
                const id = setTimeout(() => {}, 135000);
                expect(typeof id).toBe('number');
                clearTimeout(id);
            });
            """,
        )
        self.run_bjs(["timers.test.ts"], (3, 0, 0))

    def test_vi_mock_spy_option_preserves_impl_and_records_calls(self):
        self.write(
            "math.ts",
            "export function add(a: number, b: number) { return a + b; }\nexport const TAG = 'v1';\n",
        )
        self.write(
            "spy.test.ts",
            HEADER
            + """
            import { add, TAG } from './math';
            vi.mock('./math', { spy: true });
            test('spy mock calls real impl and records results', () => {
                expect(TAG).toBe('v1');
                expect(add(2, 3)).toBe(5);
                expect(add(10, 20)).toBe(30);
                const spy = vi.mocked(add);
                expect(spy).toHaveBeenCalledTimes(2);
                expect(spy.mock.calls).toEqual([[2, 3], [10, 20]]);
                expect(spy.mock.results[0]).toEqual({ type: 'return', value: 5 });
                expect(spy.mock.results[1]).toEqual({ type: 'return', value: 30 });
            });
            """,
        )
        self.run_bjs(["spy.test.ts"], (1, 0, 0))

    def test_web_storage_isolation_and_api(self):
        self.write(
            "storage_a.test.ts",
            HEADER
            + """
            test('localStorage and sessionStorage work independently', () => {
                expect(localStorage.length).toBe(0);
                expect(localStorage.getItem('missing')).toBeNull();
                expect(localStorage.key(0)).toBeNull();
                localStorage.setItem('a', 123 as any);
                localStorage.setItem('length', 'user-val');
                localStorage.setItem('getItem', 'not-a-method');
                expect(localStorage.getItem('a')).toBe('123');
                expect(localStorage.getItem('length')).toBe('user-val');
                expect(localStorage.getItem('getItem')).toBe('not-a-method');
                expect(localStorage.length).toBe(3);
                expect(localStorage.key(0)).toBe('a');
                expect(localStorage.key(1)).toBe('length');
                expect(localStorage.key(2)).toBe('getItem');
                expect(localStorage.key(3)).toBeNull();
                expect(sessionStorage.length).toBe(0);
                sessionStorage.setItem('a', 'sess');
                expect(sessionStorage.getItem('a')).toBe('sess');
                expect(localStorage.getItem('a')).toBe('123');
                expect('getItem' in localStorage).toBe(true);
                localStorage.removeItem('length');
                expect(localStorage.length).toBe(2);
                expect(localStorage.key(1)).toBe('getItem');
                localStorage.clear();
                expect(localStorage.length).toBe(0);
                expect(sessionStorage.length).toBe(1);
                localStorage.setItem('leaked', 'nope-next-file');
            });
            """,
        )
        self.write(
            "storage_b.test.ts",
            HEADER
            + """
            test('fresh storage per file', () => {
                expect(localStorage.length).toBe(0);
                expect(sessionStorage.length).toBe(0);
            });
            """,
        )
        self.run_bjs(["storage_a.test.ts", "storage_b.test.ts"], (2, 0, 0))

    def test_intl_sv_se_matches_node(self):
        script = """
        const d = new Date('2026-05-08T12:34:56.789Z');
        const out = [
            d.toLocaleDateString('sv-SE'),
            d.toLocaleTimeString('sv-SE', { timeZone: 'UTC' }),
            d.toLocaleString('sv-SE', { timeZone: 'UTC' }),
            new Intl.DateTimeFormat('sv-SE', { timeZone: 'UTC' }).resolvedOptions(),
            new Intl.DateTimeFormat('sv-SE', { month: 'numeric', day: 'numeric', timeZone: 'UTC' }).format(d),
            new Intl.DateTimeFormat('sv-SE', { year: 'numeric', month: 'numeric', timeZone: 'UTC' }).format(d),
            new Intl.DateTimeFormat('sv-SE', { dateStyle: 'short', timeZone: 'UTC' }).format(d),
            new Intl.DateTimeFormat('sv-SE', { dateStyle: 'medium', timeZone: 'UTC' }).format(d),
            new Intl.DateTimeFormat('sv-SE', { dateStyle: 'long', timeZone: 'UTC' }).format(d),
            new Intl.DateTimeFormat('sv-SE', { dateStyle: 'full', timeZone: 'UTC' }).format(d),
            new Intl.DateTimeFormat('sv-SE', { hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, timeZone: 'UTC' }).format(d),
        ];
        console.log(JSON.stringify(out));
        """
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node not found on PATH")
        env = dict(os.environ)
        env["TZ"] = "UTC"
        node = subprocess.run(
            [node_bin, "-e", script],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        bjs = subprocess.run(
            [str(BLOODJS), "-e", script],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(bjs.stdout), json.loads(node.stdout))

    def test_vi_stub_env_and_unstub_all_envs(self):
        self.write(
            "env.test.ts",
            HEADER
            + """
            afterEach(() => { vi.unstubAllEnvs(); });
            test('stubEnv sets, deletes, and restores', () => {
                expect(process.env.TEST_ONLY_VAR).toBeUndefined();
                vi.stubEnv('TEST_ONLY_VAR', 'hello');
                expect(process.env.TEST_ONLY_VAR).toBe('hello');
                vi.stubEnv('TEST_ONLY_VAR', 'world');
                expect(process.env.TEST_ONLY_VAR).toBe('world');
                vi.stubEnv('NODE_ENV', 'production');
                expect(process.env.NODE_ENV).toBe('production');
                vi.stubEnv('NODE_ENV', undefined as any);
                expect(process.env.NODE_ENV).toBeUndefined();
            });
            test('unstubAllEnvs restored previous state', () => {
                expect(process.env.TEST_ONLY_VAR).toBeUndefined();
                expect(process.env.NODE_ENV).toBe('test');
            });
            """,
        )
        self.run_bjs(["env.test.ts"], (2, 0, 0))


if __name__ == "__main__":
    unittest.main()
