# JSON report

`--json` prints one JSON object on one line of stdout for each run. Watch and stdin runs print one line for each batch. [json-report.schema.json](json-report.schema.json) describes it as JSON Schema 2020-12.

```json
{"engine":"blood","passed":1,"failed":1,"skipped":0,"files":1,"errors":["/p/a.test.ts > math > adds: Error: ..."],"logs":[],"schema_version":1,"failures":[{"file":"/p/a.test.ts","titles":["math","adds"],"message":"Error: ...","location":{"file":"/p/a.test.ts","line":5,"column":20},"stack":[{"file":"/p/a.test.ts","line":5,"column":20}]}]}
```

## Stability

`schema_version` is 1. Within version 1, fields are only added. Removing a field or changing its meaning raises the version. Ignore fields that you do not know. The wording of `message`, `errors` and `logs` is for people and can change at any time.

## Fields

| Field | Meaning |
| --- | --- |
| `schema_version` | Always present with `--json`. |
| `engine` | `blood` (`--native`, or the default), `bloodjs`, `hybrid`, or the project runner. |
| `passed`, `failed`, `skipped` | Number of tests. `failed` also counts failures outside tests. |
| `files` | Number of test files that ran. |
| `unchanged_files`, `rebuilt`, `compiled`, `elapsed_us` | Work done. A plain `--blood` run leaves these out. |
| `errors`, `logs` | Lines for people. |
| `failures` | The structured form of `errors`, see below. Absent if nothing failed. |
| `tests` | Every test, only with `--test-ids`. |
| `bloodjs_files`, `jsc_files` | Which engine ran each file, if the run can use both (`--hybrid` or the default). |
| `selection_reasons` | Why each file was selected, only with `--why`. A reason has a `kind` and a `message`, and usually a `file`, `path` and import `chain`. Without a `file` it applies to all files. |
| `incomplete`, `not_run_files` | Set if `--fail-fast` left files out. `not_run_files` is their number. The other files say nothing about them. |
| `snapshots` | Snapshots `written`, `updated` and `removed`, if the run changed any. |
| `coverage` | `lines_found`, `lines_hit` and `files` with their `uncovered` lines, such as `"7"` or `"3-5"`, if coverage was requested. |

The exit code is nonzero if `failed` is not 0 or the run is `incomplete`. Invalid options exit with 2 and print no report.

### tests

Each entry has a `file`, `titles` from the outer suite to the test, a `status` of `passed`, `failed` or `skipped`, and a `project` if the Vitest project has a name. Runs that can use both engines add the `engine`, `bloodjs` or `jsc`.

`id` is unique in the report: `[project] file > title > title`. A repeated name gets ` #2`, ` #3` and so on in the order of registration. Use `titles` to split a name, since a title can contain ` > `.

### failures

There is one entry for each entry of `errors`, in the same order. A test with several errors has several entries.

- `file`, `project` and `engine` are the same as in `tests`. `file` is the setup file for a failed `test.globalSetup`, and empty if the failure belongs to the whole run.
- `titles` names the test. For a failed `beforeAll` or `afterAll` it names the suite. It is empty if no test is to blame, such as for a syntax error, a missing import or a global setup.
- `id` is the `id` in `tests`. It needs `--test-ids`. It is absent if the failure has no test, or if several tests share the name and it is not certain which one failed.
- `message` can span lines and does not contain the stack.
- `stack` lists the known frames, innermost first, each with `file`, `line` and if known `column` and `function`. It can be empty.
- `location` is the innermost frame outside `node_modules`, or the place of a syntax error. It is absent if the engine does not know the file for certain. BloodJS then leaves `line N:` in the message.

## Limits

With `--project`, the report only adds `schema_version`. There are no `failures`, and `tests` have no `id`. `--vitest-cases` has its own format.

## GitHub annotations

If `GITHUB_ACTIONS` is `true`, runs without `--json` also print an `::error` command for each failure, so that GitHub shows it next to the code. Paths are relative to `GITHUB_WORKSPACE`. The line is left out if it is unknown. After 50 annotations, a notice gives the number of the remaining ones. Set `BLOODTEST_ANNOTATIONS=0` to turn this off. `--project` leaves annotations to the project's runner.
