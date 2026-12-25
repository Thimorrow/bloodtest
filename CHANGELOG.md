# Changelog

## Unreleased

- Added the Blood CLI with native JavaScriptCore execution, TypeScript transformation and parallel file scheduling.
- Added watch and line-driven reruns with module invalidation and an optional hot mode.
- Added native promise assertions, including failures from unawaited assertions in tests and hooks.
- Added project adapters for Bun, Vitest, Jest, Node Test, Deno Test, Rstest, Mocha and AVA.
- Added self-checking arithmetic and data-heavy catalog benchmarks.
- Added a local macOS ARM64 package with a checksum and dependency notices.
- Added native Linux x86-64 builds with JavaScriptCoreGTK and inotify.
- Enabled JavaScriptCore's JIT compiler on macOS.
- Compiled new module graphs in parallel and checked watched package imports together.
- Loaded each test file and its imports as one cached script in single runs.
- Added `--no-isolate` for native files that may share globals and modules.
- Fixed a rare JavaScriptCore crash when several files compiled their first class at once.
- Added JSON reports in watch mode for Node, Mocha, Deno and AVA projects.
