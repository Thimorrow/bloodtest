"""Standalone Vitest semantics. BLOODTEST_RUNNERS enables reference comparisons."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")
NODE = shutil.which("node")
HEADER = """import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, test, vi } from 'vitest'
"""


class VitestParity(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.root = Path(project.name).resolve()
        if RUNNERS and NODE:
            (self.root / "node_modules").symlink_to(Path(RUNNERS).resolve() / "node_modules")

    def check(self, source, counts, failures=(), reference=True):
        path = self.root / "parity.test.ts"
        path.write_text(HEADER + source, encoding="utf-8")
        code = int(counts[1] > 0)
        proc = subprocess.run(
            [ROOT / "bloodjs", "--test", "--json", path.name], cwd=self.root,
            env={"HOME": str(self.root), "PATH": ""}, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, code, proc)
        data = json.loads(proc.stdout)
        self.assertEqual((data["engine"], data["files"]), ("bloodjs", 1))
        self.assertEqual(tuple(data[k] for k in ("passed", "failed", "skipped")), counts, data)
        self.assertEqual(len(data["errors"]), counts[1], data)
        for name, error in zip(failures, data["errors"]):
            self.assertIn(f" > {name}:", error)
        if reference and RUNNERS and NODE:
            report = self.root / "reference.json"
            report.unlink(missing_ok=True)
            ref = subprocess.run(
                [NODE, "node_modules/vitest/vitest.mjs", "run", "--no-cache", "--reporter=json",
                 "--outputFile=" + report.name, path.name], cwd=self.root,
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(ref.returncode, code, ref)
            result = json.loads(report.read_text())
            self.assertEqual((result["numPassedTests"], result["numFailedTests"],
                              result["numPendingTests"] + result["numTodoTests"]), counts, result)
            cases = result["testResults"][0]["assertionResults"]
            self.assertEqual([" > ".join([*case["ancestorTitles"], case["title"]])
                              for case in cases if case["status"] == "failed"], list(failures))
        return data

    def test_nested_conditions_collection_order_and_hook_stack(self):
        source = """
            const trace = []
            const forbidden = () => { throw new Error('must not execute') }
            describe.skipIf(1)('skipped', () => {
                trace.push('collect')
                beforeAll(forbidden)
                afterAll(forbidden)
                describe.runIf(true)('inner', () => {
                    beforeEach(forbidden)
                    afterEach(forbidden)
                    it('a', forbidden)
                    test.runIf(true).each([1,2])('b %d', forbidden)
                })
            })
            describe.runIf(0)('off', () => it('c', forbidden))
            describe.skipIf(false)('active', () => {
                beforeAll(() => { trace.push('start'); return () => trace.push('clean') })
                beforeEach(() => { trace.push('A'); return () => trace.push('undo') })
                afterEach(() => trace.push('end1'))
                afterEach(() => trace.push('end2'))
                test.skipIf(true)('d', forbidden)
                it.runIf(false)('e', forbidden)
                describe.runIf('yes')('child', () => {
                    beforeEach(() => trace.push('B'))
                    it.skipIf(false)('body', () => trace.push('body'))
                    afterEach(() => trace.push('C'))
                })
                afterAll(() => trace.push('last1'))
                afterAll(() => trace.push('last2'))
            })
            trace.push('module')
            test.runIf(true)('order', () => {
                expect(trace.join(' ')).toBe('module collect start A B body C end2 end1 undo last2 last1 clean')
            })
        """
        self.check(source, (2, 0, 6))

    def test_pending_only_and_failed_collection(self):
        self.check("""
            beforeAll(() => { throw Error('must not execute') })
            describe.skipIf(true).each([1,2])('s%d', n => {
                it.each([3,4])('t%d', i => { throw Error('must not execute') })
            })
        """, (0, 0, 4))
        data = self.check("""
            describe.skip('skip', () => { throw Error('collection error') })
            test('unreachable', () => {})
        """, (0, 1, 0), reference=False)
        self.assertIn("collection error", data["errors"][0])

    def test_suite_and_test_rows_names_failure_and_repair(self):
        source = """
            describe.each([{user:{name:'red'}, n:1}, {user:{name:'blue'}, n:2}])(
                'group %# $user.name', ({user,n}) => {
                    let calls = 0
                    beforeEach(() => { calls++ })
                    it.each([[1,'a'], [2,'b']])('case %$ %i / %s', (i, s) => {
                        expect(calls).toBe(i)
                        expect(user.name + s).not.toBe('broken')
                    })
                    afterAll(() => expect(calls).toBe(2))
                    it.skip.each([1,2])('skip %i', () => { throw Error('skip') })
                })
            test.each([{key:'a', data:[3]}])('row $key $data.0', ({data}) => expect(data).toEqual([3]))
            describe.each([[2,3]])('pair $0 $1', (a,b) => {
                it.each([['4.2px','hi']])('%f %j', (s, t) => expect(a+b+t).toBe('5hi'))
            })
            it.each([[1,2],3])('mixed $0', value => expect([[1,2],3]).toContainEqual(value))
        """
        self.check(source, (8, 0, 4))
        self.check(source.replace("'broken'", "'blueb'"), (7, 1, 4), ["group 1 blue > case 2 2 / b"])
        self.check(source, (8, 0, 4))

    def test_tagged_tables_with_complete_rows(self):
        source = """
            describe.each`
                left | right
                ${1} | ${2}
                ${3} | ${4}
            `('suite $left $right', ({left,right}) => {
                it.each`
                    name    | offset
                    ${'aa'} | ${1}
                    ${'bb'} | ${2}
                `('row $name $offset', ({name,offset}) => {
                    expect(left + offset).toBe(right + (name === 'bb' ? 1 : 0))
                })
            })
        """
        self.check(source, (4, 0, 0))
        self.check(source.replace("${4}", "${5}"), (2, 2, 0),
                   ["suite 3 5 > row aa 1", "suite 3 5 > row bb 2"])
        self.check(source.replace(" | ${4}", ""), (0, 1, 0), reference=False)
        self.check(source, (4, 0, 0))

    def test_names_and_row_arguments(self):
        self.check("""
            describe.each([[1,2]])('pair $0 $1', (x,y) => {
                it.each([{id:7,meta:{key:'abc'}}])('$id $meta.key $missing', () => expect(x).toBe(y))
                test.each([['2.5x', 'yes']])('row %# %$ %f %j', () => { throw Error('body') })
                test.each([[{id:1}, 'ok']])('$id %o %s', () => { throw Error('body') })
            })
        """, (0, 3, 0), ["pair 1 2 > 7 abc undefined", 'pair 1 2 > row 0 1 2.5 "yes"',
                         "pair 1 2 > 1 { id: 1 } ok"])

    def test_assert_instances_and_mock_lifecycle(self):
        source = """
            import {assert as check} from 'vitest'
            class Parent {}
            class Child extends Parent {}
            function C() {}
            const f = vi.fn()
            beforeEach(() => { vi.clearAllMocks() })
            test('types', () => {
                expect.assertions(6)
                check(true, 'truth')
                check.equal(1, '1')
                check.strictEqual(-0, 0)
                check.deepEqual({n:[1]}, {n:[1]})
                check.instanceOf(new TypeError('e'), Error)
                expect(new Child()).toBeInstanceOf(Parent)
                expect(new C()).toBeInstanceOf(C)
                expect(new Map()).toBeInstanceOf(Map)
                expect(1).not.toBeInstanceOf(Number)
                expect(new Error('e')).not.toBeInstanceOf(TypeError)
                expect([]).toBeInstanceOf(Array)
            })
            it.each([1,2])('call %d', n => {
                f({n})
                expect(f).toHaveBeenCalledExactlyOnceWith({n})
            })
            test('instances', () => expect(new Parent()).not.toBeInstanceOf(Child))
            it('assertion', () => check(1 === 1, 'assertion failed'))
        """
        self.check(source, (5, 0, 0))
        bad = source.replace("f({n})", "f({n}); f({n})").replace("not.toBeInstanceOf(Child)",
              "toBeInstanceOf(Child)").replace("1 === 1", "1 === 2")
        result = self.check(bad, (1, 4, 0), ["call 1", "call 2", "instances", "assertion"])
        self.assertIn("assertion failed", result["errors"][-1])
        self.check(source, (5, 0, 0))

    def test_failed_setup_blocks_only_its_own_descendants(self):
        source = """
            describe('blocked', () => {
                beforeAll(() => { throw Error('setup error') })
                afterAll(() => console.log('teardown'))
                describe('inner', () => it.each([1,2])('row %i', () => console.log('blocked')))
            })
            it('sibling', () => console.log('sibling'))
        """
        result = self.check(source, (1, 1, 2), ["blocked > beforeAll"], reference=False)
        self.assertIn("setup error", result["errors"][0])
        self.assertEqual([line.split(" > ")[-1] for line in result["logs"]], ["teardown", "sibling"])

    def test_async_factory_result_is_shared_and_rejections_are_final(self):
        (self.root / "source.ts").write_text("throw Error('real module ran'); export const read = () => -1")
        (self.root / "client.ts").write_text("import {read} from './source'; export const answer = read()")
        source = """
            import {answer} from './client'
            import {read} from './source'
            const state = vi.hoisted(() => ({ calls: 0, stub: vi.fn() }))
            vi.mock('./source', async () => {
                const value = await Promise.resolve(42)
                state.calls++
                state.stub.mockReturnValue(value)
                return {read: state.stub}
            })
            // Vitest 5 clears calls between beforeAll and the first test.
            beforeAll(() => expect(read).toHaveBeenCalledExactlyOnceWith())
            test('shared', () => {
                expect(answer).toBe(42)
                expect(state.calls).toBe(1)
                expect(read).toBe(state.stub)
                vi.clearAllMocks()
                expect(read()).toBe(42)
                expect(read).toHaveBeenCalledExactlyOnceWith()
            })
        """
        self.check(source, (1, 0, 0))
        self.check(source.replace("resolve(42)", "resolve(43)"), (0, 1, 0), ["shared"])
        for broken, message in [
            ("await Promise.reject('factory rejected')", "factory rejected"),
            ("await new Promise(() => {})", "promise"),
            ("await Promise.resolve(42); Promise.reject('unhandled')", "unhandled"),
        ]:
            with self.subTest(broken=broken):
                result = self.check(source.replace("await Promise.resolve(42)", broken), (0, 1, 0),
                                    reference=False)
                self.assertIn(message, result["errors"][0].lower())
                self.assertNotIn("shared:", result["errors"][0])
        wrong = source.replace("return {read: state.stub}",
                               "if (state.calls) return {other: state.stub}; return {read: state.stub}")
        result = self.check(wrong, (0, 1, 0), reference=False)
        self.assertIn("Missing vi.mock export 'read'", result["errors"][0])
        self.check(source.replace("return {read: state.stub}", "return Promise.resolve({read: state.stub})"),
                   (1, 0, 0))
        self.check(source, (1, 0, 0))

    def test_partial_async_factory_keeps_original_exports(self):
        (self.root / "source.ts").write_text("""
            export const token = {}
            export const read = () => 2
        """)
        source = """
            import {read, token} from './source'
            const state = vi.hoisted(() => ({ token: null }))
            vi.mock('./source', async (importOriginal) => {
                const original = await importOriginal()
                state.token = original.token
                return {...original, read: vi.fn(() => original.read() + 3)}
            })
            test('partial', () => {
                expect(token).toBe(state.token)
                expect(read()).toBe(5)
                expect(read).toHaveBeenCalledExactlyOnceWith()
            })
        """
        self.check(source, (1, 0, 0))
        actual = source.replace("(importOriginal)", "()").replace("importOriginal()", "vi.importActual('./source')")
        self.check(actual, (1, 0, 0))
        self.check(actual.replace("+ 3", "+ 4"), (0, 1, 0), ["partial"])
        self.check(actual, (1, 0, 0))

    def test_direct_original_spread_order_overrides_and_repair(self):
        (self.root / "leaf.ts").write_text("""
            globalThis.events.push('leaf')
            export const token = {}
        """)
        dep = """
            import {token} from './leaf'
            globalThis.events.push('dep')
            export {token}
            export const label = 'real'
            export const read = () => 1
            export default 42
        """
        (self.root / "dep.ts").write_text(dep)
        source = """
            import answer, {label, read, after, token} from './dep'
            import {token as direct} from './leaf'
            const events = vi.hoisted(() => { globalThis.events = []; return globalThis.events })
            vi.mock('./dep', async (load) => ({
                label: events.push('before'),
                ...(await load<typeof import('./dep')>()),
                after: events.push('after'),
                read: vi.fn(() => 7)
            }))
            test('original', () => {
                expect(events).toEqual(['before', 'leaf', 'dep', 'after'])
                expect(label).toBe('real')
                expect(answer).toBe(42)
                expect(token).toBe(direct)
                expect(after).toBe(4)
            })
            test('override', () => {
                expect(read()).toBe(7)
                expect(read).toHaveBeenCalledExactlyOnceWith()
            })
        """
        actual = source.replace("async (load)", "async ()").replace(
            "load<typeof import('./dep')>()", "vi.importActual<typeof import('./dep')>('./dep')")
        for variant in (source, actual):
            with self.subTest(original=variant == source):
                self.check(variant, (2, 0, 0))
                self.check(variant.replace("() => 7", "() => 8"), (1, 1, 0), ["override"])
                (self.root / "dep.ts").write_text("throw Error('source failure');" + dep)
                result = self.check(variant, (0, 1, 0), reference=False)
                self.assertIn("source failure", result["errors"][0])
                (self.root / "dep.ts").write_text(dep)
                self.check(variant, (2, 0, 0))
        nested = source.replace("'before', 'leaf', 'dep'", "'before', 'inner', 'leaf', 'dep'").replace(
            "expect(after).toBe(4)", "expect(after).toBe(5)")
        self.check(nested + """
            vi.mock('./leaf', async () => ({
                trace: events.push('inner'), ...(await vi.importActual('./leaf'))
            }))
        """, (2, 0, 0))

    def test_direct_original_is_lazy_and_evaluated_once(self):
        (self.root / "dep.ts").write_text("""
            globalThis.events.push('dep')
            export const read = () => 3
        """)
        (self.root / "unused.ts").write_text("throw Error('unexpected import')")
        source = """
            import {read} from './dep'
            const events = vi.hoisted(() => { globalThis.events = []; return globalThis.events })
            vi.mock('./unused', async (get) => ({ ...(await get()), unused: 1 }))
            vi.mock('./dep', async (get) => ({
                ...(await get()), read: () => 0, ...(await get())
            }))
            test('again', () => {
                expect(events).toEqual(['dep'])
                expect(read()).toBe(3)
            })
        """
        self.check(source, (1, 0, 0))
        (self.root / "dep.ts").write_text("throw Error('unexpected import'); export const read = () => 3")
        for variant, message in [
            ("read: fail(), ...(await get())", "earlier field"),
            ("...(false ? await get() : {}), read: () => 3", "statically known"),
        ]:
            broken = source.replace("...(await get()), read: () => 0, ...(await get())", variant)
            broken = "const fail = vi.hoisted(() => () => { throw Error('earlier field') })\n" + broken
            result = self.check(broken, (0, 1, 0), reference=False)
            self.assertIn(message, result["errors"][0])
            self.assertNotIn("unexpected import", result["errors"][0])
        early = source.replace("""(get) => ({
                ...(await get()), read: () => 0, ...(await get())
            })""", """(get) => {
                if (true) return {read: () => 3}
                return {...(await get())}
            }""")
        result = self.check(early, (0, 1, 0), reference=False)
        self.assertIn("Conditional vi.mock", result["errors"][0])
        self.assertNotIn("unexpected import", result["errors"][0])

    def test_accessor_spies_preserve_descriptors_and_receiver(self):
        source = """
            test('own', () => {
                let reads = 0
                const obj = {n:2}
                Object.defineProperty(obj, 'value', {
                    configurable: true, enumerable: false,
                    get() { reads++; return this.n },
                    set(v) { this.n = v }
                })
                const descriptor = () => Object.getOwnPropertyDescriptor(obj, 'value')
                const before = descriptor()
                const get = vi.spyOn(obj, 'value', 'get').mockReturnValueOnce(42)
                expect(vi.spyOn(obj, 'value', 'get')).toBe(get)
                expect(descriptor().get).toBe(get)
                expect(descriptor().set).toBe(before.set)
                expect(descriptor().enumerable).toBe(false)
                expect(reads).toBe(0)
                expect(obj.value).toBe(42)
                expect(reads).toBe(0)
                expect(get).toHaveBeenCalledExactlyOnceWith()
                const set = vi.spyOn(obj, 'value', 'set')
                obj.value = 4
                expect(obj.value).toBe(4)
                expect(get.mock.contexts[0]).toBe(obj)
                expect(set.mock.contexts[0]).toBe(obj)
                expect(set).toHaveBeenCalledExactlyOnceWith(4)
                set.mockImplementation(function (v) { this.n = v + 1 })
                obj.value = 6
                expect(obj.value).toBe(7)
                set.mockRestore()
                expect(descriptor().get).toBe(get)
                expect(descriptor().set).toBe(before.set)
                get.mockRestore()
                expect(descriptor()).toEqual(before)
                expect(get).not.toHaveBeenCalled()
                obj.value = 8
                expect(obj.value).toBe(8)
                expect(reads).toBe(3)
            })
            test('inherited', () => {
                const proto = {get x() { return this.n }, set x(v) { this.n = v }}
                const obj = Object.create(proto)
                const get = vi.spyOn(obj, 'x', 'get')
                const set = vi.spyOn(obj, 'x', 'set')
                obj.x = 5
                expect(obj.x).toBe(5)
                expect(get.mock.contexts[0]).toBe(obj)
                expect(set.mock.contexts[0]).toBe(obj)
                set.mockRestore()
                obj.x = 6
                expect(obj.x).toBe(6)
                expect(get).toHaveBeenCalledTimes(2)
                get.mockRestore()
                expect(Object.hasOwn(obj, 'x')).toBe(false)
                expect(obj.x).toBe(6)
            })
        """
        self.check(source, (2, 0, 0))
        self.check(source.replace("v + 1", "v + 2"), (1, 1, 0), ["own"])
        self.check(source, (2, 0, 0))

    def test_accessor_mock_reset_restore_and_errors(self):
        source = """
            test('reset', () => {
                const obj = {get x() { throw Error('original') }}
                const descriptor = () => Object.getOwnPropertyDescriptor(obj, 'x')
                const before = descriptor()
                const get = vi.spyOn(obj, 'x', 'get').mockReturnValue(3)
                expect(obj.x).toBe(3)
                get.mockClear()
                expect(get.mock.contexts).toEqual([])
                expect(obj.x).toBe(3)
                get.mockReset()
                expect(() => obj.x).toThrow('original')
                get.mockReturnValue(4)
                expect(obj.x).toBe(4)
                vi.restoreAllMocks()
                expect(get).toHaveBeenCalledTimes(2)
                expect(descriptor()).toEqual(before)
                expect(() => obj.x).toThrow('original')
                const set = vi.spyOn(obj, 'x', 'set')
                obj.x = 9
                expect(set).toHaveBeenCalledExactlyOnceWith(9)
                set.mockRestore()
                expect(descriptor()).toEqual(before)
            })
            test('locked', () => {
                const obj = Object.freeze({get x() { return 2 }})
                vi.spyOn(obj, 'x', 'get')
            })
        """
        self.check(source, (1, 1, 0), ["locked"])
        self.check(source.replace('Object.freeze(', '('), (2, 0, 0))
        self.check("""
            test('missing', () => vi.spyOn({}, 'x', 'set'))
            test('invalid', () => vi.spyOn({get x() {return 1}}, 'x', 'bad'))
            test('data', () => vi.spyOn({x:1}, 'x', 'get'))
        """, (0, 3, 0), ["missing", "invalid", "data"], reference=False)

    def test_unsupported_checks_cannot_pass(self):
        for source in [
            "import {expectTypeOf} from 'vitest'; test('types', () => expectTypeOf(1).toBeString())",
            "test('bad', () => expect(1).not.toBeInstanceOf(123))",
            "it.each([])('empty', () => {}); it('extra', () => {})",
            "describe('empty', () => {})",
            "test('late', () => it.runIf(false)('late', () => {}))",
            "test('plan', () => { expect.assertions(1) });",
        ]:
            with self.subTest(source=source):
                self.check(source, (0, 1, 0), reference=False)


if __name__ == "__main__":
    unittest.main()
