# How a test run works

The explicit `--blood` mode branches after file discovery. It calls [BloodJS](engine/main.blood) directly. The [lexer](engine/lexer.blood), [parser](engine/syntax.blood) and [module loader](engine/modules.blood) build a shared tree for [execution](engine/machine.blood), [JavaScript output](engine/javascript.blood) and [native compilation](engine/aot.blood). The standalone programs use the same package with no host FFI. See [BloodJS](BLOODJS.md) for scope.

By default, [main.blood](main.blood) checks for a project runner first. Ordinary isolated built-in runs then use the same routing as explicit `--hybrid`. The latter bypasses project selection. Explicit engine choices, `--hot`, `--no-isolate`, `--parallel` and `--rstest-config` bypass automatic hybrid routing.

Each worker calls `try_file` before starting JavaScriptCore. The loader can decline a graph during parsing, resolution or capability checks. Evaluation always returns a final report. Parallel runs batch the declined files for compilation. Serial runs choose the engine and execute each file in discovery order.

## Inside BloodJS

- [Register instructions](engine/compiled.blood) speed up eligible loops and repeated calls within the interpreter. They share the file's VM and count as BloodJS in reports.
- [Project configuration](engine/project_config.blood) follows supported Vitest and Jest package commands in a separate BloodJS VM. Explicit config readers have narrower rules. Vitest [type checks](engine/typecheck.blood) use the project's `tsc` or `vue-tsc` and associate diagnostics with test callbacks without executing the type tests.
- [Snapshot comparison](engine/snapshots.blood) reads existing Jest and Vitest snapshots as literal data. It never evaluates a snapshot file. With `--update`, [snapshot updates](engine/snapshot_update.blood) writes the results of both engines once the tests of a file have ended.

## JavaScriptCore and project runners

1. [main.blood](main.blood) reads options. With automatic selection it asks [project.go](compiler/project.go) which runner and files to use. The project path runs a child process and uses [reports.go](compiler/reports.go) for structured output.
2. For the native path Blood discovers files and assigns a separate context to each one. The entry is module slot zero. New import targets get new slot numbers in discovery order. Cycles reuse previously assigned slots.
3. [main.go](compiler/main.go) transforms source through esbuild. A [batch cache](compiler/cache.go) shares work between Blood workers. It is cleared between filesystem observations. On a one-shot run the [bundle planner](compiler/bundle_group.go) can compile related files together. Each isolated context receives the same immutable script and a selector for its own entry. The compiler joins pending disk writes before Blood reports the run.
4. [jsc.c](native/jsc.c) initializes JavaScriptCore while the compiler works. It owns the native references and protects the live JS functions for the lifetime of a context. [runtime.js](native/runtime.js) creates a new module table, registers tests, runs hooks and returns the report. [embed.mjs](native/embed.mjs) embeds the test API and optional libraries at build time.
5. [kqueue on macOS](native/watch.c) and [inotify on Linux](native/watch_linux.c) wake Blood on local edits and name the changed paths, so that only their users are checked. Periodic rescans detect new tests and cover missing subscriptions. Source fingerprints, import candidates, missed resolutions and package targets determine what to rebuild. Failed files run again when an edit triggers the next batch.
6. For `--related` and `--changed` Blood links the module graph of every test file without starting a VM and sends it to [selection.go](compiler/selection.go), which matches it against the changed paths. The graphs are then discarded and the selected files take the ordinary path from step 2.

In a configured Vitest file, an `import()` or optional `require()` only reserves the slot of its target. When the running test needs that module, its VM thread waits in `expand_graph` in [jsc.c](native/jsc.c) and `Engine.run` returns to the Blood worker. `expand` in [main.blood](main.blood) continues the same graph walk, and `Engine.resume` hands the new links to the VM. The VM thread therefore never enters Go. A single run also remembers the links of each module for its other files (`Engine.remember`). Watch mode does not, because every file there records its own inputs.

For a configured Vitest run, [vitest_eval.go](compiler/vitest_eval.go) reads the configuration without running it. [vitest_runtime.go](compiler/vitest_runtime.go) bundles and runs the ones that this cannot resolve, with [host.js](native/host.js) in place of Vite. The same file runs the global setups that [vitest_setup.go](compiler/vitest_setup.go) plans. Blood starts them after file selection and keeps their VMs until all files have finished.

The native binary uses the system JavaScriptCore on macOS and JavaScriptCoreGTK 4.1 on Linux. Both use JavaScriptCore SPI for the execution limit and unhandled rejection callback. VM execution stays on system threads that never enter Go. This lets JavaScriptCore scan their stacks during garbage collection, even between hot runs.
