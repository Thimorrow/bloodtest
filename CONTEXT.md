# How a test run works

1. [main.blood](main.blood) reads options. With automatic selection it asks [project.go](compiler/project.go) which runner and files to use. The project path runs a child process and uses [reports.go](compiler/reports.go) for structured output.
2. For the native path Blood discovers files and assigns a separate context to each one. The entry is module slot zero. New import targets get new slot numbers in discovery order. Cycles reuse previously assigned slots.
3. [main.go](compiler/main.go) transforms source through esbuild. A [batch cache](compiler/cache.go) shares work between Blood workers. It is cleared between filesystem observations.
4. [jsc.c](native/jsc.c) initializes JavaScriptCore while the compiler works. It owns the native references and protects the live JS functions for the lifetime of a context. [runtime.js](native/runtime.js) creates a new module table, registers tests, runs hooks and returns the report. [embed.mjs](native/embed.mjs) embeds the test API and optional libraries at build time.
5. [watch.c](native/watch.c) uses kqueue to wake Blood on local edits. Periodic rescans detect new tests and cover the descriptor limit. Source fingerprints, import candidates, missed resolutions and package targets determine what to rebuild. Failed files run again when an edit triggers the next batch.

The native binary targets Apple Silicon macOS and uses JavaScriptCore SPI for the execution limit and unhandled rejection callback. The compiler bridge also has a portable Go test suite. A Linux pass cannot verify the macOS binary.
