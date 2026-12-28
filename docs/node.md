# Node built-in modules in the native runtime

The native JavaScriptCore runtime provides Node's modules without Node. They run offline and in process. This page lists what differs from Node 24. [test_node_api_names.py](../tests/test_node_api_names.py) compares every public name with the installed Node and reads the two tables below, so an undocumented gap fails the build.

Importing any module below always works. A function that has no offline equivalent throws `… is unsupported in Bloodtest` with the code `ERR_FEATURE_UNAVAILABLE_ON_PLATFORM` when a test calls it.

## Limits by design

- **Files.** Plain `--native` runs are read-only, and `node:fs` has no write functions there. Vitest, Jest and Bun runs can also write, but only below a directory that `fs.mkdtemp` created directly in `os.tmpdir()`. That tree lives in memory and disappears with the test file. Any other write fails with `EROFS`, including one through a symbolic link. `O_NOFOLLOW` and `O_DIRECTORY` apply to every open, also outside of that tree. Every operation is available as `nameSync`, `name` with a callback and `fs.promises.name`. File descriptors belong to the test file and never reach the operating system.
- **The process.** `process.exit()` fails the test with `process.exit unexpectedly called with "1"`, as in Vitest. `process.kill()` only accepts signal 0 for the current process. `process.abort()` and changes to user or group ids throw. `process.chdir()` throws `ERR_WORKER_UNSUPPORTED_OPERATION`, because test files share one process. `process.umask()` and `process.exitCode` only affect the test file. `process.stdin` is empty.
- **`createRequire`.** The returned function loads built-in modules, project files and packages that are requested with a literal name, and any JSON file. It ignores mocks, as in Vitest. A computed name can only load code that is already part of the module graph. Native addons are unsupported, apart from sharp.
- **The home directory.** `os.homedir()` and `os.userInfo().homedir` never return the account's real home directory.
- **The network.** There are no host sockets and no name lookups, except that `localhost` is always the loopback address. Vitest runs have an [in-memory network](#servers-in-vitest-runs) for the servers of the same file. In other modes `fetch`, `net` and `http` refuse every connection. `tls.rootCertificates` is empty.

## Servers in Vitest runs

With `--framework vitest` or a Vitest configuration, a test can start a `net` or `http` server and talk to it through `fetch`, `http.request`, `net.connect` or a library on top of them. Connections stay in memory. `node:http` is a port of Node's own client, server and agent, and real HTTP/1.1 bytes pass between them. `fetch` sends the request headers and reports the errors of undici, the implementation in Node.

- A server can listen on `localhost`, any `127.x.x.x` address, `::1`, `0.0.0.0`, `::` or no address. Any other address fails with `EADDRNOTAVAIL`. Ports belong to the test file and are neither taken from nor visible on the host.
- A connection to a loopback port without a listener fails with `ECONNREFUSED`. `fetch` to any other host fails with `fetch is unsupported: there is no network. Mock it.`, and sockets fail with `ENETUNREACH`.
- `vi.stubGlobal("fetch")`, msw, nock and the dispatchers of the undici package, such as `MockAgent`, replace or intercept requests as they do in Node, also for other hosts.
- There is no TLS, HTTP/2, Unix domain socket, UDP socket or `WebSocket` global. A TLS handshake with a local listener fails before any data is sent. The `ws` package works.
- A gzip or deflate response is decoded as it arrives while its decoded size is below 256 KiB. Larger ones arrive in fewer, larger steps. Brotli and Zstandard responses are decoded at their end. `flush()` of a compression stream takes effect for gzip and Zstandard.
- Socket timeouts and keep-alive use real time, also with fake timers.

Compression and hashing copy their data between the engine and Go. Each operation accepts up to 512 MiB. Buffers, streams and request bodies have no such limit.

## Differences between the engines

- `Intl` uses the ICU data of the installed JavaScriptCore, while Node bundles its own. For `new Intl.DateTimeFormat("en-US", {dateStyle: "medium", timeStyle: "short"})`, Node and JavaScriptCoreGTK 2.52 print `Sep 27, 2026, 2:05 PM`. JavaScriptCore on macOS prints `Sep 27, 2026 at 2:05 PM`. In Node, `formatToParts` returns a narrow no-break space before `AM` and `PM`. JavaScriptCore on Linux returns an ordinary space. Several other locales differ in punctuation. Bloodtest does not rewrite the output, because the correct pattern depends on the locale and its data version. Avoid exact comparisons of formatted dates if a test has to pass on both engines.
- `v8.serialize` writes the same bytes as Node. `v8.getHeapStatistics` and `process.memoryUsage` describe the JavaScriptCore heap.
- `util.types.isProxy` asks the engine and never runs a trap. `isGeneratorObject`, `isMapIterator` and `isSetIterator` compare the prototype and tag, because JavaScriptCore has no check for them without side effects.
- `util.getCallSites` returns positions in the compiled script.
- `buffer.constants` reports the limits of JavaScriptCore.
- Messages of errors that the engine throws itself differ, for example for `undefined.name`, `JSON.parse` and arithmetic with a `BigInt`. Compare the class of such an error or a part of the message that your own code sets.
- `error.stack` has the frames of JavaScriptCore, without the leading `Error: message` line, and shows positions in the compiled script. `util.inspect` and `console.log` print the header and Node's frame format. Reported failures show source positions.
- `util.inspect` cannot look into promises, iterators, `WeakMap` and `WeakSet`. It prints every promise as `<pending>` and `<items unknown>` for the others. `showProxy` shows an empty handler.
- `v8.setFlagsFromString("--expose-gc")` adds a working `gc()` to contexts created later, as in `vm.runInNewContext("gc")`. All other flags are accepted and ignored. The collector scans the stack conservatively, so it can keep a single object alive.
- `perf_hooks.monitorEventLoopDelay()` samples the event loop of its own test file.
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
| `node:http` | `WebSocket`, `setGlobalProxyFromEnv` |
| `node:http2` | `Http2ServerRequest`, `Http2ServerResponse`, `performServerHandshake` |
| `node:inspector` | `Session`, `open`, `waitForDebugger` |
| `node:inspector/promises` | `Session`, `open`, `waitForDebugger` |
| `node:module` | `register`, `registerHooks`, `runMain`, `stripTypeScriptTypes` |
| `node:net` | `BoundSocket` |
| `node:os` | `setPriority` |
| `node:perf_hooks` | `createSlidingWindowHistogram`, `importHistogram` |
| `node:process` | `abort`, `dlopen`, `execve`, `initgroups`, `setUncaughtExceptionCaptureCallback`, `setegid`, `seteuid`, `setgid`, `setgroups`, `setuid` |
| `node:repl` | `REPLServer`, `start` |
| `node:sea` | `getAsset`, `getAssetAsBlob`, `getAssetKeys`, `getRawAsset` |
| `node:sqlite` | `DatabaseSync`, `Session`, `StatementSync`, `backup` |
| `node:test/reporters` | `dot`, `junit`, `lcov`, `spec`, `tap` |
| `node:tls` | `getCertificateCompressionAlgorithms` |
| `node:trace_events` | `createTracing` |
| `node:url` | `URLPattern` |
| `node:v8` | `GCProfiler`, `cachedDataVersionTag`, `getCppHeapStatistics`, `getHeapCodeStatistics`, `getHeapSnapshot`, `getHeapSpaceStatistics`, `queryObjects`, `setHeapSnapshotNearHeapLimit`, `startCpuProfile`, `writeHeapSnapshot` |
| `node:wasi` | `WASI` |
| `node:worker_threads` | `moveMessagePortToContext`, `postMessageToThread` |

`net.Socket`, `net.Stream`, `tls.TLSSocket` and `http.OutgoingMessage` exist in Vitest runs only. They throw in other modes. `node:child_process`, `node:crypto` and `node:vm` are subsets. See the [README](../README.md#native-compatibility).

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
