# Roadmap

The long-term goal is to make Bloodtest the fastest JavaScript and TypeScript test runner across representative projects. A win requires correct results on the same work. Project-runner timings, language execution and type checking are three separate measurements.

## Now

1. **Trust the result.** Expand the differential tests for assertions, hooks, file selection, package resolution and watch recovery. Verify a passing baseline, a specific failure and a clean repair. A runner that drops an unsupported test or changes the engine silently fails this check.
2. **Reduce latency with JavaScriptCore.** Measure new processes and edits separately. Track memory, high-percentile latency and work done per edit. Compare like-for-like isolation. Keep hot globals opt-in.
3. **Make comparisons reproducible.** Reuse the same fixtures for Bun Test, Vitest, Jest, Node Test, Deno Test, Rstest, Mocha and AVA. Record exact versions, commands, sample counts, median and p95. Include workloads where a competing runner wins. Expand beyond the arithmetic and catalog fixtures before making general performance claims.
4. **Cover real project setups.** Improve the boundary between native mode and the installed project runner. Preserve framework preload scripts, configuration, file selection and exit status. Test both a native path and a delegated path with each change.

## Later

**Expand the independent BloodJS engine.** Track per-case regressions against the [offline Test262 sample](tests/test262/README.md) and report unsupported cases and skips separately. The opt-in tree interpreter and numeric native compiler share a parser. Add differential coverage for standard language behavior before extending the [supported subset](BLOODJS.md). Evaluate Test262 cases, isolation, memory, startup and throughput on multiple workloads before considering any automatic selection.

**Type checking** is a separate goal. A comparison with [tsc-rs](https://github.com/pingdotgg/ts-rust) requires the same source tree, tsconfig, library definitions and detected type errors. Measure cold and incremental checks independently. Bloodtest currently transforms TypeScript for execution. It does not provide a type checker.
