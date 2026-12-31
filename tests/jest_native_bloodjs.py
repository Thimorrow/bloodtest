"""Jest's synchronous subset, independently of JavaScriptCore."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'import {test, it, expect, jest, describe, beforeEach, afterEach} from "@jest/globals";\n'


class JestBloodJS(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="jest bloodjs ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "case.test.ts"

    def check(self, source, passed, failed=0, header=HEADER):
        self.case.write_text(header + source)
        for binary, flag in [("bloodtest", "--blood"), ("bloodjs", "--test")]:
            with TemporaryDirectory() as home:
                proc = subprocess.run(
                    [ROOT / binary, flag, "--json", "--serial", self.case],
                    cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                    capture_output=True, text=True, timeout=12, check=False,
                )
            self.assertEqual(proc.returncode, int(failed > 0), proc)
            report = json.loads(proc.stdout)
            self.assertEqual(
                tuple(report[k] for k in ("engine", "files", "passed", "failed", "skipped")),
                ("bloodjs", 1, passed, failed, 0), report,
            )
            self.assertEqual(len(report["errors"]), failed, report)
        return report

    def test_function_and_history(self):
        code = """
            test('implementation and history', () => {
                const f = jest.fn((n) => n * 2);
                const original = f.getMockImplementation();
                f.mockImplementationOnce((n) => n + 4);
                expect(f.getMockImplementation()).toBe(original);
                expect(jest.isMockFunction(f)).toBe(true);
                expect(jest.mocked(f)).toBe(f);
                expect(f(1)).toBe(5);
                expect(f(3)).toBe(6);
                expect(f).toHaveBeenNthCalledWith(1,1);
                expect(f).toHaveLastReturnedWith(6);
                const saved = f.mock;
                expect(f.mockClear()).toBe(f);
                expect(saved.calls).toEqual([[1],[3]]);
                expect(f.mock).not.toBe(saved);
                expect(f.mock.calls).toHaveLength(0);
                f.mockName('read');
                expect(f.getMockName()).toBe('read');
                expect(f.mockReset()).toBe(f);
                expect(f.getMockName()).toBe('jest.fn()');
                expect(f()).toBeUndefined();
                expect(f.mockRestore()).toBeUndefined();
            });
            test('receiver', () => {
                const x = {value:4, fn:jest.fn().mockReturnThis()};
                expect(x.fn()).toBe(x);
                expect(x.fn.mock.instances[0]).toBe(x);
                expect(x.fn.mock.contexts[0]).toBe(x);
            });
        """
        for header in (HEADER, ""):
            self.check(code, 2, header=header)

    def test_captured_default_implementation_and_return_state(self):
        self.check("""
            test('saved implementation', () => {
                const f = jest.fn().mockReturnValue(3).mockReturnValueOnce(4);
                const first = f.getMockImplementation();
                expect(typeof first).toBe('function');
                expect(jest.isMockFunction(first)).toBe(false);
                expect(f.getMockImplementation()).toBe(first);
                expect(first()).toBe(3);
                expect(f).not.toHaveBeenCalled();
                expect(f()).toBe(4);
                f.mockReturnValue(7);
                expect(f.getMockImplementation()()).toBe(7);
                expect(first()).toBe(3);
                f.mockReturnThis();
                const obj = { fn: f.getMockImplementation() };
                expect(obj.fn()).toBe(obj);
                f.mockReset();
                expect(f.getMockImplementation()).toBeUndefined();
                expect(first()).toBe(3);
            });
            test('pending', () => {
                const fn = jest.fn(() => {
                    expect(fn).not.toHaveReturned();
                    expect(fn.mock.results[0].type).toBe('incomplete');
                });
                fn();
                expect(fn).toHaveReturnedTimes(1);
            });
        """, 2)

    def test_spy_restore_and_framework_ownership(self):
        self.check("""
            import {vi} from "vitest";
            import {mock} from "bun:test";
            const obj = {n: 2, add: function (x) { return this.n + x; }};
            const original = obj.add;
            const v = vi.fn(() => 'v');
            const b = mock(() => 'b');
            const j = jest.fn(() => 'j');
            test('isolated resets', () => {
                const spy = jest.spyOn(obj,'add');
                expect(obj.add(4)).toBe(6);
                expect(spy.mock.instances[0]).toBe(obj);
                expect(spy.getMockName()).toBe('jest.fn()');
                expect(jest.restoreAllMocks()).toBe(jest);
                expect(obj.add).toBe(original);
                expect(spy).toHaveBeenCalledWith(4);
                b(); v(); j();
                expect(jest.clearAllMocks()).toBe(jest);
                expect(j).not.toHaveBeenCalled();
                expect(j()).toBe('j');
                expect(jest.resetAllMocks()).toBe(jest);
                expect(v).toHaveBeenCalledTimes(1);
                expect(b).toHaveBeenCalledTimes(1);
                expect(j()).toBeUndefined();
            });
        """, 1)

    def test_assertions_include_hooks_and_reset_between_rows(self):
        report = self.check("""
            describe('scope', () => {
                beforeEach(() => { expect(2).toBe(2); });
                afterEach(() => { expect(3).toBe(3); });
                test('three', () => { expect.assertions(3); expect(1).toBe(1); });
                test('missing', () => { expect.assertions(3); expect(1); });
            });
            test('empty', () => { expect.hasAssertions(); });
            test('clean', () => { expect.assertions(0); });
        """, 2, 2)
        self.assertIn("Expected 3 assertions, got 2", report["errors"][0])
        self.assertIn("Expected at least one assertion", report["errors"][1])

    def test_matchers_and_errors(self):
        self.check("""
            test('numeric', () => {
                expect(0.1+0.2).toBeCloseTo(0.3);
                expect(1).not.toBeCloseTo(1.1,2);
                expect(Infinity).toBeCloseTo(Infinity);
                expect(-Infinity).not.toBeCloseTo(Infinity);
                expect(NaN).not.toBeCloseTo(NaN);
            });
            test('nested', () => {
                expect([{a:1,b:[2,3]}]).toMatchObject([{a:1}]);
                expect([{a:[1]}]).toContainEqual({a:[1]});
                expect({}).not.toMatchObject({missing:undefined});
                expect([{a:1}]).not.toMatchObject([]);
            });
            test('missing item', () => expect([{a:1}]).toContainEqual({a:2}));
            test('extra array item', () => expect([1,2]).toMatchObject([1]));
            test('bad precision', () => expect(1).not.toBeCloseTo(1,'x'));
            test('supported clock', () => {
                jest.useFakeTimers({now: 10});
                const f = jest.fn();
                setTimeout(f, 5);
                jest.advanceTimersByTime(4);
                expect(f).not.toHaveBeenCalled();
                jest.advanceTimersByTime(1);
                expect(f).toHaveBeenCalledTimes(1);
                expect(Date.now()).toBe(15);
                jest.useRealTimers();
            });
            test('unsupported legacy API', () => jest.useFakeTimers({legacyFakeTimers:true}));
        """, 3, 4)

    def test_asymmetric_matchers_reach_nested_values_and_mock_arguments(self):
        result = self.check("""
            test('nested types', () => {
                const f = jest.fn();
                f({rows:[{id:2, text:'hello'}]});
                expect(f).toHaveBeenCalledWith({
                    rows: expect.arrayOf(expect.objectContaining({id:expect.any(Number)}))
                });
                expect(f.mock.calls).toEqual(expect.arrayContaining([[expect.anything()]]));
                expect({label:'hello'}).toMatchObject({label:expect.stringContaining('ell')});
                expect(1.11).toEqual(expect.not.closeTo(1,2));
                expect(expect.any(Number)).toEqual(2);
                expect({a:expect.anything()}).not.toEqual({a:null});
                expect([2,4]).toEqual(expect.not.arrayContaining([3]));
                expect(() => { throw Error('boom'); }).toThrow(/boo/);
                expect(() => { throw Error('boom'); }).toThrow(new Error('boom'));
            });
            test('bad type', () => expect([2]).toEqual(expect.arrayOf(expect.any(String))));
            test('negation', () => expect('team').toEqual(expect.not.stringContaining('ea')));
            test('invalid matcher', () => expect([]).not.toEqual(expect.arrayContaining(2)));
            test('capability', () => expect(() => jest.useFakeTimers({legacyFakeTimers:true})).toThrow(/Unsupported/));
        """, 1, 4)
        for index, name in enumerate(("bad type", "negation", "invalid matcher", "capability")):
            self.assertIn(name + ":", result["errors"][index])

    def test_dependency_fault_and_repair(self):
        source = """
            import {jest as tool, test, expect} from '@jest/globals';
            import {visit} from './walk';
            test('walk', () => {
                const fn = tool.fn();
                visit(fn);
                expect(fn).toHaveBeenCalledTimes(2);
            });
        """
        for count in (2, 1, 2):
            (self.root / "walk.ts").write_text(
                "export function visit(fn) { for(let i=0;i<" + str(count) + ";i+=1) fn(i); }")
            failed = int(count != 2)
            result = self.check(source, 1 - failed, failed, header="")
            if failed:
                self.assertIn("walk:", result["errors"][0])
                self.assertIn("toHaveBeenCalledTimes", result["errors"][0])


if __name__ == "__main__":
    unittest.main()
