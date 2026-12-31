# BloodJS framework coverage

This directory measures the public test APIs in the eight pinned releases from
[upstream.json](../upstream.json). It also catalogs test options, configuration,
CLI switches, browser APIs, type checks, extension points and selected workflows.
Only the **Test-API** rows contribute to the headline rate. The report labels
and offline viewer are in German.

## Run on a disposable Linux x86-64 machine

Use the full Bloodtest checkout with its framework comparison patch, Blood,
Go, make, JavaScriptCoreGTK 4.1, Linux x86-64, Python 3.11 or later and Node
24.22.2. The reference applications, TypeScript and jsdom run separately from
the native commands. No browser process is needed for the provider exclusion
case. The setup downloads public npm packages and the eight pinned source archives.

```sh
export D=$(mktemp -d)
benchmarks/frameworks/matrix/run.sh
```

The optional PATCH_SHA256 environment variable labels an independently verified
patch. When measuring an uncommitted build, save the corresponding source tree
ID in $D/tree after setup and before scoring, or use the build hashes recorded by
the comparator. The data directory must be empty at setup. Never reuse results
across builds. The instrumented version is identified by the two SHA-256 values
in originals/versions.json and controls/versions.json. The script never invokes
a project runner from either BloodJS command. The only runs using other engines
are the original reference processes and separately labeled repository tests.

The full run writes these artifacts under $D/outputs.

| File | Contents |
| --- | --- |
| matrix.html | Standalone, searchable viewer. Each row opens the actual tests, commands and phase results. |
| matrix.json | All evidence links, statuses, counts, names, error excerpts, sources, scores and versions. |
| matrix.csv | One row per framework and canonical name. German Excel dialect with UTF-8 BOM. |
| durchlaeufe.csv | One row per example, phase and engine. |
| originaldateien.csv | Digest-pinned upstream results and source links. |
| ausgeschlossen.csv | Individual suppressed implementation or inherited names. |
| Pruefbericht.md, statistik.json, ueberblick.html | Narrative report, breakdowns and small summary chart. |
| belege.tar.gz | Test inputs, dependency mutations, snapshot fixtures, phase reports, public-source digests, lockfiles, diagnostic logs and internal SHA-256 manifest. |

Only the runner-specific inputs come from third parties. The evidence archive
omits the upstream source archives, their documentation, npm installations,
binaries and working directories. The eight public revisions can be re-fetched
with sources.py. Keep generated output outside this repository.

## Regression guard

`regression-cases.json` pins the test IDs and SHA-256 digests of 42 previously
missed defects and 14 additional cases whose correct and defective results
were reversed. Both are release failures. `verify.py` requires all 56 to
match the reference across all three executions on both BloodJS entry
points. It also checks the defective exit in every other probe with a
valid passing, failing and repaired reference. Inspect `negative-controls.json`
and `inverted-controls.json` for the individual evidence.

## Method

1. Collect runtime property names from actual test contexts. Use an isolated
   TypeScript program per framework for its public declarations. Cross-check
   the pinned docs and the main command and test-command help. Mocha uses its
   actual interfaces. Deno uses its own declarations. Node combines the
   installed declarations with the running version's objects and manual.
2. Normalize inventory by framework and property path. Count a public alias if
   it has an independent entry. Avoid multiplying branches for every spelling
   of it/test, rs/rstest, serial registrations, imported namespace aliases or
   every possible modifier chain. Header-only documentation for tooling is
   recorded separately. Private fields, native prototypes and selected internal
   implementation markers are excluded. This is a versioned surface list,
   not an enumeration of every overload, plugin, input or platform.
3. Run each generated probe in fresh process and file isolation. Its test bytes
   stay fixed. Only the imported dependency switches from good to broken to
   repaired. Only the reference working directory includes installed runners.
   Both native commands run with an empty PATH, cache disabled and an explicit
   check for the bloodjs engine. Rejected CLI combinations cannot earn credit.
   The upstream comparison in the parent directory separately checks original,
   unmodified test files and a broken and repaired cart implementation.
4. Match title paths, occurrence counts, case outcomes, relevant diagnostics
   and exits. Normalize pending, ignored and todo statuses to skipped. Mocha
   JSON flattens titles. Repeat occurrences with a shared title keep their
   order, independent cases may be reported in a different order. A Deno
   cleanup error or a Jest suite error can occur outside a named test. Error
   text and stack formatting are not compared byte for byte. The independent
   audit reads the raw phase reports, checks every source digest, and rejects
   missing files, unlinked cases or unearned passes.
5. Score a row once. All linked variants must match. A real failure hidden by
   an all-green run is distinguished from inverted results, a rejection,
   partial agreement, and an unavailable original. Valid but limited probes
   remain in the denominator without credit. Missing original behavior is
   shown separately. Browser, type and tooling inventories do not raise or
   lower the test API rate. The two native commands have independent columns.
   A parser probe using a null value only records explicit key or format
   rejection. CLI spelling is a hint, never a successful comparison.
6. Reconcile JSON, CSV and inline data with verify.py. The optional UI test
   exercises filters, per-framework selections, every section, detail panels,
   pagination and CSV creation through jsdom.

## Add a check

Add an isolated positive, defect and repair example to the relevant probe
generator or a multi-case example to scenarios.py and its helper modules.
Use real values with observable effects. Where the source only tests acceptance,
mark the probe limited. For grouped cases, include a control test and inject a
failure distinct from a missing API. Snapshot reference files must be generated
by the original runner before testing either native path.

For a focused development loop on the **same build**, use a new result name.
A complete run must be made from empty result directories for publication.

```sh
cd benchmarks/frameworks/matrix
export PYTHONPATH="$PWD:$PWD/.."
python3 check.py sample --api vitest rstest --only 'expect().true' --limit 1
python3 scenarios.py selection --group project-selection
```
