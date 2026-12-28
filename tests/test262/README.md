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
| Test262 positive | 382 | 2 | 40 | 117 |
| Parse negative | 60 | 0 | 6 | 0 |
| Runtime negative | 6 | 0 | 0 | 0 |
| Differential | 159 | 0 | 0 | 0 |

The sample cannot estimate suite-wide conformance. Dynamic evaluation of
strings accounts for 32 of the 46 unsupported results. The 2 remaining failures
are the sloppy and strict variants of `typeof/get-value.js`, which call
`Object.defineProperties(this, ...)` at script top level: BloodJS now throws a
spec-compliant `TypeError` for non-object targets (previously classified as
unsupported), while top-level `this` remains `undefined` as in module code.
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
  rejections. `--check` also links, so a nonzero status alone cannot establish
  SyntaxError. BloodJS names that class only for definite early errors in
  module code, never for syntax its parser may simply lack. Parse negatives
  never execute. Runtime negatives must first pass `--check`, then produce the
  expected named error in the CLI diagnostic. The CLI exposes text rather than
  structured exception identity.
- **Skip** covers unsupported harness requirements, including extra includes,
  async flags and mixed assertion APIs. Node 24 and 26 throw Test262Error on
  the sloppy `compound-assignment/S11.13.2_A5.10_T1.js` with-binding test.
  Only that precise disagreement is quarantined and rechecked each run.
- **Error** covers unexpected reference disagreements, process crashes,
  malformed oracle JSON and timeouts. These always break the gate.

Node compiles and evaluates scripts separately with upstream `sta.js` and
`assert.js`. BloodJS cannot load the upstream assertion library. Positive
scripts keep the complete original body between a small adapter and a
completion marker. The adapter supports callable assert or SameValue methods
via Object.is. Controls check false assertions, NaN, signed zero and missing
output. Negative bodies run without adapter declarations.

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
