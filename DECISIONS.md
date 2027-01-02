# Implementation decisions

## Choose the engine before running a file

Blood owns scheduling, file selection and invalidation. After project runner selection, ordinary isolated built-in runs try [BloodJS](BLOODJS.md) first. Its loader may decline a file before evaluation. JavaScriptCore then runs that file in a fresh context. Retrying once evaluation starts could repeat side effects or hide a failure. Use `--native` to require JavaScriptCore and `--blood` to require BloodJS.

BloodJS can lower a function to register instructions within the same VM. BloodPack separately builds standalone Blood programs. Include that build in the cost of the first run.

The Linux startup path depends on Go's `_rt0_amd64_linux_lib` entry point and the [generated JavaScriptCore bindings](tools/jsc_api.py). Check both engines after toolchain upgrades, including a pure BloodJS run and a file that needs JavaScriptCore.

The macOS binary is signed with the `com.apple.security.cs.allow-jit` entitlement. Without it JavaScriptCore silently falls back to its interpreter. JavaScriptCore polls for termination because its default signal-based check never stopped compiled endless loops inside this process.

On macOS, explicit one-shot `--native` runs can prepare their first clean VM during process initialization. This work never opens project files. Short `--native` and `--hybrid` processes keep the baseline and DFG JIT tiers and skip the expensive final FTL tier by default. Set `JSC_useFTLJIT=1` to try the final tier on large CPU-bound suites. Watch and stdin sessions retain their system defaults.

## Select the runner before execution

Framework features can require the project's own loader, environment or mocking semantics. Automatic selection happens before execution. An assertion failure never triggers another runner. Reports identify the engine and benchmarks require the requested engine explicitly.

## Read configurations statically, and run them only if necessary

When BloodJS follows a supported Vitest or Jest package command, [project configuration](engine/project_config.blood) runs in its own BloodJS VM. The following rules describe the JavaScriptCore path.

The static reader needs no VM and settles ordinary Vitest configurations in a few milliseconds, so it always goes first. If it fails, the configuration is bundled with its packages and runs once in a JavaScriptCore VM of its own. Its value returns in the types of the static reader. Both paths therefore share one set of rules, and an option without native support is refused either way. The error names both reasons if neither path succeeds.

Vite and Vitest cannot run in that VM. A small replacement offers the functions that configurations call and fails on any other. Known plugins become markers, because the compiler already does their work. Plugin hooks return as source text for the static reader. A hook that uses a variable of its surroundings is an error, never a wrong result. Whole copies of the host environment are left out of `test.env` and refused elsewhere, so that a test only sees host variables that the configuration selects.

A global setup gets one VM per project, compiled like a test file of that project. The VM lives until the teardown, which keeps its state. Provided values and environment changes reach the tests as data.

## Preserve isolation by default

A separate JavaScript environment per file avoids leaking globals across files. The default rerun uses a fresh environment. The optional hot mode reuses it and must be measured separately. Both modes rebuild the module exports and run the test bodies again.

In one-shot runs the compiler can link a small group of related files into a single script with lazy entry functions. The import scan only guides scheduling. esbuild still resolves and validates the graph. Every file gets fresh globals, prototypes, hooks, module instances and mocks. Each context invokes only its own entry. A bounded set of JavaScriptCore VMs can host these contexts one at a time. An interrupted or unsettled script retires its VM. Explicit `--no-isolate` runs can instead invoke multiple entries in the same context.

The cache validates the combined input graph, so a change can rebuild the whole group. Component compilation can run independently. Unsupported groups fall back to individual bundles or the module loader before execution of that group. Larger batches split related entries into chunks of up to 16 entries and reuse up to eight VMs with fresh contexts. Each job takes the first available slot so serial runs reuse a single pool slot and parallel jobs can bypass busy VMs. A worker retires its VM after 16 files to limit the memory retained by released contexts. Cache writes overlap execution and finish before reporting.

Many packages with dynamic imports or file paths of their own cannot be bundled, so every importing test needs the module loader. A rejected group names the modules at fault, and its files that import one skip the individual links that would fail for the same reason. In batches of more than 16 files the module loader also runs its fresh contexts in the reused VMs. JavaScriptCore keeps the parsed form of identical functions per VM, so later files do not parse the same graph again. Files using `bun:jsc` keep a VM of their own, because they can inspect its heap. All files of a batch refer to one immutable copy of each compiled module and its async lowering. Factories, module instances and mocks still belong to one context.

A group is lowered for `async_hooks` only with the files that would also be lowered on their own. The compiler takes this from static imports and the emitted code. Files where tree shaking might decide otherwise get individual bundles.

During the initial link of a related group the compiler raises Go's garbage collection target to 400 percent to reduce repeated scans of live syntax trees. This can temporarily increase memory use. An explicit `GOGC` takes precedence. The compiler restores the previous target on return, including failed builds. After the last link of a graph with at least 512 modules it returns the freed memory to the system before the VMs grow.

Blood reserves up to four clean VMs, and no more than the suite has files, for the first selected files in a watch or stdin batch. It prefers the VM prepared most recently that had time to boot. The C host borrows the file's compiled sources only during execution. Before the worker tears down the old VM and creates a new one, it returns the report and drops every reference to the borrowed module table. This bounds idle memory to four prepared VMs even for large suites. The first file can change between batches. Back-to-back requests wait for preparation to complete.

## Run servers in memory, over real HTTP bytes

Vitest runs give each file an in-memory network instead of host sockets, so tests cannot depend on the machine, leak a port or reach a real service. The boundary is the TCP handle in `native/loopback.js`. Everything above it follows Node: `native/node-http.js` is a port of its client, server and agent, `native/http-parser.js` replaces its parser, and `native/fetch.js` sends requests like undici. Passing request objects between client and server was smaller, but broke every library with its own HTTP parser, upgrades and raw sockets. Reads arrive in separate turns of the timer queue, in the async context that opened the connection.

## Trust watch events only for what they prove

An event names the changed path. If that path is still a regular file with known users, and is neither a manifest nor a configuration input, only its users and outstanding failures are checked. Anything else scans the whole project, including a lost event, a removal, a directory or a pause of 500 ms. An edit to a configured test file plans the run again, because a comment can select another environment. Package targets survive between full scans only while the directories and manifests they depend on keep their stamps.

## Use isolated, synthetic benchmark fixtures

Performance numbers need a reproducible workload and a known wrong result. The public fixtures are generated from source, independent of any private project. Registration counts, failure checks and repair checks protect against measuring a runner that simply did less work.
