# Bloodtest

[![CI](https://github.com/Thimorrow/bloodtest/actions/workflows/ci.yml/badge.svg)](https://github.com/Thimorrow/bloodtest/actions/workflows/ci.yml)

A JavaScript and TypeScript test runner built with [Blood](https://github.com/anomalyco/blood) and JavaScriptCore. It keeps compiled modules in memory between edits and reruns the test files that depend on the code you changed.

**Experimental · macOS on Apple Silicon · Linux x86-64 · [MIT](LICENSE)**

## Run the examples

Install [Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23), Go 1.27.4, Node.js 24 with npm, and Python 3.9 or later. Bun is optional for the examples.

On macOS, install the Xcode Command Line Tools. On Ubuntu 24.04, install the Linux build tools and JavaScriptCoreGTK headers.

```sh
sudo apt-get install build-essential clang pkg-config libjavascriptcoregtk-4.1-dev
```

Then build and run the examples on either system.

```sh
git clone https://github.com/Thimorrow/bloodtest.git
cd bloodtest
make
./bloodtest examples
./bloodtest examples --watch --hot
```

Change the multiplier in [examples/math.ts](examples/math.ts) from 2 to 3 and save. Both test files rerun. Two tests fail and the zero case still passes. Restore 2 to see all three pass again. Press Ctrl+C to exit.

```ts
import { expect, test } from "bun:test";
import { twice } from "./math";

test("twice", () => expect(twice(3)).toBe(6));
```

## Install locally

```sh
make install
"$HOME/.local/bin/bloodtest" --version
```

The default destination is `~/.local/bin/bloodtest`. Add that directory to your `PATH` or set `PREFIX` when installing. From a trusted package directory, try `bloodtest --json` to see which runner was selected.

The Linux binary requires `libjavascriptcoregtk-4.1-0` at runtime. On macOS, `make package` builds and verifies a local ARM64 archive and SHA-256 checksum under `build/`. The macOS binary uses an ad hoc signature and the system JavaScriptCore framework.

## Which engine runs my tests?

Use `./bloodtest --native path/to/tests` to run the Blood engine directly. Blood schedules files, tracks imports, and invalidates changed modules. A statically linked esbuild bridge transforms TypeScript. JavaScriptCore runs the JavaScript. Type checking is a separate step.

Automatic mode reads the nearest package's test command. Simple unit tests can run natively. Projects that need framework setup can use their installed Bun, Vitest, Jest, Node, Deno, Rstest, Mocha or AVA runner. The output names the engine. A failed assertion never triggers a retry on another engine.

| Option | Behavior |
| --- | --- |
| `--watch` | Run once, then react to edits. Native mode reruns affected files and outstanding failures. |
| `--hot` | Reuse each file's JavaScript environment. Changes to globals and prototypes can survive a rerun. |
| `--stdin` | Run the selection for each input line. Useful with `--json`. |
| `--json` | Emit a machine-readable report with an engine name and test counts. |
| `-t text` | Select tests by name. |
| `--no-isolate` | Group native files into up to four shared VMs for a single run. Combine with `--serial` for one VM. Files in a group can affect each other. Files that cannot be bundled run separately. |
| `--serial` | Run native test files one at a time. |
| `--parallel` | Request three Bun workers for a one-shot project run. This changes isolation. |
| `--project` | Run the project's test command. For a custom script this explicitly invokes the package manager and can run lifecycle hooks. |

Only run trusted projects. Loading a test file, an installed compiler or a framework configuration can execute arbitrary code. The native runtime can read files accessible to the current user. For DOM environments, fake timers, snapshots, coverage and custom setup scripts, use the project's runner.

### Native compatibility

The [catalog matrix](tests/test_native_catalog.py) runs 80 cases through each API with an empty executable search path. It checks all 16 expected failures after a change, then all 80 passes after repair. This covers common APIs. Framework plugins, reporters and configuration still need their own runner.

| Test source | Native support |
| --- | --- |
| Bun, Vitest, Jest globals and Rstest | Registration, hooks, parameterized tests, common matchers and promise assertions. Includes Bun mocks, Jest spies, Vitest environment and global stubs, and synchronous top-level `vi.hoisted` and `vi.mock` factories for resolvable modules. |
| Node | `node:test` registration and hooks, plus a subset of `node:assert` and `node:assert/strict`. Test contexts and child tests require Node. |
| Mocha | Named BDD and TDD imports, callbacks with `done`, and hook aliases. |
| AVA and Deno | AVA assertions, plans, macros and teardown. `Deno.test` registration and ignores. No Deno permissions, AVA workers or remote imports. |

Use explicit paths with `--native`. Bloodtest supplies an isolated `process.env` with `NODE_ENV=test`, timers with a five-second queue limit, UTF-8 codecs, buffers, POSIX paths, read-only file access and URL helpers. Web support includes request and response streams, URL-encoded forms and abort signals. Mock `fetch` for HTTP tests. The Node crypto adapter covers HMAC-SHA256 and byte comparisons for test compatibility.

For server rendering, install Svelte 5 or React in the project. Bloodtest runs the project's Svelte compiler in JavaScriptCore and prefers React DOM's web-streams server entry when available. JSX uses the automatic transform. Custom preprocessors and browser mounting require the project runner.

Native tests can return or await promises, use `.resolves` and `.rejects`, and return cleanup functions from setup hooks. Always await asynchronous work. A detached callback can run after its test and report an error against a later test. The native runtime supports byte-buffer WebAssembly compilation through the synchronous JavaScriptCore constructors.

The project adapters use each framework's own discovery and configuration. With `--watch --json`, Bloodtest starts Node, Mocha, Deno and AVA again after each edit in the package, because their own watch modes have no reliable report. Restart it after changing the test command.

## Compile cache

A single native run stores each compiled test file in the user cache directory, such as `~/Library/Caches/bloodtest`. Before every use Bloodtest checks all source files, directories and package manifests that it depends on. Test results are never cached. Set `BLOODTEST_NO_CACHE=1` to turn the cache off. You can delete the directory at any time.

## Development

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [How it works](CONTEXT.md) · [Decisions](DECISIONS.md) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md)

```sh
make test
blood lint
make bench
make bench-reference
python3 benchmarks/catalog/compare.py --self-test bloodtest bun node
python3 benchmarks/catalog/watch.py --runs 21 --json bloodtest bloodtest-hot bun
```

The [benchmarks](BENCHMARKS.md) measure fresh processes and edits separately. Each checks known failures and a repair. `make bench` requires Bun. The [catalog workload](benchmarks/catalog/README.md) also supports [five additional frameworks](benchmarks/catalog/EXTERNAL.md). The fastest runner depends on your project.

Bloodtest is an independent project. See [third-party notices](THIRD_PARTY.md) for the licenses of linked and embedded dependencies.
