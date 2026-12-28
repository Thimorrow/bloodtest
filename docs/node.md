# Node built-in modules in the native runtime

The native JavaScriptCore runtime provides Node's modules without Node. They run offline and in process. This page lists what differs from Node 24. [test_node_api_names.py](../tests/test_node_api_names.py) compares every public name with the installed Node and reads the two tables below, so an undocumented gap fails the build.

Importing any module below always works. A function that has no offline equivalent throws `… is unsupported in Bloodtest` with the code `ERR_FEATURE_UNAVAILABLE_ON_PLATFORM` when a test calls it.

## Limits by design

- **Files.** Plain `--native` runs are read-only, and `node:fs` has no write functions there. Vitest, Jest and Bun runs can also write, but only below a directory that `fs.mkdtemp` created directly in `os.tmpdir()`. That tree lives in memory and disappears with the test file. Any other write fails with `EROFS`, including one through a symbolic link. Every operation is available as `nameSync`, `name` with a callback and `fs.promises.name`. File descriptors belong to the test file and never reach the operating system.
- **The process.** `process.exit()` fails the test with `process.exit unexpectedly called with "1"`, as in Vitest. `process.kill()` only accepts signal 0 for the current process. `process.abort()` and changes to user or group ids throw. `process.chdir()` throws `ERR_WORKER_UNSUPPORTED_OPERATION`, because test files share one process. `process.umask()` and `process.exitCode` only affect the test file. `process.stdin` is empty.
- **The home directory.** `os.homedir()` and `os.userInfo().homedir` never return the account's real home directory.
- **The network.** There are no host sockets and no name lookups. Configured Vitest runs have an in-memory loopback for `net` and `http`. `tls.rootCertificates` is empty.

## Differences between the engines

- `Intl` uses the ICU data of the installed JavaScriptCore, while Node bundles its own. For `new Intl.DateTimeFormat("en-US", {dateStyle: "medium", timeStyle: "short"})`, Node and JavaScriptCoreGTK 2.52 print `Sep 27, 2026, 2:05 PM`. JavaScriptCore on macOS prints `Sep 27, 2026 at 2:05 PM`. In Node, `formatToParts` returns a narrow no-break space before `AM` and `PM`. JavaScriptCore on Linux returns an ordinary space. Several other locales differ in punctuation. Bloodtest does not rewrite the output, because the correct pattern depends on the locale and its data version. Avoid exact comparisons of formatted dates if a test has to pass on both engines.
- `v8.serialize` writes the same bytes as Node. `v8.getHeapStatistics` and `process.memoryUsage` describe the JavaScriptCore heap.
- `util.types.isProxy` asks the engine and never runs a trap. `isGeneratorObject`, `isMapIterator` and `isSetIterator` compare the prototype and tag, because JavaScriptCore has no check for them without side effects.
- `util.getCallSites` returns positions in the compiled script.
- `buffer.constants` reports the limits of JavaScriptCore.
- Brotli and Zstandard output differs from Node's byte for byte. It decodes to the same data. Unsupported encoder parameters throw.
- `perf_hooks.eventLoopUtilization()` always returns zeros. A `PerformanceObserver` can observe `function`, `mark`, `measure` and `resource` entries.

## Functions that throw when called

| Module | Names |
| --- | --- |
| `node:async_hooks` | `createHook` |
| `node:cluster` | `Worker`, `disconnect`, `fork`, `setupMaster`, `setupPrimary` |
| `node:dgram` | `Socket`, `createSocket` |
| `node:dns` | `lookupService`, `resolve`, `resolve4`, `resolve6`, `resolveAny`, `resolveCaa`, `resolveCname`, `resolveMx`, `resolveNaptr`, `resolveNs`, `resolvePtr`, `resolveSoa`, `resolveSrv`, `resolveTlsa`, `resolveTxt`, `reverse` |
| `node:dns/promises` | `lookupService`, `resolve`, `resolve4`, `resolve6`, `resolveAny`, `resolveCaa`, `resolveCname`, `resolveMx`, `resolveNaptr`, `resolveNs`, `resolvePtr`, `resolveSoa`, `resolveSrv`, `resolveTlsa`, `resolveTxt`, `reverse` |
| `node:domain` | `Domain`, `create`, `createDomain` |
| `node:fs` | `statfs`, `statfsSync`, `watch`, `watchFile` |
| `node:fs/promises` | `statfs`, `watch` |
| `node:http` | `OutgoingMessage`, `WebSocket`, `setGlobalProxyFromEnv` |
| `node:http2` | `Http2ServerRequest`, `Http2ServerResponse`, `performServerHandshake` |
| `node:inspector` | `Session`, `open`, `waitForDebugger` |
| `node:inspector/promises` | `Session`, `open`, `waitForDebugger` |
| `node:module` | `register`, `registerHooks`, `runMain`, `stripTypeScriptTypes` |
| `node:net` | `BoundSocket` |
| `node:os` | `setPriority` |
| `node:perf_hooks` | `createSlidingWindowHistogram`, `importHistogram`, `monitorEventLoopDelay` |
| `node:process` | `abort`, `dlopen`, `execve`, `initgroups`, `setUncaughtExceptionCaptureCallback`, `setegid`, `seteuid`, `setgid`, `setgroups`, `setuid` |
| `node:repl` | `REPLServer`, `start` |
| `node:sea` | `getAsset`, `getAssetAsBlob`, `getAssetKeys`, `getRawAsset` |
| `node:sqlite` | `DatabaseSync`, `Session`, `StatementSync`, `backup` |
| `node:test/reporters` | `dot`, `junit`, `lcov`, `spec`, `tap` |
| `node:tls` | `getCertificateCompressionAlgorithms` |
| `node:trace_events` | `createTracing` |
| `node:url` | `URLPattern` |
| `node:v8` | `GCProfiler`, `cachedDataVersionTag`, `getCppHeapStatistics`, `getHeapCodeStatistics`, `getHeapSnapshot`, `getHeapSpaceStatistics`, `queryObjects`, `setFlagsFromString`, `setHeapSnapshotNearHeapLimit`, `startCpuProfile`, `writeHeapSnapshot` |
| `node:wasi` | `WASI` |
| `node:worker_threads` | `moveMessagePortToContext`, `postMessageToThread` |

`net.Socket` and `net.Stream` exist in configured Vitest runs, where `net.connect()` creates them. They throw in other modes. `node:child_process`, `node:crypto` and `node:vm` are subsets. See the [README](../README.md#native-compatibility).

## Names that are not provided

Most of these are internals or deprecated. Names that start with an underscore are left out. Reading one gives `undefined`.

| Module | Names |
| --- | --- |
| `node:console` | `createTask` |
| `node:events` | `kMaxEventTargetListeners`, `kMaxEventTargetListenersWarned` |
| `node:fs` | `Utf8Stream` |
| `node:process` | `binding`, `domain`, `finalization`, `moduleLoadList`, `noProcessWarnings` |
| `node:stream/web` | `ReadableStreamTee` |
| `node:sys` | `debounce`, `markPromiseAsHandled`, `setTraceSigInt`, `throttle` |
| `node:test` | `snapshot` |
| `node:util` | `debounce`, `markPromiseAsHandled`, `setTraceSigInt`, `throttle` |
| `node:worker_threads` | `locks` |
