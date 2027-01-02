# Roadmap

The long-term goal is to make Bloodtest the fastest JavaScript and TypeScript test runner across representative projects. A win requires correct results on the same work. Project-runner timings, language execution and type checking are three separate measurements.

The first user journey is simple. Install Bloodtest in an existing project, run `npx bloodtest`, edit a source file and see the same failures and repairs as with the project's own runner. Users should be able to tell which engine ran each file and why. Commands below are proposals unless listed in the [CLI guide](README.md#which-engine-runs-my-tests).

## P0 · Establish a trustworthy baseline (Complete)

The [compatibility matrix](benchmarks/matrix/RESULTS.md) covers 23 pinned
projects with direct `--test-ids` identity verification across all eight native
JavaScriptCore adapters (`vitest`, `jest`, `bun`, `node`, `mocha`, `ava`,
`deno` and `rstest`). Out of 23 pinned projects, **18 match every recorded
selection natively** (including upstream configs for Hono, Express, Zustand,
React-Redux and DOM Testing Library), **4 are partial** (Zod matches both
direct JSC and upstream Vitest `isolate: false` with 296/296 IDs while `ts-jest`
and standalone BloodJS remain blocked; Yup, Valibot and Immer match nearly
every file with remaining V8-vs.-JSC date, error-message or snapshot-text
differences), and **1 (`p-map`)** passes 416 of 423 tests (7 V8 `at async`
stack-trace regex tests). The [benchmark captures](benchmarks/public/real/RESULTS.md),
separate [failure controls](benchmarks/public/real/controls.jsonl) and
[identity check](benchmarks/matrix/verify_ids.py) verify JavaScript Algorithms
(259 IDs) and Zod (296 IDs).

### 1. Bring the existing benchmark suite up to date

- [x] Review and port the pinned JavaScript Algorithms selection (32 files, 259 tests) and Zod selection (42 files, 296 tests). Reuse the source verifier, license notices, test inventories and report generator. Keep historical results separate.
- [x] Separate the upstream fixture pins from the Bloodtest revision under test. Build a clean main revision with the [current prerequisites](README.md#run-the-examples). Record the commit, binary hashes, platform, tool versions, flags, isolation and cache state. Reject a mismatched build or changed fixture.
- [x] Start with JavaScript Algorithms and its own Jest runner. Compare the exact multiset of file, suite, title and occurrence, each outcome, skips, collection errors and process exit. Deliberately omit one result in a harness self-test and verify the comparison fails even if the total is preserved by a duplicate.
- [x] In a disposable copy, change an implementation to trigger a known failure, verify the failing IDs against the reference, restore the source and verify recovery. Keep tests and expectations unchanged. Repeat in watch mode with a real edit. Check the original file hashes after repair.
- [x] Repeat for Zod. Check configured Jest and Vitest runs separately from direct TypeScript execution. Record differences in ts-jest diagnostics, shared globals and module loading. Keep a rejected configuration visible in the report.

**Done when** a second clean checkout can reproduce both reports with one documented command after preparation. Every mode has an explicit result. Missing IDs, unsupported setup and partial runs cannot qualify for a speed comparison.

### 2. Grow the matrix from 2 to 5 to 20 projects

- [x] Add three distinct workloads first. Try a small utility such as clsx, an async library such as Hono and a component suite using jsdom. Check licensing, pinned installs and runtime requirements before selection.
- [x] Expand in batches of five. Include module mocks, monorepo aliases, setup files, dynamic imports, timers, filesystem reads and framework-specific discovery. Prefer projects that exercise behavior missing from the matrix. Keep [catalog](benchmarks/catalog/README.md) controls for Bun, Vitest, Jest, Node, Deno, Rstest, Mocha and AVA.
- [x] Generate a public compatibility table from machine-readable results. Show project revision, selected scope, reference runner, actual engine, isolation, outcomes and first blocker. Distinguish full projects from file selections, delegated runs from native runs and unsupported cases from regressions.
- [x] Fix false passes first. Then rank blockers by the number of projects they unlock. Reduce each failure to a self-contained regression test, fix it once and rerun every affected project.

**Done when** 20 pinned projects have reproducible reference results and a Bloodtest verdict. Report how many match natively out of all 20. A missing test, unexpected skip, swallowed hook error or incorrect success exit blocks a parity claim.

## P1 · Make the edit loop fast and predictable

### 3. Share one test selection engine

- [x] Reuse the watch dependency graph for `--related <path>` first. Add `--why` to show the import chain and reasons for broad reruns. Include outstanding failures in watch mode.
- [x] Build `--changed` on the same selector. Default to staged, unstaged and untracked changes against HEAD. Test deletions, renames, globs, shared setup, configuration and package changes. If dependencies are uncertain, broaden the run and say why.
- [x] Add `--last-failed` scoped to the project and configuration (file-level selection; handles renamed/deleted files and stale state explicitly). Add `--fail-fast` and mark interrupted runs incomplete. Never reuse a cached pass.
- [x] Replay edits against a fresh full run as the oracle. Verify the same failures and repairs, including a change that affects two files and leaves a third untouched. Test a new process as well as a running watcher.

### 4. Measure before optimizing

- [ ] Measure cold startup, warm startup and save-to-result latency separately. Break down discovery, invalidation, transformation, VM setup, execution and reporting. Record files rerun and peak memory.
- [ ] Start with the largest measured cost. Compare each patch to its parent on the same machine with interleaved runs. Preserve default file isolation. Report `--hot` and shared-global modes separately.
- [ ] Target p95 below 20 ms for a single leaf edit in an already running isolated watcher on a named fixture and machine. Publish shared-dependency edits separately. Check repeated edits for memory growth and stale failures.
- [ ] Prototype a persistent process for CLI clients only if repeated startup dominates. Compare it with the existing `--stdin` path. Consider function-level invalidation only if file selection remains a measured bottleneck and full-run comparisons stay correct.

### 5. Explain results to developers and coding agents

- [ ] Define a versioned JSON result shared by the CLI and integrations. Include stable IDs, actual engine, selection reasons, source locations, errors, skipped work and completion status. Keep stdout parseable and test existing consumers.
- [x] Build `bloodtest doctor` from the existing configuration and engine selection logic. Show supported options, incompatible setup and unknowns. Separate predictions from observed results. Never retry a failed assertion on another engine.
- [ ] Test an agent workflow end to end. Edit a dependency, run `--changed --json`, locate the failure, fix it, rerun `--last-failed --json` and confirm with a full run. Verify malformed configuration and interrupted runs cannot look green.

### 6. Advance BloodJS independently

- [ ] Track per-case results with the [offline Test262 sample](tests/test262/README.md). Run explicit BloodJS and JavaScriptCore lanes against the same project selections. Record loader errors, language failures and skips separately. Require exact IDs before comparing speed.
- [ ] Prioritize npm dependencies blocked by common language or loader gaps. Profile dispatch, allocations and calls on passing workloads. Extend the register tier or BloodPack only where measured gains justify maintaining another execution path.
- [ ] Verify the complete selected suite, failure and repair under `--blood` before counting an independent engine pass. Default isolated runs can also use JavaScriptCore.

## P2 · Improve daily use

- [ ] Start with readable assertion diffs, source-mapped TypeScript stacks and interactive watch controls. Verify terminal output, non-interactive logs and JSON on the same failures.
- [x] Add explicit updates for inline and file snapshots.
- [ ] Add coverage with LCOV and HTML output. Compare changes and covered lines against reference fixtures. Keep coverage overhead out of ordinary timings.
- [x] Reuse JSON reports for GitHub annotations and VS Code / Cursor test discovery and reruns.
- [ ] Give `--project` runs structured `failures`. Publish the editor extension. Detect flaky outcomes through explicit repeated runs while preserving the original failure.

## P3 · Connect Bloodwright

- [ ] Share result fields, configuration conventions and reporting with Bloodwright. Keep browser execution independently selectable. Verify a mixed unit and browser run reports each engine and fails if either suite fails.

## How to keep the work small

| When | Run |
| --- | --- |
| During a fix | One minimal regression and the affected reference fixture. Reuse verified downloads and compiled inputs. |
| Before merging | Run `make test`, `blood lint` and the affected parity checks. Keep default tests self-contained. Run upstream code separately in an isolated environment without credentials. |
| Scheduled or before release | Run the full pinned matrix on macOS ARM64 and Linux x86-64. Publish platform-specific results and compare with the previous baseline. |
| For a performance claim | Run at least 20 interleaved observations per comparable mode, one capture at a time. Retain raw samples, median, p95, maximum and memory. Report slower results too. |

Start with one change for the harness and one for the first verified regression. Once the result format is stable, fixture additions, graph selection and BloodJS fixes can proceed independently. Keep one owner for shared CLI and report changes. Batch fixture preparation, serialize timing runs and avoid running the full performance matrix on every patch.

## Separate work

**Type checking** uses the project's `tsc` or `vue-tsc` for supported Vitest `test.typecheck` configurations. Ordinary TypeScript transformation performs no type checking. A separate checker comparison would require the same sources, tsconfig, library definitions and detected errors.
