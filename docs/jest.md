# Running Jest tests natively

Run `bloodtest --native --framework jest --json` from the directory containing the Jest configuration or `package.json`. This selects the embedded JavaScriptCore runtime, one isolated context per test file. Bloodtest compiles the project's JavaScript and TypeScript with its linked compiler. It does not launch Jest, Node, Bun or a package script, even when a test fails. The application and any libraries imported by the tests must still be installed.

| Command | What it runs |
| --- | --- |
| `bloodtest --framework jest` | Tests selected by the local Jest configuration, with Jest globals by default |
| `bloodtest --framework jest --serial src` | Matching files below `src`, one file at a time |
| `bloodtest --framework jest -t checkout` | Selected test names containing `checkout` |
| `bloodtest --framework jest --watch --json` | Affected tests and outstanding failures after edits |
| `bloodtest --native math.test.ts` | A test importing its API from `@jest/globals`, without Jest project configuration |
| `bloodtest --blood --serial --json math.test.ts` | The separate BloodJS interpreter on a supported test file |

Use `--stdin --json` for one run per input line. The JSON engine is `blood` for JavaScriptCore and `bloodjs` for BloodJS. Check the process exit code and the `files`, `passed`, `failed`, `skipped` and `errors` fields together. A suite or setup failure can prevent test registration. For example, a failing `afterAll` with no earlier failure adds a failure to the report even if every test body passed. The skipped count includes pending todo cases.

## Try a dependency change

Save these files in an empty directory.

```ts
// total.ts
export function total(values: number[], visit: (value: number) => void) {
  let sum = 0
  for (const value of values) {
    visit(value)
    sum += value
  }
  return sum
}
```

```ts
// total.test.ts
import { expect, jest, test } from "@jest/globals"
import { total } from "./total"

test("adds every item once", () => {
  const visit = jest.fn()
  expect(total([2, 5], visit)).toBe(7)
  expect(visit).toHaveBeenCalledTimes(2)
})
```

Run `bloodtest --framework jest --serial --json`. Expect one file, one pass and no failures or skips. Add a second `visit(value)` to the loop in `total.ts`. Running the same command should now fail `adds every item once` and exit with status 1. Remove the extra call to restore the passing result.

## Configuration and setup

The native reader accepts one static `jest.config.*` file or the `jest` field of `package.json`. Supported configuration extensions are `.js`, `.cjs`, `.mjs`, `.ts`, `.cts`, `.mts` and `.json`. The current directory supplies the configuration even when you pass explicit test paths. `--config` belongs to the Vite and Vitest integration.

```ts
// jest.config.ts
export default {
  roots: ["<rootDir>/src"],
  testMatch: ["**/*.test.ts", "**/*.test.tsx"],
  moduleNameMapper: { "^@app/(.*)$": "<rootDir>/src/$1" },
  setupFilesAfterEnv: ["<rootDir>/setup.ts"],
  clearMocks: true,
  restoreMocks: true,
  testTimeout: 2000,
}
```

- Without explicit patterns, discovery includes files in `__tests__` and common `.test` and `.spec` filenames. `roots`, `testMatch` or `testRegex`, and `testPathIgnorePatterns` also constrain explicit paths. Regular expressions use Go's regexp syntax.
- The last matching `testMatch` rule wins. Put exclusions after inclusions. With only exclusions, even `package.json` can become an empty test suite. Use a positive pattern such as `**/*.test.ts` to limit the search. Repeated filename groups such as `+(spec|test)` are supported.
- The first matching `moduleNameMapper` rule supplies the entire destination, including any numbered capture substitutions. For example, `"\\.css$": "<rootDir>/style.js"` maps both `./theme.css` and `./nested/app.css` to the same module. Each rule accepts one replacement string.
- `setupFiles` run before the test API is installed. `setupFilesAfterEnv` run after it. Bloodtest waits for asynchronous setup functions exported by CommonJS and for top-level await in setup and entry modules. With `injectGlobals: false`, import the API from `@jest/globals`.
- `clearMocks`, `resetMocks`, `restoreMocks` and `resetModules` take effect before user `beforeEach` hooks. Promise tests and callbacks taking `done` have real deadlines even under fake timers. The host also enforces its own execution and timer queue limits.
- The default environment is `node`. For DOM tests install `jsdom` locally and set `testEnvironment: "jsdom"`, or add a leading `/** @jest-environment jsdom */` docblock. Individual files can opt back into `node`. The DOM is created before setup. Options include `url`, `html`, `referrer`, `contentType`, `pretendToBeVisual`, `storageQuota` and `includeNodeLocations`. Network clients, browser script execution and custom environment classes are unsupported.

## Assertions, mocks and snapshots

The native API supports nested suites, lifecycle hooks, table-driven cases, focused tests, assertion counts, promise matchers, asymmetric matchers, and synchronous or asynchronous matchers registered with `expect.extend`. The supported `test.failing` subset inverts assertion and snapshot mismatches only. Arbitrary exceptions, missing APIs, missing snapshots and timeouts remain failures.

Use `jest.fn`, `jest.spyOn`, `jest.replaceProperty` and the mock lifecycle methods for call history and restoration. Modern fake timers include manual advancement, automatic tick intervals, `performance.now()` and frame callbacks in DOM tests. Legacy fake timers are unsupported.

Use literal module names for mocks. The compiler moves standalone top-level `jest.mock` and `jest.unmock` calls ahead of static imports. `jest.doMock` runs where it is written. Factories, manual `__mocks__` files, `requireActual`, `requireMock`, module isolation and resets use the file's module graph. For ESM mocks register `jest.unstable_mockModule` before the dynamic import. A synchronous re-export cannot wait for an asynchronous mock factory. Use `--framework jest` for virtual modules referenced by other files.

Snapshot checks are read-only without `--update`. Inline expectations and existing v1 `__snapshots__/<test-file>.snap` entries are compared using the test name, optional hint and occurrence number. Snapshot files are parsed as data. Custom serializers work via `expect.addSnapshotSerializer` and `snapshotSerializers` in configuration. Missing, invalid and mismatched entries fail the run. Unused entries are checked for a fully executed file. There is no project-wide scan for orphan files. `--update` (`-u`) writes missing and changed snapshots, including inline ones, and removes unused entries of a file whose tests all ran and passed. Inline snapshots get the indentation that Jest uses with Prettier. In test files that a Babel configuration transforms, BloodJS reports changed inline snapshots as failures and does not write them.

In the jsdom environment you can compare a rendered element, text node, comment or document fragment directly. The serializer sorts attributes and preserves child order and adjacent text nodes. A change to a checked-in snapshot is visible on the next `--stdin` run without recompiling the test.

## Boundaries

The experimental BloodJS interpreter supports a smaller synchronous subset, including named imports from `@jest/globals`, globals, function mocks, simple method spies, assertion counts and common matchers. Use `--blood` or standalone `bloodjs --test` with explicit files. In this interpreter `expect.stringMatching` rejects global and sticky regular expressions because a comparison cannot update their search position. [DOM environments](../BLOODJS.md#dom-environments) lists what works with a DOM. [BloodJS](../BLOODJS.md#project-test-commands-in-bloodtest) lists the supported project configuration, module mocks and snapshots. Unsupported syntax or interpreter limits can fail a file before any test runs. With `--blood --framework jest`, a manual mock of an installed package applies without `jest.mock` when its `__mocks__` directory lies between the test file and the nearest `package.json`. The mock may forward to a local ES module with `module.exports = require("./file")`. Other uses of `require` for a local ES module fail with an error.

The native runner reports a failure if every selected case is skipped. Jest can exit successfully in that situation. Flow annotations in JavaScript files that require a Babel preset are unsupported. Use TypeScript extensions for TypeScript source.

Run only trusted projects. Native execution can read local files and execute project dependencies. Use the installed Jest runner for arbitrary transforms, multi-project scheduling, coverage, custom reporters or other unsupported features. `--project` explicitly allows the configured project command to run.
