# BloodJS language checks

Build the standalone interpreter with `make bloodjs`. Use Python 3.9+ and the
Node release in `.node-version`. The checked-in sample runs offline.

```sh
mkdir -p build
python3 -m unittest discover -s tests -p test_test262.py
python3 tests/test262/run.py --report build/test262.json
python3 tests/test262/run.py --strict --report build/test262-strict.json
```

Use `--bloodjs PATH` to check another build. Each variant runs in its own BloodJS
process and its own Node process with a fresh VM context. Each subprocess has
a five-second timeout. Only run trusted fixtures. There is no project runner,
JavaScriptCore fallback or framework transform.

The default gate compares **individual IDs** with `baseline.json`. It fails
on missing or added IDs, changed corpus/probes, errors or any status change
except improvement to pass. Strict mode also fails on known failures.
To review an intentional update, use `--write-baseline build/proposed.json`
alongside `--report`, inspect the diff and replace the baseline explicitly.
Generation bypasses comparison and refuses to write on infrastructure errors.

## Reading the report

The JSON has per-ID outcomes and reasons, engine versions, totals by group,
area and Test262 feature, and a regression list. Feature tags can overlap.
The sample covers 319 files in 73 areas. Default scripts run in sloppy and
strict variants. The strict variant prepends a directive. BloodJS can differ
from ECMAScript Script semantics, including how it treats strict mode.

| Group with Node 24.22.2 | Pass | Fail | Unsupported | Skip |
| --- | ---: | ---: | ---: | ---: |
| Test262 positive | 528 | 0 | 0 | 13 |
| Parse negative | 66 | 0 | 0 | 0 |
| Runtime negative | 6 | 0 | 0 | 0 |
| Differential | 159 | 0 | 0 | 0 |

The sample cannot estimate suite-wide conformance. The 759 passes include
600 Test262 variants from the pinned sample and 159 differential checks.
The generated matrix covers 16 operators
and nine operand pairs each. Another 15 scripts exercise closures, control
flow, receivers, strings, arrays, collections and other semantics. Node
supplies typed result strings, including distinct NaN and signed zero
representations for scalar numbers.

- **Pass** requires the reference outcome and successful completion with
  the expected output, or an exact negative phase and error class.
- **Fail** includes wrong output, assertion failures, unexpected diagnostics,
  accepted invalid syntax and wrong or missing exceptions.
- **Unsupported** covers explicit BloodJS limitations and untyped parse
  rejections. Parse negatives use `--check-script` without linking or
  executing the file. Only a named SyntaxError counts as a rejection of
  invalid syntax. Unknown grammar stays unsupported.
  Runtime negatives must first pass `--check`, then produce the
  expected named error in the CLI diagnostic. The CLI exposes text rather than
  structured exception identity.
- **Skip** covers ten proper-tail-call tests requiring `tcoHelper.js` and
  three specific reference disagreements. Node throws a Test262Error on the
  sloppy `compound-assignment/S11.13.2_A5.10_T1.js` with-binding test. Both
  variants of `optional-chaining/member-expression-async-identifier.js`
  read a property on a rejected promise. Node reports successful completion
  followed by an unhandled rejection. These results are checked on each run
  and excluded from the pass count.
- **Error** covers unexpected reference disagreements, process crashes,
  malformed oracle JSON and timeouts. These always break the gate.

Node compiles and evaluates scripts separately in a fresh VM context. Both
engines use the original `sta.js`, `assert.js` and the selected upstream
helpers. BloodJS runs each positive test body unchanged. Synchronous cases
must reach a completion marker. Asynchronous cases must call `$DONE` once,
with no error. The controls exercise missing and duplicate completion,
late assertion failures, rejected promises, signed zero, NaN and mismatched
exception types. Negative bodies run without helper declarations.

## Reproduce the sample

The [official Test262 revision](https://github.com/tc39/test262/tree/3bdf15a6e251c469fea90cc613486b84272785a7)
and archive SHA-256 are pinned in `select_cases.py`. The generator alone
requires PyYAML (tested with 6.0.5). Original copyright headers and upstream
license are included. Run from the repository root.

```sh
mkdir -p build
curl -fLsS https://codeload.github.com/tc39/test262/tar.gz/3bdf15a6e251c469fea90cc613486b84272785a7 -o build/test262.tgz
python3 tests/test262/select_cases.py build/test262.tgz
git diff -- tests/test262/corpus.json tests/test262/LICENSE
```

Within each listed directory, order non-fixture JS files of at most 2048
bytes by SHA-256 of their upstream paths. Take up to three positives, one
parse negative, one runtime negative and one excluded case per directory.
Selection uses source metadata and harness requirements, independent of
BloodJS results. JSON storage avoids accidental execution during discovery.

## Survey the larger archive

For engine development, use the same pinned tarball and PyYAML as above.
The optional survey reads it directly. It runs the JavaScript files under
`language`, `built-ins`, `annexB` and `intl402` except fixtures, without the
sample's file size or per-directory quotas. Use a disposable environment.
Keep a copy of the old executable before rebuilding.

```sh
python3 tests/test262/survey.py build/test262.tgz --bloodjs build/before --report build/before.json
python3 tests/test262/survey.py build/test262.tgz --compare build/before.json --report build/after.json
```

Use the same optional `--area built-ins` filter on both runs to narrow the
comparison. The default is two workers. Exit 1 is expected while cases
remain open. Check that the report was written and that both binaries and
the revision are the ones intended. The survey never changes the offline
baseline. Its counts are diagnostic, not an ECMAScript conformance score.

Each result is keyed by path and mode from the offline runner. Unsupported
flags (including module and raw), host requirements and unsupported phases
are reported as skips. A skipped file may have both mode labels. A pass
requires the expected completion or negative diagnostic. The CLI reports exceptions as text. The initial scan
uses Test262 expectations alone. With `--compare`, the report also lists
lost passes and checks each newly passing case with the Node oracle and a
second BloodJS run. Only `verification.pass` counts those confirmations.
Node can disagree with the pinned suite or lack features. Check the per-ID
verification reasons for those cases.

The script survey copies sibling `_FIXTURE.js` and `_FIXTURE.json` files from the
verified archive into a fresh directory per variant for scripts containing
imports. Tests that include `detachArrayBuffer.js` use the original helper
with a host hook backed by the captured `ArrayBuffer.prototype.transfer`.
The same hook runs in the Node control. Direct host API tests retain the
existing skip policy. The Node oracle uses VM modules for sibling JavaScript fixtures in the
same context. Other specifiers do not use Node's system loader.

### Additional script profiles

The optional `--script-hosts` survey enables the BloodJS script host.
`$262.evalScript` evaluates scripts in a shared global environment, including
lexical bindings. The callable Annex B `$262.IsHTMLDDA` object models the
special Boolean, equality and `typeof` behavior of an empty HTML collection.
The private `bloodjs --test262-script FILE` entry point installs these hooks
only for the diagnostic process. Ordinary scripts receive no `$262` global.
The profile also runs cases that require a blocking or nonblocking agent.
The nonblocking variant rejects synchronous waits even on an immediate
mismatch or a zero timeout. The Node reference uses a VM context for
script evaluation. It reports IsHTMLDDA, the nonblocking profile and
the concurrent agent API as unavailable.

`$262.createRealm()` creates another global environment with separate
intrinsics on the same interpreter heap. Its `evalScript` keeps lexical
bindings across calls. `$262.detachArrayBuffer` detaches the backing
store. The Node reference creates independent contexts for these cases.

`$262.agent` runs up to eight workers in scoped Blood tasks. Each worker
owns an interpreter. Only messages, reports and fixed-length shared
buffer storage cross task boundaries. Shared waiters use registration
order. A group accepts up to 256 broadcasts, 4,096 reports and 4,096 wait
registrations, with a 2 MiB aggregate payload budget. The external
five-second survey timeout still applies. Unknown hooks stay visible
as skips. The additional methods from `atomicsHelper.js` require the
original upstream helper.

For negative runtime cases this profile uses a separate harness script.
An exception from parsing the test, setting up the harness, or draining
later jobs cannot satisfy a runtime expectation. BloodJS checks the
native error class or the prototype of the harness's Test262Error
constructor. Messages and printed text cannot supply an error class.
Synchronous tests also receive the print function used by the harness.

This profile also runs each unadorned `raw` script once, with a `#raw` ID
and no added harness, directive or completion statement. It checks the exit
and output or the specified negative outcome. Module files are still covered
by the separate module survey. Only compare reports using the same
`--script-hosts` and `--experimental` settings.

Use `--large` for a separate survey of trusted sources with the larger
bounded script budget. It applies to every execution, including verification
runs. Parse-only checks and the five-second per-process timeout are
unchanged. Reports record the selected settings. Keep the results separate
from the default survey.

```sh
python3 tests/test262/survey.py build/test262.tgz --script-hosts --report build/hosts.json
python3 tests/test262/survey.py build/test262.tgz --script-hosts --large --report build/large.json
```

The independent `--experimental` switch enables opt-in interpreter
semantics in both surveys. It preserves the same archive, variant
selection and checks. It does not activate script hosts or raise limits.
Use distinct paths for the three reports.

```sh
python3 tests/test262/survey.py build/test262.tgz --large --script-hosts --experimental --report build/experimental.json
python3 tests/test262/modules.py build/test262.tgz --experimental --report build/experimental-modules.json
```

## Survey modules

The separate executable `modules.py` selects the 832 non-fixture files
flagged `module` in the same four areas of the pinned archive. It verifies
the same SHA-256 and copies regular test files byte for byte into a fresh
tree, including fixtures, assets and dependencies outside an area filter.
Use PyYAML and a disposable machine without credentials. A fresh process
per entry isolates VM state. The working directory is the shared extracted
source tree so dynamic imports can resolve original dependencies. This is
not a sandbox. Each process has a five-second timeout.

From the repository root, run the offline controls and the first measurement.

```sh
make bloodjs
python3 -m unittest discover -s tests -p test_test262_modules.py -v
python3 tests/test262/modules.py build/test262.tgz --report build/modules-before.json
```

After an engine change, rebuild and compare against that report.

```sh
make bloodjs
python3 tests/test262/modules.py build/test262.tgz --compare build/modules-before.json --report build/modules-after.json
```

Both binaries must implement `--test262-module`. Use `--bloodjs PATH` for
a saved build, `--jobs N` to change the two-worker default and the same
optional `--area language` filter on both runs. Exit 1 means some results
remain open. Check the report for the binary hashes, counts, new passes,
lost passes and per-path outcomes. A comparison requires matching archive,
areas and module IDs and never reruns an entry. The original survey keeps
its strict and sloppy skip IDs. Each module here has one ID, its upstream
path. Do not add these counts to the script survey or treat previously
skipped variants as failed tests.

BloodJS parses each entry as a strict module. Parse negatives stop before
linking. Resolution negatives link without running any body. Only a
parser-tagged early error, invalid JSON syntax during resolution or a
proven missing or ambiguous static export can satisfy the corresponding
SyntaxError expectation. Other loader
rejections remain unclassified. Runtime negatives require an actual thrown
built-in error of the expected class. A harness failure, thrown string,
detached job failure or log line cannot supply that class. Async positives
require exactly one successful `$DONE` through the upstream completion
handler and a clean job drain. There is no oracle or fallback runtime.

The harness loads separately before dependency bodies and publishes its
top-level bindings to the shared global object. This approximates global
scripts by copying bindings after setup. It does not reproduce every global
declaration descriptor or later rebinding. The host provides `$262.global`
and `$262.evalScript` through BloodJS's main script context. It also exposes
realm creation and buffer detachment. The module runner does not start
a concurrent agent group. Exact relative static imports
use the original file tree. Dynamic imports can reuse linked namespaces
or lazily load local modules. Import attributes select JSON, text or
immutable byte data. The loader rejects unknown attributes after parsing
the complete clause. Deferred evaluation and asynchronous cycles have partial support. These results
measure the interpreter against Test262 expectations without establishing
full conformance.
