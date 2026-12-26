# How a test run works

The explicit `--blood` mode branches after file discovery. It calls [BloodJS](engine/main.blood) directly. The [lexer](engine/lexer.blood), [parser](engine/syntax.blood) and [module loader](engine/modules.blood) build a shared tree for [execution](engine/machine.blood), [JavaScript output](engine/javascript.blood) and [native compilation](engine/aot.blood). The standalone programs use the same package with no host FFI. See [BloodJS](BLOODJS.md) for scope.

In `--hybrid` mode each file worker calls `bloodjs.try_file` before starting JavaScriptCore. Only parsing, dependency resolution and a check for selected host names may decline a file. Evaluation always returns a final report. Parallel runs collect declined files and batch their compilation so shared dependencies can be linked once. Serial runs choose the engine and execute each file in discovery order. Both engines use the same file discovery and final aggregation.

## JavaScriptCore and project runners

1. [main.blood](main.blood) reads options. With automatic selection it asks [project.go](compiler/project.go) which runner and files to use. The project path runs a child process and uses [reports.go](compiler/reports.go) for structured output.
2. For the native path Blood discovers files and assigns a separate context to each one. The entry is module slot zero. New import targets get new slot numbers in discovery order. Cycles reuse previously assigned slots.
3. [main.go](compiler/main.go) transforms source through esbuild. A [batch cache](compiler/cache.go) shares work between Blood workers. It is cleared between filesystem observations. On a one-shot run the [bundle planner](compiler/bundle_group.go) can compile related files together. Each isolated context receives the same immutable script and a selector for its own entry. The compiler joins pending disk writes before Blood reports the run.
4. [jsc.c](native/jsc.c) initializes JavaScriptCore while the compiler works. It owns the native references and protects the live JS functions for the lifetime of a context. [runtime.js](native/runtime.js) creates a new module table, registers tests, runs hooks and returns the report. [embed.mjs](native/embed.mjs) embeds the test API and optional libraries at build time.
5. [kqueue on macOS](native/watch.c) and [inotify on Linux](native/watch_linux.c) wake Blood on local edits. Periodic rescans detect new tests and cover missing subscriptions. Source fingerprints, import candidates, missed resolutions and package targets determine what to rebuild. Failed files run again when an edit triggers the next batch.

The native binary uses the system JavaScriptCore on macOS and JavaScriptCoreGTK 4.1 on Linux. Both use JavaScriptCore SPI for the execution limit and unhandled rejection callback. VM execution stays on system threads that never enter Go. This lets JavaScriptCore scan their stacks during garbage collection, even between hot runs.
