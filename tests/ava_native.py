"""AVA lifecycle in the compiled engine, with no executable search path."""

import json
import os
import re
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
IMPORT = 'import test from "ava";\n'


class NativeAVA(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ava native ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "package.json").write_text(
            '{"type":"module","scripts":{"test":"ava"}}'
        )

    def write(self, name, source):
        path = self.root / name
        path.write_text(source)
        return path

    def cli(self, files, counts, *options, stdin=None):
        with TemporaryDirectory() as home:
            proc = sp.run(
                [BIN, "--native", "--json", *options, *files],
                cwd=self.root, input=stdin, text=True, capture_output=True,
                env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                timeout=15, check=False,
            )
        self.assertEqual(proc.returncode, int(counts[1] != 0), proc)
        reports = list(map(json.loads, proc.stdout.splitlines()))
        self.assertEqual(len(reports), 1 if stdin is None else stdin.count("\n"), proc)
        for report in reports:
            self.assertEqual(report["engine"], "blood", report)
            self.assertEqual(report["files"], len(files), report)
            self.assertEqual(
                tuple(report[key] for key in ("passed", "failed", "skipped")),
                counts, report,
            )
            for field in ("logs", "errors"):
                report[field] = [s.partition(" > ")[2] for s in report[field]]
        return reports[-1]

    def native(self, source, counts, *options):
        return self.cli([self.write("case.test.js", IMPORT + source)], counts, *options)

    def reference(self, counts):
        # If available, check the exact same file against the pinned AVA CLI.
        # The native checks never need a project dependency or a Node binary.
        runners = os.environ.get("BLOODTEST_RUNNERS")
        if not runners:
            return
        modules = self.root / "node_modules"
        modules.mkdir(exist_ok=True)
        ava = Path(runners).expanduser().resolve() / "node_modules" / "ava"
        link = modules / "ava"
        link.symlink_to(ava)
        try:
            proc = sp.run(
                [shutil.which("node"), ava / "entrypoints/cli.js", "--tap", "case.test.js"],
                cwd=self.root, capture_output=True, text=True, timeout=30, check=False,
            )
        finally:
            link.unlink()
        self.assertEqual(proc.returncode, int(counts[1] != 0), proc)
        totals = dict(re.findall(r"^# (pass|fail|skip|todo|tests) (\d+)$", proc.stdout, re.MULTILINE))
        self.assertEqual(int(totals["tests"]), sum(counts), proc)
        self.assertEqual(
            (int(totals["pass"]), int(totals["fail"]),
             int(totals.get("skip", 0)) + int(totals.get("todo", 0))),
            counts, proc,
        )

    def test_context_teardowns_and_macro_titles(self):
        source = """
          const order = [];
          test.before(t => {
            t.is(t.passed, undefined);
            t.context = {shared: [], initial: 1};
            t.teardown(() => {
              t.is(t.title, 'before function teardown');
              t.is(t.context.initial, 1);
              t.deepEqual(order, ['test B', 'test A', 'after', 'always', 'setup', 'file']);
              t.log('closed');
            });
          });
          test.beforeEach('init', t => {
            t.is(t.title, 'init for adds 3');
            t.is(t.context.initial, 1);
            const {is, plan} = t;
            t.teardown(async () => {
              await Promise.resolve();
              plan(2);
              is(t.title, 'init teardown for adds 3');
              is(t.context.answer, 3);
              order.push('setup');
            });
            t.context.initial = 9;
          });
          test.afterEach(t => { t.true(t.passed); order.push('after'); });
          test.afterEach.always(t => { t.true(t.passed); order.push('always'); });
          const sum = test.macro({
            title: (given, a, b) => (given || 'adds') + '  ' + (a + b),
            exec(t, a, b) {
              t.plan(3);
              t.is(t.title, 'adds 3');
              t.is(t.context.initial, 9);
              t.context.shared.push(a + b);
              t.context = {answer: a + b};
              t.teardown(() => order.push('test A'));
              t.teardown(async () => { await null; order.push('test B'); });
              t.true(t.passed);
            },
          });
          test(sum, 1, 2);
          test.after(t => { t.deepEqual(t.context.shared, [3]); order.push('file'); });
        """
        report = self.native(source, (1, 0, 0))
        self.assertEqual(report["logs"], ["closed"])
        self.reference((1, 0, 0))

    def test_serial_order_concurrency_and_hook_barriers(self):
        source = """
          const order = [];
          let unblock;
          const ready = new Promise(resolve => { unblock = resolve; });
          test.before(async () => { await ready; order.push('end'); });
          test.before(() => { order.push('start'); unblock(); });
          test.serial.before(t => t.deepEqual(order, ['start', 'end']));
          test.before(() => { order.push('after barrier'); });
          let release;
          const started = new Promise(resolve => { release = resolve; });
          test('first', async t => {
            t.timeout(2000);
            t.context.value = 'first';
            await started;
            t.is(t.context.value, 'first');
          });
          test.serial('serial', async t => {
            await null;
            t.deepEqual(order, ['start', 'end', 'after barrier']);
            order.push('serial');
          });
          test('second', t => {
            release();
            t.is(t.context.value, undefined);
            t.is(order.at(-1), 'serial');
          });
        """
        self.native(source, (3, 0, 0))
        self.reference((3, 0, 0))

    def test_hook_failures_are_independent_results(self):
        source = """
          test.beforeEach('setup', t => {
            t.teardown(() => t.is(t.context.value, 1));
            if (t.title === 'setup for blocked') t.fail('stop before body');
          });
          test('blocked', t => t.fail('body unreachable'));
          test('passed', t => { t.context.value = 1; t.pass(); });
          test.afterEach('check', t => t.fail('bad postcondition'));
          test.afterEach.always(t => t.log('always', t.passed));
          test.after(t => t.fail('after unreachable'));
          test.after.always(t => t.log('last'));
        """
        result = self.native(source, (1, 3, 0))
        self.assertCountEqual(
            [s.partition(": ")[0] for s in result["errors"]],
            ["setup for blocked", "setup teardown for blocked", "check for passed"],
        )
        self.assertCountEqual(result["logs"], ["always true", "always false", "last"])
        self.reference((1, 3, 0))

    def test_setup_failure_unwinds_even_when_tests_cannot_run(self):
        source = """
          test.serial.before(t => {
            t.teardown(() => t.log('cleanup'));
            t.fail('setup');
          });
          test.before(t => t.fail('unreachable setup'));
          test('first', t => t.fail());
          test('second', t => t.fail());
          test.after(t => t.fail());
          test.after.always(t => t.log('postcondition'));
        """
        report = self.native(source, (0, 1, 0))
        self.assertIn("before function", report["errors"][0])
        self.assertEqual(report["logs"], ["postcondition", "cleanup"])

    def test_skips_expected_failures_and_only(self):
        source = """
          test.before.skip(t => t.fail());
          test.serial.after.always.skip(t => t.fail());
          test.skipIf(true).only('disabled', t => t.fail());
          test.runIf(false).serial.failing('also disabled', t => t.pass());
          test.runIf(true).skipIf(false)('enabled', t => t.pass());
          test.serial.todo('todo');
          test.failing('known', t => t.fail('expected failure'));
          test.serial.failing('unexpected success', t => t.pass());
          test.failing('catch', t => { try { t.is(1, 2); } catch {} });
        """
        report = self.native(source, (3, 1, 3))
        self.assertIn("unexpected success", report["errors"][0])
        self.reference((3, 1, 3))
        only = """
          test('other', t => t.fail());
          test.only('chosen', t => t.pass());
          test.serial.failing.only('known', t => t.fail());
          test.todo('left out');
        """
        self.native(only, (2, 0, 0))
        self.native(only, (0, 1, 3), "-t", "other")

    def test_attempts_plans_and_rejections(self):
        source = """
          test('attempt', async t => {
            t.plan(4);
            t.context = {count: 1};
            const check = test.macro({
              exec(x, value) { x.log('attempt log'); x.context.count++; x.is(value, 1); },
              title: (_, value) => 'check ' + value,
            });
            const a = await t.try(check, 0);
            a.discard();
            t.false(a.passed);
            t.is(a.errors.length, 1);
            t.is(t.context.count, 1);
            const b = await t.try(check, 1);
            b.commit();
            b.commit();
          });
          test('bad attempt', async t => {
            const result = await t.try(x => x.fail('inner'));
            try { result.commit(); } catch {}
          });
          test('undecided', async t => { await t.try(x => x.pass()); });
          test('pending', async t => {
            const a = await t.try(x => x.pass());
            t.pass();
            a.discard();
          });
          test('unawaited', t => { t.notThrowsAsync(Promise.resolve()); });
          test('observed', t => t.notThrowsAsync(Promise.resolve()));
          test('observable', t => ({
            subscribe({complete}) { t.pass(); complete(); }
          }));
          test('error', t => ({
            subscribe({error}) { t.pass(); error(Error('bad subscription')); }
          }));
        """
        result = self.native(source, (3, 5, 0))
        self.assertCountEqual(
            [s.partition(": ")[0] for s in result["errors"]],
            ["bad attempt", "undecided", "pending", "unawaited", "error"],
        )
        self.assertEqual(result["logs"], ["attempt log"])
        self.reference((3, 5, 0))

    def test_timeout_and_teardown_rules(self):
        source = """
          test('deadline', t => {
            t.timeout(10, 'deadline marker');
            t.teardown(() => t.log('unwound'));
            return new Promise(() => {});
          });
          test('cleared', async t => {
            t.timeout(10); t.timeout.clear();
            await new Promise(resolve => setTimeout(resolve, 20)); t.pass();
          });
          test('snapshot skip', t => { t.plan(1); t.snapshot.skip(); });
          test('invalid timeout', t => { t.timeout(100, 1); t.pass(); });
          test('fail on teardown', t => { t.pass(); t.teardown(() => t.pass()); });
          test('throw', t => { t.pass(); t.teardown(() => { throw undefined; }); });
        """
        report = self.native(source, (2, 4, 0))
        self.assertIn("deadline marker", "\n".join(report["errors"]))
        self.assertEqual(report["logs"], ["unwound"])
        self.native("test.failing('unsupported', t => t.snapshot(1));", (0, 1, 0))

    def test_shared_vm_reset_filters_and_file_metadata(self):
        source = """
          import { registerCompletionHandler } from 'ava';
          const path = test.meta.file;
          test.before(t => { t.context.path = path; });
          test('same', t => t.is(t.context.path, import.meta.url));
          registerCompletionHandler(() => console.log(path));
        """
        names = ["a space #1.test.js", "b.test.js"]
        files = [self.write(name, IMPORT + source) for name in names]
        report = self.cli(files, (2, 0, 0), "--serial", "--no-isolate")
        self.assertEqual(report["logs"], [file.as_uri() for file in files])
        report = self.cli(files, (2, 0, 0), "--stdin", "--hot", stdin="\n\n")
        self.assertEqual(report["logs"], [file.as_uri() for file in files])
        bad = self.write("0.test.js", IMPORT + "test.only('same', t => t.fail()); missing()")
        self.cli([bad, *files], (2, 1, 0), "--serial", "--no-isolate")

    def test_comparison_and_failure_values(self):
        source = """
          test('views and boxes', t => {
            t.notDeepEqual(new Number(1), 2n ** 2n === 4n && new Number(2));
            t.deepEqual(new String('x'), new String('x'));
            t.notDeepEqual(new ArrayBuffer(1), new ArrayBuffer(2));
            const bytes = new Uint8Array([3, 5, 6, 8]);
            t.deepEqual(new DataView(bytes.buffer, 1, 2), new DataView(bytes.slice(1, 3).buffer));
            t.notDeepEqual(bytes.buffer, bytes.slice().reverse().buffer);
            t.notDeepEqual(Promise.resolve(1), Promise.resolve(1));
            const same = Promise.resolve();
            t.deepEqual([same], [same]);
          });
          test('error details', async t => {
            const a = await t.try(x => { try { x.fail('first'); } catch (e) { x.log(e.name); } });
            a.discard();
            t.deepEqual(a.logs, ['TestFailure']);
            t.is(a.errors[0].name, 'AssertionError');
            t.is(a.errors[0].message, 'first');
            t.is(a.errors[0].assertion, 't.fail()');
            const b = await t.try(() => { throw Error('boom'); });
            b.discard();
            t.is(b.errors[0].cause.message, 'boom');
          });
          test('wrong byte', t => t.deepEqual(new Uint8Array([1]), new Uint8Array([2])));
          test('same box', t => t.notDeepEqual(new Number(2), new Number(2)));
        """
        result = self.native(source, (2, 2, 0))
        self.assertCountEqual([e.partition(": ")[0] for e in result["errors"]], ["wrong byte", "same box"])
        self.reference((2, 2, 0))

    def test_exception_message_predicate_receiver(self):
        source = """
          test('predicate', async t => {
            const expected = {
              name: 'Error',
              message(text) { return this.name === 'Error' && text === 'marker'; },
            };
            t.throws(() => { throw Error('marker'); }, expected);
            await t.throwsAsync(async () => { throw Error('marker'); }, expected);
          });
        """
        self.native(source, (1, 0, 0))
        self.reference((1, 0, 0))

    def test_dependency_fault_and_repair(self):
        dep = self.write("value.js", "export const add = (a, b) => a + b;")
        source = """
          import {add} from './value.js';
          test.before(t => { t.context.add = add; });
          test('sum', t => t.is(t.context.add(2, 3), 5));
          test('zero', t => t.is(t.context.add(0, 0), 0));
        """
        self.native(source, (2, 0, 0))
        original = dep.read_bytes()
        dep.write_text("export const add = (a, b) => a - b;")
        result = self.native(source, (1, 1, 0))
        self.assertIn("sum: ", result["errors"][0])
        dep.write_bytes(original)
        self.native(source, (2, 0, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
