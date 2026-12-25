# Bloodtest

[![CI](https://github.com/Thimorrow/bloodtest/actions/workflows/ci.yml/badge.svg)](https://github.com/Thimorrow/bloodtest/actions/workflows/ci.yml)

A JavaScript and TypeScript test runner built with [Blood](https://github.com/anomalyco/blood) and JavaScriptCore. It keeps compiled modules in memory between edits and reruns the test files that depend on the code you changed.

**Experimental · macOS on Apple Silicon · [MIT](LICENSE)**

## Run the examples

Install Blood 0.0.23, the Xcode Command Line Tools, Go 1.27.4, Node.js with npm, and Python 3. Bun is optional for the examples.

```sh
git clone https://github.com/Thimorrow/bloodtest.git
cd bloodtest
make
./bloodtest examples
./bloodtest examples --watch --hot
```

Change the multiplier in [examples/math.ts](examples/math.ts) from 2 to 3, save, then change it back. Both test files import this function. Watch mode should report three failures, then three passes. Press Ctrl+C to exit.

```ts
import { expect, test } from "bun:test";
import { twice } from "./math";

test("twice", () => expect(twice(3)).toBe(6));
```

## Which engine runs my tests?

Use `./bloodtest --native path/to/tests` to run the Blood engine directly. Blood schedules files, tracks imports, and invalidates changed modules. A statically linked esbuild bridge transforms TypeScript. JavaScriptCore runs the JavaScript. Type checking is a separate step.

Automatic mode reads the nearest package's test command. Simple unit tests can run natively. Projects that need framework setup can use their installed Bun, Vitest, Jest, or Node runner. The output names the engine. A failed assertion never triggers a retry on another engine.

| Option | Behavior |
| --- | --- |
| `--watch` | Run once, then react to edits. Native mode reruns affected files and outstanding failures. |
| `--hot` | Reuse each file's JavaScript environment. Changes to globals and prototypes can survive a rerun. |
| `--stdin` | Run the selection for each input line. Useful with `--json`. |
| `--json` | Emit a machine-readable report with an engine name and test counts. |
| `-t text` | Select tests by name. |
| `--serial` | Run native test files one at a time. |
| `--parallel` | Request three Bun workers for a one-shot project run. This changes isolation. |
| `--project` | Run the project's test command. For a custom script this explicitly invokes the package manager and can run lifecycle hooks. |

Only run trusted projects. Loading a test file or a framework configuration can execute arbitrary code. Native support covers a subset of common test APIs. For DOM environments, timers, mocks, snapshots, coverage, or custom loaders, use the project's runner.

## Development

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Catalog workload](benchmarks/catalog/README.md)

```sh
make test
blood lint
make bench
```

The benchmark requires Bun. It measures fresh processes and edit-to-result latency separately using generated TypeScript sources. It also introduces a wrong result and checks that every affected test fails. The benchmark is a narrow workload. It cannot establish which runner will be fastest on your project.

Bloodtest is an independent project. See [third-party notices](THIRD_PARTY.md) for the licenses of linked and embedded dependencies.
