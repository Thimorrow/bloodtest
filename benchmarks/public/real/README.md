# Upstream CLI benchmarks

[Results](RESULTS.md) · [Process samples](process.jsonl) · [Watch samples](watch.jsonl) · [Synthetic controls](../README.md)

These are fixed selections of complete upstream test files. All tests in a
selected file must run. The harness compares the unpacked sources, tests,
configuration and lockfiles byte for byte with their pinned archives before
and after use. No wrapper code, rewritten imports, injected setup, test-name
filters in timed runs, new skip markers or changed expectations.

| Project | Selection | Files | Pass / fail / skip | Reference |
|---|---|---:|---|---|
| [javascript-algorithms](https://github.com/trekhleb/javascript-algorithms/tree/85293e3e2b88f4d2ce330d956b139cf628aa1e82/src/data-structures) | All data structures, including graphs, trees, queues and linked lists | 32 | 259 / 0 / 0 | [Jest IDs](javascript-algorithms.json) |
| [Zod 3.23.8](https://github.com/colinhacks/zod/tree/ca42965df46b2f7e2747db29c40a26bcb32a51d5/src/__tests__) | Fixed TypeScript schema composition, coercion, async parsing, transformations and collection tests | 42 | 296 / 0 / 0 | [Jest IDs](zod.json) |

The JavaScript fixture imports the original implementations and their shared
dependencies. Zod tests load the source entry point, helpers, schema types,
error handling and locales. [sources.py](sources.py) pins the archives by
commit and SHA-256 and lists the entire Zod selection. It leaves out unrelated
areas such as language tooling, random mock data and security-related files.
Neither selection represents an entire application or browser workload.
See [upstream MIT notices](NOTICES.md).

The [process](process.jsonl), [watch](watch.jsonl) and [fault control](controls.jsonl)
captures here use [de9226e](https://github.com/Thimorrow/bloodtest/commit/de9226e656d96e27d3c3e3c370f43d2039a9f4f6)
on macOS ARM64. They precede the Vitest context changes described in the
[compatibility matrix](../../matrix/README.md). Historical smoke timings
in the parent directory refer to a different build.

## Repeat

Start at the repository root in a clean checkout of this benchmark commit
with the [native prerequisites](../../../README.md#run-the-examples). Use
Blood 0.0.25, Go 1.27.4, Node 24.22.2, Bun 1.3.13 and Python 3.13.
The builder exports HEAD into a temporary directory, builds the two release
executables there and replaces the local bloodtest and bloodjs binaries.
Measurements verify both hashes against the build record and check tracked
runtime files against HEAD. Fixture pins are independent of this revision.
Run in a disposable checkout without credentials. Upstream code executes
during testing. The virtual environment and upstream packages contain
symlinks which can interfere with subsequent in-place Blood builds.

```sh
python3.13 benchmarks/public/real/build.py
npm ci --prefix benchmarks/runners --ignore-scripts --no-audit --no-fund
python3.13 -m venv build/real/env
build/real/env/bin/python -m pip install --only-binary=:all: psutil==7.2.2
suite=benchmarks/public/real
py=build/real/env/bin/python
"$py" "$suite/sources.py"
"$py" benchmarks/matrix/controls.py > build/real/controls.jsonl &&
"$py" "$suite/bench.py" > build/real/process.jsonl &&
"$py" "$suite/edits.py" > build/real/watch.jsonl &&
"$py" "$suite/analyze.py" build/real/process.jsonl build/real/watch.jsonl
```

Only preparation downloads dependencies. It installs JavaScript Algorithms
from its own npm lock. Zod requests `@jest/globals` via `^29.4.3` but the Yarn
lock keys that package by `^29.7.0`. Yarn 1.22.22 refuses a frozen install
from that manifest. A separate temporary installer uses the lock's key and
its existing 29.7.0 resolution with the unchanged frozen lock. Only installed
dependencies move into the project. All dependency installs disable lifecycle
scripts. The tests themselves execute public code. Use the dedicated
`build/real` directory only for this suite. Preparation replaces its installed
dependencies and measurements clear its Vite caches. Run one capture at a time.

## Runner choices and checks

* JavaScript Algorithms uses its Jest 30.2.0 config and Babel preset-env 7.29.0.
  JSC runs with `--native --framework jest --serial`. Bun 1.3.13 uses
  `--isolate --max-concurrency=1`. The external Vitest 5.1.2 CLI supplies Jest-style
  globals and uses one isolated worker. These alternative engines use their
  own loaders. They do not execute Babel's transform.
* Zod uses its actual `configs/ts-jest.config.json` with Jest 29.7.0, ts-jest
  29.1.2 and TypeScript 4.5.5. Jest runs in band on both projects.
  Zod's Vitest 0.32.4 runs single-threaded with its own
  `configs/vitest.config.ts`, including the upstream alias for `@jest/globals`.
  It requests shared globals (`isolate: false`). Keep that row separate.
  Bun uses its own test API compatibility as in Zod's Bun script.
* The measured JSC runner rejects Zod's Jest transform and shared Vitest
  configuration. Both rejections are verified before timing. `jsc-direct`
  is a separate `--native --serial` run on the original TypeScript files.
  It runs the tests with isolated globals and native transpilation. No
  ts-jest diagnostics or configured Jest/Vitest parity can be inferred.
  BloodJS cannot load Zod's helper module. Its loader failures are recorded
  separately from test failures. None of these rejected modes is timed.
* All timed runs have one serial test lane. The native binaries cannot fall
  back to project runners. File globals are isolated except for Zod's shared
  Vitest lane. Worker internals, transforms, reporters and VM costs differ.

Each ID is a relative file path plus the suite and test titles joined by
` > `. Repeated identical titles count by occurrence. The frozen inventories
come from Jest's JSON assertion results and preserve multiplicity. Each Bun,
Jest and Vitest sample must match the per-file multiset, statuses and totals.
Empty top-level Vitest ancestor names and Bun durations are presentation only.
A nonzero process exit or a mismatch aborts measurement.

The historical build did not report passed names. Current native builds can
run `python3.13 benchmarks/matrix/verify_ids.py` after source preparation.
This checks each file, title, occurrence count and status in one isolated
serial run per project using `--test-ids`. The timing workflow stays unchanged.
Before timing, the harness runs
every distinct full title per file through the native substring filter and
checks the matching and excluded counts, including overlapping names.
The standalone binary has no filter. Its name check uses `bloodtest --blood`
with the same interpreter as a proxy. Timed JSC and standalone samples check
engine, file count, passes, failures, skips and errors. They cannot independently
establish every passed ID on each invocation. Treat those observations as
diagnostics when exact per-run identity is required.

## Measurements

* Process modes start a new CLI each time. Wall time spans launch through
  captured output and exit, excluding post-run validation. Cold uses fresh
  home, temp, Jest and Bun cache paths and cleared local Vite caches. OS pages
  and installed dependencies stay warm. Warm reuses caches after one unmeasured
  prime per runner. JSC must compile in cold and report zero compilations in
  warm. Standalone has no persistent compile cache. All cold rounds precede
  warm rounds, so changes in host load can affect differences across modes.
* Each project has 20 rounds per mode. Runner starting positions rotate and
  direction reverses each cycle. No concurrency across runners, no trimming,
  no CPU pinning. UTC, test environment, one shared host with background load.
* Watch opens one original test file per project, Graph (19 tests) or Zod
  object (37 tests). Four rotated sessions per runner each include an initial
  report, an untimed save and five timed saves with 350 ms outside the timer.
  Each save writes identical bytes and waits for a complete report. This
  measures notification and rerun latency without changing the source. It
  does not measure a semantic edit, dependency invalidation or full-suite
  watch. There is no revision marker inside upstream code. Standalone has
  no watch support.
* Memory uses `wait4` RSS in bytes plus periodic sums of resident bytes for
  the CLI and visible descendants via psutil 7.2.2. The sampler waits 15 ms
  between scans. Scans cost time, can miss short-lived processes and double
  count shared pages. A sampled peak may be below the CLI high-water mark.
  Watch memory includes startup and controls for each whole session.
  No claim of exact simultaneous or unique physical memory.

## Failure controls

[controls.py](../../matrix/controls.py) runs a separate, untimed check on
disposable copies. It changes Graph vertex lookup and Zod object shape
access, checks failures against Jest in a fresh native process and a live
native watcher, then restores the original bytes. Zod uses direct JSC.
This exercises a semantic edit separately from the identical-byte timings.

## Raw format

The header records host, versions, binary hashes and repetition count. The
inherited `tools.harness_sha256` and `tools.jest` describe the synthetic
control harness and runner installation. Project-specific `packages` records
identify the actual measured versions. Project headers also contain archive
and manifest digests, counts and optional watch target. Filter and incompatible
records are untimed. A process observation contains `round`, `runner`, `mode`,
`wall_ns`, `rss`, `tree_rss`, `scans` and optional JSC `compiled`. Watch
observations contain `block` and five nanosecond samples. Only complete
captures with matching metadata are summarized. Median uses the middle
pair, p95 uses nearest rank (19th of 20). Slow samples are above Q3 plus
1.5 times the interquartile range using inclusive quartiles. Twenty repeats
give limited tail precision. The five saves within each session are correlated.
