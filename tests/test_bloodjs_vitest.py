"""Standalone Vitest compatibility. Set BLOODTEST_RUNNERS for a differential run."""

import json
import os
import shutil
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'import {vi, test, expect, beforeEach, afterEach} from "vitest";\n'
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")
NODE = shutil.which("node")


class StandaloneVitest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        if RUNNERS and NODE:
            (self.root / "node_modules").symlink_to(Path(RUNNERS).resolve() / "node_modules")

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def check(self, args, expected, files=1, reference=False):
        for mode in ([], ["--serial"]):
            proc = sp.run([ROOT / "bloodjs", "--test", "--json", *mode, *args],
                          cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                          capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, int(expected[1] > 0), proc)
            data = json.loads(proc.stdout)
            self.assertEqual((data["engine"], data["files"]), ("bloodjs", files), data)
            self.assertEqual((data["passed"], data["failed"], data["skipped"]), expected, data)
            self.assertEqual(len(data["errors"]), expected[1], data)
            if mode:
                self.assertEqual(data, previous)
            previous = data
        if reference and NODE and RUNNERS:
            proc = sp.run([NODE, "node_modules/vitest/vitest.mjs", "run", "--no-cache",
                           "--reporter=json", "--outputFile=ref.json", *args],
                          cwd=self.root, capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, int(expected[1] > 0), proc)
            report = json.loads((self.root / "ref.json").read_text())
            self.assertEqual(len(report["testResults"]), files)
            self.assertEqual((report["numPassedTests"], report["numFailedTests"],
                              report["numPendingTests"] + report["numTodoTests"]), expected, report)
        return data["errors"]

    def test_typed_assignment_and_labeled_async_loops(self):
        path = "loop.test.ts"
        self.write(path, HEADER + """
            let resolve!: (n: number) => void;
            async function collect() {
                const seen = [];
                outer: for (let i = 0; i < 4; i++) {
                    for await (const x of [1, 2]) {
                        if (i === 0) continue outer;
                        if (i === 2) break outer;
                        seen.push(x);
                    }
                }
                return seen;
            }
            test("labels", async () => {
                const ready = new Promise<number>(done => { resolve = done; });
                resolve(3);
                expect(await ready).toBe(3);
                expect(await collect()).toEqual([1, 2]);
            });
        """)
        self.check([path], (1, 0, 0), reference=True)

    def test_hook_timeouts_and_recovery(self):
        source = HEADER + """
            import {beforeAll, afterAll} from "vitest";
            let count = 0;
            const step = () => { count++; };
            beforeAll(async () => {
                await new Promise(resolve => setTimeout(resolve, DELAY));
                step();
            }, LIMIT);
            beforeEach(step, 1000);
            afterEach(step, 0);
            afterAll(() => { expect(count).toBe(3); }, 1000);
            test("ran hooks", () => expect(count).toBe(2));
        """
        path = "timed.test.ts"
        for limit, delay in [(1000, 1), (5, 100), (1000, 1)]:
            body = source.replace("DELAY", str(delay)).replace("LIMIT", str(limit))
            if limit < delay:
                body = body.replace("toBe(3)", "toBe(0)")
            self.write(path, body)
            if limit < delay:
                self.assertIn("timed out after 5ms", self.check([path], (0, 1, 1))[0])
            else:
                self.check([path], (1, 0, 0), reference=True)

    def test_fetch_stub_is_reversible_and_preserves_lexical_bindings(self):
        source = HEADER + """
            const original = fetch;
            const read = () => fetch;
            const shadow = (fetch) => fetch;
            afterEach(() => { vi.unstubAllGlobals(); });
            test("replace", async () => {
                expect(read()).toBe(original);
                const mock = vi.fn(async () => new Response("local"));
                vi.stubGlobal("fetch", mock);
                expect(read()).toBe(mock);
                expect(shadow(7)).toBe(7);
                expect(globalThis.fetch).toBe(mock);
                const response = await fetch("data:,unused");
                expect(await response.text()).toBe("EXPECTED");
                expect(mock).toHaveBeenCalledWith("data:,unused");
                vi.stubGlobal("fetch", undefined);
                expect(typeof fetch).toBe("undefined");
                expect(globalThis.fetch).toBe(undefined);
            });
            test("restored", () => {
                expect(read()).toBe(original);
                expect(globalThis.fetch).toBe(original);
            });
        """
        for value in ("local", "wrong", "local"):
            self.write("stub.test.ts", source.replace("EXPECTED", value))
            fail = int(value == "wrong")
            self.check(["stub.test.ts"], (2-fail, fail, 0), reference=True)

    def test_per_case_timeout_and_recovery(self):
        source = HEADER + """
            const wait = async () => {
                await new Promise(resolve => setTimeout(resolve, DELAY));
            };
            test("timed", { timeout: LIMIT }, wait);
            test("same callback", wait, 1000);
            test("no deadline", { timeout: 0 }, () => expect(true).toBe(true));
        """
        for limit, delay in [(1000, 1), (5, 65), (1000, 1)]:
            self.write("limit.test.ts", source.replace("LIMIT", str(limit)).replace("DELAY", str(delay)))
            fail = int(delay > limit)
            errors = self.check(["limit.test.ts"], (3-fail, fail, 0), reference=True)
            if fail:
                self.assertIn("timed out after 5ms", errors[0])

    def test_reject_unsupported_test_options(self):
        for options in ("{timeout: -1}", "{timeout: 1.5}", "{retry: -1}", "{retry: 1.5}", "{retry: {delay: 1}}", "{timeout: 10, fails: true}"):
            self.write("invalid.test.ts", HEADER + 'test("bad", ' + options + ', () => {});')
            self.check(["invalid.test.ts"], (0, 1, 0))

    def test_project_graph_setup_hoisting_failure_and_repair(self):
        self.write("vitest.config.ts", """
            import { defineConfig } from 'vitest/config'
            export default defineConfig({
                resolve: { alias: { '@src': %s } },
                test: { globals: true, environment: 'node', setupFiles: ['./setup.ts'],
                    include: ['src/**/*.{test,spec}.{js,ts}'], exclude: ['**/dist/**'],
                    env: { VITE_COLOR: 'red' } },
            })
        """ % json.dumps(str(self.root / "src")))
        self.write("src/dist/ignored.test.ts", "throw Error('excluded')")
        self.write("setup.ts", """
            import { beforeEach } from 'vitest'
            import { inc } from './src/parts/n'
            beforeEach(() => { inc() })
        """)
        self.write("src/driver.ts", "throw new Error('original ran'); export const read = () => -1")
        self.write("src/index.ts", "export * from './parts/n'; export {read} from './driver'")
        self.write("src/graph.test.ts", HEADER + """
            import { n, read } from '@src/index'
            import * as direct from './parts/n'
            const { stub } = vi.hoisted(() => ({ stub: vi.fn(() => 41) }))
            vi.mock('./driver', () => ({ read: stub }))
            const parts = import.meta.glob('./parts/*.ts', { eager: true })
            test('one instance', async () => {
                expect(await import('./parts/n')).toBe(direct)
                expect(read()).toBe(41)
                expect(stub).toHaveBeenCalledTimes(1)
                expect(parts['./parts/n.ts']).toBe(direct)
                expect(import.meta.env.MODE).toBe('test')
                expect(import.meta.env.VITE_COLOR).toBe('red')
                expect(import.meta.env.SSR).toBe(true)
            })
            test('live', () => {
                expect(parts['./parts/n.ts'].n).toBe(n)
                expect(n).toBe(3)
            })
            test.skip('known skip', () => { throw new Error('skip') })
        """)
        self.write("src/nested/other.spec.js", """
            import { n } from '../parts/n'
            test('another VM', () => expect(n).toBeGreaterThan(0))
        """)
        for step in (1, 2, 1):
            self.write("src/parts/n.ts", f"export let n = 1; export function inc() {{ n += {step} }}")
            errors = self.check(["--config", "vitest.config.ts"], (4-step, step-1, 1), 2, True)
            if errors:
                self.assertIn("live", errors[0])

    def test_reject_unsupported_configuration_and_missing_globals(self):
        for config in ("{plugins: []}", "{test:{environment:'jsdom'}}", "() => ({})",
                       "{test:{include:['src/[a-z]*.test.ts']}}", "{test:{globals:true,globals:false}}"):
            self.write("vitest.config.ts", "export default " + config)
            self.check(["--config", "vitest.config.ts"], (0, 1, 0), 0)
        self.write("vitest.config.ts", "export default {test:{include:['**/*.test.ts']}}")
        self.write("a.test.ts", "test('not global', () => {})")
        self.assertIn("Undefined name", self.check(["--config", "vitest.config.ts"], (0, 1, 0))[0])
        self.write("a.test.ts", HEADER + "const x=import.meta.glob('./*.ts'); test('lazy',()=>{})")
        self.check(["--config", "vitest.config.ts"], (0, 1, 0))

    def test_fake_time_spies_async_hooks_and_stubs(self):
        self.write("a.test.ts", HEADER + """
            const obj = {n: 2, read(x) { return this.n + x }}
            const log = []
            beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(100) })
            afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })
            test('order', () => {
                const f = vi.spyOn(obj,'read')
                expect(obj.read(1)).toBe(3)
                f.mockReturnValueOnce(7)
                const id = setTimeout(() => log.push('bad'), 2)
                clearTimeout(id)
                setTimeout((x) => { log.push(obj.read(x)); setTimeout(() => log.push('next'), 0) }, 5, 3)
                setTimeout(() => log.push(Date.now()), 5)
                vi.setSystemTime(new Date(200))
                vi.advanceTimersByTime(5)
                expect(log).toEqual([7,205])
                expect(f).toHaveBeenCalledWith(3)
                expect(vi.getTimerCount()).toBe(1)
                vi.runAllTimers()
                expect(log).toEqual([7,205,'next'])
                vi.stubGlobal('myFlag', {ok:true})
                expect(myFlag.ok).toBe(true)
            })
            test('restore', async () => {
                expect(vi.isMockFunction(obj.read)).toBe(false)
                expect(typeof myFlag).toBe('undefined')
                expect(new Date().getTime()).toBe(100)
                const f=vi.fn(async () => 6).mockResolvedValueOnce(9).mockRejectedValueOnce(new Error('bad'))
                await expect(f()).resolves.toBe(9)
                await expect(f()).rejects.toThrow(/bad/)
                expect(await f()).toBe(6)
            })
        """)
        self.check(["a.test.ts"], (2, 0, 0), reference=True)

    def test_rejections_and_timer_limits_are_final(self):
        self.write("a.test.ts", HEADER + """
            test('unhandled', () => { vi.fn().mockRejectedValue('unhandled')() })
            test('wrong', async () => { await expect(Promise.resolve(1)).rejects.toBe(1) })
            test('limit', () => {
                vi.useFakeTimers()
                function loop(){setTimeout(loop, 1)}
                loop()
                try { vi.runAllTimers() } catch {}
            })
            test('still runs', () => expect(1).toBe(1))
        """)
        errors = self.check(["a.test.ts"], (1, 3, 0))
        self.assertIn("Unhandled", errors[0])
        self.assertIn("settlement", errors[1])
        self.assertIn("limit", errors[2])

    def test_iterator_and_language_semantics(self):
        self.write("a.test.ts", HEADER + r"""
            type T = import('./erased').Missing
            export async function total<T>(first: number, ...rest: number[]) { return first + rest.length }
            test('iterators', async () => {
                const re = /(?<key>[éa])([0-9])?/g
                re.lastIndex=1
                const it='aé3a'.matchAll(re)
                const first=it.next().value
                expect(first.groups.key).toBe('é')
                expect(first.index).toBe(1)
                expect(first.input).toBe('aé3a')
                expect([...it][0][2]).toBeUndefined()
                expect([...it]).toEqual([])
                expect(re.lastIndex).toBe(1)
                expect([...'💡'.matchAll(/(?:)/gu)].map(m=>m.index)).toEqual([0,2])
                expect('aéa'.replace(/(é)/g, (m, g, i, s) => g+i+s)).toBe('aé1aéaa')
                expect('x'.replace('x', () => '$&')).toBe('$&')
                expect('aé'.split(/é/)).toEqual(['a',''])
                expect('a\u0085\u2029'.replace(/[\x80-\u00ff\u2029]/g, '')).toBe('a')
                const f = <U>(x: U): U => x
                const [a,,b,...tail]=[1,2,3,4,5]
                expect(await total(f(a), b,...tail)).toBe(4)
                const arr = [1,2,3]
                expect(arr.splice(-2,1,7,8)).toEqual([2])
                expect(arr).toEqual([1,7,8,3])
                expect(arr.splice(0,2)).toEqual([1,7])
                expect(arr).toEqual([8,3])
                const t = {n:1}
                expect(Object.assign(t, null, {n:2})).toBe(t)
                expect(t.n).toBe(2)
                expect('line').toMatchInlineSnapshot('"line"')
                const keys = []
                const o = {a:1, b:2, c:3}
                for(const k in o){keys.push(()=>k);delete o.b}
                expect(keys.map(fn=>fn())).toEqual(['a','c'])
                for (const set of [new Set([1,2]),new Set([1,2,3,4,5,6,7])]){
                    const it=set.values()
                    expect(it.next().value).toBe(1)
                    expect(set.delete(1)).toBe(true)
                    expect(it.next().value).toBe(2)
                    expect(set.delete(1)).toBe(false)
                }
            })
        """)
        self.check(["a.test.ts"], (1, 0, 0), reference=True)

    def test_missing_exports_failed_setup_and_unlinked_imports_stop_the_run(self):
        self.write("dep.ts", "export const key = 123")
        self.write("a.test.ts", HEADER + """
            import {key} from './dep'
            vi.mock('./dep', () => ({other: 123}))
            test('missing', () => expect(key).toBe(123))
        """)
        self.assertIn("does not export", self.check(["a.test.ts"], (0, 1, 0))[0])
        self.write("a.test.ts", HEADER + """
            test('no missing fallback', async () => {
                try { await import('./missing-dep') } catch {}
            })
        """)
        self.assertIn("static import", self.check(["a.test.ts"], (0, 1, 0))[0])
        self.write("a.test.ts", HEADER + "test('ok', () => expect(true).toBe(true))")
        self.write("vitest.config.ts", "export default {test:{setupFiles:'./broken.ts'}}")
        self.write("broken.ts", "throw new Error('setup failed')")
        self.assertIn("setup failed", self.check(["--config", "vitest.config.ts"], (0, 1, 0))[0])

    def test_mock_is_file_local_and_global_restore_preserves_history(self):
        self.write("dep.ts", "export const read = () => 'original'")
        self.write("a.test.ts", HEADER + """
            import {read} from './dep'
            vi.mock('./dep', () => ({read: () => 'replacement'}))
            test('mock', () => {
                expect(read()).toBe('replacement')
                const obj = {read}
                const spy = vi.spyOn(obj,'read').mockReturnValue('spy')
                expect(obj.read()).toBe('spy')
                vi.restoreAllMocks()
                expect(obj.read).toBe(read)
                expect(spy).toHaveBeenCalledTimes(1)
                expect(spy()).toBe('spy')
            })
        """)
        self.write("b.test.ts", HEADER + """
            import {read} from './dep'
            test('original', () => expect(read()).toBe('original'))
        """)
        self.check(["a.test.ts", "b.test.ts"], (2, 0, 0), 2, True)

    def test_match_all_storage_and_callback_limits(self):
        self.write("a.test.ts", HEADER + r"""
            const collect = (s) => [...s.matchAll(/x/g)]
            test('retained input', () => {
                const input = ('x' + 'a'.repeat(39)).repeat(1000)
                const hits = collect(input)
                expect(hits.length).toBe(1000)
                expect(hits[999].input).toBe(input)
                expect(hits[999].index).toBe(39960)
            })
            test('bounded', () => {
                try { collect('x'.repeat(500000)) } catch {}
            })
        """)
        self.assertIn("limit", self.check(["a.test.ts"], (1, 1, 0))[0])
