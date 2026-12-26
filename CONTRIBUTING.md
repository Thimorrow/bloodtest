# Contributing to Bloodtest

Start with a [small reproducible issue](https://github.com/Thimorrow/bloodtest/issues/new/choose) or an existing issue. Discuss changes to test semantics or engine selection before implementing a large feature. Follow the [code of conduct](CODE_OF_CONDUCT.md) and use [private reporting](SECURITY.md) for security issues.

## Test a change

Follow [the build instructions](README.md#run-the-examples) for macOS or Linux. To work on the Go bridge in isolation, run `cd compiler && go test -race ./... && go vet ./...`.

1. Add a case that fails before the fix. For a new matcher include a negative assertion. For watch mode include a breaking edit and a repair.
2. Run `make test`, `blood lint` and `./bloodtest --native examples`. Install Bun to exercise its optional adapter tests. Mention any unavailable checks in the pull request.
3. Keep changes scoped. Format Go with gofmt. Keep generated binaries and local recordings out of git.
4. Include the observed behavior, the engine and the tests you ran. Describe any compatibility or architecture change.

For performance work, compare identical inputs, expected failures, isolation and setup. Separate fresh processes from reruns. Report sample counts, versions and variability. The time taken by a project runner belongs to that runner.

To run the optional integration tests, install the [locked runner packages](benchmarks/catalog/EXTERNAL.md#set-up-once) outside the checkout. With `BLOODTEST_RUNNERS` exported, run `BLOODTEST_RSTEST_MODULES="$BLOODTEST_RUNNERS/node_modules" make test`. The default build has no dependency on those frameworks.

Only submit material you have the right to share. For imported fixtures or code, record the upstream revision, retain license notices and describe changes. Use synthetic data for reproductions.

By contributing, you agree to make your contribution available under the [MIT license](LICENSE).
