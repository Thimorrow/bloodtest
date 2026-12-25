# Implementation decisions

## Use JavaScriptCore for native execution

Blood owns scheduling, file selection and invalidation. The system JavaScriptCore framework runs the JavaScript. This keeps the current project focused on test behavior and performance. An independent engine is a [long-term goal](ROADMAP.md).

The macOS binary is signed with the `com.apple.security.cs.allow-jit` entitlement. Without it JavaScriptCore silently falls back to its interpreter. JavaScriptCore polls for termination because its default signal-based check never stopped compiled endless loops inside this process.

## Select the runner before execution

Framework features can require the project's own loader, environment or mocking semantics. Automatic selection happens before execution. An assertion failure never triggers another runner. Reports identify the engine and benchmarks require the requested engine explicitly.

## Preserve isolation by default

A separate JavaScript environment per file avoids leaking globals across files. The default rerun uses a fresh environment. The optional hot mode reuses it and must be measured separately. Both modes rebuild the module exports and run the test bodies again.

## Use isolated, synthetic benchmark fixtures

Performance numbers need a reproducible workload and a known wrong result. The public fixtures are generated from source, independent of any private project. Registration counts, failure checks and repair checks protect against measuring a runner that simply did less work.
