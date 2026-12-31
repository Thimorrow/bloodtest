# Release check with 50 public projects

This study asks whether a developer can type `bloodtest` at the package
root and get the same unit-test result as the project's framework. Every
project counts once. The target is 45 of 50. Keep failing projects, missing
dependencies, invalid selectors, timeouts and unstable IDs in the denominator.

## Fixed sample

The first cohort was drawn before running the projects and has SHA-256
`cae752e4ecc71d99de3ed118a9acdaa6f7c05710f7b8c837bf8998e6a7198cbd`.
Five of its projects were replaced after the run of commit 3d59512, see
below. The SHA-256 of the current `cohort.json` is
`ce5847bd3f483f59b7ea89415cc7d7443ca48c92fd5fa0654be227cf699e9459`.
The input was a public npm package list and keyword search, followed by
release metadata and source archives pinned to public repository revisions.
[candidates.json](candidates.json) records 384 projects, of which 309 passed
the initial filters. It has SHA-256
`bb97781358b088e3a85c3df7df80d5d214f6c8e2454dc5a4d64c6f54d107cfca`.
Use `python3 verify_sample.py candidates.json` to reproduce the draw.

| Framework | 1 to 4 files | 5 to 24 | 25 or more | Total |
| --- | ---: | ---: | ---: | ---: |
| Vitest | 6 | 6 | 5 | 17 |
| Jest | 5 | 6 | 6 | 17 |
| Bun | 5 | 6 | 5 | 16 |

A project is replaced only if its original run cannot give a clean reference.
Bloodtest and BloodJS results play no part in that decision. Striking the
five and repeating the same draw keeps the other 45 projects unchanged.

| Struck | Reason | Next in the draw |
| --- | --- | --- |
| J04 rudyhuynh/use-url-search-params | expects local times of a UTC+8 machine, fails in UTC | J18 rayrutjes/jest-serializer-html |
| J10 SamSike/jest-markdown-expand-reporter | its test script selects a file that does not exist | J19 libre-org/atom |
| B09 bogeychan/elysia-logger | its first hook deletes a file that a fresh checkout lacks | B17 vermaysha/elysia-compress |
| B11 bunup/dts | its own tests rewrite a tracked source file | B18 kwhitley/itty-router |
| B15 temenosjs/temenos | needs a running database | B19 stainless-code/persist |

With the first cohort, commit 3d59512 reached 29 of 50 in pure BloodJS on
Linux x86-64. Results of the two cohorts are not directly comparable.

Sizes use pre-run filename conventions, including helper files under test
directories. Actual suite sizes come from the runner. Ranking uses the seed
`bloodtest-release-50-v1`, one zero byte and the lowercase repository
name. Owner and domain caps reduce concentration. The sample covers UI,
utilities, APIs, tooling, dates and data. Its population is publicly released
JavaScript and TypeScript packages. It cannot estimate success for arbitrary
private applications, browser services or a different dependency mix.

## What counts

Each project starts from the same public archive for each invocation.
Archive hashes and the input file manifest are checked. Build outputs may be
added only when absent from the source archive. A changed tracked file or a
new snapshot disqualifies a clean run. The project installation is reused and
the temporary working directory is discarded between invocations. Writes to
`node_modules` go to an overlay that ends with the invocation, so no lane
sees a cache from an earlier one.

1. Run the package's original framework stage with its own selection and
   options. Do not execute arbitrary shell commands or auxiliary package steps.
2. Run the same stage with the original framework's structured reporter.
   Jest's `--json` changes the worker console stream, so the diagnostic
   command restores `--useStderr=false`. Compare this with the direct run.
3. Run `bloodtest` with **no arguments** and record the engine, file and
   case totals, skipped cases and exit code. This invocation determines
   whether automatic selection works.
4. Replay the selected route with `--json --test-ids`. Project runners use
   `--project`. Automatic built-in runs use `--hybrid` with per-file engine
   attribution. Summary output alone cannot establish case identity.
5. Measure `bloodtest --blood --json --test-ids` separately. Require engine
   `bloodjs` for every file and the same result. Projects that start `node`,
   a shell or `cargo` in their tests find the same executables as in the
   original run. The controls repeat this route with an empty search path.

Bun also prints individual titles by default. Check both direct console
outputs against the structured report, excluding the runner's recap. For
Jest and Vitest, case identity normally comes from the two structured
invocations. The two ordinary invocations must agree on totals and exit.

The comparison uses file, project name when reported, title segments, the
occurrence of a duplicate title and status. File order can vary. Names such
as timestamps are never rewritten. Pending and todo cases count as skipped.
A Vitest expected failure fulfilled according to the framework's own report
counts as a pass. A matching red result is reported separately from a clean
pass. Unnamed suite errors, a missing report or zero runnable cases cannot
be green. A diagnostic pass cannot rescue a failed ordinary run.

The scope is the framework's unit-test command. The report lists omitted
steps such as lint, build, type-checks, standalone Node packaging probes or
a separate property-testing program. Full package automation remains an
explicit `--project` decision. The sample never runs package lifecycle
scripts as a fallback.

## Reproduce on a disposable Linux x86-64 machine

Use Node 24.22.2, npm, Bun 1.5.0, Git with `clone --revision`, Python 3.11+
and Bubblewrap 0.11 or later with user namespaces, not installed setuid. It
provides the overlay for `node_modules`. Reserve about 45 GiB. Work from a
trusted Bloodtest checkout with its build dependencies. Use a fresh,
unprivileged environment without logins or credentials. Set `BWRAP` to a
working Bubblewrap executable. The example uses Ubuntu packages for the
Rust fixture. Run setup with public package and archive access. The actual
builds and test invocations for the 50 packages run in isolated network
namespaces with fresh home directories and only a loopback interface.

```sh
make -j2 bloodtest bloodjs
export BLOOD_BIN_DIR=$PWD BUN_EXE=$(command -v bun)
export BWRAP=$(command -v bwrap)
export Q=$(mktemp -d)
cd benchmarks/frameworks/projects
sha256sum -c cohort.sha256
python3 bootstrap.py
python3 setup.py --jobs 3
mkdir -p "$Q/tools/rust"
(
    cd "$Q/tools/rust"
    apt-get download cargo rustc libgit2-1.9 libstd-rust-1.93 libstd-rust-1.93-dev cargo-1.93 rustc-1.93
    for package in *.deb; do dpkg-deb -x "$package" .; done
)
python3 bootstrap.py --rust
python3 bootstrap.py --check --rust
python3 prerequisites.py --jobs 2
export PROFILE=release PREPARED=1
python3 controls.py release
python3 measure_projects.py release --jobs 1 --timeout 540
python3 -m unittest -v test_measurement
python3 report.py release --controls release --output "$Q/report"
```

A stage name stores its binary identities and setup profile. Keep the
output directory for every attempt. After a timeout check that the process
has exited before using a new name. A completed lane is read from disk.
A partial lane with only a start marker is never started again automatically.
A project whose installation failed stays in the report as blocked. `setup.py`
exits with 1 if it could not finish an attempt. `--retry` repeats failed ones.
The scripts use the package's lockfile when available. They record resolution
without a lockfile, tool versions, build prerequisites, public revision,
checksums, engine labels and the exact invocations.

The release profile uses project-declared Node and Bun versions where
available. It supplies the public Git index and HEAD for lint-staged and
a pre-fetched Rust dependency cache for bincode-ts. It also checks
ts-luxon under its CI locale and Node 24.14.0. No repository gets replacement tests,
an edited configuration or a pre-created passing snapshot.

Use `replay.py` for an explicitly labelled comparison with the same
original results. It checks the preparation profile and uses a separate
directory and binary hashes. It never unions the successes from several
runs. A report of a `--native-only` replay checks the new build against its
controls and names the build of the inherited lanes separately. The `controls.py` price example tests a real arithmetic error in
a separate synthetic input module with identical tests in all three
phases. It verifies the exact failure, an unaffected test, one skip and the
exit sequence 0, 1, 0 across both direct CLIs, automatic selection and
the original runners. The [framework API matrix](../matrix/README.md)
checks the wider set of APIs independently.
