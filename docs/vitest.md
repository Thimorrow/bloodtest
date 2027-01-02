# Running Vitest projects natively

From the project directory, run `bloodtest --framework vitest --json`. Bloodtest discovers a local `vitest.config.*` or `vite.config.*`, or uses Vitest defaults when neither exists. An explicit `--config` requires a readable configuration. A broken configuration or failing test ends the native run with a nonzero exit code.

Bloodtest uses its linked esbuild compiler and an isolated JavaScriptCore environment per test file. The JSON report identifies this path as `"engine":"blood"`. No Node executable, Vitest process or Vite server is started. The project still needs its application dependencies and any compilers or DOM packages used by the tests. Run only trusted projects.

| Command | Effect |
| --- | --- |
| `bloodtest --framework vitest src` | Run matching files under `src`, with default discovery if no configuration exists. |
| `bloodtest --vitest-project server --json` | Select the native Vitest project named `server` even if another project needs a browser. |
| `bloodtest --config . --watch` | Require a local configuration and rerun affected files and outstanding failures on edits. |
| `bloodtest --config packages/web --serial` | Use that directory as the working directory and execute files one at a time. |
| `bloodtest --config vitest.config.ts --mode qa -t login` | Keep the current working directory, read the named configuration and select test names containing `login`. |

Use `--stdin --json` to request a fresh run for each newline. Do not combine configured Vitest runs with `--project`, `--hot`, `--no-isolate`, `--hybrid` or `--blood`.

## A small example

Save this configuration as `vitest.config.ts`.

```ts
import { defineConfig } from "vitest/config"

export default defineConfig({
  resolve: { alias: { "@": import.meta.dirname + "/src" } },
  test: {
    env: { CHANNEL: "test" },
    projects: [
      { extends: true, test: { name: "logic", include: ["src/**/*.test.ts"] } },
      { extends: true, test: { name: "views", include: ["src/**/*.spec.ts"], environment: "jsdom" } },
    ],
  },
})
```

With jsdom installed in the project (or happy-dom, if `environment` names it), these two files exercise separate environments in one invocation.

```ts
// src/channel.test.ts
import { expect, test } from "vitest"

test("logic runs on the server", () => {
  expect(import.meta.env.SSR).toBe(true)
  expect(process.env.CHANNEL).toBe("test")
  expect(typeof document).toBe("undefined")
})
```

```ts
// src/button.spec.ts
import { expect, test } from "vitest"

test("click", () => {
  const button = document.createElement("button")
  button.addEventListener("click", () => { button.textContent = "Saved" })
  button.click()
  expect(button.textContent).toBe("Saved")
})
```

Run `bloodtest --config . --json`. The report should show two files, two passes, zero failures and zero skips. To check failure reporting, change the text assigned by the listener and leave the expectation intact. The error starts with `[views]`.

## Configuration and discovery

The native reader understands declarative configuration, local imports, object spreads, `defineConfig`, `defineProject`, `mergeConfig`, path helpers and individual environment lookups. A directory argument searches for Vitest configuration before Vite configuration. A file argument keeps the caller's working directory. Use `root`, `test.dir`, `test.include`, `test.exclude` and `test.includeSource` to control discovery. Explicit file and directory arguments narrow that selection. Every requested path must match at least one selected file.

- `test.projects` accepts inline definitions, project directories, Vite or Vitest configuration files and glob patterns with exclusions. The runner validates all selected projects before executing tests. A file included in two projects counts twice, with separate setup, module state, aliases and environment. Use `extends: true` for explicit inheritance across Vitest versions. Without an installed Vitest package, the native reader uses Vitest 5 defaults.
- Most configurations are read without running them. If one uses loops, assignments, async functions, top-level await, imported packages or other code, Bloodtest runs it once in JavaScriptCore, which adds a few hundredths of a second. The resolved options follow the same rules, so an unsupported option is still an error. `defineConfig`, `mergeConfig`, `loadEnv` and `configDefaults` work as in Vite and Vitest. Starting a server, a child process or other tools from a configuration is unsupported. Output of the configuration goes to stderr.
- Changes to `process.env` in a configuration reach the tests. Tests do not inherit the variables of the shell. Select the ones they need, as in `env: { TOKEN: process.env.TOKEN }`. A copy such as `loadEnv(mode, process.cwd(), "")` or `{ ...process.env }` in `test.env` applies values from environment files and leaves unselected host variables out, with a note.
- A configuration can read local UTF-8 data with `readFileSync`, check `existsSync` and use `JSON.parse` without a reviver. Watch mode tracks these files, including values captured by plugin hooks, and runs a configuration again only when one of its inputs changes.
- Use `--vitest-project NAME` to select projects by name. It implies native Vitest discovery and works with `--config`. Matches are case-insensitive. Repeat the flag to select several names, use `*` for any text and prefix exclusions with `!`. For example, `bloodtest --config . --vitest-project 'web*' --vitest-project '!web-e2e'` selects web projects except web-e2e. Exclusions take precedence. A container name includes all its children. To select a single child, use its full label, such as `'app (unit)'`. An empty selection fails. Without this flag all projects are checked, including any that need a real browser.
- Setup files execute in order in each fresh test environment. Imported test APIs work without globals. Set `test.globals` to expose them globally. Test and hook timeouts remain subject to the native host's execution limits.
- With `test.isolate: false`, a single run groups files into up to four VMs, or one with `--serial`, `fileParallelism: false` or a single worker. Files in a group share globals, imported modules and the DOM document. As in Vitest, setup files run again before each test file. Unlike Vitest, stubbed globals, stubbed environment variables and fake timers are restored after each file. Files that need their own module graph, for example for `vi.mock` or a dynamic import, still run in separate VMs, and stderr reports how many. An endless loop fails every file in its group. Watch and stdin sessions isolate every file. The `vmThreads` and `vmForks` pools ignore the setting. `poolOptions` can override it for Vitest 3 and earlier.
- Use `test.provide` for JSON values and import `inject` from `vitest` to read them in a test. Child projects inherit the parent's values and can override individual keys. Each file gets a fresh copy.
- `test.globalSetup` accepts files with a default export, or with `setup` and `teardown`. See [Global setup](#global-setup).
- `test.retry` accepts a number, or an object with `count` and `delay`. Hooks run again with every attempt. A `condition` is unsupported.
- Bloodtest runs files and tests in their declared order. `test.sequence.shuffle` and a custom `test.sequence.sequencer` are left out with a note.
- Set `test.expect.requireAssertions` to reject tests without an assertion, including tests declaring `expect.assertions(0)`. Focused tests and suites support `.only`, including nested groups and `.each`. Set `test.allowOnly` to `false` to reject focused runs before executing their callbacks.
- Vite mode defaults to `test`. The loader reads `.env`, `.env.local` and their mode-specific variants from the configured `envDir`. Keep secrets outside `envPrefix` (normally `VITE_`). Values explicitly selected by `loadEnv`, `test.env` or `define` can also reach the tests. Runtime environment values are passed separately from compiled scripts.
- `test.environment` accepts `node`, `jsdom` and `happy-dom`. The DOM package has to be installed in the project. `environmentOptions.happyDOM` takes static values such as `url`, `width`, `height` and `settings`.
- A file can select an environment with `// @vitest-environment happy-dom` or the corresponding Jest comment. A single-line JSON object following `@vitest-environment-options` replaces the configured options for that file. An imported helper's comment does not change the entry's environment.

## Global setup

A global setup runs once per run, before the first test file. This one offers a value to every test.

```ts
// global-setup.ts
import type { TestProject } from "vitest/node"

export default function setup(project: TestProject) {
  project.provide("startedAt", new Date())
  process.env.TZ = "UTC"
  return () => { /* runs after all files, even if tests failed */ }
}
```

With `globalSetup: "./global-setup.ts"` in the configuration, `inject("startedAt")` returns a copy of the date in each file. Values can hold anything that `structuredClone` accepts, except blobs. The order follows Vitest: first the projects with a selected file, then the root, and the teardowns in reverse. A failed setup stops the run before any test. A failed teardown fails the run for every Vitest version, although Vitest 4 only prints it.

In watch mode a setup stays active between reruns, calls `onTestsRerun` callbacks and starts over when a configuration file changes. Ctrl+C runs the teardown. Besides `provide`, the project offers `name`, `getProvidedContext`, `isRootProject` and the main fields of `config`. Anything else is an error.

The setup has the same limits as a test, in a VM of its own. It cannot start child processes or reach the network. A server on a local port, temporary files and globals are not visible to the test files.

## Modules and components

The configured loader handles aliases, custom extensions, dependency deduplication, separate client and server export conditions, root-relative paths, public assets, JSON and CSS modules. CSS processing is disabled. Imports using `?raw` read UTF-8 text. Media imports support URLs and explicit `?inline` or `?no-inline` selection. Linked files outside the project root can have `/@fs/` URLs.

Use literal patterns with `import.meta.glob`. For example, `import.meta.glob(["./messages/*.txt", "!./messages/draft.txt"], { eager: true, query: "?raw", import: "default" })` loads a map of strings. Lazy imports, named exports, aliases, `base` and `exhaustive` are supported. Watch mode tracks directories so a new matching file can change a previously empty result.

A source file using `import.meta.vitest` needs a matching `test.includeSource` pattern. The API is visible in the selected entry only. Top-level await works in test entries, setup files, static ESM dependencies and dynamic imports. CommonJS `require` cannot consume an unfinished asynchronous module. In a static import cycle through an asynchronous module, the module that closes the cycle reads live exports that may still be empty, as in Vitest. Imports of `data:` URLs accept JavaScript, WebAssembly and, with `{ with: { type: "json" } }`, JSON.

The runner recognizes common React, Svelte, Svelte Testing Library and TypeScript path-mapping plugin declarations. For component tests install the project's Svelte 5 compiler, jsdom or happy-dom, and testing dependencies locally. The Svelte plugin enables runes in names such as `Counter.svelte.test.ts`. The Node environment also exposes web events and abort signals. The jsdom and happy-dom environments use the package's own document, selectors, events and storage. happy-dom also supplies `fetch`, `Request`, `Response` and `Headers`, as in Vitest. After the last hook of a file its pending timers and requests are aborted. Its `fetch` can reach an HTTP server started by the same test. Mock other network requests. Synchronous requests and WebSocket connections are unsupported.

Use `vi.hoisted` for synchronous values, and `vi.mock` with a literal path or `import("./module")`. Without a factory, a file in an adjacent `__mocks__` directory (or the one in the project root for a package) replaces the module. Otherwise its functions and classes are mocked and its arrays emptied. A full replacement can avoid compiling the original dependency tree. An earlier setup import, an `importOriginal` callback or `{ spy: true }` keeps the real module available. While a factory runs, modules that it loads see the original instead of the mock. That needs a factory with an `importOriginal` parameter, or a call to `vi.importActual`, since a full replacement leaves the original out of the graph. An unresolved target, failed factory or failed assertion is still an error. Reading an export that a factory did not return throws, as in Vitest.

`vi.spyOn(namespace, "name")` works for modules that Vitest transforms, and reaches every importer. The namespace of a package that Node can load itself stays read-only.

`vi.resetModules()` reloads project modules and packages that Vitest transforms: TypeScript, ES syntax without `"type": "module"`, and everything in `server.deps.inline`. All other packages keep their single instance and their state, because Vitest leaves them to Node. A package without `exports` loads its `main` file. Its `module` field is ignored.

An import that cannot be resolved or compiled fails when the module that contains it is evaluated. A module behind an `import()` that never runs therefore does not fail the file. It is not even compiled. The first `import()` links it while the test waits, and that time does not count against the timeout of the test. A static import from the test file still fails it before any test runs.

## SvelteKit projects

With `sveltekit()` from `@sveltejs/kit/vite`, Bloodtest resolves modules such as `$app/env`, `$app/state` and `$app/navigation` from the project's installed SvelteKit 3 runtime. It reads package subpath imports and static Kit options for paths, version, aliases, assets and output directories. A jsdom document alone does not select Kit's browser exports. Use `svelteTesting()` from `@testing-library/svelte/vite` in the client project to enable them.

Imports that need generated modules require existing Kit development output in `.svelte-kit/generated/dev` or the configured output directory. Bloodtest does not start a development server, generate routes or run adapters. It rejects private Kit environment imports and client imports of `$app/server`. A missing runtime or required generated file is an error.

`ssr.external` accepts a list of packages and takes precedence over `ssr.noExternal` for those packages. Tailwind and Lingui plugin declarations are recognized for tests without CSS generation or catalog compilation. The runner reports these limitations on stderr and rejects catalog imports requiring compilation. A literal `?raw` import still reads the source text.

With `react({ plugins: [["@lingui/swc-plugin", {}]] })` from `@vitejs/plugin-react-swc`, the native compiler expands named `t`, `msg` and `defineMessage` imports from `@lingui/core/macro`. Tagged templates and literal descriptors support simple variable substitutions. `t` calls the project's `@lingui/core` runtime. Other SWC plugins, custom macro options, plural and JSX macros still require the project runner. This transform is unavailable with `--blood`.

## Local Vite plugins

A local object plugin can supply declarative `config`, `resolveId`, `load` and `transform` hooks. For example, add this object to the configuration's `plugins` array to provide a virtual module.

```ts
{
  name: "test-label",
  resolveId(id) {
    if (id === "virtual:label") return "\0virtual:label"
  },
  load(id) {
    if (id === "\0virtual:label") return "export const label = 'unit'"
  },
}
```

The test can then use `import { label } from "virtual:label"`. Hooks may use local constants, conditionals, supported string operations, literal return values, and objects containing `code` and an optional `map`. The loader respects `enforce` order and the `serve` or `build` filter. Load and transform hooks can read local UTF-8 files with `readFileSync`, use `existsSync`, and declare watch inputs with `this.addWatchFile`. Their generated modules stay out of the disk cache.

These hooks always use the restricted expression reader, even if the configuration itself had to run. In that case a hook cannot refer to variables outside of it. Stateful plugin APIs, arbitrary JavaScript effects, network requests and general Rollup plugin execution are outside this subset. An unsupported operation in an active hook fails the run.

## Native assertions and parameterized tests

`test.each` accepts arrays and tagged tables with a header and interpolated cells.
Vitest 5 renders string fields such as `$method` without quotes. Older
configured projects retain quoted fields. Use `--json --test-ids` to inspect
each title and result, including repeated titles and runtime skips.

The Vitest adapter compares enumerable properties of ordinary class instances
with plain objects for `toEqual`. Use `toStrictEqual` when prototypes matter.
Inline snapshots support ordinary functions, simple errors and maps. Mocks,
aggregate errors and errors with a cause are outside this subset.

`--update` (`-u`) writes missing and changed snapshots in `.snap` files and in
the test source, and removes unused entries of a file whose tests all ran and
passed. A value that the engine cannot print exactly fails its test and is not
written. Inline snapshots have to stand in the test file itself, and one call
cannot hold two different values. `toMatchFileSnapshot` only compares.

Set `vi.setConfig({ testTimeout: 10000 })` before registering tests to override
the file's default timeout. Explicit test and suite timeouts take precedence.
`vi.resetConfig()` restores the default for later registrations. It also accepts
`hookTimeout`, `retry` and the options that clear or restore mocks and stubs.
Other `vi.setConfig` keys are unsupported. Vite configuration can define direct
`global.NAME` and `globalThis.NAME` properties as source replacements.
They do not assign fields on the global object.

## API coverage

The adapter exports every name of Vitest 5.1 except `TestRunner`, `Snapshots`,
`EvaluatedModules` and `recordArtifact`. Reading one of those is an error. The
same goes for the `bench` context function and `toBeFasterThan` and
`toBeSlowerThan`. Other unknown names are undefined, as in Vitest.

- `vi.spyOn(namespace, "name")` changes the export for every importer if
  Vitest would transform the module itself. Installed packages and Node
  builtins keep a fixed namespace, and the call throws. A call inside the
  module that declares the function does not see the spy. This needs native
  Vitest discovery, not `--native`.
- `expect.poll` and promise assertions have to be awaited. Vitest 5 fails a
  test that drops one, and so does this adapter. Projects with an older
  Vitest only fail if the dropped assertion fails. Defaults for `expect.poll`
  in the configuration are not read.
- Built-in matchers report shorter messages than Vitest and throw an `Error`.
  Chai's own assertions keep their text and `AssertionError`.
- `test.concurrent`, `describe.concurrent` and `describe.shuffle` register
  ordinary tests that run in order. Tests that wait for each other do not
  settle.
- The context's `signal` aborts when a test skips itself. A test that exceeds
  its timeout is judged after its callback settles, so the signal does not
  abort early. Annotations are kept on the task and not reported.
- `vi.useFakeTimers({ toFake: ["nextTick"] })` throws, as in the default pool
  of Vitest.

The [API tests](../tests/test_vitest_api.py) run the same sources natively and,
if `BLOODTEST_RUNNERS` names a project with Vitest 5.1, in that runner.

## Conditional skips

A native test or beforeEach hook can call `skip()`, `skip("reason")` or
`skip(condition, "reason")` on its Vitest context. Passing false continues
the test. A skip unwinds the callback and still runs cleanup. A cleanup error
or an outstanding failed promise assertion fails the test. For nested suites,
`task.suite` exposes the immediate parent with `name`, `type` and `suite`.
Top-level tests have no parent suite. The Vitest expectation adapter also
accepts `expect(value).instanceOf(Constructor)`.

## Boundaries

Check stderr for configuration options that affect presentation or retries. Use the project's own runner for real browsers, networked integration setups, arbitrary Vite plugins, custom preprocessors and coverage. The native runner rejects unsupported behavior that could change test results. `--project` is an explicit choice and may run package-manager scripts.
