# Implementation decisions

## Use JavaScriptCore for native execution

Blood owns scheduling, file selection and invalidation. JavaScriptCore remains the default native runtime. [BloodJS](BLOODJS.md) is opt-in because it supports a smaller language subset. It interprets a syntax tree directly. BloodPack can also lower numeric functions and assertions to standalone Blood programs. That separate build step belongs in the cost of the first run.

The macOS binary is signed with the `com.apple.security.cs.allow-jit` entitlement. Without it JavaScriptCore silently falls back to its interpreter. JavaScriptCore polls for termination because its default signal-based check never stopped compiled endless loops inside this process.

On macOS, explicit one-shot `--native` runs can prepare their first clean VM during process initialization. This work never opens project files. Short `--native` and `--hybrid` processes keep the baseline and DFG JIT tiers and skip the expensive final FTL tier by default. Set `JSC_useFTLJIT=1` to try the final tier on large CPU-bound suites. Watch and stdin sessions retain their system defaults.

## Select the runner before execution

Framework features can require the project's own loader, environment or mocking semantics. Automatic selection happens before execution. An assertion failure never triggers another runner. Reports identify the engine and benchmarks require the requested engine explicitly.

## Preserve isolation by default

A separate JavaScript environment per file avoids leaking globals across files. The default rerun uses a fresh environment. The optional hot mode reuses it and must be measured separately. Both modes rebuild the module exports and run the test bodies again.

Blood reserves one clean VM for the first selected file in a watch or stdin batch. The C host borrows the file's compiled sources only during execution. Before the worker tears down the old VM and creates a new one, it returns the report and drops every reference to the borrowed module table. This bounds idle memory to one prepared VM even for large suites. The first file can change between batches. Back-to-back requests wait for preparation to complete.

## Use isolated, synthetic benchmark fixtures

Performance numbers need a reproducible workload and a known wrong result. The public fixtures are generated from source, independent of any private project. Registration counts, failure checks and repair checks protect against measuring a runner that simply did less work.
