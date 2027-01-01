# Synthetic CLI and edit benchmarks

For the separate, unchanged upstream suites, see the [real-world benchmarks](real/README.md).

Two original JavaScript fixtures under the repository [MIT license](../../LICENSE).
The archived smoke report used
[7d53b72](https://github.com/Thimorrow/bloodtest/commit/7d53b72c7ba20de6d2c5003c40eab844edff4baf).
No user project, network service or application data is involved.

## Reproduce

Use a clean checkout of the benchmark commit with the [repository build prerequisites](../../README.md#run-the-examples).
Put Blood 0.0.30, Go 1.27.4, Node 24.22.2 with npm, Bun 1.3.13 and
Python 3.9+ on PATH. Use macOS arm64 or Linux x86-64. From the repository root:

```sh
make bloodtest bloodjs
npm ci --prefix benchmarks/runners --ignore-scripts --no-audit --no-fund
python3 benchmarks/public/run.py --runs 3 > build/public-smoke.json
```

The existing runner lock pins Vitest 5.1.2 and Jest 30.5.2. Installation can
download packages. Measurement uses local binaries and temporary directories.
The harness checks tool versions and tracked source against the base, and records
binary hashes. It cannot establish how an existing executable was built. Build
both tools in this checkout. The harness resolves HEAD at startup. Keep new reports separate from the archived smoke run.

Use `--runners jsc standalone bun vitest jest`, `--workloads assertions invoices`
or `--modes cold warm watch` to select subsets. Three repetitions are a smoke
check. With fewer than 20 samples nearest-rank p95 is the maximum. Use a quiet
machine and more repetitions before interpreting differences.

## What runs

* **assertions** runs 64 synchronous integer checks with `toBe` in one file.
* **invoices** runs six `toEqual` checks per file across twelve files. A shared
  ESM graph calculates tiered prices and tax. An invoice counter must restart at
  one in each file. Python generates independent expected values.

[fixtures.py](fixtures.py) pins each initial tree by SHA-256 over sorted UTF-8
filename, NUL, content, NUL records. The runners receive identical file bytes
and explicit paths. Each has one serial test lane with fresh file globals.
JSC uses `bloodtest --native --serial`, standalone uses `bloodjs --test --serial`.
Neither delegates. Bun uses `--isolate --max-concurrency=1`, Vitest uses
`--globals --isolate --no-file-parallelism --maxWorkers=1`, and Jest uses
`--runInBand` with VM modules and no transforms. Runtime threads, VM boundaries,
reporters and compiler strategies differ. These are end-to-end CLI workloads.

Each process configuration first runs a faulty dependency and its repair.
Watch validates an initial pass, a fault and repair in the same process.
The fault raises the first actual value by one, leaving expectations intact.
Only ID zero may fail, and one-shot exits must be 1 then 0. Each file prints
its revision and the IDs that reached a successful assertion. Checks match the
full multiset, the runner counts including zero skips, and the reported failed
IDs. The native JSON reports aggregate passes, so the callback proof supplies
their identities. Any mismatch aborts the invocation without a results document.

## Timing and result schema v1

* **cold** starts a fresh process in a new fixture directory with an empty
  home, temp and cache area for every sample. OS page caches remain intact.
* **warm** also starts a fresh process, reusing the repaired directory and
  caches. JSC must compile on cold samples and report zero compilations on
  warm ones. The harness allows 40 ms outside timing after setup and repair
  for the compiler's 20 ms freshness guard. Other runners may retain different
  amounts of work. Standalone has no equivalent persistent compile cache.
* Both process modes rotate the starting runner each round. Wall time spans
  process launch through collected output and exit, excluding validation.
* **watch** keeps one process per runner, in order, and writes a new fixed-size
  revision of the shared dependency. All files must rerun and report that
  revision. Timing starts before opening the file and ends at the complete
  report line or JSON file completion notice. The 350 ms gap before each
  edit is excluded. No hot globals. Standalone has no watcher.

The single JSON object contains `schema`, `kind`, `host`, `versions`, `runs`,
`workers`, `isolation`, `runner_order` and `workloads`. Host metadata omits
usernames, paths and hostnames. Each workload records its `sha256`, file count,
ordered `ids`, and the verified pass/fail/skip counts for samples and repair
(`verified`) and for the control (`fault`, including `failed_ids`).

Read `workloads.<workload>.results.<mode>.<runner>`. Supported cells contain
`wall_ms` and, for process modes, `peak_rss_bytes`. Each metric has `samples`
in execution order, `median` and nearest-rank `p95`. Watch has one
`session_peak_rss_bytes` including startup and controls. An `unsupported`
cell carries only the reason. Never treat it as a zero or a pass.

RSS is the OS high-water mark returned by `wait4` for the launched CLI,
converted from KiB on Linux. Child accounting varies by OS. This metric
does not sum concurrent processes and can undercount worker memory. Compare
only matching workload hashes, modes, verified IDs, settings and hosts.
These synthetic fixtures do not predict application performance.

[smoke.json](smoke.json) is a local macOS verification sample with three
repetitions per supported cell, 84 timed observations total. It documents
the protocol and observed spread on a shared machine. It is not a ranking.
