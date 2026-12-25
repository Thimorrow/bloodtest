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
- Added JSON reports in watch mode for Node, Mocha, Deno and AVA projects.
