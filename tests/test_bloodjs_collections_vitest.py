"""Self-contained differential tests for Map/Set.prototype.forEach, vi.waitFor,
vi.useFakeTimers(options), and vi.spyOn on inherited prototype methods."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE_ENV = dict(os.environ)
HEADER = "import { afterEach, describe, expect, it, test, vi } from 'vitest';\n"


class BloodjsCollectionsVitestTest(unittest.TestCase):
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

    def run_node_json(self, script):
        path = self.write("node_probe.mjs", script)
        result = subprocess.run(
            ["node", str(path)],
            cwd=self.dir,
            env=NODE_ENV,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def test_map_and_set_foreach_match_node(self):
        body = """
            const mapLog = [];
            const mapCtx = { tag: 'ctx' };
            const m = new Map([['a', 1], ['b', 2], [-0, 3], [NaN, 4]]);
            const retMap = m.forEach(function (v, k, ref) {
                mapLog.push([this.tag, Object.is(k, -0) ? '-0' : String(k), v, ref === m]);
            }, mapCtx);

            // Live mutation on Map: delete unvisited, overwrite unvisited, overwrite visited,
            // delete + re-add moves to end, add new entry during iteration.
            const liveMap = new Map([['a', 1], ['b', 2], ['c', 3], ['d', 4]]);
            const liveMapLog = [];
            liveMap.forEach((v, k) => {
                liveMapLog.push([k, v]);
                if (k === 'a') {
                    liveMap.delete('b');
                    liveMap.set('c', 30);
                    liveMap.delete('d');
                    liveMap.set('d', 40);
                    liveMap.set('e', 50);
                }
                if (k === 'c') {
                    liveMap.set('a', 10);
                }
            });

            // Clear + re-add on Map.
            const clearMap = new Map([['x', 1], ['y', 2]]);
            const clearMapLog = [];
            let cleared = false;
            clearMap.forEach((v, k) => {
                clearMapLog.push([k, v]);
                if (!cleared) {
                    cleared = true;
                    clearMap.clear();
                    clearMap.set('z', 9);
                }
            });

            // Delete current entry on Map.
            const delCurMap = new Map([['p', 1], ['q', 2], ['r', 3]]);
            const delCurLog = [];
            delCurMap.forEach((v, k) => {
                delCurLog.push([k, v]);
                if (k === 'q') delCurMap.delete('q');
            });

            // Set basic + thisArg + small->hash growth (>6 elements) + live mutation.
            const setLog = [];
            const s = new Set([1, 2, 3]);
            const retSet = s.forEach(function (v, v2, ref) {
                setLog.push([this.tag, v, v2, ref === s]);
                if (v === 1) {
                    s.delete(2);
                    s.add(4);
                    s.add(5);
                    s.add(6);
                    s.add(7);
                    s.add(8);
                }
                if (v === 3) {
                    s.delete(4);
                    s.add(4);
                }
            }, mapCtx);

            // Set delete + clear.
            const s2 = new Set(['a', 'b']);
            const s2Log = [];
            let sCleared = false;
            s2.forEach((v) => {
                s2Log.push(v);
                if (!sCleared) {
                    sCleared = true;
                    s2.clear();
                    s2.add('final');
                }
            });

            // Undefined thisArg when omitted.
            let defaultThis = 'unset';
            new Set([1]).forEach(function () { defaultThis = this; });

            // Subclasses.
            class MyMap extends Map {}
            class MySet extends Set {}
            const mm = new MyMap([['k', 42]]);
            const ms = new MySet(['item']);
            const subMapLog = [];
            const subSetLog = [];
            mm.forEach((v, k, ref) => subMapLog.push([k, v, ref === mm]));
            ms.forEach((v, v2, ref) => subSetLog.push([v, v2, ref === ms]));

            const out = {
                retMapIsUndef: retMap === undefined,
                retSetIsUndef: retSet === undefined,
                defaultThisIsUndef: defaultThis === undefined,
                mapLog,
                liveMapLog,
                clearMapLog,
                delCurLog,
                setLog,
                s2Log,
                subMapLog,
                subSetLog,
            };
        """
        node_out = self.run_node_json(f"'use strict';\n{body}\nconsole.log(JSON.stringify(out));")
        self.write(
            "collections.test.ts",
            HEADER
            + f"const EXPECTED = {json.dumps(node_out)};\n"
            + "test('Map/Set forEach matches Node semantics', () => {\n"
            + body
            + "\nexpect(out).toEqual(EXPECTED);\n});\n",
        )
        self.run_bjs(["collections.test.ts"], (1, 0, 0))

    def test_map_and_set_foreach_errors_and_limits(self):
        self.write(
            "errors.test.ts",
            HEADER
            + """
            test('non-callable callback throws TypeError', () => {
                expect(() => new Map().forEach(123)).toThrow(TypeError);
                expect(() => new Set().forEach(null)).toThrow(TypeError);
                expect(() => new Map().forEach()).toThrow(TypeError);
            });
            test('callback exception propagates', () => {
                const m = new Map([['a', 1]]);
                expect(() => m.forEach(() => { throw new RangeError('boom'); })).toThrow(RangeError);
                const s = new Set([1]);
                expect(() => s.forEach(() => { throw new Error('set boom'); })).toThrow('set boom');
            });
            """,
        )
        self.run_bjs(["errors.test.ts"], (2, 0, 0))

        self.write(
            "weak_errors.test.ts",
            HEADER
            + """
            test('WeakMap rejects forEach', () => { new WeakMap().forEach(() => {}); });
            test('WeakSet rejects forEach', () => { new WeakSet().forEach(() => {}); });
            """,
        )
        weak_summary = self.run_bjs(["weak_errors.test.ts"], (0, 2, 0))
        self.assertEqual(len(weak_summary["errors"]), 2)
        for error in weak_summary["errors"]:
            self.assertIn("TypeError: (intermediate value).forEach is not a function", error)

        self.write(
            "infinite.test.ts",
            HEADER
            + """
            test('infinite self-appending Map forEach hits VM limit', () => {
                const m = new Map([[0, 0]]);
                let n = 0;
                m.forEach(() => { n += 1; m.set(n, n); });
            });
            """,
        )
        summary = self.run_bjs(["infinite.test.ts"], (0, 1, 0))
        self.assertRegex(json.dumps(summary), r"limit")

    def test_vi_wait_for_real_and_fake_timers(self):
        self.write(
            "waitfor.test.ts",
            HEADER
            + """
            afterEach(() => { vi.useRealTimers(); });

            test('sync immediate success returns value', async () => {
                const value = await vi.waitFor(() => 42);
                expect(value).toBe(42);
                const undef = await vi.waitFor(() => { expect(1).toBe(1); });
                expect(undef).toBeUndefined();
            });

            test('sync retries until success with options object', async () => {
                let count = 0;
                const res = await vi.waitFor(() => {
                    count += 1;
                    if (count < 3) throw new Error('not yet ' + count);
                    return 'ready-' + count;
                }, { timeout: 500, interval: 15 });
                expect(res).toBe('ready-3');
                expect(count).toBe(3);
            });

            test('async retries until resolved', async () => {
                let count = 0;
                const res = await vi.waitFor(async () => {
                    count += 1;
                    if (count < 3) throw new Error('async wait ' + count);
                    return 'ok-' + count;
                }, 500);
                expect(res).toBe('ok-3');
            });

            test('timeout rejects with last thrown error', async () => {
                let count = 0;
                let caught = null;
                try {
                    await vi.waitFor(() => {
                        count += 1;
                        throw new Error('fail-' + count);
                    }, { timeout: 80, interval: 20 });
                } catch (err) {
                    caught = err;
                }
                expect(caught).toBeInstanceOf(Error);
                expect(caught.message).toBe('fail-' + count);
                expect(count).toBeGreaterThanOrEqual(2);
            });

            test('non-callable and invalid options reject with TypeError', async () => {
                let e1 = null;
                try { await vi.waitFor('nope'); } catch (err) { e1 = err; }
                expect(e1).toBeInstanceOf(TypeError);

                let e2 = null;
                try { await vi.waitFor(() => 1, 'bad'); } catch (err) { e2 = err; }
                expect(e2).toBeInstanceOf(TypeError);

                let e3 = null;
                try { await vi.waitFor(() => 1, { timeout: -1 }); } catch (err) { e3 = err; }
                expect(e3).toBeInstanceOf(TypeError);
            });

            test('interval larger than timeout still rejects near timeout', async () => {
                let caught = null;
                try {
                    await vi.waitFor(() => { throw new Error('slow'); }, { timeout: 40, interval: 5000 });
                } catch (err) {
                    caught = err;
                }
                expect(caught.message).toBe('slow');
            });

            test('works with fake timers and advanceTimersByTimeAsync', async () => {
                vi.useFakeTimers();
                let ready = false;
                setTimeout(() => { ready = true; }, 120);
                const p = vi.waitFor(() => {
                    if (!ready) throw new Error('still pending');
                    return 'done';
                }, { timeout: 500, interval: 50 });
                await vi.advanceTimersByTimeAsync(200);
                expect(await p).toBe('done');
            });

            test('works with fake timers and async callback', async () => {
                vi.useFakeTimers();
                let ready = false;
                setTimeout(() => { ready = true; }, 90);
                const p = vi.waitFor(async () => {
                    await Promise.resolve();
                    if (!ready) throw new Error('async pending');
                    return 'async-done';
                }, { timeout: 400, interval: 40 });
                await vi.advanceTimersByTimeAsync(160);
                expect(await p).toBe('async-done');
            });
            """,
        )
        self.run_bjs(["waitfor.test.ts"], (8, 0, 0))

    def test_use_fake_timers_options(self):
        self.write(
            "faketimers.test.ts",
            HEADER
            + """
            afterEach(() => { vi.useRealTimers(); });

            test('empty options object and numeric now', () => {
                vi.useFakeTimers({});
                expect(vi.isFakeTimers()).toBe(true);
                vi.useFakeTimers({ now: 1700000000000 });
                expect(Date.now()).toBe(1700000000000);
                vi.advanceTimersByTime(250);
                expect(Date.now()).toBe(1700000000250);
            });

            test('Date now option and shouldAdvanceTime', () => {
                const start = new Date('2025-01-02T03:04:05.000Z');
                vi.useFakeTimers({ now: start, shouldAdvanceTime: false });
                expect(Date.now()).toBe(start.getTime());
                expect(new Date().toISOString()).toBe('2025-01-02T03:04:05.000Z');
            });

            test('toFake with Date and timer methods', () => {
                vi.useFakeTimers({ now: 5000, toFake: ['Date', 'setTimeout', 'clearTimeout'] });
                let ran = false;
                setTimeout(() => { ran = true; }, 100);
                expect(Date.now()).toBe(5000);
                vi.advanceTimersByTime(100);
                expect(ran).toBe(true);
                expect(Date.now()).toBe(5100);
            });

            test('toFake Date only freezes Date and updates via setSystemTime', () => {
                vi.useFakeTimers({ now: 12345, toFake: ['Date'] });
                expect(Date.now()).toBe(12345);
                vi.setSystemTime(99999);
                expect(Date.now()).toBe(99999);
                vi.useRealTimers();
                expect(vi.isFakeTimers()).toBe(false);
            });
            """,
        )
        self.run_bjs(["faketimers.test.ts"], (4, 0, 0))

        self.write(
            "faketimers_invalid.test.ts",
            HEADER
            + """
            test('non-object rejected', () => { vi.useFakeTimers(42); });
            test('bad now rejected', () => { vi.useFakeTimers({ now: 'yesterday' }); });
            test('unsupported toFake rejected', () => { vi.useFakeTimers({ toFake: ['hrtime'] }); });
            test('unknown option rejected', () => { vi.useFakeTimers({ mystery: true }); });
            """,
        )
        summary = self.run_bjs(["faketimers_invalid.test.ts"], (0, 4, 0))
        self.assertIn("hrtime", json.dumps(summary))

    def test_spyon_inherited_prototype_methods(self):
        self.write(
            "spyon.test.ts",
            HEADER
            + """
            class Base {
                base = 10;
                compute(x) { return this.base + x; }
            }
            class Child extends Base {}

            test('spy on class prototype method and mockRestore removes own shadow', () => {
                const a = new Child();
                const b = new Child();
                expect(Object.hasOwn(a, 'compute')).toBe(false);

                const spy = vi.spyOn(a, 'compute');
                expect(vi.spyOn(a, 'compute')).toBe(spy);
                expect(Object.hasOwn(a, 'compute')).toBe(true);
                expect(Object.keys(a)).toEqual(['base']);

                expect(a.compute(5)).toBe(15);
                expect(b.compute(5)).toBe(15);
                expect(spy).toHaveBeenCalledWith(5);
                expect(spy).toHaveReturnedWith(15);

                spy.mockReturnValue(99);
                expect(a.compute(5)).toBe(99);
                expect(b.compute(5)).toBe(15);

                spy.mockReset();
                expect(Object.hasOwn(a, 'compute')).toBe(true);
                expect(a.compute(5)).toBe(15);

                spy.mockRestore();
                expect(Object.hasOwn(a, 'compute')).toBe(false);
                expect(a.compute(5)).toBe(15);
            });

            test('spy on Object.create prototype method and restoreAllMocks', () => {
                const proto = { greet(name) { return 'hi ' + name; } };
                const obj = Object.create(proto);
                const own = { ping() { return 'pong'; } };

                const s1 = vi.spyOn(obj, 'greet').mockReturnValue('yo');
                const s2 = vi.spyOn(own, 'ping').mockReturnValue('mocked');
                expect(obj.greet('world')).toBe('yo');
                expect(own.ping()).toBe('mocked');
                expect(s1).toHaveBeenCalledOnce();
                expect(s2).toHaveBeenCalledOnce();

                vi.restoreAllMocks();
                expect(Object.hasOwn(obj, 'greet')).toBe(false);
                expect(obj.greet('world')).toBe('hi world');
                expect(own.ping()).toBe('pong');
            });

            test('frozen instance rejects spying on inherited method', () => {
                const obj = Object.freeze(new Child());
                expect(() => vi.spyOn(obj, 'compute')).toThrow(TypeError);
            });
            """,
        )
        self.run_bjs(["spyon.test.ts"], (3, 0, 0))

        self.write(
            "spyon_invalid.test.ts",
            HEADER
            + """
            test('non-function inherited property rejected', () => {
                const proto = { count: 7 };
                const obj = Object.create(proto);
                vi.spyOn(obj, 'count');
            });
            """,
        )
        invalid_spy = self.run_bjs(["spyon_invalid.test.ts"], (0, 1, 0))
        self.assertIn("spyOn", json.dumps(invalid_spy))


if __name__ == "__main__":
    unittest.main()
