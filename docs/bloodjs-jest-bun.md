# Jest and Bun assertions in BloodJS

Use a named import from `@jest/globals` or `bun:test` to select the matcher
behavior for each `expect`. For tests that use globals, pass
`--framework jest` or `--framework bun` to either `bloodtest --blood` or
`bloodjs --test`.

```js
import { expect, test } from "@jest/globals"

test("profile", async () => {
  const profile = { "user.id": 2, user: { id: 7 } }
  expect(profile).toHaveProperty("user.id", 7)
  expect(profile).toHaveProperty(["user.id"], 2)
  expect(new Set(["admin"])).toContain("admin")
  await expect(() => Promise.resolve(profile)).resolves.toMatchObject({
    user: { id: 7 }
  })
})
```

Save the example as `profile.test.mjs` and run either command.

```sh
./bloodtest --blood --json --test-ids profile.test.mjs
./bloodjs --test --json profile.test.mjs
```

Both commands run the file in BloodJS and report `"engine":"bloodjs"`.
Changing the import source to `bun:test` exercises the same example with Bun
matchers. There is no retry in another engine.

## Matcher behavior

- `toHaveProperty` interprets dots and numeric brackets in string paths.
  Use an array of keys for literal dots or brackets. A missing property
  differs from a property whose value is `undefined`.
- `toContain` uses strict equality for iterable elements and substring
  matching for strings. `toContainEqual` compares elements structurally.
  Maps yield key/value pairs and strings yield code points. Both runners
  consume synchronous iterators before comparing, so a later throw still
  fails the test.
- `toEqual` allows trailing holes and `undefined` elements. `toStrictEqual`
  checks array length and holes. Two distinct invalid dates compare unequal
  in both matchers.
- `toMatchObject` reads requested fields, including inherited properties and
  getters. An exception from a getter propagates through `.not`. Jest allows
  trailing `undefined` array elements in this matcher. Bun requires equal
  lengths. Bun 1.5.0 compares enumerable fields in this matcher. Different
  dates, regular expressions and collection contents can therefore match.
  Use `toEqual` for timestamp or entry comparisons. Jest compares the dates
  in nested fields. A missing field still fails on both paths.
- `toHaveLength` supports functions and objects with a `length` property.
  Jest requires a number. Bun also accepts numeric strings.
- Await or return `.resolves` and `.rejects` assertions. A promise factory
  runs once per matcher call. A synchronous exception from the factory fails
  the test. For `.rejects.toThrow("denied")`, Jest requires an error reason.
  Bun also matches a rejected string containing `"denied"`.
- Bun 1.5 matchers return a promise. BloodJS tracks pending assertions through
  the test deadline, including assertions that the test does not return.
  A failing matcher still rejects and can be caught by the test. A timer
  unrelated to an assertion still needs a returned promise or `done`.
  For a package with a numeric `packageManager` pin in the Bun 1.3 or 1.4
  series, the matcher waits before returning `undefined`. The control cases
  cover Bun 1.3.6, 1.4.5 and 1.5.0. No Bun executable is loaded by BloodJS.

## Jest callbacks

A Jest test that takes an extra required parameter receives a `done` function.
For `test.each`, the callback receives its row first. Call `done()` on success
or pass an error to signal failure. Calling it twice or also returning a
value or promise fails the test. If the event loop runs out of jobs before
completion, BloodJS reports the missing callback immediately. This differs
from Jest's timeout delay. The adapter also supplies `done` to Jest
`beforeAll`, `beforeEach`, `afterEach` and `afterAll` with a required parameter.
Ordinary functions passed to a test and its `beforeEach` and `afterEach` hooks
share one `this` object, which is new for every test.
A setup error blocks the test body. A failing suite teardown leaves the
completed case statuses intact and adds a separate error to the summary.
Hook errors cannot satisfy `test.failing`.

Jest tables can use `%p` and named columns, including literal punctuation.
Object previews truncate nested containers after one level. A tagged row
with missing values registers a failure under its test title. Later tests
still run. Custom pretty-format plugins are outside this adapter.

## Regression check

Run `python3 tests/test_bloodjs_jest_bun_expect.py` after building. The
[self-contained tests](../tests/test_bloodjs_jest_bun_expect.py) use a fresh
temporary directory and an empty executable search path. They change only
the imported implementation, check each title and status, then restore it.
The reference runs used Jest 30.5.2 on Node.js 24.22.2 and Bun 1.5.0.

| Implementation | Passed | Failed | Skipped | Exit |
| --- | ---: | ---: | ---: | ---: |
| Original | 14 | 0 | 1 | 0 |
| Broken | 8 | 6 | 1 | 1 |
| Restored | 14 | 0 | 1 | 0 |

The failing titles are `nested`, `indexed`, `membership`, `entries`, `resolved`
and `rejected`. The test named `disabled` stays skipped in all three runs.
