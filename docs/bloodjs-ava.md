# AVA tests in BloodJS

Import `test` from `ava` in an explicit test file. Both commands below run the
BloodJS interpreter with a fresh file environment. The test needs no AVA
installation. Each registered test has one result, including when it runs
several attempts. Check the exit status and the report's errors as well as
the test list. A hook can fail independently of a test.

```sh
PATH='' ./bloodtest --blood --json --test-ids sample.test.mjs
PATH='' ./bloodjs --test --vitest-cases sample.test.mjs
```

## Attempts and plans

Save this example as `sample.test.mjs`.

```js
import test from 'ava';

test('choose a parser', async t => {
  t.plan(3);
  const decimal = await t.try('decimal', x => {
    x.log('tried base 10');
    x.is(Number.parseInt('ff', 10), 255, 'invalid decimal');
  });
  decimal.discard();
  t.false(decimal.passed);
  t.is(decimal.errors[0].message, 'invalid decimal');

  const hex = await t.try('hex', x => {
    x.plan(2);
    x.is(Number.parseInt('ff', 16), 255);
    x.is(Number.parseInt('10', 16), 16);
  });
  hex.commit();
});
```

- Await `t.try([title,] implementation, ...args)`. Functions and AVA macros
  receive their own execution context. Attempts can start other attempts,
  return promises and register teardown callbacks. Teardowns run in reverse
  order before the result is available.
- The result exposes `title`, `passed`, `errors`, `logs`, `commit()` and
  `discard()`. The example's second title is `choose a parser ─ hex`. An
  unnamed second attempt would be `choose a parser ─ attempt 2`. Duplicate
  titles reject the promise.
- Decide every attempt before making assertions on its parent. A commit
  counts once toward the parent plan, regardless of the child's assertion
  count. A failed commit fails the parent even if the caller catches the
  exception. A discard counts zero. Repeating the same decision has no
  effect. Reversing a decision fails the parent.
- A commit retains the attempt's `t.log()` messages by default. A discard
  drops them. Pass `{retainLogs: false}` or `{retainLogs: true}` to change this.
  Changing the result's log array leaves the saved messages intact.
- A body with zero assertions needs `t.plan(0)`. Skipped assertions count.
  `t.plan.skip()` leaves the plan unchanged. A missing decision still fails a
  zero plan. Use `await` or return promise assertions to keep the body open.
- `t.throws()` and `t.throwsAsync()` accept real errors and error subclasses.
  An object inheriting from `Error.prototype` alone fails. Use an explicit
  own `any: true` expectation when testing a thrown non-error value.
  A successful `t.notThrowsAsync()` resolves to `true`.

## Boundaries

The reference for these behaviors is AVA 8.6.1. BloodJS runs ordinary test
bodies serially. Overlapping attempts within a body share the event loop
and the parent's resource limits. Each attempt receives a shallow copy of
the context at creation. AVA can defer this copy until the first read.
Mutations of nested objects and other shared state survive a discard.

Attempts are available inside tests. Calling `t.try()` from a hook fails
the hook. Unsupported interpreter operations and resource limits fail the
run even inside a discarded attempt or a test marked `failing`. Snapshot
comparisons, per-attempt timeouts, observable results and custom thenables
returned directly from an attempt are unsupported. The top-level numeric
`t.timeout()` argument is accepted but does not enforce an AVA deadline.
The interpreter's limits still apply. Avoid depending on the exact order
of detached promise callbacks.

BloodJS uses its own value formatting and source locations. Attempt errors
expose the first failure, including the assertion name or thrown cause when
available. AVA's reporter diffs, full assertion stacks, worker processes
and project configuration are outside this adapter.

Run `python3 tests/test_bloodjs_ava_attempts.py -v` after building both
executables. The self-contained checks include a dependency change and
repair with identical test source, diagnostics for failed commits, and
negative controls for stale contexts and unsupported operations.
