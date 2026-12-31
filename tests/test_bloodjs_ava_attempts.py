"""AVA attempts on both BloodJS entry points, without an installed runner."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
HEADER = "import test from 'ava';\n"

ATTEMPTS = HEADER + """
test('commit once', async t => {
  t.plan(1);
  const a = await t.try(x => { x.plan(3); x.pass(); x.is.skip(); x.true(x.passed); });
  a.commit();
  a.commit();
});
test('discard only', async t => {
  t.plan(0);
  const a = await t.try(x => { x.log('hidden'); x.fail('ignored'); });
  a.discard();
  a.discard();
});
test('macro context', async t => {
  t.context = {n: 2, shared: []};
  const macro = test.macro({
    title: (name, n) => name + '  ' + n,
    exec(x, n) {
      x.is(x.title, 'macro context ─ check 2');
      x.is(x.context.n++, n);
      x.context.shared.push(n);
      x.log('saved', n);
      x.teardown(() => x.log('last'));
      x.teardown(async () => { await Promise.resolve(); x.log('first'); });
    }
  });
  const a = await t.try(' check ', macro, 2);
  const logs = a.logs.slice();
  a.logs.push('not retained');
  a.commit();
  t.deepEqual(logs, ['saved 2', 'first', 'last']);
  t.deepEqual(a.errors, []);
  t.is(a.title, 'macro context ─ check 2');
  t.deepEqual(t.context, {n: 2, shared: [2]});
});
test('caught child', async t => {
  const a = await t.try(x => {
    try { x.fail('specific'); } catch (e) { x.log(e.name); }
    x.false(x.passed);
  });
  a.discard({retainLogs: true});
  t.false(a.passed);
  t.deepEqual(a.logs, ['TestFailure']);
  t.is(a.errors.length, 1);
  t.is(a.errors[0].name, 'AssertionError');
  t.is(a.errors[0].assertion, 't.fail()');
  t.is(a.errors[0].message, 'specific');
  t.true(t.passed);
});
test('nested', async t => {
  t.plan(1);
  const outer = await t.try(async x => {
    x.plan(2);
    const inner = await x.try(y => { y.log('muted'); y.pass(); });
    inner.commit({retainLogs: false});
    x.is(inner.title, 'nested ─ attempt 1 ─ attempt 1');
  });
  outer.commit();
});
test('overlap', async t => {
  const events = [];
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const slow = t.try('slow', async x => {
    events.push('begin');
    await gate;
    events.push('end');
    x.is(x.title, 'overlap ─ slow');
  });
  const fast = await t.try(x => { events.push('other'); x.plan(0); });
  fast.commit();
  release();
  (await slow).commit();
  t.is(fast.title, 'overlap ─ attempt 2');
  t.deepEqual(events, ['begin', 'other', 'end']);
});
test('attempt errors', async t => {
  const reason = new Error('marker');
  const a = await t.try(() => { throw reason; });
  a.discard();
  t.is(a.errors[0].cause, reason);
  t.is(a.errors[0].message, 'Error thrown in test');
  const b = await t.try(async () => { await Promise.resolve(); throw reason; });
  b.discard();
  t.is(b.errors[0].cause, reason);
  t.is(b.errors[0].message, 'Rejected promise returned by test');
  const c = await t.try(x => { x.pass(); x.teardown(() => { throw reason; }); });
  c.discard();
  t.is(c.errors[0], reason);
  const d = await t.try(x => x.plan(1));
  d.discard();
  t.is(d.errors[0].assertion, 't.plan()');
  t.is(d.errors[0].message, 'Planned for 1 assertion, but got 0.');
});
test('duplicate rejected', async t => {
  (await t.try('same', x => x.pass())).commit();
  await t.throwsAsync(t.try(' same ', x => x.pass()), {message: /Duplicate test title/});
  await t.throwsAsync(t.try('no body'), {instanceOf: TypeError});
});
test('async values', async t => {
  const a = await t.try(async x => {
    x.plan(2);
    x.true(await x.notThrowsAsync(Promise.resolve(42)));
  });
  a.commit();
});
test('suspended contexts', async t => {
  const wait = new Promise(resolve => setTimeout(resolve, 1));
  const child = t.try(async x => {
    x.context.id = 'child';
    const note = {text: 'closed'};
    x.teardown(() => x.log(note.text));
    await wait;
    x.is(x.context.id, 'child');
  });
  const failed = await t.try(x => x.fail('kept'));
  for (let i = 0; i < 35000; i++) {
    const row = {i, temp: [i]};
    if (row.i !== i) throw Error('lost row');
  }
  failed.discard();
  const a = await child;
  a.commit({retainLogs: false});
  t.deepEqual(a.logs, ['closed']);
  t.is(failed.errors[0].message, 'kept');
});
test('async details', async t => {
  const invalid = await t.try(x => x.throwsAsync(2));
  invalid.discard();
  t.is(invalid.errors[0].name, 'AssertionError');
  t.is(invalid.errors[0].assertion, 't.throwsAsync()');
  const late = await t.try(x => { x.pass(); x.teardown(() => x.fail()); });
  late.discard();
  t.is(late.errors[0].message, 'Assertion failed, but test has already finished');
});
test('returned chain', t => t.try(x => x.pass()).then(a => a.commit()));
test.failing('expected failure', async t => {
  (await t.try(x => x.fail('expected'))).commit();
});
"""
PASS_NAMES = [
    "commit once", "discard only", "macro context", "caught child", "nested", "overlap",
    "attempt errors", "duplicate rejected", "async values",
    "suspended contexts", "async details", "returned chain", "expected failure",
]

NEGATIVE = HEADER + """
test('failed commit', async t => {
  const a = await t.try(x => x.fail('child failed'));
  try { a.commit(); } catch {}
  t.false(t.passed);
});
test('async failed commit', async t => {
  const a = await t.try(async x => { await x.notThrowsAsync(Promise.reject(Error('bad')), 'child async'); });
  a.commit();
});
test('throw cause', async t => {
  (await t.try(() => { throw Error('sync cause'); })).commit();
});
test('reject cause', async t => {
  (await t.try(async () => { throw Error('async cause'); })).commit();
});
test('child plan', async t => { (await t.try(x => { x.plan(2); x.pass(); })).commit(); });
test('parent plan', async t => { t.plan(2); (await t.try(x => { x.pass(); x.pass(); })).commit(); });
test('zero plan', async t => { t.plan(0); (await t.try(x => x.plan(0))).commit(); });
test('discard no assertions', async t => { (await t.try(x => x.pass())).discard(); });
test('empty child', async t => { (await t.try(() => {})).commit(); });
test('undecided', async t => { t.plan(0); await t.try(x => x.pass()); });
test('forgot attempt', t => { t.try(x => x.pass()); });
test('wrong context', async t => { (await t.try(x => { t.pass(); x.pass(); })).discard(); });
test('pending', async t => { const a = await t.try(x => x.pass()); t.pass(); a.commit(); });
test('discard then commit', async t => {
  const a = await t.try(x => x.pass()); a.discard(); try { a.commit(); } catch {}
});
test('commit then discard', async t => {
  const a = await t.try(x => x.pass()); a.commit(); try { a.discard(); } catch {}
});
test('forgot assertion', t => { t.notThrowsAsync(Promise.resolve()); });
test('forgot in async body', async t => { t.notThrowsAsync(Promise.resolve()); });
test('forgot in attempt', async t => {
  (await t.try(async x => { x.notThrowsAsync(Promise.resolve()); })).commit();
});
test('bad async message', async t => { await t.notThrowsAsync(Promise.resolve(), 1); });
test('bad throws message', async t => { await t.throwsAsync(Promise.reject(Error('x')), undefined, {}); });
test('control', t => t.pass());
"""
FAILURES = {
    "failed commit": "child failed",
    "async failed commit": "child async",
    "throw cause": "sync cause",
    "reject cause": "async cause",
    "child plan": "Planned for 2 assertions, but got 1.",
    "parent plan": "Planned for 2 assertions, but got 1.",
    "zero plan": "Planned for 0 assertions, but got 1.",
    "discard no assertions": "Test finished without running any assertions",
    "empty child": "Test finished without running any assertions",
    "undecided": "Test finished, but not all attempts were committed or discarded",
    "forgot attempt": "Test finished, but not all attempts were committed or discarded",
    "wrong context": "an attempt is pending",
    "pending": "an attempt is pending",
    "discard then commit": "previously discarded",
    "commit then discard": "previously committed",
    "forgot assertion": "an assertion was not awaited",
    "forgot in async body": "an assertion was not awaited",
    "forgot in attempt": "an assertion was not awaited",
    "bad async message": "The assertion message must be a string",
    "bad throws message": "The assertion message must be a string",
}

BRANDS = HEADER + """
class Custom extends TypeError {}
test('genuine', async t => {
  const reason = new Custom('custom');
  t.is(t.throws(() => { throw reason; }, {instanceOf: Custom}), reason);
  t.is(await t.throwsAsync(Promise.reject(reason), {instanceOf: TypeError}), reason);
  t.throws(() => { throw Error('ok'); });
  const fake = Object.create(Error.prototype);
  t.is(t.throws(() => { throw fake; }, {any: true}), fake);
  t.is(await t.throwsAsync(Promise.reject(fake), {any: true}), fake);
});
test('prototype', t => t.throws(() => { throw Object.create(Error.prototype); }));
test('prototype async', async t => { await t.throwsAsync(Promise.reject(Object.create(Error.prototype))); });
test('inherited any', t => {
  const fake = Object.create(Error.prototype);
  const options = Object.create({any: true});
  options.is = fake;
  t.throws(() => { throw fake; }, options);
});
test('inherited any async', async t => {
  const fake = Object.create(Error.prototype);
  const options = Object.create({any: true});
  options.is = fake;
  await t.throwsAsync(Promise.reject(fake), options);
});
"""
BRAND_FAILURES = dict.fromkeys(
    ["prototype", "prototype async", "inherited any", "inherited any async"], "not an error"
)
REPAIR = HEADER + """
import {total} from './total.mjs';
test('sum', async t => {
  t.plan(1);
  const a = await t.try(x => x.is(total(4, 3), 7, 'wrong sum'));
  a.commit();
});
test('zero', async t => { (await t.try(x => x.is(total(4, 0), 4))).commit(); });
"""


class AvaAttempts(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def verify(self, source, names, failures, logs=()):
        case = self.root / "case.test.mjs"
        case.write_text(source)
        for binary, flags in (("bloodtest", ["--blood", "--json", "--test-ids"]),
                              ("bloodjs", ["--test", "--vitest-cases"])):
            with self.subTest(binary=binary):
                proc = subprocess.run(
                    [ROOT / binary, *flags, case.name], cwd=self.root, text=True,
                    env={"PATH": "", "HOME": str(self.root)}, capture_output=True, timeout=20,
                )
                self.assertEqual(proc.returncode, int(bool(failures)), proc)
                output = json.loads(proc.stdout)
                report = output.get("summary", output)
                tests = output["reports"][0]["tests"] if binary == "bloodjs" else output["tests"]
                self.assertEqual(report["engine"], "bloodjs")
                self.assertEqual((report["files"], report["passed"], report["failed"], report["skipped"]),
                                 (1, len(names) - len(failures), len(failures), 0), report)
                self.assertEqual([(t["titles"], t["status"]) for t in tests],
                                 [([n], "failed" if n in failures else "passed") for n in names])
                errors = [s.partition(" > ")[2] for s in report["errors"]]
                self.assertEqual(len(errors), len(failures), errors)
                for name, message in failures.items():
                    self.assertTrue(any(e.startswith(name + ": ") and message in e for e in errors), errors)
                self.assertEqual([s.partition(" > ")[2] for s in report["logs"]], list(logs))

    def test_attempts(self):
        self.verify(ATTEMPTS, PASS_NAMES, {}, ["saved 2", "first", "last", "TestFailure"])

    def test_failures(self):
        self.verify(NEGATIVE, [*FAILURES, "control"], FAILURES)

    def test_error_brand(self):
        self.verify(BRANDS, ["genuine", *BRAND_FAILURES], BRAND_FAILURES)

    def test_fault_and_repair(self):
        for op in ("+", "-", "+"):
            (self.root / "total.mjs").write_text(f"export const total = (a,b) => a {op} b;")
            self.verify(REPAIR, ["sum", "zero"], {"sum": "wrong sum"} if op == "-" else {})

    def test_stale_attempt_cannot_target_another_case(self):
        self.verify(HEADER + """
          let before;
          test.serial('retain', async t => { before = await t.try(x => x.pass()); before.commit(); });
          test.serial('reuse', async t => {
            const next = await t.try(x => x.pass());
            before.commit();
            next.commit();
          });
        """, ["retain", "reuse"], {"reuse": "Inactive AVA"})

    def test_capability_errors_cannot_be_discarded(self):
        self.verify(HEADER + """
          test.failing('unsupported', async t => {
            const a = await t.try(x => x.snapshot('x'));
            a.discard();
            t.pass();
          });
          test('timeout', async t => {
            const a = await t.try(x => { x.timeout(10); x.pass(); });
            a.discard();
            t.pass();
          });
        """, ["unsupported", "timeout"], {
            "unsupported": "Unsupported AVA assertion", "timeout": "Unsupported AVA attempt timeout",
        })


if __name__ == "__main__":
    unittest.main()
