# Working on Bloodtest

Read README.md, then main.blood for the CLI and dependency graph. compiler/ contains the Go bridge to esbuild and the project runner adapters. native/ connects JavaScriptCore and kqueue to Blood. The JavaScript test API is in native/runtime.js. tests/integration.py exercises the compiled CLI.

Build with `make` on macOS ARM64. Run `make test` and `blood lint`. On other platforms, run `cd compiler && go test ./... && go vet ./...` for the portable part. The native engine needs Apple's JavaScriptCore. Do not claim a native pass based on a project runner.

Keep tests self-contained. Never commit user projects, captured output containing local paths, credentials, or build products. Keep assertions intact, confirm failures propagate, and document the engine and isolation mode for any timing claim.
