# Changelog

## Unreleased

- Added native `eval()`, `Function`/`AsyncFunction`/`GeneratorFunction`/`AsyncGeneratorFunction` (`engine/dynamic_eval.blood`), `node:vm` (`engine/node_vm.blood`), and destructuring `catch` bindings to BloodJS, bringing the offline Test262 sample to 655/655 active passes (0 fail, 0 unsupported).
- Added read-only `.snap` snapshot matchers (`engine/snapshots.blood`), custom properties on `Request`/`Response`/`Headers` (`engine/web_props.blood`), `CompressionStream`/`DecompressionStream`, streaming `Request.clone()`/`Response.clone()` via `ReadableStream.tee()`, `BigInt.prototype.toString(radix)`, `EvalError`/`URIError`, `EventEmitter` mixins on functions and `process`, `events.getEventListeners`, non-strict `node:assert` for Mocha, and CommonJS test-mode export scanning to BloodJS.
- Made BloodJS-first hybrid routing the default for built-in isolated `bloodtest` runs (with automatic per-file JavaScriptCore fallback only for unsupported APIs; `--native`, `--blood`, `--hybrid`, and `--project` remain explicit). Modernized hybrid preflight for real timers, `Proxy.revocable`, `Intl.Segmenter`, async AVA, UTC `Date` setters, `Date.now()`, and `process.hrtime`/`nextTick`.
- Added a mark-and-sweep arena garbage collector to BloodJS (`engine/gc.blood`). Long loops and files with many tests that write to shared state now reuse the memory of unreachable objects, closures, scopes, and strings instead of hitting the allocation limit.
- Added real call-stack frames, lazy `Error.stack`, `Error.captureStackTrace`, `Error.prepareStackTrace`, `Error.stackTraceLimit`, and the V8 `CallSite` API to BloodJS (`engine/stack_frames.blood`).
- Added native `Intl.Segmenter` with Unicode 17.0 UAX #29 grapheme, word, and sentence segmentation (`engine/intl_segmenter.blood`, `engine/unicode_grapheme.blood`).
- Added native JSX and TSX parsing and classic/automatic AST transforms to BloodJS (`engine/jsx.blood`), plus RegExp `/d` (`hasIndices`), ECMAScript Unicode `trim`/`trimStart`/`trimEnd`, balanced folding of long logical operator chains, Vitest `beforeEach`/`afterEach` context (`task.suite` and `ctx.skip()`), unified `toThrow` prototype-getter matching, and AVA custom `Error` subclass `instanceOf` checks.
- Added one event loop to BloodJS for scripts and all eight test APIs, with suspending async functions and mocks, real timers, `process.nextTick`, `Promise.any`, AVA's async assertions and top-level `await` in scripts. Timers now stay pending across callbacks in a file.
- Added `Proxy.revocable`, the remaining `Proxy` traps except `construct`, proxied arrays and `Object.defineProperty` on array elements and `length` to BloodJS.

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
