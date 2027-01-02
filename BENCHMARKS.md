# Reproducing the benchmarks

## Linux measurements before 0.4.0

[Commit 3abd552](https://github.com/Thimorrow/bloodtest/commit/3abd5521868230d489287ba7848e9c4dea6f5eb7) on Heaven, Linux x86-64, four virtual cores, PGO build. Each cell shows median wall time in ms and peak memory in MB across 11 fresh processes per command, run in rotation. BloodJS isolates each file. Bun 1.5.0 ran both with and without file isolation.

| Workload | `bloodtest --blood` | `bun test --isolate` | `bun test` |
|---|---:|---:|---:|
| One small file | 1.8 / 17 | 5.9 / 17 | 4.5 / 17 |
| 256 small files | 10 / 20 | 123 / 35 | 23 / 23 |
| Zod 3.23.8 | 63 / 63 | 220 / 57 | 82 / 50 |
| javascript-algorithms, data structures | 31 / 33 | 77 / 45 | 60 / 40 |

One algorithms file failed because loading `pngjs` required an extra option. That row measures a run with a failure. Zod used more memory under BloodJS. Other load on the VM affected the results. Zod's 95th percentile reached 131 ms under BloodJS and 118 ms under default Bun. In six separate compute workloads BloodJS took roughly 1.5 to 13 times as long as Bun.

## Existing projects

Start with the [compatibility matrix](benchmarks/matrix/README.md) for
project-specific results. The [upstream benchmark guide](benchmarks/public/real/README.md)
covers the pinned JavaScript Algorithms and Zod selections, failure controls,
engine limits and reproducible process and watch measurements.

## Compare a suite with Bun

Build with `make -j4` and put Bun on `PATH`. The [suite harness](benchmarks/suite.py) can generate test files or run an existing trusted project. These examples use 21 measured processes per mode by default.

```sh
python3 benchmarks/suite.py --many 256 --engine blood
python3 benchmarks/suite.py --cold --many 256 --engine blood
python3 benchmarks/suite.py --cold --engine native --isolate examples
python3 benchmarks/suite.py --engine native --isolate examples
python3 benchmarks/suite.py --root /path/to/project --engine hybrid ./tests/unit
```

The generated suite imports a single function from every file. The harness changes the function in its temporary project, requires every test to fail and checks the repair. For existing projects it only runs the supplied paths. It requires identical positive test and file counts with no failures or skips. This count check alone cannot prove identical coverage. Verify your project with an independent failure and repair before drawing conclusions. Use `--preload ./setup.ts` if Bun needs a preload.

The harness rotates the command order and checks the engine on each run. It gives Bloodtest a private bundle cache and an empty executable search path. By default it discards two warmups. The `bloodtest` row then requires zero compilations during sampling. The `uncached` row requires compilation with `BLOODTEST_NO_CACHE=1`. Pure BloodJS runs have no bundle cache, so they omit that row.

Use `--cold` to time a fresh process with empty application caches on every invocation, including the initial correctness checks. Each process gets a temporary `HOME`, `XDG_CACHE_HOME` and `BUN_RUNTIME_TRANSPILER_CACHE_PATH`. Creating and removing the directories happens outside the timer. Cache writes are included. Every run using JavaScriptCore must report fresh compilation. The operating system's file cache and project-local caches can remain warm. This option changes what code reading the user's home directory sees.

The JSON includes every sample, the executable hash and the median and p95 in milliseconds. Use `--isolate` to request Bun file isolation or `--shared` for Bloodtest's optional shared environments. These flags affect different runners.

Use `--require-faster` for a local performance check. It exits unsuccessfully unless all measured Bloodtest modes beat Bun on both median and p95. CI checks the results on the generated suite without a timing threshold.

## BloodJS and native compilation

Run `make bench-blood` with Bun 1.5.0 and Blood 0.0.30 on `PATH`. The [harness](tests/bench_blood.py) reuses the 1,000-case arithmetic fixture below. It runs the same TypeScript source in Bun, the Bloodtest JavaScriptCore mode, Bloodtest with `--blood` and standalone BloodJS. Each process starts fresh. Three warmups precede 31 samples per runner, in rotating order. Change the sample count with `RUNS=51 make bench-blood`.

The `executable` row measures a previously built binary. Its source is static and the native compiler may fold constant expressions. Compilation is measured separately for the original, broken and repaired inputs. Never present execution of that binary as the time to test changed source. All five modes must report 1,000 passes, 1,000 failures after changing the implementation and 1,000 passes after repair. Raw timings, versions and hashes are in `build/bloodjs-samples.json`.

## Numeric loops from source

Run `python3 benchmarks/numeric.py --runs 21 --json bloodjs bloodtest bun` after `make`. Add `--baseline /path/to/old/bloodjs` to include an earlier standalone executable. Each process receives the same source, an empty executable search path and fresh user and transpiler caches. The OS file cache can remain warm. Timing includes startup, parsing, execution, assertions, reporting and exit. The order rotates between samples.

Each of four single-file workloads runs 36 distinct callbacks and 1,179,000 loop iterations. The tests compare the computed sums, sums of squares, affine transforms or sums of prefixes with independent integer formulas. Before timing, the harness changes the initial accumulator, checks all 36 failure names and restores the source. Use `--self-test` to run only these checks. The `bloodtest` row uses `--blood` and the standalone program uses `--test`. These results describe arithmetic loops. Use the catalog for object and collection workloads and the suite harness for projects.

These iteration counts describe the JavaScript source. BloodJS can sum bounded integer polynomials in a single calculation. It checks all intermediate magnitudes, counter dependencies and the instruction budget before taking that path. It runs the last iteration normally. Results on these loops say little about workloads that allocate or compare objects.

## Dynamic import registry

Run `python3 benchmarks/registry.py --runs 21 --json` to compare isolated native files with `bun test --isolate --max-concurrency=1`. Six test files import one of 110 available modules through the same asynchronous registry. Each test checks the module's identity, its computation and its AsyncLocalStorage context. The harness changes only the first dependency, requires a failure with every expected test name, then repairs it before measuring.

Use `--active 110` to measure the dense case, or `--baseline /path/to/old/bloodtest` for a native comparison against an older build. Each sample has an empty executable search path, a fresh home and disabled or empty runner caches. The OS file cache can be warm. The order rotates. Wall time includes process startup and exit. CPU time is the sum of child user and system time and can exceed wall time. Neither runner's test results are cached.

## Repeatable reference run

Use an idle machine with the [build prerequisites](README.md), Bun 1.5.0 and Git. Run one checkout at a time. On Linux, install the JavaScriptCoreGTK development headers. A disposable worker only needs this repository.

```sh
make
make bench-reference
```

The target installs the locked comparison packages under `benchmarks/runners` unless `BLOODTEST_RUNNERS` points to a prepared installation. It writes raw results to `build/reference.json` after all checks pass. Use `RUNS=5 make bench-reference` for a smoke test. The default is 21 samples per case.

The process comparison rotates native Bloodtest, Bun, Bloodtest with the compile cache disabled, and Vitest. Each process runs all 80 cases in one file. The harness verifies a cache hit for every measured cached Bloodtest process and fresh compilation for every uncached one. The OS page cache remains warm. The watch comparison separately measures fresh JavaScriptCore contexts, hot reruns and Bun. Every mode verifies the fault and repair before timing.

Keep the commit, dirty flag, CLI versions, machine details and load readings with the median and p95. Compare machines separately. Virtual CPUs can share a host, so repeat noisy runs and report the spread. A clean checkout and a dedicated worker reduce interference but cannot guarantee exclusive physical cores.

## Catalog

The [synthetic parts catalog](benchmarks/catalog/README.md) runs 80 synchronous cases against arrays, nested records, search and reverse links. Each invocation must execute all 80 named callbacks and make one assertion per callback. The harness changes a stock threshold in a temporary copy, verifies the names of all 16 failing cases, then restores all 80 passes before sampling.

```sh
make
python3 benchmarks/catalog/compare.py --self-test bloodtest bloodjs bun node
python3 benchmarks/catalog/compare.py --cold --runs 21 --json bloodtest bun
python3 benchmarks/catalog/compare.py --runs 21 --json bloodtest bloodjs bun node deno
python3 benchmarks/catalog/watch.py --runs 21 --json bloodtest bloodtest-blood bloodtest-hot bun
```

Named runners are required. Leave the names out to use the available built-ins. The `bloodjs` row runs the standalone interpreter on source. The `bloodtest` row uses `--native` and JavaScriptCore. Each row checks the reported engine, test counts and names of the failures. Follow the [external runner setup](benchmarks/catalog/EXTERNAL.md) to add Vitest, Jest, Rstest, Mocha or AVA to the fresh-process run.

`compare.py` alternates fresh CLI processes with captured output. Its measurements include startup and teardown. Each framework uses its own registration, reporter and assertion implementation. Node and Deno use Node's strict deep equality. Disk caches can remain warm by default. The `--cold` option uses the same temporary directories per process as the suite harness. A failing process must exit with a nonzero status.

`watch.py` starts each watcher separately. The clock runs from opening the imported module for a single fixed-length write through receiving a complete report. Each report must identify the exact edit. Timed edits alternate two equivalent stock comparisons. Watchers are measured in the requested order, so reverse that order on repeat runs. The `bloodtest` and `bloodtest-blood` modes use isolated JavaScriptCore and BloodJS runs respectively. Each report must name the requested engine. Keep `bloodtest-hot` separate because it reuses globals. Both scripts include the median, nearest-rank p95, range and individual samples in their timed JSON output.

## Arithmetic

Use a clean checkout on an Apple Silicon Mac with the [build prerequisites](README.md) and Bun on `PATH`. The parser expects the summary format emitted by Bun 1.3.14. Run from the repository root with the machine plugged in and other heavy work paused.

```sh
make bench
```

Make builds the release binary if needed, then runs [tests/bench.py](tests/bench.py). Building is outside the measurements. The benchmark generates a temporary TypeScript module and one test file with 1,000 synchronous `expect(twice(i)).toBe(i * 2)` assertions. Both runners use the same source and execute the whole file on every run. No external project is needed.

### What to compare

| Case | Engine and isolation | Measurement |
| --- | --- | --- |
| `cold_bun` | `bun test --only-failures`, fresh process | Launch through exit |
| `cold_blood` | `bloodtest --native --json`, fresh process using JavaScriptCore | Launch through exit |
| `watch_bun` | Bun's default `--watch` behavior | Edit through complete report |
| `watch_blood` | Native Blood `--watch`, fresh JavaScriptCore context per rerun | Edit through complete report |
| `watch_blood_hot` | Native Blood `--watch --hot`, reused context per file | Edit through complete report |

Compare the two fresh-process rows together. They include startup, discovery, reporting and teardown. “Cold” refers to the process. The OS file cache can be warm. The script alternates runner order and discards three warmups per runner.

For interactive latency, compare the watch rows separately. Each watcher gets its own copy of the fixture. The script checks the initial report, discards five warmup edits and rotates runner order. Timing starts just before one fixed-length, in-place write to the imported module and stops on receipt of the complete report, including its final newline. The 15 ms quiet check before each edit and validation after receipt are outside the timer. **Report `--hot` separately.** Globals and prototype changes can survive between runs even though tests register again.

### Checks and results

The module logs an edit identifier. The harness verifies it against the write, requires exactly 1,000 passes in one file with no skips, checks Bun's assertion count and requires `engine: "blood"` from Bloodtest. After sampling, every case must report 1,000 failures for a deliberately wrong return value, then 1,000 passes after restoring the original bytes. Fresh processes must exit with status 1 on failure and 0 on success. These controls are excluded from the samples. A missing or invalid report, unexpected exit or 10-second timeout aborts the run.

Each case has 31 samples. The script prints the median and nearest-rank p95 in milliseconds and writes versions, commands, settings and raw samples to `build/samples.json` after success. A `null` version means the probe was unavailable. When sharing results, include the file, Mac model, power mode and any local changes. Repeat the whole run under the same conditions and report variation across runs. One small file says little about large dependency graphs or framework setup.

Run `python3 tests/test_bench.py` on any platform to check the report parser independently.

## Scope

The arithmetic benchmark covers Bloodtest and Bun. The catalog adds data-heavy assertions and optional frameworks. Neither workload represents an entire application. Type checking is separate, and these measurements make no speed claim about `tsc-rs`.
