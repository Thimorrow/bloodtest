"""Jest ABI checks using only the compiled native runner and an empty PATH."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class NativeJest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="jest native ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.write("package.json", '{"scripts":{"test":"jest"}}')

    def write(self, name, source):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source)
        return file

    def check(self, passed, failed=0, skipped=0, *, files=1, args=(), globals=True):
        select = ["--framework", "jest"] if globals else []
        with TemporaryDirectory() as home:
            proc = subprocess.run(
                [BIN, "--native", "--serial", "--json", *select, *args],
                cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                input="\n" if "--stdin" in args else None,
                capture_output=True, text=True, timeout=15, check=False,
            )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        report = json.loads(proc.stdout)
        self.assertEqual(
            [report[key] for key in ("engine", "files", "passed", "failed", "skipped")],
            ["blood", files, passed, failed, skipped], report,
        )
        self.assertEqual(bool(report["errors"]), bool(failed), report)
        return report

    def test_imports_typescript_and_synchronous_and_async_matchers(self):
        self.write("matchers.ts", """
            import {expect} from '@jest/globals';
            expect.extend({
              toMatchId(value: { id: number }, id: number) {
                return { pass: this.equals(value.id, id),
                  message: () => 'wrong id ' + this.utils.printReceived(value.id) };
              },
              async toLoad(value: number) { return {pass: (await value) === 7}; },
            });
        """)
        self.write("items.test.ts", """
            import {describe, expect, it} from '@jest/globals';
            import './matchers';
            describe('data', () => {
              it('checks rows', async () => {
                expect.assertions(6);
                expect({id: 5}).not.toMatchId(3);
                expect([{id: 5}]).toEqual(expect.arrayOf(expect.toMatchId(5)));
                expect({id: 5}).toEqual(expect.not.toMatchId(4));
                await expect(Promise.resolve(7)).resolves.toLoad();
                expect(expect.getState().currentTestName).toBe('data checks rows');
                expect(expect.getState().testPath).toMatch(/items.test.ts$/);
              });
              it('wrong data', () => expect({id: 9}).toMatchId(3));
              it('async failure', () => { expect(8).toLoad(); });
              it('negated promise', () => expect(Promise.resolve(7)).resolves.not.toLoad());
            });
        """)
        for args in [(), ("--stdin",)]:
            report = self.check(1, 3, globals=False, args=args)
            self.assertIn("wrong id 9", report["errors"][0])
            self.assertIn("async failure", report["errors"][1])
            self.assertIn("negated promise", report["errors"][2])

    def test_assertion_plans_callbacks_and_cleanup(self):
        self.write("lifecycle.test.js", """
            const events = [];
            beforeEach(function(done) {
              this.counter = 1;
              process.nextTick(() => { events.push('before'); done(); });
            });
            afterEach(function() {
              events.push('after');
              expect(this.counter).toBe(1);
            });
            test('ok', function(done) {
              expect.assertions(2);
              expect(this.counter).toBe(1);
              done();
            });
            test('missing', () => { expect.assertions(2); expect(1); });
            test('double', done => { done(); done(); });
            test('mixed', done => { done(); return Promise.resolve(); });
            test('failing', done => done(Error('bad row')));
            test('thrown after done', done => { done(); throw Error('after done'); });
            test('repair', () => {
              expect.assertions(2);
              expect(events.filter(e => e === 'after')).toHaveLength(6);
            });
        """)
        errors = self.check(2, 5)["errors"]
        for reason in ["Expected 2 assertions, got 1", "more than once",
                       "return a value", "bad row", "after done"]:
            self.assertIn(reason, "\n".join(errors))

    def test_matcher_errors_cannot_disappear(self):
        self.write("negative.test.js", """
            test('empty', () => { expect.hasAssertions(); expect(2); });
            test('unsupported', () => { expect(2).not.toNoSuchMatcher?.(); });
            test('bad result', () => {
              expect.extend({ toBad() { return {pass: 1}; } });
              expect(2).toBad();
            });
            test('rejected', () => { expect(Promise.resolve(1)).rejects.not.toBe(2); });
            test('wrong value', () => { expect(Promise.resolve(1)).resolves.toBe(2); });
            test('ok', () => expect([NaN]).not.toContain(NaN));
        """)
        self.check(1, 5)

    def test_mocks_and_property_restoration(self):
        self.write("accessors.test.ts", """
            import { jest, expect, test } from '@jest/globals';
            test('getter and setter', () => {
              const obj = {n: 2, get value(){return this.n;}, set value(v){this.n = v;}};
              const get = jest.spyOn(obj,'value','get');
              const set = jest.spyOn(obj,'value','set');
              obj.value = 6;
              expect(obj.value).toBe(6);
              expect(set).toHaveBeenCalledWith(6);
              expect(get).toHaveReturnedWith(6);
              get.mockRestore();
              obj.value = 7;
              expect(set).toHaveBeenCalledTimes(2);
              jest.restoreAllMocks();
              expect(obj.value).toBe(7);
              expect(jest.isMockFunction(Object.getOwnPropertyDescriptor(obj,'value').set)).toBe(false);
            });
            test('replace', () => {
              const child = Object.create({mode:'old'});
              const one = jest.replaceProperty(child,'mode','first');
              expect(jest.replaceProperty(child,'mode','second')).toBe(one);
              expect(child.mode).toBe('second');
              one.replaceValue('third');
              expect(child.mode).toBe('third');
              jest.restoreAllMocks();
              expect(Object.hasOwn(child,'mode')).toBe(false);
              expect(child.mode).toBe('old');
              expect(() => jest.replaceProperty({},'missing',1)).toThrow();
            });
            test('temporary', async () => {
              const fn = jest.fn(() => 'default').mockReturnValueOnce('once');
              await fn.withImplementation(() => 'inner', async () => {
                await Promise.resolve();
                expect(fn()).toBe('inner');
              });
              expect(fn()).toBe('once');
              expect(fn()).toBe('default');
              expect(jest.clearAllMocks()).toBe(jest);
              expect(fn).not.toHaveBeenCalled();
            });
        """)
        self.check(3, globals=False)

    def test_virtual_time_and_real_timeout(self):
        self.write("time.test.js", """
            const api = require('@jest/globals');
            test('one generation', async () => {
              expect(api.jest).toBe(jest);
              expect(globalThis.test).toBe(api.test);
              jest.useFakeTimers({now:100});
              const run = jest.fn();
              setTimeout(() => {run(Date.now()); setTimeout(() => run(Date.now()), 9);},5);
              jest.runOnlyPendingTimers();
              expect(run.mock.calls).toEqual([[105]]);
              expect(jest.getTimerCount()).toBe(1);
              await jest.advanceTimersToNextTimerAsync();
              expect(run.mock.calls).toEqual([[105], [114]]);
              expect(jest.getTimerCount()).toBe(0);
              jest.useRealTimers();
            });
            test('timeout', done => { setTimeout(done, 15); }, 2);
            test('next', () => expect(jest.now()).toBeGreaterThan(114));
        """)
        self.assertIn("timed out", self.check(2, 1)["errors"][0])

    def test_only_and_tables(self):
        self.write("tables.test.js", """
            describe('ignored', () => {
              beforeAll(() => { throw Error('wrong suite'); });
              test('must not run', () => { throw Error('wrong test'); });
            });
            describe.only('chosen', () => {
              test.each`
                n | square
                ${2} | ${4}
                ${3} | ${9}
              `('square of $n', ({n,square}) => {
                expect(expect.getState().currentTestName).toBe('chosen square of ' + n);
                expect(n*n).toBe(square);
              });
              test.each([[1],[2]])('row %#', (n,done) => {
                expect(n).toBeGreaterThan(0);
                done();
              });
            });
        """)
        self.check(4, skipped=1)


if __name__ == "__main__":
    unittest.main()
