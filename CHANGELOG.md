# Changelog

## Unreleased

- `--json` reports have `"schema_version": 1` and list `failures` with file, titles, message, location and stack. Tests listed by `--test-ids` have an `id`. The [report format](docs/json-report.md) has a JSON Schema. `--project` runs only add the version.
- `--update` (`-u`) writes missing and changed Jest and Vitest snapshots, in `.snap` files and inline, with `--native`, `--blood` and `--hybrid`. It removes obsolete entries only from files whose tests all ran and passed, and refuses values an engine cannot print exactly. Without the flag a missing snapshot still fails. `--project` passes it on to Vitest, Jest and Bun. The report counts the changes under `snapshots`.
- Failed comparisons print a diff of the expected and received value. Stacks point to the original TypeScript and JavaScript positions with `--native`, `--blood` and `--hybrid`, and the terminal shows the lines around the first one. Long diffs are cut.
- `--coverage` prints line coverage and writes `coverage/lcov.info` with `--native`, `--blood` and `--hybrid`. The report has the totals and the uncovered lines under `coverage`.
- In GitHub Actions, failures appear as annotations at their line. Set `BLOODTEST_ANNOTATIONS=0` to turn this off.
- A [VS Code and Cursor extension](editors/vscode/README.md) lists tests in the editor, runs all, one or only the affected ones, and shows failures at their line. It is in the Visual Studio Marketplace. For Cursor, install it from source.

## 0.4.0

- BloodJS translates functions that are called again or contain loops to register instructions instead of walking their syntax tree. Calls of frequent built-in functions find their implementation with one lookup, and loops that build or scan long texts no longer copy them. With `--blood` on macOS ARM64 (Apple M5, a new process per run, isolated files), javascript-algorithms takes 366 instead of 888 ms and Zod 3.23.8 41 instead of 64 ms. The retired instructions fell by 60% and 51%, and the peak memory from 295 to 73 MB and from 155 to 105 MB. Test outcomes stayed the same.
- On Linux x86-64 (4 virtual cores, PGO build, a new process per run, isolated files, median of 11), `bloodtest --blood` takes 10 instead of 24 ms for 256 small test files and 63 instead of 117 ms for Zod. Bun 1.5.0 needs 123 and 220 ms with `--isolate`, and 23 and 82 ms without. The [Linux measurements](BENCHMARKS.md#linux-measurements-before-040) include peak memory, variability and a failing algorithms file. Zod used more memory under BloodJS and pure computation took longer than in Bun.
- BloodJS parses a dependency that several test files share once, also when the files start at the same time.
- BloodJS collects garbage earlier and stores values, properties and objects in less memory.
- BloodJS reads source files and searches, compares and trims text in blocks of 16 or 32 bytes. Large sources load with about 30% fewer instructions.
- Two halves of a surrogate pair that meet through `join`, `concat`, `repeat`, `replace`, `replaceAll` or `String.raw` form one character in BloodJS.
- Arrays, Maps and Sets in BloodJS follow a prototype set with `Object.setPrototypeOf` and methods added to or deleted from their prototypes. A call of a missing method throws the `TypeError` of Node.
- A BloodJS worker keeps the syntax trees of shared modules for its next test file. The more source code test files share, the more this saves: about 11% of the CPU time in zod, nothing when they only share a few lines. Every file still links and evaluates its own modules.
- Passing assertions and small tests take a shorter path in BloodJS. A file with 200,000 `expect` calls needs about half the instructions. Large projects change little.
- Calls of small functions and of `Math.max`, `Math.floor` and the like need fewer instructions in BloodJS, above all in CommonJS modules of a test. A plain call takes about 40% fewer.
- `bind` in BloodJS leaves the name and length of the new function until something reads them, and instances of derived classes get new fields on a shorter path. zod needs about 25% fewer instructions.
- BloodJS calls a replaced `BigInt.prototype.toString`, and a replaced `bind` of functions from `util.deprecate`.
- Callbacks of `map`, `filter`, `forEach`, `reduce`, `Array.from`, `sort` and of the `forEach` of Maps and Sets start directly in translated code in BloodJS, and short Maps find their keys without encoding them.
- `sort` and `toSorted` in BloodJS call the comparator with the same pairs in the same order as Node, and only once per element for a sorted list. Stack traces name the right column of `list.map(...)` and similar calls after the first element, too.
- A BloodJS worker remembers where relative imports lead until a test writes files, and a single run no longer checks every loaded file again at its end. 256 small test files need about 25% fewer instructions.
- BloodJS looks for the first possible character of a regular expression 32 bytes at a time and tries simple patterns without building a table. Large JSON documents read and write faster.
- Errors about frozen objects and properties without a setter name the class and the property in BloodJS, as in Node.
- On Linux, `bloodtest --blood` starts the Go runtime only when it needs it, and the programs load at a fixed address. A small test file takes about half the wall time and a third of the CPU time of before (Linux x86-64, one fresh process per run). Parallel files look up the `package.json` of their directory once.
- Building needs Blood 0.0.30.

## 0.3.0

- Assertion chains in BloodJS follow Chai 6, so `expect(list).to.be.an("array").that.includes(3)` checks the list. Some wrong chains passed before.
- `toStrictEqual` in BloodJS tells a `Buffer` from a `Uint8Array`, as in Vitest and Jest. Tests that mix the two fail now.
- BloodJS reports output that a test writes through `process.stdout`, `pipe(process.stdout)` or the descriptors 1 and 2. It used to get lost.
- Views that BloodJS passes to compiled addons have their real length even if a program overrides `byteLength`, and calls from other threads survive the end of a script. Some WebAssembly start functions, element segments and array imports no longer crash.
- `pipeline` in BloodJS fails instead of hanging when a stream is closed already. Writing to `file/.` leaves the file unchanged, and `import(name)` finds the exports of `node:assert`.
- Statements of a closed `bun:sqlite` database behave as in Bun 1.5, and rows follow columns that were renamed or added after `prepare`. Asynchronous factories of `mock.module` work with `import(name)`.
- `bloodtest --blood --watch` runs a file again when it or its imports are edited during a run.
- Jest projects in BloodJS follow `transformIgnorePatterns`, compile `globalSetup` with the project's Babel and fail on a broken Babel configuration.
- `Intl.DateTimeFormat` in BloodJS names cities in every supported language and keeps daylight saving time after 2099.
- Timers end on time in macOS CI jobs, where the system stretches a sleep of 10 ms to as much as 100 ms.
- The benchmark study of public projects needs Bubblewrap 0.11.
- BloodJS keeps `.not` and the other Chai flags for the rest of a chain, so `expect(false).not.to.be.ok.and.equal(false)` fails as in Vitest.
- BloodJS follows `resolve.extensions` of Vitest and its default order. `./file` now means `file.js` before `file.ts` when both exist.
- Tests no longer see variables that Jest's `globalSetup` deleted. `v8.deserialize` restores an error that causes itself.
- `bloodtest --blood --watch` no longer ignores the third of several edits that each follow a report within a few milliseconds.
- CI and the release preflight build `bloodtest` with a profile (`make PGO=1`), which speeds up BloodJS, most of all in jsdom tests.
- `bloodtest --blood PATH` applies the project's Jest or Vitest configuration to the named files. Installed packages no longer see `import.meta.env` in a configured Vitest project.
- BloodJS runs calls of small functions, regular expressions, `arguments` and getters with far fewer instructions, and its timers no longer end up to half a period late on macOS. The interval between two clicks in a React component test under jsdom fell from 113 to 37 ms (macOS ARM64, `--blood`, isolated files). `Bun.build` bundles one entry to one ES module, and `WeakRef` loses unreachable targets when a collection runs. On macOS the release build uses link-time optimization.
- BloodJS runs the project's own Babel when a Jest project configures plugins beyond the official presets, resolves the `require` build of packages in Jest, prints React and DOM nodes in snapshots, and supports `bun:sqlite`, `v8.serialize`, worker threads with messages, happy-dom and Vue components.
- Files that BloodJS loads with `require` at run time no longer read packages again that the program already holds. Projects with their own Babel plugins start faster and need less memory. TypeScript types can contain bigint literals.
- Outside of test files, BloodJS runs `import()` in code from `eval` and `new Function`, and `import(name)` reaches built-in modules. `require.resolve` finds files with any extension, a failed script keeps the output it printed before, and a test may hold up to 1 GiB if the reserve of its file allows it.
- BloodJS stack traces contain the columns of calls, in Jest projects those of the original source.
- Modules that BloodJS loads with `import()` or `require` and that call each other share their syntax trees at any depth. Prettier used a copy of its plugins per level before.
- BloodJS runs WebAssembly modules in an interpreter, supports `fs.watch`, lets classes extend the fetch classes and proxies, and applies replaced methods of the fetch classes. Vitest projects can use plugins that transform, resolve or load files, aliases in modules that a computed import loads, and `vi.doMock` with originals in CommonJS.
- BloodJS loads compiled addons (`*.node`) through Node-API, with `require`, `createRequire` and `process.dlopen`. Addons that need V8 or libuv directly still fail to load. `--hybrid` can therefore choose BloodJS for files that use an addon.
- `bloodtest --blood` runs the `jsdom` environment of Jest and Vitest by executing the project's own jsdom in BloodJS. The configuration, the installed Jest version or a file comment selects it. It replaces the small built-in window for jsdom projects. Jest resolves packages with `customExportConditions`, which is `browser` for jsdom from version 28.
- BloodJS dates follow `process.env.TZ`, including changes at run time. Without TZ the local zone stays UTC on every host. Date strings follow V8, including its legacy formats, and fractional advances of fake timers add up as in Vitest and Jest.
- Custom matchers in BloodJS receive the original value instead of a copy. A fetch that is aborted while its body arrives fails, and a promise that fails late in a `globalSetup` teardown fails the run.
- `bloodtest --blood --changed` reports an invalid configuration even if no test is selected. Test scripts with patterns such as `run-s test:*` that Bloodtest cannot resolve are refused instead of being run in part.

## 0.2.0

- Made the pure Blood engine faster on suites whose files share sources and on code that indexes arrays or scans long strings. The files of one run share source text and syntax trees, but no module state. With `--blood --serial` on macOS ARM64, the retired instructions fell by 63% for Zod 3.23.8, 75% for Valibot, 82% for Hono 5.0.6, 15% for date-fns 3.6.0 and 14% for javascript-algorithms with `--large`. Test IDs and outcomes stayed the same.
- Added static Jest JSON discovery via `--blood --framework jest --config`, Vitest `test.dir` and `vi.resetModules()` in BloodJS.
- Added asynchronous iteration over ReadableStream, fixed-width BigInt conversions, typed array and DataView getters, and a subset of `Intl.Locale` and `Reflect.construct`.
- Enabled 104 previously skipped checks using the original Test262 assertion library and additional harness files. The [offline sample](tests/test262/README.md) now records 600 passing Test262 variants, 13 skips and 159 passing differential checks.

- Added native `eval()`, `Function`/`AsyncFunction`/`GeneratorFunction`/`AsyncGeneratorFunction` (`engine/dynamic_eval.blood`), `node:vm` (`engine/node_vm.blood`), and destructuring `catch` bindings to BloodJS.
- Added read-only `.snap` snapshot matchers (`engine/snapshots.blood`), custom properties on `Request`/`Response`/`Headers` (`engine/web_props.blood`), `CompressionStream`/`DecompressionStream`, streaming `Request.clone()`/`Response.clone()` via `ReadableStream.tee()`, `BigInt.prototype.toString(radix)`, `EvalError`/`URIError`, `EventEmitter` mixins on functions and `process`, `events.getEventListeners`, non-strict `node:assert` for Mocha, and CommonJS test-mode export scanning to BloodJS.
- BloodJS exposes iterator helpers on generators and helper results as ordinary functions, so `typeof it.map` and `it.map.call(other, fn)` work. The callable `node:assert` export now has `rejects` and `doesNotReject`.
- Configured Vitest files only load what they use. Modules behind an `import()` or an optional `require()` are compiled when a test runs it, so a setup file that can import the whole application no longer slows down every test. Files of a single run share linked modules, projects that compile alike share them too, and async code is lowered in parallel. In a generated monorepo whose setup file can import 2,000 modules, one small file took 0.13 s instead of 4.4 s, and 64 files in 10 projects 4.2 s instead of 40 s (Linux x64, isolated JavaScriptCore, 4 cores).
- With `test.isolate: false`, a setup file or test that needs its own module graph is recognized before any group is built. Bloodtest used to build and reject up to 60 large scripts in such a project first.
- Large suites need less memory. A reused VM is replaced after 16 MB of loaded source, and the compiler no longer prefetches hundreds of modules at once.
- Functions of a configured Vitest file with an `import()` that has not run are prepared for `node:async_hooks`, because the imported module may use it. Their `async` functions therefore compile to generators, as in every file that imports `node:async_hooks`.
- Small isolated Vitest runs can reuse cached scripts across CLI starts again. Large monorepos keep the shared module loader. Test files share resolved imports and compiled modules instead of linking a script each, which halved the CPU time of every measured project (macOS ARM64, isolated JavaScriptCore).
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
- Added `vm.Script`, `vm.createScript`, `vm.runInThisContext` and `navigator.locks`. A happy-dom window created inside a test can evaluate scripts.
- Mock call, `toContainEqual`, `toHaveProperty` and asymmetric matchers compare class instances and values of another realm like `toEqual` does in Vitest.
- The text of a function no longer contains the `__name` helper in Vitest projects that call `toString()`.
- `AsyncLocalStorage` works in `test.globalSetup` and its teardown.
- In-memory temporary files belong to the current user instead of root.
- `require` with a computed absolute path loads JSON files.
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
