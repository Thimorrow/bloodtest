# BloodJS, BloodRun and BloodPack

These experimental programs share one parser and module loader written in Blood. They have no dependency on JavaScriptCore, Node, Bun, Go or esbuild. Building from source needs Blood 0.0.23 and its native toolchain. Running `bloodpack --compile` also needs the Blood compiler on `PATH`.

## Commands

| Command | Result |
| --- | --- |
| `bloodjs -p '2 + 3 * 4'` | Evaluate a JavaScript expression and print its value. |
| `bloodjs -e 'console.log("hello")'` | Run an inline script. |
| `bloodjs --check entry.ts` | Parse and resolve the graph without running it. This does no type checking. |
| `bloodrun entry.ts arg` | Execute a module and expose the first user argument at `process.argv[2]`. |
| `bloodrun -e 'const n: number = 4; console.log(n)'` | Run inline TypeScript. |
| `bloodpack entry.ts -o app.mjs` | Emit a single ES module. Omitting `-o` prints the source. |
| `bloodpack entry.ts --emit blood -o main.blood` | Inspect the generated native program. |
| `bloodpack entry.ts --compile -o app` | Compile an executable for the current host. |
| `bloodjs --test --json --config vitest.config.ts` | Read a [static Vitest configuration](#standalone-vitest-projects) and discover tests from the current directory. |
| `bloodjs --test --json file.test.ts` | Run explicit test files with the standalone interpreter. |
| `bloodjs --test --large compute.test.js` | Raise the step and allocation limits for trusted tests. |
| `bloodjs --test --pngjs pixels.test.js` | Supply the named PNG import with the built-in RGBA8 decoder. |
| `bloodjs --test --framework bun --json file.test.ts` | Select Bun globals explicitly for files without a framework import. |
| `bloodtest --blood --json -t name tests/` | Discover files and filter tests with the same interpreter in the full CLI. |
| `bloodtest --hybrid --json tests/` | Select BloodJS or JavaScriptCore per file and report the paths assigned to each. |

## Interpreter scope

The interpreter can parse and serialize JSON, including Unicode, nested values, indentation and an array of selected keys. It accepts numeric timestamps and ISO dates with explicit time zones, supports UTC getters, `Date.UTC`, `toISOString` and date serialization. Vitest files can read the system clock with `Date.now()` and `new Date()`. A synchronous function replacer can transform plain data before serialization. Local date conversion, JSON revivers and custom `toJSON` methods remain unsupported.

In standalone scripts, reading an undeclared variable can throw a catchable `ReferenceError`. Test files and calls to unknown functions retain strict diagnostics so that missing host APIs cannot satisfy an exception assertion.

The interpreter walks the parsed tree. It represents lexical environments and objects by indexes into a per-run arena. Each test file has its own arena. Tests in one file share that file's variables. Multiple files run in parallel by default. Reports retain the supplied file order, or discovery order for Bloodtest. Pass `--serial` to Bloodtest or after `--test` in BloodJS and BloodRun to process one file at a time. Only run trusted code. Execution, allocation, recursion and input limits guard against runaway programs, without providing a security sandbox.

- Read `.js`, `.mjs`, `.ts` and `.mts` files. Use default, named, namespace and side-effect imports, export lists and named or star re-exports. Each dependency runs once in dependency order. A default expression captures a value. A named export stays live. The interpreter supports a cycle when the back edge imports local named bindings from an ancestor. Functions are hoisted and reads before lexical initialization fail. Self-imports, side-effect and namespace back edges, cyclic re-exports and cycles in BloodPack remain unsupported. Relative imports can use directory index files and TypeScript counterparts of `.js` paths.
- Standalone ES modules can default-import local CommonJS dependencies that use `module.exports`, `exports`, and literal relative `require` calls. Each VM initializes a required module on first use. Named CommonJS imports, external or computed require targets, cycles and CommonJS output from BloodPack remain unsupported.
- Local namespace objects expose sorted, read-only, live exports. Star exports omit the default and ambiguous names. An explicit export resolves a conflict. For test frameworks and supported Node modules, use direct member reads such as `vt.test` on a namespace. Passing that namespace as a value and re-exporting the entire host module are unsupported. The native compiler accepts star re-exports between supported modules, but cannot create namespace objects.
- Use bare and scoped packages with local `node_modules`, including linked workspaces. Package self-references use the nearest manifest. The resolver handles exact and wildcard `exports`, local and external `imports` targets, ordered conditions, and `main` or index files when no export map applies. A blocked or missing export fails without a filesystem fallback. Unsupported targets and hidden paths fail. Packages must use syntax the interpreter understands.
- Use decimal numbers with separators, binary, octal and hexadecimal literals up to 64 bits, strings, untagged templates with primitive substitutions, booleans, null, undefined, arrays and object literals. Syntax includes optional chaining, nullish coalescing, nested destructuring, array assignment patterns, spread in literals and calls, property assignment, lexical declarations, functions, arrows, default parameters, flat pattern defaults, array elisions in binding patterns, array and object rest bindings, rest parameters, closures and binding function receivers and leading arguments with `bind`.
- Numeric expressions support right-associative `**`, bitwise operators and shifts with 32-bit operands. Compound assignments evaluate their target once. The Math subset includes `pow`, `log`, `log2`, `log10`, `round`, `sin`, `cos`, `atan` and `random`. Use `parseInt`, `parseFloat`, `toFixed` with up to 18 digits and `toString(radix)` on safe integers. Loose equality supports primitive inputs and nullish checks.
- Named classes support constructors, instance and static methods and fields, computed keys, getters and setters, single inheritance, `super()`, `super.method()`, `new.target` in constructors and `instanceof` for these classes. Use `new ClassName(...)` with parentheses. Class expressions may be anonymous or named. Private instance and static fields, methods and accessors use lexical identities. TypeScript abstract members are erased while concrete methods execute. Static blocks run in declaration order. TypeScript constructor parameter properties initialize on the instance after `super()` in derived classes. Class declarations are interpreter-only and cannot be bundled by BloodPack.
- Use `Symbol()`, `Symbol.for()` and `Symbol.keyFor()` for identity and computed object keys. `Symbol.dispose`, `Symbol.asyncDispose` and `Symbol.asyncIterator` are distinct built-in keys. They do not enable automatic resource management. Symbol keys survive object spread and assignment. String-key enumeration and JSON output omit them. Use `Object.getOwnPropertySymbols` and `Reflect.ownKeys` to include symbol keys. Function constructors have per-function prototypes and can define `Symbol.hasInstance`. Ordinary objects support `Object.create`, copying own data and accessor descriptors, and `Object.freeze`. Exotic objects, arbitrary prototype changes, proxies and general descriptor coercion are outside this subset.
- `WeakMap` and `WeakSet` support object keys and hold references for the lifetime of their arena. There is no garbage collector. `BigInt` supports decimal conversion, identity by value and decimal string output. Arithmetic is unsupported. Synchronous generators support default parameters, yield statements, simple loops, direct `next()` and iteration. Async generators, `yield*` and suspending inside `try/finally` remain unsupported. Dynamic code generation is disabled. A `new Function(...)` probe throws a catchable error, so libraries can use their normal interpreted path.
- The interpreter supports named template tags with optional TypeScript type arguments. A parenthesized function expression or arrow function can also serve as a tag. A tag receives one immutable array per template site with cooked fragments, a non-enumerable `raw` array and the original substitution values. Invalid cooked escapes are rejected. BloodPack does not emit tagged templates.
- Control flow includes `if`, `switch` with fallthrough and a single optional default, `for`, `for…of`, `for…in` over own enumerable keys, `while`, `break`, `continue`, `return` and `try/catch/finally`. Put declarations in blocks inside switch cases. Code can catch explicit throws and matcher failures. Unsupported operations and exhausted resource budgets still fail the test.
- Arrays support `Array.from`, `map`, `flat()`, `flatMap`, `filter`, `forEach`, `find`, `findIndex`, `findLast`, `findLastIndex`, `some`, `every`, `reduce`, `includes`, `push`, `shift`, `unshift`, `reverse`, `fill`, `at`, `slice`, `splice`, `indexOf`, `concat`, `join` with primitives and objects and stable sorting with a comparator or ASCII strings. Use `Object.keys`, `values`, `entries`, `fromEntries`, `hasOwn` and `is` with supported values. Map and Set support construction from iterables, keyed reads, insertion, size and live single-use iterators. `Object.assign` accepts plain objects. Deleting a Map or Set entry preserves insertion order and adjusts active cursors. After `clear()`, live iterators see new entries and exhausted iterators stay done. Equality compares entries and handles cyclic objects.
- A numeric array length creates holes until individual writes. Direct method chains on a positive length require an immediate full fill, as in `new Array(n).fill(0)`. Indexed writes past the end leave holes. Property checks and callback methods distinguish holes from explicit undefined elements. Sparse sorting is unsupported.
- Arrays have live `keys()`, `values()` and `entries()` iterators. Arrays and strings both support `lastIndexOf`.
- `ArrayBuffer`, `DataView` and `Uint8Array` share backing storage. Use DataView to read and write single bytes and 32-bit or 64-bit floats in either byte order. Byte arrays support indexed access, iteration, `subarray` and overlapping `set` from another byte array.
- String operations include `split`, `replace`, `replaceAll`, `slice`, `substring`, `indexOf`, `at`, `charAt`, `padStart`, `padEnd` and `repeat`. Indexes count UTF-16 code units. An isolated surrogate is an error. `localeCompare` covers printable ASCII with English ordering and optional numeric and sensitivity settings.
- Regular expressions support ASCII and case-sensitive BMP literals on Unicode input, classes, ranges, word boundaries, anchors, groups, named captures, alternatives, lookarounds and greedy, lazy and counted quantifiers. Supported flags are `g`, `i`, `m`, `s`, `u` and `y`. Global and sticky tests share `lastIndex` across references. Replacement strings can reference captures. A character class stores up to eight disjoint non-ASCII ranges and merges adjacent or overlapping ranges as it parses them. Without `u`, escaped surrogate ranges can match individual UTF-16 units. With `u`, `\p{M}`, `\p{Mark}` and their complements use Unicode 17.0. Other Unicode property escapes, non-BMP pattern literals, non-ASCII pattern literals with `i` and backreferences are unsupported. `matchAll` computes the matches up front and returns a single-use iterator. It preserves the original cursor. `replace` accepts a synchronous callback returning a primitive for string and RegExp searches.
- TypeScript support includes type-only imports, inline type imports, type aliases, mapped types, template literal types, ambient `declare const` and `declare module` declarations, interfaces, semicolon-terminated overload signatures followed immediately by the implementation, generic signatures, generic arrows, import types and type arguments, readonly arrays, tuples, unions, intersections, indexed access, type predicates, `as` and `satisfies`. Types are erased. No type declarations are fetched or checked.
- In test mode, import `test`, `it`, `describe` and `expect` from `bun:test`, `vitest`, `@jest/globals`, `@rstest/core` or `bloodtest`, or use the globals. Hooks include `beforeAll`, `afterAll`, `beforeEach`, `afterEach` and cleanup functions returned by setup. The runner collects callbacks before execution. It supports nested suites, skips, simple `test.each` rows, negation, identity, deep equality, numeric comparisons, length, containment and explicit throws. Async test arrows can directly await `Promise.resolve(primitive)` or `Promise.reject(reason)`. In files that construct promises with `new Promise`, test and hook callbacks can also return or await promises with synchronous executors and synchronous reaction handlers. Unsettled work and unhandled rejections fail the callback. There is no general event loop.
- With `--pngjs`, BloodJS supplies `import { PNG } from "pngjs"` directly in Blood. It does not execute the npm package. Without this option, normal package resolution applies. Use `fs.createReadStream(path).pipe(new PNG()).on("parsed", callback)` inside an awaited or returned promise. The adapter reads a regular file synchronously and queues the listener with the decoded byte array and image receiver. It accepts non-interlaced RGBA8 PNGs up to 2 MiB and 2,097,152 pixels. General streams, encoding and other color formats are unsupported.
- The Node subset includes `node:test` registration, `node:assert/strict` comparisons and synchronous throws, selected POSIX path functions, local file URLs and `readFileSync(path, "utf8")` for regular files up to 2 MiB. Use `readdirSync(path)` or `readdirSync(path, { withFileTypes: true })` for a single directory with at most 16,384 entries. Import `Buffer` from `node:buffer` for `from`, `alloc`, `concat`, shared slices, byte lengths and conversions between UTF-8, hex, Base64, Base64url, ASCII, Latin-1 and UTF-16LE. Only execute trusted code. The interpreter can read files accessible to the current user.
- `node:fs/promises` and `fs.promises` return promises in tests and hooks. Operations run on the VM thread. Use `mkdtemp` under `os.tmpdir()` for writable fixtures. Each file has a private in-memory tree under `/tmp/bloodjs`. Hooks in the file share it. The adapter rejects writes outside that tree and limits each file to 2 MiB.
- `node:util` provides `isDeepStrictEqual` for supported data types, including byte views and cyclic structures. Default and named `node:crypto` imports support `timingSafeEqual` for byte views of equal length, zero-argument `randomUUID()`, whole-view `randomFillSync(Uint8Array)` and `createHash` with `sha256`, `sha512`, `sha1` or `md5`. Updates copy UTF-8 strings or byte views under the allocation limit. Digest output is bytes or hexadecimal. Randomness comes from the OS device on macOS and Linux. Hashes use the Blood standard library.
- Named `AsyncLocalStorage` from `node:async_hooks` supports `run`, `getStore` and static `snapshot`. Supported promise reactions inherit the registration context. This does not implement Node's event loop, general async resource tracking or propagation through arbitrary timers.
- `Deno.test` supports serial steps, hooks, tables and retries. Await steps directly or return them from the callback. Detached steps, permission changes and nonzero timeouts are rejected.
- In Bun tests and hooks, a synchronous `new Promise` executor can resolve or reject from a timer, microtask or `process.nextTick`. The interpreter handles `Bun.sleep(ms)`, `Promise.resolve`, `Promise.reject` and synchronous `then` and `catch` handlers. Always return or await pending work. Jobs share the callback timeout and file budget. Nested promise adoption in executors and handlers, arbitrary thenables and suspending mock implementations remain unsupported. Bun mocks also support `mockResolvedValue`, `mockRejectedValue` and their one-shot variants.
- Bun `mock.module("virtual/api", factory)` registers a virtual bare specifier in the current file. A direct `await import("virtual/api")` runs the factory once and returns a read-only namespace. The initial factory may be async and must produce a plain object. A synchronous replacement updates existing exports in place. Relative paths, static import replacement, computed imports and dynamic loading from disk remain unsupported.
- The [Vitest subset](#standalone-vitest-projects) includes conditional suites and tests, table-driven cases, spies, module factories, fake timeouts and async helpers.
- The standalone interpreter supports `URL`, mutable `URLSearchParams`, module-relative `import.meta.url`, file URL conversion and reading a file URL as UTF-8. Browser networking and a complete implementation of international domain names are outside this subset.
- There is no general Node or browser API, JSX, general prototype emulation or full JavaScript coercion model. The interpreter is not ECMAScript-conformant. Use `bloodtest --native` for the wider JavaScriptCore path and `--project` for a configured framework.

For simple `for` and `while` loops, BloodJS can resolve numeric variables once and run the arithmetic on unboxed numbers. It checks every read and write before taking this path. Calls, properties, control flow inside the loop and nonnumeric variables use the regular interpreter. Both paths charge the same steps. If the remaining budget cannot cover a whole iteration, the interpreter resumes with the current values to report the exact error location.

Long unit-step loops over exact integers can advance by summing a polynomial. BloodJS checks the dependencies, bounds on intermediate values and available steps first. It executes the last iteration normally to preserve signed zero. Fractional inputs, unsafe magnitudes and unsupported recurrences keep their original arithmetic order.

The test runner budgets two million interpreter steps per callback and twenty million across callbacks in one file. It releases temporary objects and locals between callbacks when references have not escaped into shared state. Workloads with long-lived graphs can reach the allocation limit. A limit breach is a failure.

For trusted workloads, `--large` raises the callback and file budgets to 200 million and 400 million steps. It raises the per-file allocation budget from 16 MiB to 512 MiB. This measures interpreter charges, not process memory. Recursion limits stay in force. Repeated empty Jest mock calls can share a compact history until code reads the entries. Expanding that history still consumes the allocation budget. Use `--serial` to avoid running several large files at once. Both `--large` and `--pngjs` are available after `bloodjs --test` or with `bloodtest --blood` and can be used independently.

BloodPack preserves supported test framework imports in the ES module. A bundle with external test imports still needs a compatible host. Otherwise local sources and their annotations are removed as dependencies. Ordinary ES modules run with the semantics of the target runtime.

## Standalone Vitest projects

From the project root, run `bloodjs --test --json --config vitest.config.ts`. Add `--serial` to run a single file at a time. This opt-in adapter uses the Blood parser, filesystem and interpreter. It neither runs the configuration as JavaScript nor starts Vite, Vitest or any JavaScript runtime. An unsupported configuration or module fails the run. Only use trusted files.

```ts
import { defineConfig } from "vitest/config"

export default defineConfig({
  test: {
    environment: "node",
    globals: false,
    include: ["src/**/*.{test,spec}.{js,ts}"],
    exclude: ["**/node_modules/**", "**/dist/**"],
    setupFiles: ["./setup.ts"],
    env: { VITE_LABEL: "test build" },
  },
})
```

- Supply one config path with no file arguments. The working directory is the project root. Use a default object literal or a direct named `defineConfig` import from `vitest/config` or `vite`. Use `resolve.alias` to map names to absolute paths. A static `resolve.conditions` list replaces the configured defaults of `module`, `node` and `development`. Packages select the first matching branch in declaration order. Add `svelte` explicitly when needed. Strings must be nonempty. Only the Node environment is accepted, with the limited host API described above.
- Discovery supports literal directories, an optional `**/` before the filename, one filename wildcard and brace lists. Exclude directories with `**/name/**`. By default, discover test and spec files and exclude `node_modules` and `.git`. Unsupported file types still fail. Discovery rejects relevant symlinks, over 100,000 entries, more than 4,096 matches or nesting beyond 48 levels.
- Each file gets a fresh VM. Setup files run in order before the entry and share its module cache. `globals` defaults to false in configured runs. The adapter exposes `MODE`, `BASE_URL`, `DEV`, `PROD`, `SSR` and explicit `VITE_` strings from `test.env` on `import.meta.env`. It does not read ambient or dotenv variables. Use `import.meta.glob("./parts/*.ts", { eager: true })` for sorted, relative namespace imports within the project. Lazy globs, browser environments, plugins and workspace configurations are unsupported.
- Explicit files still work with `bloodjs --test file.test.ts` and keep the existing test globals. Both modes support directly imported `vi` in the test entry. Top-level `vi.hoisted` callbacks and const initializers run before static dependencies. `vi.mock("./dep", () => ({ read: stub }))` replaces a resolvable module, including transitive imports. Synchronous and async factories run once at the first import and require statically identifiable exports. Partial mocks can use a leading `const original = await importOriginal()` or spread `...(await importOriginal())` into their return object. Host modules, previously loaded targets and automocking remain unsupported. A Vitest entry may use direct, unconditional top-level awaits and literal relative imports. The module initializes when execution reaches the import. Repeated imports share the namespace. Conditional top-level awaits and awaits at the top level of dependencies remain unsupported.
- Use `vi.fn`, `vi.spyOn` on own methods or configurable getters and setters, `mockResolvedValue`, `mockRejectedValue` and their one-shot variants. Vitest 4-style `restoreAllMocks` restores spied properties and preserves captured histories. `vi.stubGlobal` supplies new names for identifier and `globalThis` reads until `vi.unstubAllGlobals()`. It cannot override builtins. The interpreter supports string inline snapshots and promise assertions via `resolves` and `rejects`.
- Use `describe.skipIf`, `describe.runIf` and the corresponding test methods for conditional registration. Use `describe.each` or `it.each` with arrays or tagged tables. The adapter supports `toBeInstanceOf` and selected Vitest `assert` methods. Type-level checks remain unsupported.
- Vitest helpers and async mocks can suspend across supported awaits. Combine promises with `Promise.all`, `Promise.allSettled` or `Promise.race`. Return or await pending work. Unhandled rejections fail the callback. Custom thenables, async executors and some complex expressions with nested awaits are unsupported.
- Inside `vi.useFakeTimers()`, use `Date.now()`, `new Date()`, `vi.setSystemTime`, `setTimeout`, `clearTimeout`, `vi.advanceTimersByTime`, `vi.runAllTimers`, `vi.getTimerCount` and `vi.clearAllTimers`. Timeouts use the current file's virtual clock. Restore it with `vi.useRealTimers()`. Real timers, intervals, async advancement and automatic clock progression are unsupported. A queue holds at most 4,096 timers and a single advance runs at most 10,000 callbacks.

Run `python3 -m unittest discover -s tests -p test_bloodjs_vitest.py` after building. Set `BLOODTEST_RUNNERS` to a directory with Vitest installed under `node_modules` to compare the same sources, injected defect and repair with Vitest. Only the Python reference checks invoke Node.

### Offline Zod checks

The integration test imports the original ESM of `zod@4.6.7` and `zod/v4` from a SHA-512-verified npm archive. It checks nested issues, transforms, defaults and detached parsers. Raising a minimum length must fail exactly one of six tests. Restoring it must pass all six. Standalone runs use an empty `PATH` and separate VMs per file, both serially and in parallel.

```sh
mkdir -p build
npm pack --ignore-scripts --pack-destination build zod@4.6.7
BLOODJS_ZOD_TGZ="$PWD/build/zod-4.6.7.tgz" python3 tests/test_bloodjs_zod.py -v
```

Without a tarball, only the package integration test is skipped. For both package checks, set `BLOODTEST_RUNNERS` to a directory with `node_modules/vitest` and make Node available to Python for an independent reference run. No dependency is downloaded by the tests.

### Offline Drizzle checks

The standalone tests exercise the published ESM sources of `drizzle-orm@0.45.2` with PostgreSQL schema metadata and parameterized SQL generation. They need no database. The test verifies the public npm archive's SHA-512 before extracting it in a temporary directory. Without the archive, the package integration test is skipped and the language tests still run.

```sh
mkdir -p build
npm pack --ignore-scripts --pack-destination build drizzle-orm@0.45.2
BLOODJS_DRIZZLE_TGZ="$PWD/build/drizzle-orm-0.45.2.tgz" python3 tests/test_bloodjs_drizzle.py -v
```

These checks do not cover database drivers, live connections or features that use `Proxy`, such as Drizzle table aliases.

## Native programs

The native backend accepts a smaller subset. Write pure numeric functions with a single return expression. Use numeric constants, arrow functions, arithmetic, earlier declared functions, relative named imports and `Number(process.argv[2])` or higher argument indexes. Use decimal arguments. Top-level calls can log strings and numbers or register a named `test` or `it` with a single numeric `expect(actual).toBe(expected)` assertion. Test APIs must be imported from `bun:test`, `vitest` or `bloodtest`. The backend rejects unsupported statements, shadowed bindings and recursive calls. It reports failed test names and exits nonzero on failure.

```sh
bloodpack examples/native/temperature.ts --compile -o temperature
./temperature -40
./temperature 100

bloodpack examples/simple.test.ts --compile -o check-twice
./check-twice
```

The two inputs produce `-40` and `212`. The test program prints `1 passed, 0 failed`. Generated executables are snapshots. They have no runtime source dependency or invalidation mechanism. Recompile after changing a dependency. A failed build leaves an existing output in place. Check the build exit code before running a previous artifact.
