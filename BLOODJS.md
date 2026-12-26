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
| `bloodjs --test --json file.test.ts` | Run explicit test files with the standalone interpreter. |
| `bloodtest --blood --json -t name tests/` | Discover files and filter tests with the same interpreter in the full CLI. |

## Interpreter scope

The interpreter walks the parsed tree. It represents lexical environments and objects by indexes into a per-run arena. Each test file has its own arena. Tests in one file share that file's variables. Only run trusted code. Execution, allocation, recursion and input limits guard against runaway programs, without providing a security sandbox.

- Read `.js`, `.mjs`, `.ts` and `.mts` files. Use named relative imports, optional aliases and named `export const`, `export let` or `export function` declarations. Local dependencies run once per graph, in dependency order. Directory index files and TypeScript counterparts of `.js` imports are supported.
- Use decimal numbers, quoted strings, booleans, null, undefined, arrays, object literals, property reads, expressions, lexical declarations, named functions, arrows, closures, return, if, for, while and throw. Arrays support `map`, `filter`, `forEach`, `reduce`, `includes` and length. Selected string, Set and Math operations are available. Regular expressions support ASCII literals, simple classes, ranges, anchors, dot and greedy `?`, `*` and `+`, without flags.
- Annotations can use `number`, `string`, `boolean`, `void`, `any`, `unknown` and arrays of those types. Types are erased.
- In test mode, import `test`, `it`, `describe` and `expect` from `bun:test`, `vitest`, `@jest/globals`, `@rstest/core` or `bloodtest`, or use the globals. The runner collects callbacks before execution. It supports skips, simple `test.each` rows, negation, identity, deep equality, numeric comparisons, length, containment and explicit throws. Async test arrows can directly await `Promise.resolve(primitive)` or `Promise.reject(reason)`. There is no general event loop.
- There is no general Node or browser API, package resolver, dynamic import, cyclic module loading, JSX, template literal interpolation, destructuring, class system, prototype emulation, TypeScript generics, mock framework or full JavaScript coercion model. The interpreter is not ECMAScript-conformant. Use `bloodtest --native` for the wider JavaScriptCore path and `--project` for a configured framework.

BloodPack preserves supported test framework imports in the ES module. A bundle with external test imports still needs a compatible host. Otherwise local sources and their annotations are removed as dependencies. Ordinary ES modules run with the semantics of the target runtime.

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
