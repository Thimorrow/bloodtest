# Changelog

## Unreleased

- Configured Vitest runs are much faster in large monorepos. Test files share resolved imports and compiled modules instead of linking a script each, which halved the CPU time of every measured project (macOS ARM64, isolated JavaScriptCore).
- happy-dom and jsdom are also found next to Vitest, as pnpm installs them for workspace members.
- Added the Vitest environment `happy-dom` to configured native runs, using the project's installed package. It works through `test.environment`, projects, file comments and `environmentOptions.happyDOM`.
- DOM tests start after the document has loaded. DOM nodes compare with `isEqualNode`, inline snapshots print elements and shadow roots, and `vi.spyOn` and `vi.useFakeTimers` cover window functions and animation frames. Assigning a window property such as `innerWidth` also updates the DOM's own window.
- Extended the native Vitest API with `expect.poll`, `expect.soft`, `expect.schemaMatching`, `expect.addEqualityTesters`, custom assertion messages, the complete chai `assert` and assertion chains, `test.extend`, retries, repeats, `test.fails`, `aroundEach`, `aroundAll`, `vi.waitUntil`, `vi.when`, `vi.mockObject` and settled mock results.
- `vi.mock` without a factory mocks a module automatically or uses its `__mocks__` file. Added `vi.unmock` and `vi.importMock`, and factories that return a promise without being async functions.
- `vi.useFakeTimers` also controls `performance`, `process.hrtime`, `Intl`, animation frames and, on request, `queueMicrotask`. It accepts `toNotFake` and `shouldAdvanceTime` and returns timer objects. An error in one timer no longer stops a bounded advance.
- Tests and hooks can return `vi` in files that use `node:async_hooks`. Names that Vitest does not define are undefined instead of an error.
- Partial mocks of modules in an import cycle and static cycles through top-level await load as in Vitest instead of failing with "Cannot synchronously load a module with pending top-level await".
- A promise assertion that is not awaited fails its test with Vitest 5, like in Vitest.
- Source that only causes a compiler warning, such as a duplicate case or key, no longer fails the file.
- Added imports of `data:` URLs with JavaScript, JSON or WebAssembly.
- `AsyncFunction` and `AsyncGeneratorFunction` constructors work in files that use `node:async_hooks`.
- Added `console.trace` and `process.hrtime`.
- Tests that import sharp 0.35.5 or 0.35.6 run in the native engine without setup. The bridge ships with Bloodtest and finds the installed addon in npm, hoisted and pnpm layouts.
- `vi.mock` accepts a module that is not installed, as long as nothing imports it for real. Mocks no longer reach the imports of packages that Vitest leaves to Node.
- Fixed `for await` loops that rethrew an earlier error when a function ran a second time.
- `--framework vitest` exits 0 when every test is skipped, like Vitest.
- Vitest configurations that need to run, with loops, computed lists, async functions or imported packages, are executed in JavaScriptCore when the static reader cannot resolve them. `bloodtest doctor` follows the same path.
- Added `test.globalSetup` for the root and for projects, including `provide` with structured values, changes to `process.env`, teardown after failed tests and `onTestsRerun` in watch mode.
- Applied `test.retry` with `count` and `delay`, `test.passWithNoTests`, and the Vitest 5 default of `test.clearMocks`. Custom sequencers, `test.sequence.shuffle` and memory flags in `test.execArgv` no longer stop a run. Vitest 4 and later ignore `vitest.workspace` files.
- Extended `node:crypto` in the native engine with key derivation (`scrypt`, `pbkdf2`, `hkdf`), AES ciphers, key objects, signatures, key agreement and the matching `crypto.subtle` methods.
- Completed the public API of Node's built-in modules in the native runtime. Added `readline`, `v8`, `stream/consumers`, `path/win32`, legacy `url` functions, `util.types.isProxy`, `util.parseArgs`, `perf_hooks` marks, measures and observers, file handles and the missing `fs` variants. The remaining modules can be imported and throw when an unsupported function is called. [docs/node.md](docs/node.md) lists every gap.
- Vitest tests can start a server and call it in the same file with `fetch`, `node:http`, `node:net` or libraries such as Express, Fastify, Hono, supertest, axios, undici, msw, ws and the MCP SDK. `node:http` is now a port of Node's implementation, with streaming, keep-alive, upgrades, trailers and informational responses. Nothing leaves the process. Requests to other hosts still fail.
- `server.listen()` accepts all loopback and wildcard addresses and every form of arguments. A refused connection fails with Node's `ECONNREFUSED` error.
- A running Vitest test can wait for unreferenced timers. This failed with "Promise did not settle. No pending timers."
- Raised the limit of one compression or hashing operation from 64 MiB to 512 MiB. gzip and deflate streams pass on data as it arrives, compression streams have `flush()`, and unknown zlib options are ignored like in Node.
- Added `Response.error()`, `Response.redirect()`, `crypto.pseudoRandomBytes()` and the `process` string tag. `StringDecoder` can be called without `new` by older libraries. `dns.lookup("localhost")` returns the loopback address.
- Fixed a rare crash of the whole run when a test compressed, hashed or resolved a path while another file collected garbage.
- Large native suites whose dependencies cannot be bundled reuse VMs, compiled sources and the result of a failed group link. Files using `async_hooks` can share a script.
- `vi.resetModules()` keeps packages that Vitest leaves to Node, so a second import of a project module no longer registers their state twice. Packages without `exports` load their `main` file, as in Vitest.
- An import that cannot be resolved or compiled only fails when its module is evaluated, not when it sits behind an `import()` that never runs.
- `vi.spyOn` can replace exports of modules that Vitest transforms, for every importer, and functions behind getters. Packages that Node loads and Node builtins still refuse it. Reading an export that a `vi.mock` factory forgot throws.
- `createRequire` loads project files, packages and JSON. Added `import.meta.resolve`, `import.meta.main`, dynamic imports with `{with: {type: "json"}}` and `module.id`, `filename` and `paths` in CommonJS files.
- Replaced `Buffer`, `util.inspect`, `util.format` and `console` formatting with ports of Node's own implementation. This adds the missing `Buffer` methods, inspect options and formats for web classes.
- `using` and `await using` work with mocks and servers. Added `DisposableStack`, `AsyncDisposableStack`, `SuppressedError`, `navigator`, `SharedArrayBuffer` and the stream reader and controller globals.
- Opening a symbolic link with `O_NOFOLLOW` fails with `ELOOP`. Read streams open at once and report a missing file without a reader.
- `v8.setFlagsFromString("--expose-gc")` with `vm.runInNewContext("gc")` returns a working collector. Added `perf_hooks.monitorEventLoopDelay`.

## 0.1.0

- Extended `--test-ids` across all eight native JavaScriptCore adapters (`vitest`, `jest`, `bun`, `node`, `mocha`, `ava`, `deno` and `rstest`) and updated the 23-project compatibility matrix to verify exact per-case IDs directly (18/23 full native match, 4 partial, 1 V8-stack-trace mismatch).
- Added `--related`, `--changed` and `--last-failed` to select native test files by their module graph or last result, `--why` to explain the selection and `--fail-fast` to stop after the first failure.
- Added `bloodtest doctor [path] [--json]` to diagnose project configuration and predicted engine selection without executing tests.
- Improved standalone BloodJS ECMAScript parity on the offline Test262 sample (boxed primitives, object coercions, custom iterables, parser escapes and sloppy global assignments; 443 to 594 passes).
- Added `test.isolate: false` for native Vitest runs, including setup files, jsdom, projects and `--test-ids`.
- Native watch mode only checks the users of changed files, runs files saved together in one batch and prepares up to four clean environments.
- Fixed error locations in shared VMs when another file in the group passes.
- Added standalone Vitest conditional suites, table-driven cases, partial async module mocks, accessor spies and direct top-level awaits in test entries.
- Extended BloodJS with class expressions, private methods and fields, TypeScript parameter properties, abstract declarations, template literal types, block and loop `var` declarations, and synchronous generators.
- Added package self-references, conditional export and import maps, explicit Vite resolution conditions and local CommonJS default imports.
- Added VM-local writable temporary fixtures, filesystem promises, Buffer encodings and Node comparison APIs. Expanded async helper support with promise combinators and rejection handling.

- Fixed Bun matcher behavior for invalid dates, trailing undefined array entries and repeated regular expression matches in JavaScriptCore and BloodJS.
- Expanded standalone BloodJS support for Vitest suites that use Zod and Drizzle, including class fields, descriptors, symbol keys, tagged templates and named imports across module cycles.

- Added native Bun test registration, Node subtests and mock timers, Deno lifecycle callbacks, and top-level await in test entries, setup files and dynamically imported modules.
- Added SHA digests, random bytes and UUIDs backed by Go's standard library. Deno can load local import maps and workspace exports without a network connection.
- Extended native Rstest registration, fixtures, mocks and assertion checks. Added read-only Jest snapshots and Mocha context, timeout and retry handling.
- Added an offline jsdom environment and Svelte Testing Library rendering to configured native runs using locally installed packages.
- Added native AVA hooks, parallel tests and macros. Extended `Buffer` integer reads and added legacy text decoders loaded on demand.
- Extended native Jest and Deno globals and added URL, URLSearchParams and module-relative file URL support to BloodJS.
- Added explicit Mocha globals via `--framework mocha`, file identity for native adapters, more Node assertions and JavaScript `using` declarations.
- Extended native Vite configuration with environment files, assets, CSS module names, package resolution options and in-source tests.
- Added bounded JSON parsing and serialization, UTC dates and distinct error types to BloodJS. Fixed argument storage for the JavaScriptCore bootstrap.
- Added synchronous Vitest mock functions, call order and argument checks, and return matchers to the standalone interpreter.
- Added native Node events, in-memory streams, process ticks and more Buffer operations. Expanded POSIX path support in the standalone interpreter.
- Added literal dynamic imports to the native module loader. Missing optional dependencies can be installed and removed in watch mode without editing the importer.
- Fixed cancellation between watched runs. Added the Node `global` alias and preserved the async context of deferred queries resolved with `Promise.resolve`.
- Added live module namespaces and star re-exports to BloodJS and BloodPack. Ambiguous named imports fail before module execution.
- Added native `--config` support for static Vitest configuration, including ordered setup files, discovery, aliases, globals and environment settings. Added offline address classification and operating-system information.
- Added native Vitest contexts, assertion plans, lifecycle callbacks, more matchers, read-only inline snapshots and fake timers. Added Vite `?raw` and `?url` imports to both engines.
- Extended JavaScriptCore with read-only filesystem promises, async-local context, a monotonic performance clock, Blob and File, multipart bodies, base64 and structured cloning.
- Added BloodJS regular expression flags and Unicode input, live array iterators, reverse searches, number constants and uninitialized `let` bindings. Reused cleared object buffers and callback argument storage.
- Replaced string type checks with compact value tags and added guarded numeric loop execution to BloodJS. Added a cold process benchmark with fault and repair checks.
- Batched compilation of files assigned to JavaScriptCore in parallel hybrid runs so shared dependencies can be compiled once.
- Extended BloodJS with nested setup and teardown hooks, named and default module exports, package manifests, Node test and assertion imports, selected read-only host APIs, typed signatures, numeric separators and more string, array and object methods.
- Reused uncaptured lexical scopes in BloodJS so long loops and many short function calls can run within the existing memory budget.

- Linked related native tests once and reused JavaScriptCore VMs across independent bundles while preserving a fresh environment per file. Overlapped cache writes and component compilation with test execution and deferred mock and promise setup.
- Added `--cold` to the suite and catalog benchmarks to measure new processes with empty user and Bun transpiler caches.
- Rechecked changed watch inputs before compilation to avoid running a briefly empty file during an in-place save.

- Ran independent BloodJS files in parallel with ordered reports. Added expression dispatch, lexical slot and property lookup optimizations, compact small sets and separate build slots for parallel Make targets.
- Started the first native VM earlier on macOS, reduced repeated deep equality and shared reporting work, and kept valid bundles when another output needs the module loader.
- Added `benchmarks/suite.py` to compare existing and generated suites with Bun, including cache checks and an optional speed threshold.
- Added opt-in `--hybrid` selection with per-file engine reports and no retries after execution begins.
- Extended BloodJS and BloodPack with templates, typed imports, default parameters, destructuring, optional chains, iteration, mutation and exception handling. Added ordered Map and Set iterators and deep comparison of cyclic data.
- Reduced temporary allocations for lexical scopes, object literals and call arguments. Added the standalone interpreter to the catalog fault and repair checks.
- Added BloodJS, a standalone interpreter in Blood, and the explicit `bloodtest --blood` test engine.
- Added BloodRun for JS and TS entry files and BloodPack for ES modules, generated Blood source and standalone numeric executables.
- Added source and native compilation checks, including runtime inputs, failure and repair, and `make bench-blood`.
- Prepared one fresh JavaScriptCore environment between native watch and stdin runs and started the first VM during test discovery for isolated CLI runs.
- Filtered test names during collection and fixed deep comparisons for sparse arrays with inherited indices and reordered proxy keys.
- Added native test API subsets for Node, Mocha, Rstest, AVA and Deno, plus spies, mock factories, asymmetric matchers, timers and read-only Node file APIs.
- Added native Svelte 5 server compilation, automatic JSX, streamed request bodies and URL-encoded form parsing.
- Overlapped startup with compilation, shared import probes between bundles and deferred optional JavaScript libraries until first use.
- Checked bundle integrity and invalidated changed package subpaths, CommonJS exports, Svelte compilers and files read by tests.
- Added an eight-API native regression suite and `make bench-reference` for repeatable CLI and watch measurements.

- Added the Blood CLI with native JavaScriptCore execution, TypeScript transformation and parallel file scheduling.
- Added watch and line-driven reruns with module invalidation and an optional hot mode.
- Added native promise assertions, including failures from unawaited assertions in tests and hooks.
- Added project adapters for Bun, Vitest, Jest, Node Test, Deno Test, Rstest, Mocha and AVA.
- Added self-checking arithmetic and data-heavy catalog benchmarks.
- Added a local macOS ARM64 package with a checksum and dependency notices.
- Added native Linux x86-64 builds with JavaScriptCoreGTK and inotify.
- Enabled JavaScriptCore's JIT compiler on macOS.
- Compiled new module graphs in parallel and checked watched package imports together.
- Loaded each test file and its imports as one cached script in single runs.
- Added `--no-isolate` for native files that may share globals and modules.
- Fixed a rare JavaScriptCore crash when several files compiled their first class at once.
- Added JSON reports in watch mode for Node, Mocha, Deno and AVA projects.
