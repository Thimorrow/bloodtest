# BloodJS framework comparison

This comparison uses original files from eight release revisions. It checks
both native entry points against each framework in a separate process. A
matching file can include many deliberately failing tests. An expected failure
must have the same title, outcome, relevant diagnostic and process exit code.

## Related checks

- The [project cohort](projects/README.md) compares the original unit command,
  ordinary `bloodtest` and forced BloodJS on a fixed sample of 50 public
  projects. It records project-runner usage separately.
- The [API inventory](matrix/README.md) separates spelling and parser support
  from independently verified behavior. Checks retain identical tests across
  the correct implementation, a defect and its repair.

## Reproduce

Use a disposable Linux x86-64 environment without credentials and Node
24.22.2. Run from the repository root. The network is needed for setup.
The comparison itself reads local files. The runners use the existing npm
lockfile. Bun and Deno are separate, versioned reference binaries.

```sh
make -j2 bloodtest bloodjs
work=$(mktemp -d)
mkdir -p "$work/runners" "$work/tools"
cp benchmarks/runners/package*.json "$work/runners/"
npm ci --prefix "$work/runners" --ignore-scripts --no-audit --no-fund
npm install --prefix "$work/tools" --ignore-scripts --no-audit --no-fund \
  @oven/bun-linux-x64@1.5.0 @deno/linux-x64-glibc@2.9.10
python3 benchmarks/frameworks/fetch.py --sources "$work/upstream"
python3 benchmarks/frameworks/compare.py --sources "$work/upstream" \
  --runners "$work/runners" --tools "$work/tools" --output "$work/originals"
python3 benchmarks/frameworks/compare.py --sources "$work/upstream" \
  --runners "$work/runners" --tools "$work/tools" --output "$work/controls" --controls
```

Pass `--api jest` to either script to restrict it to one framework. Repeat
`--api` for a subset. Pass `--bin DIR` to compare another pair of builds.
[The manifest](upstream.json) lists repositories, full commit IDs, file paths
and SHA-256 digests. The downloader only writes named regular files with a
matching digest. The comparator checks source integrity before and after each
process and records the runner versions and binary digests in `versions.json`.

## What is compared

Each file runs alone under its original basename in a fresh directory.
Only the reference gets a link to the installed runner dependencies. Both
`bloodtest --blood --json --test-ids` and `bloodjs --test --vitest-cases` run
with an empty PATH. Their reports must name the BloodJS engine. The preset
is explicit for Jest, Bun and Mocha. The remaining files identify their API
through imports or globals.

The comparison checks the full title path and the outcome of each occurrence
of a repeated title. Independent groups can appear in different orders.
Mocha's JSON reporter provides flattened full titles. Pending, ignored and
TODO cases count as skipped. TAP `not ok` counts as failed, including the
Node plan timeout. The original Node cancellation count is saved separately.
A Jest suite error adds one BloodJS summary failure outside the list of
individual tests. Mocha reports failed hooks as additional named entries.
The comparison requires the exact exit code, including Mocha's failure count.

For the pinned negative cases, error checks use the assertion and operands,
plan counts, missing argument counts, thrown message or hook diagnostic.
Unknown failure reasons stop that comparison. Stack formatting, timings,
full diffs and reporter styling are outside this check. See `results.json`
and the per-process logs under each output directory.

`--controls` holds the test bytes fixed while changing a cart implementation.
The initial and repaired runs must pass both tests. Only the total for a
nonempty cart must fail in between. The empty-cart control stays green.

## Scope

These are selected, standalone upstream files. Repository-wide configuration,
browser projects, true concurrent execution, type checking and all upstream
test suites are outside this matrix. See [BloodJS](../../BLOODJS.md),
[Jest and Bun](../../docs/bloodjs-jest-bun.md) and
[AVA](../../docs/bloodjs-ava.md) for supported operations and limits.
