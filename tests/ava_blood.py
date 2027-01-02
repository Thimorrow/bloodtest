"""AVA on BloodJS, its standalone executable and hybrid selection."""

import json
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'import test from "ava";\n'


class BloodAVA(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ava interpreter ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "package.json").write_text('{"type":"module","scripts":{"test":"ava"}}')

    def check_cli(self, files, counts, mode, *options):
        direct = mode == "--test"
        binary = ROOT / ("bloodjs" if direct else "bloodtest")
        with TemporaryDirectory() as home:
            proc = sp.run(
                [binary, mode, "--json", *options, *files],
                cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                capture_output=True, text=True, timeout=15, check=False,
            )
        self.assertEqual(proc.returncode, int(counts[1] > 0), proc)
        r = json.loads(proc.stdout)
        engine = {"--native": "blood", "--hybrid": "hybrid"}.get(mode, "bloodjs")
        self.assertEqual(r["engine"], engine, r)
        self.assertEqual(r["files"], len(files), r)
        self.assertEqual((r["passed"], r["failed"], r["skipped"]), counts, r)
        for key in ("errors", "logs"):
            r[key] = [s.partition(" > ")[2] for s in r[key]]
        return r

    def compare(self, body, counts, *options, full=False):
        case = self.root / "case.test.ts"
        case.write_text(HEADER + body)
        first = self.check_cli([case], counts, "--blood", *options)
        if not options:
            standalone = self.check_cli([case], counts, "--test")
            # Only bloodtest has the versioned fields of docs/json-report.md.
            self.assertEqual(standalone, {k: v for k, v in first.items() if k not in ("schema_version", "failures")})
        if full:
            native = self.check_cli([case], counts, "--native", *options)
            self.assertEqual(native["logs"], first["logs"])
            self.assertCountEqual(
                [s.partition(": ")[0] for s in native["errors"]],
                [s.partition(": ")[0] for s in first["errors"]],
            )
        return first

    def test_registration_and_macros(self):
        source = """
          const check = test.macro({
            exec(t, a: number, b: number) {
              t.plan(3);
              t.is(t.title, 'adds 1 2');
              t.is(a + b, 3);
              t.true(t.passed);
            },
            title(provided, a, b) { return provided + '  ' + a + ' ' + b; }
          });
          test(' adds ', check, 1, 2);
          test.serial('regular', test.macro((t, expected) => t.is(expected, true)), true);
          test.serial.todo('later');
          test.skipIf(true).only('disabled', t => t.fail());
          test.failing('known', t => t.is(1, 2));
          test.serial.failing('surprise', t => t.pass());
          test.runIf(true).skipIf(false)('path', t => t.is(test.meta.file, import.meta.url));
        """
        r = self.compare(source, (4, 1, 2), full=True)
        self.assertIn("surprise", r["errors"][0])
        self.compare(source, (1, 0, 6), "-t", "adds 1", full=True)
        self.compare("""
          test('invisible', t => t.fail());
          test.only('chosen', t => t.pass());
          test.serial.failing.only('also chosen', t => t.fail());
        """, (2, 0, 0), full=True)

    def test_hook_order_and_context_lifetime(self):
        source = """
          const events = [];
          test.before(t => {
            t.context = {start: 1, nested: {seen: []}};
            t.teardown(() => {
              t.is(t.context.start, 1);
              t.deepEqual(t.context.nested.seen, ['second', 'first', 'third']);
              t.log('closed');
            });
          });
          test.beforeEach('init', t => {
            const {is} = t;
            is(t.context.start, 1);
            events.push(t.title);
            t.context.start = 2;
            t.teardown(() => {
              t.plan(1);
              is(t.context.answer, 42);
              events.push(t.title);
            });
          });
          const body = t => {
            t.is(t.context.start, 2);
            t.context.nested.seen.push(t.title);
            t.context = {answer: 42};
            events.push(t.title);
            t.teardown(() => events.push('late ' + t.title));
            t.teardown(() => events.push('early ' + t.title));
          };
          test('first', body);
          test.serial('second', body);
          test('third', body);
          test.afterEach('check', t => { t.true(t.passed); events.push(t.title); });
          test.afterEach.always('audit', t => events.push(t.title));
          test.after(() => console.log(events.join('|')));
        """
        result = self.compare(source, (3, 0, 0), full=True)
        self.assertEqual(result["logs"][-1], "closed")
        self.assertIn("init for first|init for third|first|early first|third", result["logs"][0])

    def test_setup_failure_unwinds_and_postcondition_counts(self):
        source = """
          test.beforeEach('open', t => {
            t.teardown(() => t.is(t.context.n, 2));
            if (t.title === 'open for missing') t.fail('stop');
          });
          test('missing', t => t.fail('unreachable'));
          test('present', t => { t.context.n = 2; t.pass(); });
          test.afterEach('check', t => t.fail('bad postcondition'));
          test.afterEach.always(t => t.log('always', t.passed));
          test.after(() => { throw Error('unreachable'); });
          test.after.always(t => t.log('closed'));
        """
        r = self.compare(source, (1, 3, 0), full=True)
        self.assertEqual(r["logs"], ["always false", "always true", "closed"])
        self.assertCountEqual(
            [e.partition(": ")[0] for e in r["errors"]],
            ["open for missing", "open teardown for missing", "check for present"],
        )

    def test_assertions_plans_and_caught_failures(self):
        source = """
          test('values', t => {
            t.plan(10);
            t.is(NaN, NaN);
            t.not(0, -0);
            t.notDeepEqual(new Set([1, 2]), new Set([2, 1]));
            t.notDeepEqual(new Map([[1, 2], [3, 4]]), new Map([[3, 4], [1, 2]]));
            t.like({a: [1, 2, 3], b: 4}, {a: [1, 2]});
            t.like({a: undefined}, {b: undefined});
            const re = /foo/g;
            t.regex('foo', re);
            t.regex('foo', re);
            t.is(re.lastIndex, 3);
            t.is.skip(1, 2);
          });
          test('exceptions', t => {
            const error = Error('boom');
            const result = t.throws(() => { throw error; }, {
              is: error, name: 'Error', instanceOf: Error, message: /oo/g,
            });
            t.is(result, error);
            t.is(t.throws(() => { throw null; }, {any:true}), null);
            t.throws(() => { throw error; }, {message: text => text === 'boom'});
            t.true(t.notThrows(() => 1));
          });
          test('plan', t => { t.plan(2); t.pass(); });
          test('empty', t => {});
          test('late assertion', t => { t.pass(); t.teardown(() => t.pass()); });
          test('caught', t => { try { t.is(1, 2); } catch {} t.false(t.passed); });
          test('wrong error', t => t.throws(() => { throw Error('x'); }, {message: 'y'}));
          test('false positive', t => t.notRegex(1, /a/));
          test('zero', t => t.plan(0));
        """
        r = self.compare(source, (3, 6, 0), full=True)
        self.assertIn("Planned for 2", "\n".join(r["errors"]))

    def test_unsupported_is_never_an_expected_failure(self):
        r = self.compare("""
          test.failing('unsupported', t => t.snapshot(1));
          test.failing('unsupported operation', t => t.throws(() => [1].missing()));
          test('unhandled thenable', t => { t.pass(); return {then() {}}; });
          test('unsupported caught', t => { try { t.try(x => x.pass()); } catch {} t.pass(); });
        """, (0, 4, 0))
        self.assertEqual(len(r["errors"]), 4)
        self.assertIn("Unsupported AVA assertion", r["errors"][0])
        self.assertIn("thenable", r["errors"][2])
        self.compare("test('dup', t => t.pass()); test(' dup ', t => t.pass());", (0, 1, 0))

    def test_context_token_cannot_target_a_later_test(self):
        r = self.compare("""
          let previous;
          test.serial('retain', t => { previous = t; t.pass(); });
          test.serial('old', t => { t.pass(); previous.pass(); });
        """, (1, 1, 0))
        self.assertIn("Inactive AVA", r["errors"][0])

    def test_invalid_usage_and_registration(self):
        self.compare("""
          test('catch usage errors', t => {
            try { t.teardown({}); } catch (e) { t.is(e.name, 'TypeError'); }
            try { t.plan('bad'); } catch (e) { t.is(e.name, 'TypeError'); }
            t.plan(2);
          });
          test('invalid plan', t => { t.pass(); t.plan('bad'); });
          test('teardown', t => { t.pass(); t.teardown({}); });
        """, (1, 2, 0), full=True)
        for source in (
            "test('a');",
            "test.todo('bad', t => t.pass());",
            "test('outer', t => { test('inner', u => u.pass()); t.pass(); });",
            "test('none', () => {});",
        ):
            with self.subTest(source):
                self.compare(source, (0, 1, 0))

    def test_namespace_reexport_and_hybrid_no_retry(self):
        (self.root / "api.ts").write_text("export { default as run } from 'ava';")
        sync = self.root / "a.test.ts"
        sync.write_text("""
          import {run} from './api.js';
          import * as ava from 'ava';
          run('identity', t => t.is(run, ava.default));
          run('broken', t => { t.log('once'); t.is(1, 2); });
        """)
        special = self.root / "b.test.ts"
        special.write_text(HEADER + "test('timeout', t => { t.timeout(1000); t.pass(); });")
        async_case = self.root / "c.test.ts"
        async_case.write_text(HEADER + "test('async', async t => { await t.notThrowsAsync(Promise.resolve()); });")
        for options in [(), ("--serial",)]:
            r = self.check_cli([sync, special, async_case], (3, 1, 0), "--hybrid", *options)
            self.assertEqual(r["bloodjs_files"], [str(sync), str(async_case)])
            self.assertEqual(r["jsc_files"], [str(special)])
            self.assertEqual(r["logs"], ["once"])
            self.assertIn("broken", r["errors"][0])
        self.check_cli([async_case], (1, 0, 0), "--blood")

    def test_callback_receivers(self):
        self.compare("""
          const macro = test.macro({
            title() { return typeof this.exec; },
            exec(t) {
              t.is(t.title, 'function');
              t.is(this, null);
              t.throws(() => { throw Error('boom'); }, {
                name: 'Error',
                message(value) { return this.name === 'Error' && value === 'boom'; }
              });
            }
          });
          test.before(function (t) { t.is(this, null); });
          test(macro);
        """, (1, 0, 0))

    def test_dependency_can_break_and_recover(self):
        dep = self.root / "math.ts"
        original = "export const sum = (a: number, b: number) => a + b;"
        dep.write_text(original)
        source = """
          import {sum} from './math.js';
          test('sum', t => t.is(sum(2, 3), 5));
          test('unchanged', t => t.is(sum(2, 0), 2));
        """
        self.compare(source, (2, 0, 0))
        dep.write_text(original.replace("a + b", "a - b"))
        result = self.compare(source, (1, 1, 0))
        self.assertIn("sum: ", result["errors"][0])
        dep.write_text(original)
        self.compare(source, (2, 0, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
