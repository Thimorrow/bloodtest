# Upstream compatibility

The [generated matrix](RESULTS.md) records 23 pinned projects refreshed on
macOS ARM64 with Node 24.22.2 and direct `--test-ids` verification across all
native adapters. Eighteen match every recorded selection (including upstream
configurations for Hono, Express, Zustand, React-Redux, DOM Testing Library,
`p-limit`, `p-throttle`, `p-props`, `p-min-delay`, JavaScript Algorithms,
`date-fns`, `dayjs`, `camelcase`, `string-width`, `media-typer`,
`range-parser`, `content-disposition` and `content-type`), four are partial
(Zod matches direct JSC and upstream Vitest `isolate: false` while `ts-jest`
and standalone BloodJS remain blocked; Yup, Valibot and Immer match nearly
every file with remaining JSC-vs.-V8 date, JSON/regex message or revoked-proxy
snapshot differences), and one (`p-map`) passes 416 of 423 tests with 7
V8-specific `at async` stack-trace regex assertions failing. A selection may
be a single test file. These figures describe the sampled files and
configurations, not the percentage of compatible JavaScript projects.

## Check pure BloodJS

After [preparing the pinned projects](../public/real/README.md), use the local build and the repository’s Node version.

```sh
python3.13 benchmarks/matrix/verify_ids.py --blood
python3.13 benchmarks/matrix/controls.py --blood
```

The first command compares every file, full title, occurrence, outcome and exit against the frozen Jest inventories. The second uses temporary copies, changes one implementation per project, checks the failing IDs against Jest, and restores the original code. BloodJS runs in a fresh process for each stage with default limits. The default controls without `--blood` still cover JavaScriptCore and its watcher. Both commands accept `--build-root PATH` for another prepared fixture directory.

See the separate [React and jsdom](bloodjs_dom/README.md) and [Svelte SSR](bloodjs_svelte/README.md) probes for rendering tests and explicit limits. These checks do not change the historical captures below.

## Second compatibility pass

The [follow-up capture](followup/RESULTS.md) covers five groups on macOS
ARM64. It is separate from the original 23-project inventory. No timings
were taken for these changes. Counts include matching skips and cover
complete files. The two Yup modes overlap.

| Selection | First candidate | Second candidate |
| --- | ---: | ---: |
| Hono, derived Vitest config | 2,068 | 2,238 |
| Immer, upstream config | 484 | 575 |
| Zustand, derived Node config | 94 | 112 |
| Yup, async | 278 | 344 |
| Yup, sync | 281 | 347 |

Hono now agrees on 22 files with 82 skips. Its three remaining blocked files
cover 362 cases. The trie mutation still produced 172 matching failures.
Immer's large base suite now executes but still has failing assertions.
Zustand's jsdom setup still needs `require.resolve`. Yup now runs its own
project definitions instead of the earlier setup-file substitution. The
remaining title mismatches and date parsing failure count against parity.
The DOM Testing Library selection uses its original tr46 dependency. Its
snapshot serializer still blocks the original setup. The p-map suite gets
past `node:vm` but hits the five-second timer limit.

Run `python3.13 benchmarks/matrix/verify_ids.py` after preparing the two
[upstream selections](../public/real/README.md). The second candidate matched
259 JavaScript Algorithms and 296 Zod titles, including repeated occurrences
and outcomes. Zod uses direct JSC. Both failure and repair controls also
matched the reference. The earlier timed captures remain unchanged.

## First compatibility pass

[Hono and Express before](backend/results.json) and [after](backend/candidate.json)
use the same harness on macOS ARM64. The candidate adds Vitest context skips,
parent suite metadata and the instanceOf matcher. The Hono harness uses a
derived Vitest configuration on both sides, with the original source and tests.

| Hono selection | Baseline | Candidate |
| --- | ---: | ---: |
| Files with matching results | 11 | 18 |
| Passed tests in those files | 462 | 1,986 |
| Skips in those files | 0 | 82 |
| Cases in blocked files | 2,033 | 427 |
| Cases in files with a mismatch | 105 | 105 |

The candidate reproduced 172 failing IDs after changing trie node ordering.
Both runners returned to green on repair. Express stayed at 20 matching and
106 blocked cases. The candidate was also checked against the Graph and Zod
[failure controls](../public/real/controls.jsonl). Other rows and all
[timings](../public/real/RESULTS.md) describe the baseline.

## Reading the evidence

- **Match** covers the row's setup. Direct JSC, derived configurations and
  adapted dependencies are separate from running the original configuration.
  In particular, both DOM projects remain blocked with upstream setup.
- **Blocked** records an unsupported prerequisite or configuration.
  **Mismatch** includes differences in titles, collection or outcomes.
  A file with one difference can put every test in that file in this group.
- Counts overlap across modes. In particular, Yup sync and async are one
  project. Do not sum table rows. Configured and direct runs can cover the
  same files. Inspect the linked JSON for the exact selection.
- Native JSON now supports `--test-ids` across all eight native JavaScriptCore
  adapters (`vitest`, `jest`, `bun`, `node`, `mocha`, `ava`, `deno` and
  `rstest`). The matrix harnesses use `--test-ids` directly to verify exact
  per-file case IDs, skips and outcomes alongside mutation and repair controls.
  The historical [timed captures](../public/real/RESULTS.md) remain separate
  from these compatibility checks.
- The upstream and utils captures ran on macOS ARM64. The other project
  groups ran on Linux x86-64. Backend results were reproduced on both.
  Sources are pinned by archive hash. Dependency resolution varies by group,
  including frozen locks and explicit package versions without a complete
  transitive lock. Check the group's run.py before comparing new captures.

## Reproduce

From the repository root, render the checked-in evidence offline with Python 3.13.

```sh
python3.13 benchmarks/matrix/report.py --expect-projects 23 > benchmarks/matrix/RESULTS.md
python3.13 benchmarks/matrix/test_report.py
python3.13 benchmarks/matrix/upstream/rows.py
```

For a new comparison, build Bloodtest first with the [repository prerequisites](../../README.md#run-the-examples).
Use a disposable checkout without credentials. Runs download dependencies
and execute upstream code. Select the affected groups and a new output directory.
The command copies the executable once and records its hash, Node version,
platform and individual group exits. Each run keeps its own JSON and Markdown.

```sh
python3.13 benchmarks/matrix/capture.py build/check backend state
python3.13 benchmarks/matrix/capture.py build/all async backend dates dom parsing schema state strings utils
```

Use `--binary /path/to/bloodtest` for another build. Exit 0 requires all
selected rows to match. Exit 1 can indicate a completed report with gaps.
A missing RESULTS.md means the capture was incomplete. Individual run.py
scripts write to their own group by default, including checked-in results.
Use capture.py to preserve those files.

The [benchmark guide](../public/real/README.md) describes the separate
preparation for JavaScript Algorithms and Zod. After that run, use
`python3.13 benchmarks/matrix/upstream/rows.py build/real` to regenerate
those rows and `build/real/env/bin/python benchmarks/matrix/test_controls.py`
to check that the verifier rejects duplicated or misattributed cases.
