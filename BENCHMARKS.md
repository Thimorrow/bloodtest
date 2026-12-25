# Reproducing the smoke benchmark

Use a clean checkout on an Apple Silicon Mac with the [build prerequisites](README.md) and Bun on `PATH`. The parser expects the summary format emitted by Bun 1.3.14. Run from the repository root with the machine plugged in and other heavy work paused.

```sh
make bench
```

Make builds the release binary if needed, then runs [tests/bench.py](tests/bench.py). Building is outside the measurements. The benchmark generates a temporary TypeScript module and one test file with 1,000 synchronous `expect(twice(i)).toBe(i * 2)` assertions. Both runners use the same source and execute the whole file on every run. No external project is needed.

## What to compare

| Case | Engine and isolation | Measurement |
| --- | --- | --- |
| `cold_bun` | `bun test --only-failures`, fresh process | Launch through exit |
| `cold_blood` | `bloodtest --native --json`, fresh process using JavaScriptCore | Launch through exit |
| `watch_bun` | Bun's default `--watch` behavior | Edit through complete report |
| `watch_blood` | Native Blood `--watch`, fresh JavaScriptCore context per rerun | Edit through complete report |
| `watch_blood_hot` | Native Blood `--watch --hot`, reused context per file | Edit through complete report |

Compare the two fresh-process rows together. They include startup, discovery, reporting and teardown. “Cold” refers to the process. The OS file cache can be warm. The script alternates runner order and discards three warmups per runner.

For interactive latency, compare the watch rows separately. Each watcher gets its own copy of the fixture. The script checks the initial report, discards five warmup edits and rotates runner order. Timing starts just before one fixed-length, in-place write to the imported module and stops on receipt of the complete report, including its final newline. The 15 ms quiet check before each edit and validation after receipt are outside the timer. **Report `--hot` separately.** Globals and prototype changes can survive between runs even though tests register again.

## Checks and results

The module logs an edit identifier. The harness verifies it against the write, requires exactly 1,000 passes in one file with no skips, checks Bun's assertion count and requires `engine: "blood"` from Bloodtest. After sampling, every case must report 1,000 failures for a deliberately wrong return value, then 1,000 passes after restoring the original bytes. Fresh processes must exit with status 1 on failure and 0 on success. These controls are excluded from the samples. A missing or invalid report, unexpected exit or 10-second timeout aborts the run.

Each case has 31 samples. The script prints the median and nearest-rank p95 in milliseconds and writes versions, commands, settings and raw samples to `build/samples.json` after success. A `null` version means the probe was unavailable. When sharing results, include the file, Mac model, power mode and any local changes. Repeat the whole run under the same conditions and report variation across runs. One small file says little about large dependency graphs or framework setup.

Run `python3 tests/test_bench.py` on any platform to check the report parser independently.

## Scope

A future goal is fair comparative coverage of Bun, Vitest, Jest, Node, Deno, Rstest, Mocha and AVA with matching work, failure checks and documented isolation. This benchmark currently compares native Bloodtest and Bun only. TypeScript transformation and test execution are timed. Type checking is separate, and these measurements make no speed claim about `tsc-rs`.
