"""Rstest registration, per-attempt state and mocks in the embedded engine."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
API = """import {
    test, it, describe, expect, rs, rstest, beforeAll, afterAll,
    beforeEach, afterEach, onTestFinished, onTestFailed
} from '@rstest/core';
"""


class RstestNative(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "sample.test.ts"
        (self.root / "package.json").write_text('{"scripts":{"test":"rstest run"}}')
        self.env = {
            "PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1",
            "XDG_CACHE_HOME": str(self.root / ".cache"),
        }

    def check(self, source, passed, failed=0, skipped=0, *, args=(), globals=False):
        self.case.write_text(("" if globals else API) + source)
        mode = ["--framework=rstest"] if globals else ["--native"]
        proc = subprocess.run(
            [BIN, *mode, "--json", "--serial", *args, self.case],
            cwd=self.root, env=self.env, text=True, capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        data = json.loads(proc.stdout)
        self.assertEqual(
            [data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
            ["blood", 1, passed, failed, skipped], data,
        )
        self.assertEqual(bool(data["errors"]), bool(failed), data)
        return data

    def test_chai_equality_and_custom_failure_output(self):
        source = """
          test("chain", () => {
            const value = { flag: true };
            expect(value).to.equal(value);
            expect(value).not.to.eq({flag: true});
            expect(value).to.deep.equal({flag: true});
            expect(value).to.eql({flag: true});
          });
          test("diagnostic", () => {
            const tagged = { [Symbol.for("chai/inspect")]() { return "tagged value" } };
            expect(tagged).to.equal(null);
          });
        """
        report = self.check(source, 1, 1)
        self.assertIn("tagged value", report["errors"][0])

    def test_collection_tables_and_selection(self):
        code = """
            describe('outside', async () => {
                await Promise.resolve()
                describe.skip('inactive', () => {
                    test.only('not selected', () => { throw Error('skip') })
                })
                test.each([[2, 3], [3, 2]])('sum %# %i %i', (a, b) => expect(a + b).toBe(5))
                it.for([[4, 1]])('tuple', ([x, y], { expect }) => expect(x + y).toBe(5))
                test.runIf(true).each`
                    price | count
                    ${3} | ${4}
                `('total $price x $count', ({ price, count }) => {
                    expect(expect.getState().currentTestName).toBe('outside > total 3 x 4')
                    expect(price * count).toBe(12)
                })
            })
            it.skipIf(true)('conditional', () => { throw Error('not called') })
            it.todo('later')
        """
        self.check(code, 4, skipped=3)
        self.check(code, 1, skipped=6, args=("-t", "sum 1 3 2"))
        self.check(code + "test.only('focused', () => expect(rs).toBe(rstest))", 1, skipped=7)

    def test_attempts_fixture_cleanup_and_failure_callbacks(self):
        data = self.check("""
            const scoped = test.extend({
                db: async (_, use) => {
                    console.log('open')
                    await use({ number: 42 })
                    console.log('close')
                },
                unused: () => { throw Error('unrequested') }
            })
            beforeEach(({ task }) => {
                console.log('before', task.retryCount)
                onTestFailed(() => console.log('failed'))
                return () => console.log('cleanup')
            })
            afterEach(({ task }) => console.log('after', task.result.status))
            scoped('retry', { retry: 1, repeats: 1 }, ({ db, expect, task, onTestFinished }) => {
                expect.assertions(2)
                onTestFinished(() => console.log('finished'))
                expect(db.number).toBe(42)
                expect(task.retryCount).toBe(1)
            })
        """, 1)
        self.assertEqual([line.split(" > ")[-1] for line in data["logs"]], [
            "open", "before 0", "after failed", "cleanup", "close", "finished", "failed",
            "open", "before 1", "after passed", "cleanup", "close", "finished",
        ] * 2)

    def test_negative_repair_without_changing_test(self):
        code = """
            import { find } from './db'
            const watched = rs.fn(find)
            expect.extend({
                toBeFound(value) {
                    return { pass: value === 'book', message: () => 'item missing' }
                }
            })
            test('search', async ({ expect: local, task }) => {
                expect.assertions(4)
                local(task.filepath).toBe(__filename)
                local(await watched(7)).toBeFound()
                expect(watched).toHaveResolvedWith('book')
                expect(watched).nthCalledWith(1, 7)
            })
            test('other', () => expect(rs.isMockFunction(watched)).toBe(true))
        """
        for value in ("book", "missing", "book"):
            (self.root / "db.ts").write_text("export async function find() { return '" + value + "' }")
            failed = int(value == "missing")
            result = self.check(code, 2 - failed, failed)
            if failed:
                self.assertIn("search: Error: item missing", result["errors"][0])

    def test_exact_failure_reasons(self):
        cases = [
            ("test('plan', () => expect.hasAssertions())", "at least one assertion"),
            ("test('plan', () => expect.assertions(2))", "2 assertions"),
            ("test.fails('no failure', () => expect(1).toBe(1))", "Expected test to fail"),
            ("test.fails('missing', () => expect(1).missing?.())", "unsupported"),
            ("test('async', () => { expect(Promise.resolve(2)).resolves.toBe(1) })", "toBe 1"),
            ("test('bad', () => onTestFinished(() => { throw Error('cleanup broke') }))", "cleanup broke"),
            ("test('bad', () => { throw Error('body broke') })", "body broke"),
            ("test('bad', () => test('nested', () => {}))", "after collection"),
            ("test.extend('file', { scope: 'file' }, ({ file }) => file)", "Circular fixture"),
            ("test.concurrent('not serial', () => {})", "unsupported"),
        ]
        for source, reason in cases:
            with self.subTest(source=source):
                data = self.check(source, 0, 1)
                self.assertIn(reason, data["errors"][0])

    def test_skipped_attempt_and_soft_failures(self):
        data = self.check("""
            test('runtime', ({ skip }) => { skip(); throw Error('unreachable') })
            test('soft', () => {
                expect.soft(1).toBe(3)
                console.log('continued')
                expect.soft(2).toBe(4)
            })
            test.fails('inverted', () => expect(2).toBe(3))
        """, 1, 1, 1)
        self.assertEqual(len(data["errors"]), 2)
        self.assertTrue(data["logs"][0].endswith("continued"))

    def test_globals_and_rstest_mock_state(self):
        self.check("""
            const service = { get count() { return 7 } }
            const query = rs.fn(() => 'base')
            rs.setConfig({ restoreMocks: true, clearMocks: true })
            test('override', async () => {
                expect(rstest).toBe(rs)
                rs.spyOn(service, 'count', 'get').mockReturnValue(3)
                expect(service.count).toBe(3)
                query.mockReturnValueOnce('once')
                await query.withImplementation(() => 'temp', async () => {
                    expect(query()).toBe('temp')
                })
                expect(query()).toBe('once')
            })
            test('restored', () => {
                expect(service.count).toBe(7)
                expect(query).not.toHaveBeenCalled()
                expect(query()).toBe('base')
            })
        """, 2, globals=True)


if __name__ == "__main__":
    unittest.main()
