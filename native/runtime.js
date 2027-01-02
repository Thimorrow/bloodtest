"use strict";
// Capture these before tests can spy on them. An assertion must never add
// calls to the spy that it checks.
const {
  is, hasOwn, defineProperty, keys: keysOf, getPrototypeOf: prototypeOf,
  getOwnPropertyNames: namesOf, getOwnPropertySymbols: symbolsOf,
} = Object;
const { ownKeys } = Reflect;
const { isArray } = Array;
const RealError = Error;
globalThis.global = globalThis;
installEncoding();
let abortTimer;
const { threadModule, getBlobs, getWeb, getForms, eventTargetListeners, loadedWeb } = installWeb((fn, delay) => abortTimer(fn, delay));
globalThis.queueMicrotask ??= function queueMicrotask(fn) {
  if (typeof fn !== "function") throw TypeError("Expected a callback");
  Promise.resolve().then(() => {
    fn();
  });
};
// JavaScriptCore's asynchronous Wasm compiler completes on a host event
// loop. Keep byte-buffer compilation on this VM's promise queue instead.
if (typeof WebAssembly !== "undefined") {
  const { Module, Instance } = WebAssembly;
  WebAssembly.compile = async (bytes, options) => new Module(bytes, options);
  WebAssembly.instantiate = async (source, imports, options) => {
    if (source instanceof Module) return new Instance(source, imports);
    const module = new Module(source, options);
    return { module, instance: new Instance(module, imports) };
  };
}
const compileLibrary = Function; // Capture before tests can replace it.
// Source that only exists at run time still needs the compiler, see
// runtimeSource. It runs outside the VM, on bytes, like compression.
function compileSource(kind, source) {
  const buffer = getBuffer();
  const output = binaryCall("source:" + kind + (asyncHooks ? ":async" : ""), buffer.from(source), 0);
  return buffer.from(output).toString();
}
function lazyValue(load) {
  let value, loaded = false;
  return () => {
    if (!loaded) { value = load(); loaded = true; }
    return value;
  };
}
let types, streams, urls, buffer, asyncHooks, perfHooks, system;
const systemModules = () => (system ??= createSystem(systemCall));
function lazyGlobal(name, load) {
  function set(value) {
    Object.defineProperty(globalThis, name, {
      value,
      writable: true,
      configurable: true,
    });
  }
  if (!(name in globalThis))
    Object.defineProperty(globalThis, name, {
      configurable: true,
      get() {
        const value = load();
        set(value);
        return value;
      },
      set,
    });
}
// The registry belongs to one VM and is cleared after every test file.
// Keep object URLs in memory, even when the file host is read-only.
let objectURLs;
function objectURLKey(id) {
  return String(id).split(/[?#]/, 1)[0];
}
function resolveObjectURL(id) {
  const blob = objectURLs?.get(objectURLKey(id));
  return blob?.slice(0, blob.size, blob.type);
}
function urlModule() {
  if (urls) return urls;
  const api = createURL();
  api.URL.createObjectURL = (blob) => {
    if (!(blob instanceof getBlobs().Blob) && !(typeof Blob === "function" && blob instanceof Blob))
      throw Object.assign(TypeError("Expected a Blob"), {code: "ERR_INVALID_ARG_TYPE"});
    const id = "blob:nodedata:" + cryptoModule().randomUUID();
    (objectURLs ??= new Map()).set(id, blob);
    return id;
  };
  api.URL.revokeObjectURL = (id) => {
    objectURLs?.delete(objectURLKey(id));
  };
  return (urls = api);
}
for (const name of ["URL", "URLSearchParams"])
  lazyGlobal(name, () => urlModule()[name]);
let utilities, inspector, bufferExports;
const nodePrimordials = lazyValue(() => createPrimordials());
const utilModule = () => (utilities ??= createUtil(nodeEvents, (...args) => console.warn(...args), {
  isProxy,
  isInstance(kind, value) {
    const Class = kind === "KeyObject" ? cryptoModule().KeyObject : cryptoModule().webcrypto?.CryptoKey;
    return typeof Class === "function" && value instanceof Class;
  },
}));
// The formatter is large. Load it for the first value that a file displays.
const inspectModule = () => (inspector ??= createInspect(nodePrimordials(), nodeInternals(), {
  types: utilModule().types, isProxy, proxyTarget: (value) => systemCall("proxyTarget", value),
  getURL: urlModule, getBuffer,
  createWebInspect: (inspect) => createWebInspect(inspect, () => ({ ...urls, ...loadedWeb(), ...streams, ...encodings() })),
}));
// Never load a class only to compare a value with it.
function encodings() {
  const found = {};
  for (const name of ["TextEncoder", "TextDecoder"])
    found[name] = Object.getOwnPropertyDescriptor(globalThis, name)?.value;
  return found;
}
const inspectValue = (...args) => inspectModule().inspect(...args);
const bufferModule = () => (bufferExports ??= createBuffer(nodePrimordials(), nodeInternals(), {
  types: utilModule().types, deprecate: utilModule().deprecate, inspect: inspectValue, untransferable,
  getOwnNonIndexProperties: (...args) => inspectModule().getOwnNonIndexProperties(...args),
}));
// The bundled polyfill has minified class names.
function getStreams() {
  if (streams) return streams;
  streams = loadStreams();
  for (const [name, value] of Object.entries(streams))
    if (typeof value === "function") Object.defineProperty(value, "name", { value: name, configurable: true });
  return streams;
}
const getBuffer = () => (buffer ??= bufferModule().Buffer);
lazyGlobal("Buffer", getBuffer);
let disposables;
for (const key of ["DisposableStack", "AsyncDisposableStack", "SuppressedError"])
  lazyGlobal(key, () => (disposables ??= createDisposables())[key]);
lazyGlobal("navigator", () => {
  let locks;
  class Navigator {
    get locks() { return locks ??= createLocks(nodeInternals().codes); }
    get hardwareConcurrency() { return systemModules().os.availableParallelism(); }
    get language() { return "en-US"; }
    get languages() { return Object.freeze(["en-US"]); }
    get platform() { return process.platform === "darwin" ? "MacIntel" : process.platform; }
    get userAgent() { return "Node.js/" + process.versions.node.split(".")[0]; }
  }
  return new Navigator();
});
let baseCrypto, nodeCrypto;
// Random values need neither digests nor keys. Load those on first use.
function cryptoModule() {
  return (baseCrypto ??= createCrypto(
    (a, b) => cryptoCall(true, a, b),
    binaryCall,
    (...args) => realImmediate(...args), nodeEvents,
    () => nodeCryptoModule().subtle,
  ));
}
function nodeCryptoModule() {
  return (nodeCrypto ??= createNodeCrypto(cryptoModule(), {
    binary: binaryCall,
    hmac: (a, b) => cryptoCall(false, a, b),
    events: nodeEvents,
    stream: () => (stream ??= createStream(nodeEvents(), getBuffer(), nodeDecoders())),
    decoder: () => nodeDecoders().StringDecoder,
    constants: () => loadConstants(),
    createKeys: createCryptoKeys, createSubtle,
  }));
}
lazyGlobal("crypto", () => cryptoModule().webcrypto);
lazyGlobal("CryptoKey", () => nodeCryptoModule().CryptoKey);
const perfModule = () => (perfHooks ??= completePerfHooks(createPerfHooks(hostTime), nodeInternals(), {
  now: () => hostTime(false), every: (...args) => realInterval(...args), getClone: () => structuredClone, providers: nodeMetadata().performance,
}));
lazyGlobal("performance", () => perfModule().performance);
for (const key of ["Performance", "PerformanceEntry", "PerformanceMark", "PerformanceMeasure",
  "PerformanceObserver", "PerformanceObserverEntryList", "PerformanceResourceTiming"])
  lazyGlobal(key, () => perfModule()[key]);
// Keep output in the reporter, including writes through a retained stream
// in hot mode. The host stdout can carry machine-readable reports.
let outputStream, writeOutput, outputs, events, stream;
// A retained stream must enqueue callbacks on the current run's timer queue.
const nodeEvents = () => (events ??= createEvents(
  (...args) => writeOutput(...args), (...args) => realNextTick(...args), eventTargetListeners, inspectValue,
));
let decoders;
const nodeDecoders = () => (decoders ??= createStringDecoder(
  nodeEvents(), getBuffer(),
));
// A test VM has its own environment. Never inherit secrets from the host.
// v8.setFlagsFromString("--expose-gc") gives contexts created later a gc().
const engineFlags = { gc: false };
function gc(options) {
  // Only the synchronous collector finishes a full collection before it returns.
  if (!heapCall(true)) heapCall(false);
  return options?.execution === "async" ? Promise.resolve() : undefined;
}
function cwd() {
  const dir = fsCall();
  if (dir === undefined) throw Error("Cannot determine working directory");
  return dir;
}
let internals, metadata, loadBuiltin, nodeExtras;
const nodeInternals = () => (internals ??= createNodeInternals({
  AbortError: nodeEvents().AbortError, inspect: inspectValue,
}));
const nodeMetadata = () => (metadata ??= loadNodeMetadata());
let processMembers;
const memberOf = () => (processMembers ??= completeProcess(globalThis.process, {
  host: systemCall, hostTime, heapCall, internals: nodeInternals, metadata: nodeMetadata,
  load: (id) => loadBuiltin(id), readable: () => loadBuiltin("node:stream").Readable,
}));
lazyGlobal("process", () => {
  const process = {
    cwd,
    // Two entries precede the arguments, and there are none.
    get argv() { return (this.argv = Array(2).fill(memberOf().execPath)); },
    set argv(value) {
      Object.defineProperty(this, "argv", { value, writable: true, enumerable: true, configurable: true });
    },
    version: "v" + bloodtestVersion,
    versions: { bloodtest: bloodtestVersion, node: "24.22.2" },
    execArgv: [],
    get stdout() { return outputStream(1); },
    get stderr() { return outputStream(2); },
    // These listeners belong to this VM. Do not bind to host process events.
    get on() { return nodeEvents().EventEmitter.prototype.on; },
    get once() { return nodeEvents().EventEmitter.prototype.once; },
    get off() { return nodeEvents().EventEmitter.prototype.off; },
    get addListener() { return nodeEvents().EventEmitter.prototype.addListener; },
    get removeListener() { return nodeEvents().EventEmitter.prototype.removeListener; },
    get listeners() { return nodeEvents().EventEmitter.prototype.listeners; },
    get rawListeners() { return nodeEvents().EventEmitter.prototype.rawListeners; },
    get removeAllListeners() { return nodeEvents().EventEmitter.prototype.removeAllListeners; },
    get eventNames() { return nodeEvents().EventEmitter.prototype.eventNames; },
    get prependListener() { return nodeEvents().EventEmitter.prototype.prependListener; },
    get prependOnceListener() { return nodeEvents().EventEmitter.prototype.prependOnceListener; },
    get listenerCount() { return nodeEvents().EventEmitter.prototype.listenerCount; },
    get emit() { return nodeEvents().EventEmitter.prototype.emit; },
    emitWarning(warning, type, code) {
      nodeEvents().emitWarning(globalThis.process, warning, type, code);
    },
    nextTick(fn, ...args) {
      realNextTick(fn, ...args);
    },
    get platform() { return systemModules().os.platform(); },
    get arch() { return systemModules().os.arch(); },
    env: Object.assign(Object.create(null), { NODE_ENV: "test" }),
    // Projects use these without importing anything. Load the implementation on
    // first use. Methods are plain properties, so a spy can replace them.
    chdir(...args) { return memberOf().chdir(...args); },
    umask(...args) { return memberOf().umask(...args); },
    uptime(...args) { return memberOf().uptime(...args); },
    cpuUsage(...args) { return memberOf().cpuUsage(...args); },
    threadCpuUsage(...args) { return memberOf().threadCpuUsage(...args); },
    resourceUsage(...args) { return memberOf().resourceUsage(...args); },
    getuid(...args) { return memberOf().getuid(...args); },
    geteuid(...args) { return memberOf().geteuid(...args); },
    getgid(...args) { return memberOf().getgid(...args); },
    getegid(...args) { return memberOf().getegid(...args); },
    getgroups(...args) { return memberOf().getgroups(...args); },
    availableMemory(...args) { return memberOf().availableMemory(...args); },
    constrainedMemory(...args) { return memberOf().constrainedMemory(...args); },
    getActiveResourcesInfo(...args) { return memberOf().getActiveResourcesInfo(...args); },
    getBuiltinModule(...args) { return memberOf().getBuiltinModule(...args); },
    loadEnvFile(...args) { return memberOf().loadEnvFile(...args); },
    ref(...args) { return memberOf().ref(...args); },
    unref(...args) { return memberOf().unref(...args); },
    openStdin(...args) { return memberOf().openStdin(...args); },
    hasUncaughtExceptionCaptureCallback(...args) { return memberOf().hasUncaughtExceptionCaptureCallback(...args); },
    setSourceMapsEnabled(...args) { return memberOf().setSourceMapsEnabled(...args); },
    reallyExit(...args) { return memberOf().reallyExit(...args); },
    exit(...args) { return memberOf().exit(...args); },
    kill(...args) { return memberOf().kill(...args); },
    abort(...args) { return memberOf().abort(...args); },
    dlopen(...args) { return memberOf().dlopen(...args); },
    execve(...args) { return memberOf().execve(...args); },
    initgroups(...args) { return memberOf().initgroups(...args); },
    setgroups(...args) { return memberOf().setgroups(...args); },
    setegid(...args) { return memberOf().setegid(...args); },
    seteuid(...args) { return memberOf().seteuid(...args); },
    setgid(...args) { return memberOf().setgid(...args); },
    setuid(...args) { return memberOf().setuid(...args); },
    setUncaughtExceptionCaptureCallback(...args) { return memberOf().setUncaughtExceptionCaptureCallback(...args); },
    hrtime(...args) { return memberOf().hrtime(...args); },
    memoryUsage(...args) { return memberOf().memoryUsage(...args); },
    get release() { return memberOf().release; },
    get features() { return memberOf().features; },
    get config() { return memberOf().config; },
    get pid() { return memberOf().pid; },
    get ppid() { return memberOf().ppid; },
    get stdin() { return memberOf().stdin; },
    get report() { return memberOf().report; },
    get sourceMapsEnabled() { return memberOf().sourceMapsEnabled; },
    get allowedNodeEnvironmentFlags() { return memberOf().allowedNodeEnvironmentFlags; },
    get execPath() { return memberOf().execPath; }, set execPath(value) { memberOf().execPath = value; },
    get title() { return memberOf().title; }, set title(value) { memberOf().title = value; },
    get exitCode() { return memberOf().exitCode; }, set exitCode(value) { memberOf().exitCode = value; },
    get argv0() { return memberOf().argv0; }, set argv0(value) { memberOf().argv0 = value; },
    get debugPort() { return memberOf().debugPort; }, set debugPort(value) { memberOf().debugPort = value; },
  };
  process.hrtime.bigint = () => memberOf().hrtime.bigint();
  process.memoryUsage.rss = () => memberOf().memoryUsage.rss();
  // Libraries such as axios recognize Node by this tag.
  Object.defineProperty(process, Symbol.toStringTag, { value: "process" });
  return process;
});
for (const key of [
  "TransformStream",
  "ReadableStream",
  "WritableStream",
  "ByteLengthQueuingStrategy",
  "CountQueuingStrategy",
  "ReadableStreamDefaultReader", "ReadableStreamBYOBReader", "ReadableStreamBYOBRequest",
  "ReadableStreamDefaultController", "ReadableByteStreamController", "WritableStreamDefaultWriter",
  "WritableStreamDefaultController", "TransformStreamDefaultController",
]) {
  lazyGlobal(key, () => getStreams()[key]);
}
for (const key of ["TextEncoderStream", "TextDecoderStream", "CompressionStream", "DecompressionStream"])
  lazyGlobal(key, () => loadBuiltin("node:stream/web")[key]);
lazyGlobal("BroadcastChannel", () => loadBuiltin("node:worker_threads").BroadcastChannel);
// Retain the already rendered values. Reporting a failure must not call
// getters again or change the message and stack observed by a catch block.
let comparisons;
function comparison(error, actual, phrase, expected) {
  (comparisons ??= new WeakMap()).set(error, { actual, phrase, expected });
}
function brief(text) {
  if (text.length <= 72) return text;
  return text.slice(0, /[\uD800-\uDBFF]/.test(text[71]) ? 71 : 72) + "...";
}
function pretty(text) {
  if (text.length > 65536) return brief(text);
  try {
    const value = JSON.parse(text);
    return typeof value === "string" ? value : JSON.stringify(value, null, 2).slice(0, 32768);
  } catch {
    return text;
  }
}
function show(x) {
  if (typeof x === "bigint") return x + "n";
  if (typeof x === "number" && !Number.isFinite(x)) return String(x);
  if (Object.is(x, -0)) return "-0";
  if (x instanceof Error || x instanceof RegExp) return String(x);
  if (x instanceof Map || x instanceof Set)
    return (x instanceof Map ? "Map " : "Set ") + show([...x]);
  try {
    return JSON.stringify(x) ?? String(x);
  } catch {
    return String(x);
  }
}
// Custom matchers build their messages with these in Jest and Vitest. Reports
// carry no terminal colors.
const matcherUtils = {
  printReceived: show,
  printExpected: show,
  stringify: show,
  matcherHint(name, received = "received", expected = "expected", options) {
    // Older matchers include the modifiers and the leading dot in the name.
    const dot = name.includes(".") ? "" : ".";
    return "expect(" + received + ")" + (options?.isNot ? ".not" : "") +
      dot + name + "(" + expected + ")";
  },
  printWithType: (label, value, print) =>
    (value == null ? "" : label + " has type:  " + (Array.isArray(value) ? "array" : typeof value) + "\n") +
    label + " has value: " + print(value),
  diff: (expected, received) =>
    "- Expected: " + show(expected) + "\n+ Received: " + show(received),
};
for (const key of ["EXPECTED_COLOR", "RECEIVED_COLOR", "INVERTED_COLOR", "BOLD_WEIGHT", "DIM_COLOR"])
  matcherUtils[key] = String;
function checkSerializer(plugin) {
  if (typeof plugin?.test !== "function" || typeof (plugin.serialize ?? plugin.print) !== "function")
    throw TypeError("A snapshot serializer requires test and print or serialize functions");
  return plugin;
}
function enumerable(obj, key) {
  return Object.prototype.propertyIsEnumerable.call(obj, key);
}
function sameEntries(a, b, mode, stack) {
  const map = a instanceof Map,
    depth = stack.length;
  const matches = (x, y) => {
    if (
      equal(x, y, mode, stack) &&
      (!map || equal(a.get(x), b.get(y), mode, stack))
    )
      return true;
    // A failed comparison leaves its open pairs behind.
    stack.length = depth;
    return false;
  };
  let remaining;
  for (const x of a.keys()) {
    if (
      (x === null || typeof x !== "object") &&
      b.has(x) &&
      (!remaining || remaining.has(x))
    ) {
      if (map && !equal(a.get(x), b.get(x), mode, stack)) return false;
      remaining?.delete(x);
      continue;
    }
    // Consume each deep match once. Even identical object keys must pass
    // the cycle check when one is a reference to an ancestor.
    if (!remaining) {
      remaining = new Set(b.keys());
      // Every earlier key was a primitive already matched with itself.
      for (const used of a.keys()) {
        if (is(used, x)) break;
        remaining.delete(used);
      }
    }
    if (remaining.has(x) && !stack.includes(x) && matches(x, x)) {
      remaining.delete(x);
      continue;
    }
    let found = false;
    for (const y of remaining) {
      if (matches(x, y)) {
        remaining.delete(y);
        found = true;
        break;
      }
    }
    if (!found) return false;
  }
  return true;
}
function dense(list, n) {
  // An empty array with only its mandatory length is trivially dense.
  if (!n) return ownKeys(list).length === 1;
  if (n < 10) {
    // Enumerate only visible strings. Check every position since proxies
    // can reorder keys or supply a named property in place of a hole.
    const keys = keysOf(list);
    if (keys.length !== n) return false;
    for (let i = 0; i < n; i++)
      if (keys[i] !== String(i)) return false;
    return !symbolsOf(list).length;
  }
  // Avoid allocating a large key array. Inherited indices come after all
  // own keys, so a last index supplied by the prototype must disqualify it.
  let count = 0,
    last;
  for (last in list) if (last !== String(count++)) return false;
  return (
    count === n &&
    hasOwn(list, last) &&
    !symbolsOf(list).length
  );
}
function sameKeys(keys, other) {
  const n = keys.length;
  if (other.length !== n) return false;
  for (let i = 0; i < n; i++) if (keys[i] !== other[i]) return false;
  return true;
}
// Undefined unless one side is its own ancestor. The pair must then point back
// to the same depth on both sides. A one-way cycle check could incorrectly
// match a nested object against its parent.
function sameCycle(a, b, stack) {
  for (let i = stack.length - 2; i >= 0; i -= 2)
    if (stack[i] === a || stack[i + 1] === b)
      return stack[i] === a && stack[i + 1] === b;
}
// Compare plain data with matching keys directly and leave everything else to
// equalAny before reading any value. A getter may answer differently the next
// time, so no part of a comparison may be repeated by another path.
let equalityTesters; // From expect.addEqualityTesters, which few files use.
function equalWith(testers, a, b, mode) {
  const previous = equalityTesters;
  if (testers?.length) equalityTesters = [...new Set([...(previous ?? []), ...testers])];
  try {
    return equal(a, b, mode);
  } finally {
    equalityTesters = previous;
  }
}
// Every matcher of a Vitest file compares like toEqual, not only toEqual.
let defaultMode;
function equal(a, b, mode, stack) {
  mode ??= defaultMode;
  // Avoid prototype walks until a matcher has actually been constructed.
  // Keep the flag for the lifetime of the VM, including hot reruns.
  if (hasAsymmetric && mode !== "node" && mode !== "nodeSkipPrototype") {
    const asymmetric = matchAsymmetric(a, b);
    if (asymmetric !== undefined) return asymmetric;
  }
  if (equalityTesters && mode !== "node" && mode !== "nodeSkipPrototype")
    for (const tester of equalityTesters) {
      const result = tester.call({ equals: (a, b) => equal(a, b, mode) }, a, b, equalityTesters);
      if (result !== undefined) return result;
    }
  if (!a || !b || typeof a !== "object" || typeof b !== "object")
    return is(a, b);
  stack ??= [];
  const cycle = sameCycle(a, b, stack);
  if (cycle !== undefined) return cycle;
  if (a === b) return true;
  stack.push(a, b);
  const checkPrototype = mode === "strict" || mode === "bunStrict" || mode === "node";
  if (isArray(a) && isArray(b)) {
    if (
      checkPrototype &&
      prototypeOf(a) !== prototypeOf(b)
    )
      return false;
    if (!equalArrays(a, b, mode, stack)) return false;
  } else {
    const pa = prototypeOf(a),
      pb = prototypeOf(b);
    if (checkPrototype && pa !== pb) return false;
    if (
      pa === Object.prototype &&
      pb === Object.prototype &&
      !isArray(a) &&
      !isArray(b)
    ) {
      if (!equalObjects(a, b, mode, stack)) return false;
    } else if (!equalAny(a, b, mode, stack)) return false;
  }
  stack.pop();
  stack.pop();
  return true;
}
// Keep indexed loads separate from named property loads for JavaScriptCore.
// Identical objects still need the ancestor check, even in a dense array.
function equalArrays(a, b, mode, stack) {
  const n = a.length;
  // Bun's loose comparison treats absent indices like undefined. The
  // enumerable-key walker also handles sparse arrays and extra properties.
  if (n !== b.length) return mode === "bun" && equalAny(a, b, mode, stack);
  if (!dense(a, n) || !dense(b, n)) return equalAny(a, b, mode, stack);
  for (let i = 0; i < n; i++) {
    const left = a[i],
      right = b[i];
    if (typeof left !== "object" && typeof right !== "object") {
      if (!is(left, right)) return false;
    } else if (!equal(left, right, mode, stack)) return false;
  }
  return true;
}
function equalObjects(a, b, mode, stack) {
  const keys = keysOf(a);
  if (
    !sameKeys(keys, keysOf(b)) ||
    symbolsOf(a).length ||
    symbolsOf(b).length
  )
    return equalAny(a, b, mode, stack);
  // JSC can use the enumerator to read the current property directly.
  // Stop at inherited keys or if a getter changed the enumeration order.
  let i = 0;
  for (const key in a) {
    if (i === keys.length || key !== keys[i]) break;
    i++;
    const left = a[key],
      right = b[key];
    if (typeof left !== "object" && typeof right !== "object") {
      if (!is(left, right)) return false;
    } else if (!equal(left, right, mode, stack)) return false;
  }
  // Finish from the original key list without repeating earlier getters.
  for (; i < keys.length; i++) {
    const key = keys[i];
    if (!equal(a[key], b[key], mode, stack)) return false;
  }
  return true;
}
class UnsupportedComparison extends Error {}
// Neither check below runs a trap. A revoked proxy has lost its target, but
// Array.isArray still refuses it, as the specification requires.
function isProxy(value) {
  if (systemCall("proxy", value)) return true;
  if (value === null || (typeof value !== "object" && typeof value !== "function")) return false;
  try { isArray(value); return false; } catch { return true; }
}
const lazyMethods = new WeakSet();
const boxedTags = new Set(["[object Number]", "[object String]", "[object Boolean]"]);
const blobTags = new Set(["[object Blob]", "[object File]"]);
// Node keeps the bytes of a Blob out of reach of toEqual, so Vitest matches
// any two of the same size and type. Report different contents instead.
function sameBlob(a, b, bun) {
  const { bytesOf } = getBlobs();
  const left = bytesOf(a),
    right = bytesOf(b);
  // A DOM has its own Blob class, whose contents are only readable later.
  if (!left || !right)
    throw new UnsupportedComparison("Unsupported object in toEqual");
  if (left.length !== right.length || a.type !== b.type || a.name !== b.name)
    return false;
  if (!bun && a.lastModified !== b.lastModified) return false;
  for (let i = 0; i < left.length; i++)
    if (left[i] !== right[i]) return false;
  return true;
}
// These untagged host classes keep state in private fields, where Node has
// enumerable symbols. Comparing only their visible keys could pass falsely.
const opaqueHosts = new Set([
  "AsyncResource", "AsyncLocalStorage", "BlockList", "Channel", "Console",
  "FileType", "MockTimers", "MockTracker", "Timeout",
]);
// Vitest compares ordinary instances by their enumerable own keys alone.
function ordinary(value) {
  if (
    Object.prototype.toString.call(value) !== "[object Object]" ||
    "asymmetricMatch" in value
  )
    return false;
  for (
    let proto = prototypeOf(value);
    proto && proto !== Object.prototype;
    proto = prototypeOf(proto)
  ) {
    const type = Object.getOwnPropertyDescriptor(proto, "constructor")?.value;
    if (
      typeof type === "function" && (type === decoders?.StringDecoder ||
        (opaqueHosts.has(type.name) && Function.prototype.toString.call(type).includes("#")))
    )
      return false;
  }
  return true;
}
// Iterating these host classes shows their whole state.
const entryTags = new Set(["[object Headers]", "[object URLSearchParams]", "[object FormData]"]);
function isDOMNode(value) {
  return typeof value.nodeType === "number" && typeof value.nodeName === "string" &&
    typeof value.isEqualNode === "function";
}
function equalAny(a, b, mode, stack) {
  const node = mode === "node" || mode === "nodeSkipPrototype";
  const bun = mode === "bun" || mode === "bunStrict";
  const strict = mode === "strict" || mode === "bunStrict" || node;
  const vitest = mode === "vitest";
  const pa = prototypeOf(a),
    pb = prototypeOf(b);
  const isSubset = mode === "subset" || mode === "jestSubset";
  const isSpecialSubset = (v) =>
    v instanceof Date ||
    (mode !== "jestSubset" && v instanceof RegExp) ||
    v instanceof Set || v instanceof Map ||
    v instanceof Error || ArrayBuffer.isView(v) || v instanceof ArrayBuffer ||
    boxedTags.has(Object.prototype.toString.call(v)) ||
    blobTags.has(Object.prototype.toString.call(v));
  if (
    isSubset &&
    (pb === Object.prototype || pb === null || isArray(b) || (pb === pa && !isSpecialSubset(b)))
  ) {
    if (isArray(b) && (!isArray(a) || a.length !== b.length))
      return false;
    for (const key of ownKeys(b))
      if (
        enumerable(b, key) &&
        (!(key in a) || !equal(a[key], b[key], mode, stack))
      )
        return false;
    return true;
  }
  const dom = !node && !bun && globalThis.__bloodtest_dom__;
  if (dom && isDOMNode(a) && isDOMNode(b)) return a.isEqualNode(b);
  // The package's own classes run here as they do in Vitest, so their visible
  // state is the same. Compare it the same way.
  const window = dom && dom.owns(a) && dom.owns(b);
  if (isArray(a)) {
    if (!isArray(b) || (mode !== "bun" && a.length !== b.length)) return false;
  } else if (isArray(b)) return false;
  else if (node || (a instanceof Error && b instanceof Error)) {
    if (!node && pa !== pb) return false;
    if (!sameNodeValue(a, b, mode, stack, equal, sameEntries)) return false;
  } else if (ArrayBuffer.isView(a) || ArrayBuffer.isView(b)) {
    if (pa !== pb || !ArrayBuffer.isView(a) || !ArrayBuffer.isView(b)) return false;
    // Typed-array indices are enumerable. The normal walker compares
    // elements (including NaN and signed zero) and any custom properties.
    // DataView has no indexed keys, so compare just its visible bytes.
    if (a instanceof DataView || b instanceof DataView) {
      if (!sameNodeValue(a, b, mode, stack, equal, sameEntries)) return false;
    } else if (a.length !== b.length) return false;
  } else if (a instanceof ArrayBuffer || b instanceof ArrayBuffer) {
    if (pa !== pb || !sameNodeValue(a, b, mode, stack, equal, sameEntries)) return false;
  } else if (
    (pa !== Object.prototype && pa !== null) ||
    (pb !== Object.prototype && pb !== null)
  ) {
    const tag = Object.prototype.toString.call(a),
      otherTag = Object.prototype.toString.call(b);
    // Another realm has its own Date and RegExp. Vitest only looks at the tag.
    const date = (value, tag) => value instanceof Date || (vitest && tag === "[object Date]");
    const regexp = (value, tag) => value instanceof RegExp || (vitest && tag === "[object RegExp]");
    if (date(a, tag) || date(b, otherTag))
      return date(a, tag) && date(b, otherTag) && (bun ? +a === +b : is(+a, +b));
    if (regexp(a, tag) || regexp(b, otherTag))
      return regexp(a, tag) && regexp(b, otherTag) && String(a) === String(b);
    if (
      a instanceof Set ||
      b instanceof Set ||
      a instanceof Map ||
      b instanceof Map
    ) {
      // A collection is matched in full, even inside toMatchObject.
      if (
        pa !== pb ||
        a.size !== b.size ||
        !sameEntries(a, b, bun || vitest ? mode : strict ? "strict" : undefined, stack)
      )
        return false;
    } else if (boxedTags.has(tag) || boxedTags.has(otherTag)) {
      if (tag !== otherTag || !is(a.valueOf(), b.valueOf())) return false;
      // Only Bun continues with any properties added to the wrapper.
      if (!bun) return true;
    } else if (window || (vitest && entryTags.has(tag))) {
      if (tag !== otherTag) return false;
      if (tag === "[object URL]") return a.href === b.href;
      if (Symbol.iterator in a && Symbol.iterator in b &&
          (a.constructor !== b.constructor || !equal([...a], [...b], mode, stack)))
        return false;
    } else if (blobTags.has(tag) && tag === otherTag) {
      if (!sameBlob(a, b, bun)) return false;
    } else if (!bun && (blobTags.has(tag) || blobTags.has(otherTag))) {
      return false;
    } else {
      // Both the host URL and jsdom's URL keep their state off enumerable keys.
      const domURL = globalThis.__bloodtest_dom__ && globalThis.jsdom?.window?.URL;
      const isURL = (value) => (urls && value instanceof urls.URL) ||
        (typeof domURL === "function" && value instanceof domURL);
      const left = isURL(a), right = isURL(b);
      if (left || right) return left && right && a.href === b.href;
      // Vitest compares two iterables by their items, not by their keys.
      if (
        !vitest || !ordinary(a) || !ordinary(b) ||
        (Symbol.iterator in a && Symbol.iterator in b)
      )
        throw new UnsupportedComparison("Unsupported object in toEqual");
    }
  }
  // Object.keys already excludes non-enumerable string keys. Matching
  // positions are common for arrays and objects built from the same schema.
  const keys = keysOf(a),
    other = keysOf(b);
  if (strict && keys.length !== other.length) return false;
  let consumed = 0;
  for (let i = 0; i < keys.length; i++) {
    const key = keys[i];
    const left = a[key];
    if (key !== other[i] && !enumerable(b, key)) {
      if (strict || left !== undefined) return false;
      continue;
    }
    const right = b[key];
    if (typeof left !== "object" && typeof right !== "object") {
      if (!is(left, right)) return false;
    } else if (!equal(left, right, mode, stack)) return false;
    consumed++;
  }
  // Read a getter only once. Loose equality permits a missing key only
  // when the corresponding property is explicitly undefined.
  if (consumed !== other.length) {
    if (strict) return false;
    for (const key of other)
      if (!enumerable(a, key) && b[key] !== undefined) return false;
  }
  for (const key of symbolsOf(a)) {
    if (!enumerable(a, key)) continue;
    const left = a[key];
    // Vitest counts a symbol key, but never matches an undefined value.
    if (vitest && left === undefined) return false;
    if (!enumerable(b, key)) {
      if (strict || left !== undefined) return false;
    } else if (!equal(left, b[key], mode, stack)) return false;
  }
  for (const key of symbolsOf(b)) {
    if (
      enumerable(b, key) &&
      !enumerable(a, key) &&
      (strict || vitest || b[key] !== undefined)
    )
      return false;
  }
  return true;
}
function isDeepStrictEqual(a, b, skipPrototype = false) {
  if (typeof skipPrototype !== "boolean")
    throw TypeError("isDeepStrictEqual requires a boolean skipPrototype");
  return equal(a, b, skipPrototype ? "nodeSkipPrototype" : "node");
}
function numeric(x) {
  if (typeof x !== "number" && typeof x !== "bigint")
    throw TypeError("Comparison requires numbers or bigints");
  return x;
}
function isPattern(x) {
  return typeof x === "string" || x instanceof RegExp;
}
function matches(text, pattern) {
  // Never consume or inherit the caller's lastIndex for a global/sticky regex.
  if (typeof pattern === "string") return text.includes(pattern);
  if (pattern.global || pattern.sticky) pattern = new RegExp(pattern);
  return pattern.test(text);
}
function satisfies(value, predicate) {
  if (
    typeof predicate !== "function" ||
    Object.prototype.toString.call(predicate).endsWith("GeneratorFunction]")
  )
    throw TypeError("toSatisfy requires a predicate");
  const result = predicate(value);
  if (typeof result?.then === "function")
    throw TypeError("toSatisfy requires a synchronous predicate");
  return Boolean(result);
}
function oneOf(value, choices) {
  // Vitest treats an empty list or set as unconstrained.
  if (isArray(choices))
    return !choices.length || choices.some((item) => equal(value, item));
  if (choices instanceof Set)
    return (
      !choices.size ||
      choices.has(value) ||
      [...choices].some((item) => equal(value, item))
    );
  throw TypeError("toBeOneOf requires an array or Set");
}
function closeTo(value, expected, precision = 2) {
  if (typeof expected !== "number" || !Number.isInteger(precision))
    throw TypeError("toBeCloseTo requires numbers and an integer precision");
  return (
    typeof value === "number" &&
    (value === expected || Math.abs(value - expected) < 0.5 * 10 ** -precision)
  );
}
class Match {
  constructor(x, neg, track, message) {
    this.track = track;
    this.x = x;
    this.neg = neg;
    this.message = message;
  }
  get not() {
    return new Match(this.x, !this.neg, this.track, this.message);
  }
  get resolves() {
    return new PromiseMatch(this, false);
  }
  get rejects() {
    const input = this.x;
    // Invoke once, even when multiple assertions share this rejects chain.
    const match =
      typeof input === "function"
        ? new Match(input(), this.neg, this.track, this.message)
        : this;
    return new PromiseMatch(match, true);
  }
  check(ok, method, expected) {
    if (Boolean(ok) === this.neg) {
      const prefix = (this.message ? this.message + ": " : "") + "expected ";
      const actual = show(this.x), wanted = show(expected);
      const phrase = (this.neg ? " not " : " ") + method + " ";
      const error = Error(prefix + actual + phrase + wanted);
      if (["toBe", "toEqual", "toStrictEqual", "toMatchObject"].includes(method))
        comparison(error, actual, phrase, wanted);
      // A Jest failing test may consume assertion failures, never loader
      // or capability errors. Mock matchers forward the same tracker.
      this.track?.mismatch?.(error);
      throw error;
    }
  }
  toBeInstanceOf(x) {
    this.check(this.x instanceof x, "to be instance of", x.name);
  }
  toHaveProperty(path, expected) {
    const keys = isArray(path)
      ? path
      : path
          .replace(/\[(\d+)\]/g, (_, i, pos) => (pos ? "." : "") + i)
          .split(".");
    if (!keys.length)
      throw TypeError("toHaveProperty requires a non-empty path");
    let value = this.x;
    for (const key of keys) {
      if (key === undefined) throw TypeError("Invalid property path");
      if (value == null || !(key in Object(value)))
        return this.check(false, "to have property", path);
      value = value[key];
    }
    this.check(
      arguments.length === 1 || equal(value, expected),
      "to have property",
      path,
    );
  }
  toMatchObject(x) {
    if (!this.x || !x || typeof this.x !== "object" || typeof x !== "object")
      throw TypeError("toMatchObject requires two objects");
    this.check(equal(this.x, x, "subset"), "toMatchObject", x);
  }
  toBe(x) {
    this.check(Object.is(this.x, x), "toBe", x);
  }
  toEqual(x) {
    this.check(equal(this.x, x), "toEqual", x);
  }
  toStrictEqual(x) {
    this.check(equal(this.x, x, "strict"), "toStrictEqual", x);
  }
  toBeTruthy() {
    this.check(this.x, "to be truthy", true);
  }
  toBeFalsy() {
    this.check(!this.x, "to be falsy", false);
  }
  toBeDefined() {
    this.check(this.x !== undefined, "to be defined", true);
  }
  toBeUndefined() {
    this.toBe(undefined);
  }
  toBeNull() {
    this.toBe(null);
  }
  toBeNullable() {
    this.check(this.x == null, "to be nullable", true);
  }
  toBeTypeOf(type) {
    if (
      ![
        "bigint",
        "boolean",
        "function",
        "number",
        "object",
        "string",
        "symbol",
        "undefined",
      ].includes(type)
    )
      throw TypeError("toBeTypeOf requires a typeof result");
    this.check(typeof this.x === type, "to be type of", type);
  }
  toSatisfy(predicate, message) {
    this.check(
      satisfies(this.x, predicate),
      "to satisfy",
      message ?? predicate,
    );
  }
  toBeOneOf(choices) {
    this.check(oneOf(this.x, choices), "to be one of", choices);
  }
  toBeNaN() {
    this.check(Number.isNaN(this.x), "to be", NaN);
  }
  toBeGreaterThan(x) {
    this.check(numeric(this.x) > numeric(x), ">", x);
  }
  toBeLessThan(x) {
    this.check(numeric(this.x) < numeric(x), "<", x);
  }
  toBeGreaterThanOrEqual(x) {
    this.check(numeric(this.x) >= numeric(x), ">=", x);
  }
  toBeLessThanOrEqual(x) {
    this.check(numeric(this.x) <= numeric(x), "<=", x);
  }
  toBeCloseTo(x, p = 2) {
    if (typeof this.x !== "number")
      throw TypeError("toBeCloseTo requires numbers and an integer precision");
    this.check(closeTo(this.x, x, p), "to be close to", x);
  }
  toHaveLength(x) {
    const length = this.x?.length;
    if (typeof length !== "number" || !Number.isSafeInteger(x) || x < 0)
      throw TypeError("toHaveLength needs a length and a non-negative integer");
    this.check(length === x, "to have length", x);
  }
  toContain(x) {
    const value = this.x;
    if (typeof Node === "function" && value instanceof Node) {
      if (!(x instanceof Node)) throw TypeError("Expected a DOM node");
      return this.check(value.contains(x), "to contain node", x);
    }
    if (typeof DOMTokenList === "function" && value instanceof DOMTokenList) {
      if (typeof x !== "string") throw TypeError("Expected a class name");
      return this.check(value.contains(x), "to contain class", x);
    }
    if (typeof value === "string" && typeof x !== "string")
      throw TypeError("String containment requires a string");
    if (value instanceof Set) return this.check(value.has(x), "to contain", x);
    if (typeof value?.includes === "function")
      return this.check(value.includes(x), "to contain", x);
    if (typeof value?.[Symbol.iterator] !== "function")
      throw TypeError("Expected a string, iterable or DOM node");
    for (const item of value)
      if (item === x) return this.check(true, "to contain", x);
    this.check(false, "to contain", x);
  }
  toContainEqual(x) {
    for (const item of this.x)
      if (equal(item, x)) return this.check(true, "to contain equal", x);
    this.check(false, "to contain equal", x);
  }
  toMatch(x) {
    if (typeof this.x !== "string" || !isPattern(x))
      throw TypeError("toMatch requires text and a string or RegExp pattern");
    this.check(matches(this.x, x), "to match", x);
  }
  toMatchInlineSnapshot(snapshot) {
    if (updateInline) return updateInline("toMatchInlineSnapshot", this, [...arguments]);
    if (this.neg || arguments.length !== 1 || typeof snapshot !== "string")
      throw TypeError(
        "Expected a single inline snapshot string without negation",
      );
    checkInlineSnapshot(this.x, snapshot);
  }
  toThrowErrorMatchingInlineSnapshot(...args) {
    if (updateInline) return updateInline("toThrowErrorMatchingInlineSnapshot", this, args);
    const fn = this.x;
    if (typeof fn !== "function")
      throw TypeError("Expected a throwing function");
    try {
      fn();
    } catch (error) {
      return new Match(error, this.neg, this.track, this.message).toMatchInlineSnapshot(
        ...args,
      );
    }
    throw Error("Expected function to throw for inline snapshot");
  }
  toThrowError(x) {
    this.toThrow(x);
  }
  toThrow(x) {
    const fn = this.x;
    if (typeof fn !== "function")
      throw TypeError("toThrow requires a function");
    if (
      x !== undefined &&
      typeof x !== "function" &&
      !(x instanceof Error) &&
      !(x instanceof Asymmetric) &&
      !isPattern(x)
    )
      throw TypeError("toThrow needs an error, constructor, string or RegExp");
    if (typeof x === "function") Reflect.construct(Object, [], x);
    let match = false;
    try {
      fn();
    } catch (e) {
      if (x === undefined) match = true;
      else if (typeof x === "function") match = e instanceof x;
      else if (x instanceof Asymmetric) match = x.asymmetricMatch(e);
      else if (x instanceof Error) match = isDeepStrictEqual(e, x);
      else match = matches(String(e?.message ?? e), x);
    }
    this.check(match, "to throw", x);
  }
}
class PromiseMatch {
  constructor(match, rejects) {
    if (matcherNames) installPromiseMatchers();
    this.match = match;
    this.rejectsExpected = rejects;
  }
  get not() {
    return new PromiseMatch(this.match.not, this.rejectsExpected);
  }
}
const matchers = () => namesOf(Match.prototype).filter((name) => name.startsWith("to"));
// Await and Promise.resolve observe a subclass through its then method.
// Derived promises are ordinary promises with normal rejection handling.
class AssertionPromise extends Promise {
  static get [Symbol.species]() {
    return Promise;
  }
  then(ok, fail) {
    this.observed = true;
    return super.then(ok, fail);
  }
}
// Replaces the inline snapshot checks of plain globals for --update.
let updateInline;
const mocks = createMockApi(Match, equal, UnsupportedComparison);
// Snapshot the built-in matcher names before tests can change the prototype.
// Install their promise wrappers once per VM, on the first resolves or rejects.
const defineMatcher = Object.defineProperty;
let matcherNames = matchers();
function installPromiseMatchers() {
  for (let i = 0; i < matcherNames.length; i++) {
    const name = matcherNames[i];
    defineMatcher(PromiseMatch.prototype, name, {
      value: promiseMatcher(name),
      configurable: true,
      enumerable: true,
      writable: true,
    });
  }
  matcherNames = undefined;
}
function promiseMatcher(name, custom, word = name) {
  return function (...args) {
    const { match, rejectsExpected } = this;
    const then = match.x?.then;
    if (typeof then !== "function")
      throw TypeError(
        (rejectsExpected ? "rejects" : "resolves") + " requires a promise",
      );
    // Read then once, and let Promise guard against repeated settlement.
    const input = new Promise((resolve, reject) => {
      then.call(match.x, resolve, reject);
    });
    function check(value) {
      if (
        name === "toThrow" ||
        name === "toThrowError" ||
        name === "toThrowErrorMatchingInlineSnapshot"
      ) {
        if (rejectsExpected) {
          const reason = value;
          value = () => {
            throw reason;
          };
        } else if (typeof value !== "function") value = () => {};
      }
      const settled = new Match(value, match.neg, match.track, match.message);
      return custom ? custom(settled, ...args) : settled[name](...args);
    }
    function wrong(value) {
      const message = rejectsExpected
        ? "expected promise to reject, but it resolved with "
        : "expected promise to resolve, but it rejected with ";
      throw Error((match.message ? match.message + ": " : "") + message + show(value));
    }
    return match.track(
      rejectsExpected ? input.then(wrong, check) : input.then(check, wrong),
      "expect(actual)." + (rejectsExpected ? "rejects." : "resolves.") + (match.neg ? "not." : "") +
        word + (args.length ? "(expected)" : "()"),
    );
  };
}
// The session of a global setup outlives the execution that started it. Its
// functions still use the console of that execution.
let runHostPhase, hostReport;
function execute(filter, factories, links, selector, trackContext, entryPath, bunPaths, resolveModule, configRequest, expandGraph) {
  equalityTesters = undefined;
  if (trackContext)
    asyncHooks ??= createAsyncHooks((source) => {
      const module = {};
      compileLibrary("module", compileSource("function", "module.exports = " + source))(module);
      return module.exports;
    });
  const selectedFramework = links.framework;
  const jestSettings = links.jest;
  const rstestSettings = links.rstest;
  const settings = links.vitest;
  const testIds = links.testIds;
  const coverage = links.coverage;
  const host = links.host;
  const update = links.update;
  if (settings || selectedFramework || testIds || update || coverage) links = links.links;
  // Only the module loader prefixes the entry with a virtual setup module.
  const setupPrefix = "bloodtest:setup:";
  let testPath = (settings || jestSettings || rstestSettings) && entryPath.startsWith(setupPrefix)
    ? entryPath.slice(setupPrefix.length)
    : entryPath;
  const state = Object.create(null);
  mocks.beginTimers(state);
  const realSleep = setTimeout;
  abortTimer = state.abortTimer;
  state.workerAlive = Boolean(settings);
  const emptyReport = () => ({
    passed: 0,
    failed: 0,
    skipped: 0,
    errors: [],
    logs: [],
    reads: [],
  });
  let report = emptyReport();
  const snapshotUse = update && ((jest, item) => {
    const found = (report.snapshots ??= { jest, uses: [] });
    found.jest = jest;
    found.uses.push(item);
  });
  function forgetSnapshots(name) {
    if (report.snapshots) report.snapshots.uses = report.snapshots.uses.filter((item) => item.test !== name);
  }
  let plainSnapshots;
  updateInline = update && ((method, match, args) => {
    if (match.neg) throw Error("Snapshot matchers cannot be used with not");
    if (bun || rstest) throw Error("--update does not support the snapshots of this test runner");
    const text = args.at(-1);
    // Vitest prints a thrown value, Jest its message. Plain globals name neither.
    if (method.startsWith("toThrow")) {
      if (args.length < 2 || typeof text !== "string")
        throw Error("--update cannot tell whether this snapshot belongs to Vitest or Jest. " +
          "Import expect from vitest or @jest/globals, or select --framework");
    }
    const jest = method.startsWith("toThrow") && !text.trim().startsWith("[");
    plainSnapshots ??= {};
    (plainSnapshots[jest] ??= createJestSnapshots(
      { equal, Asymmetric, getFS: () => framework("node:fs"), getPath: () => testPath, snapshotUse, checkInline: jest ? undefined : checkInlineSnapshot, RealError },
      new WeakMap(), (error) => error, [], !jest,
    )).match(method, match.x, args, "", { currentTestName: activeName });
  });
  if (coverage) report.counts = globalThis.__bloodtest_coverage__ = [];
  let pending;
  let acceptingAssertions = false;
  function expect(x) {
    return new Match(x, false, track);
  }
  // Vitest 5 fails a test that drops the promise of an assertion.
  let droppedAssertions = false;
  const dropped = (label) => Error("Promise returned by `" + label + "` was not awaited. This assertion is " +
    "asynchronous and must be awaited; otherwise, it is not guaranteed to complete before the test finishes:\n\nawait " + label);
  function unawaited(label) {
    if (!acceptingAssertions)
      throw Error("Promise assertions require a running test or hook");
    const promise = { observed: false };
    (pending ??= []).push({ promise, outcome: { error: dropped(label) } });
    return () => { promise.observed = true; };
  }
  function track(assertion, label) {
    // Observe rejection immediately, even while the callback awaits other work.
    const promise = new AssertionPromise((ok, fail) =>
      assertion.then(ok, fail),
    );
    const outcome = Promise.prototype.then.call(
      promise,
      undefined,
      (error) => ({
        error,
      }),
    );
    if (!acceptingAssertions)
      throw Error("Promise assertions require a running test or hook");
    (pending ??= []).push({ promise, outcome, label });
    return promise;
  }
  async function finish(value) {
    let failure, result;
    try {
      result = await value;
    } catch (error) {
      // A skip must not hide an unobserved, failing promise assertion.
      if (!vitest?.isSkip(error)) throw error;
      result = error;
    } finally {
      // Assertions can enqueue further assertions while settling. Drain them
      // even if the callback threw, without masking its original error.
      if (pending) {
        for (const { promise, outcome, label } of pending) {
          const settled = await outcome;
          if (!promise.observed)
            failure ??= settled ?? (droppedAssertions && label && activeName !== undefined
              ? { error: dropped(label) } : undefined);
        }
        pending = undefined;
      }
      acceptingAssertions = false;
    }
    if (failure) throw failure.error;
    if (vitest?.isSkip(result)) throw result;
    if (typeof result === "function") return result;
  }
  function invoke(fn) {
    let value;
    acceptingAssertions = true;
    try {
      value = asyncHooks ? asyncHooks.invoke(fn) : fn();
    } catch (error) {
      if (!pending) {
        acceptingAssertions = false;
        throw error;
      }
      return finish(Promise.reject(error));
    }
    // Leave ordinary synchronous tests on the fast path. Only await reads then.
    if (
      pending ||
      (value && (typeof value === "object" || typeof value === "function"))
    )
      return finish(value);
    acceptingAssertions = false;
  }
  // Like Vitest, judge the time after a callback settles. The host ends
  // callbacks that never do.
  function timed(fn, limit, kind) {
    // Measure real elapsed time regardless of fake timers or wall clock changes.
    if (!settings && !limit) return invoke(fn);
    const start = settings ? beginCallback(limit) : hostTime();
    if (!limit) return invoke(fn);
    const linked = linkTime;
    const check = (value) => {
      if (hostTime() - start - (linkTime - linked) >= limit)
        throw Error(kind + " timed out in " + limit + "ms.");
      return value;
    };
    const work = invoke(fn);
    return work ? work.then(check) : check();
  }
  const invokeTest = (fn) => timed(fn, vitest?.timeout(fn) ?? settings?.testTimeout, "Test");
  const invokeHook = (fn) =>
    timed(fn, vitest?.timeout(fn) ?? mocks.config?.hookTimeout ?? settings?.hookTimeout, "Hook");
  // Vitest unwinds the hooks of a suite in reverse unless told otherwise.
  const unwind = (hooks) =>
    settings?.hooks === "stack" ? hooks.slice().reverse() : hooks;
  const unwindCleanups = (list) =>
    settings?.hooks === "list" ? list : list.reverse();
  function log(...args) {
    (hostReport ?? report).logs.push(
      args.map((x) => (typeof x === "string" ? x : show(x))).join(" "),
    );
  }
  const console = { log, error: log, warn: log, info: log, debug: log };
  // Build the other methods when a test first calls one of them.
  for (const key of ["assert", "clear", "count", "countReset", "dir", "dirxml", "group",
    "groupCollapsed", "groupEnd", "table", "time", "timeEnd", "timeLog", "trace"])
    console[key] = (...args) => framework("node:console")[key](...args);
  for (const key of keysOf(console).slice(5)) lazyMethods.add(console[key]);
  writeOutput = log;
  outputStream = (fd) => {
    outputs ??= [];
    if (!outputs[fd]) {
      const { Writable } = framework("node:stream");
      const stream = new Writable({
        write(bytes, encoding, done) {
          writeOutput(bytes.toString().replace(/\r?\n$/, ""));
          done();
        },
      });
      stream.fd = fd;
      stream._isStdio = true;
      outputs[fd] = stream;
    }
    return outputs[fd];
  };
  function suite(name, skip) {
    return {
      name,
      skip,
      runnable: 0,
      skipped: 0,
      items: [],
      beforeEach: [],
      afterEach: [],
      beforeAll: [],
      afterAll: [],
    };
  }
  let current = suite("", false);
  let collecting = true;
  function checkCallback(fn, args = 0, skip = false) {
    if (!collecting)
      throw Error("Cannot register tests, suites or hooks after collection");
    if (!skip) validateCallback(fn, args);
  }
  function validateCallback(fn, args) {
    if (typeof fn !== "function" || fn.length > args)
      throw TypeError(
        args
          ? "each callback requires more arguments than the row provides"
          : "Only zero-argument test callbacks are supported",
      );
    if (Object.prototype.toString.call(fn).endsWith("GeneratorFunction]"))
      throw TypeError("Generator callbacks are unsupported");
  }
  function add(name, fn, skip) {
    checkCallback(fn, 0, skip);
    const title = name;
    name = current.name + name;
    if (skip || current.skip || (filter && !name.includes(filter))) {
      current.skipped++;
      return;
    }
    current.items.push({ name, fn, title });
    current.runnable++;
  }
  function test(name, fn) {
    add(name, fn, false);
  }
  test.skip = test.todo = (name) => add(name, null, true);
  const it = test;
  // Start async callbacks one at a time after the module has registered its
  // siblings. A single current suite can then span every await in a callback.
  let pendingGroups;
  function group(name, fn, skip) {
    checkCallback(fn);
    const parent = current;
    const child = suite(parent.name + name + " > ", parent.skip || skip);
    child.title = name;
    child.parent = parent;
    parent.items.push(child);
    if (testIds) {
      child.titles = [...(parent.titles ?? []), title(name)];
      child.cases = [];
      (parent.cases ?? cases).push(child.cases);
    }
    if (Object.prototype.toString.call(fn) === "[object AsyncFunction]") {
      (pendingGroups ??= []).push({ child, fn });
      return;
    }
    current = child;
    try {
      if (fn()?.then) throw Error("async describe is unsupported");
    } finally {
      parent.runnable += child.runnable;
      parent.skipped += child.skipped;
      current = parent;
    }
  }
  async function collectGroups() {
    const root = current;
    try {
      // The iterator also visits nested suites appended during collection.
      for (const { child, fn } of pendingGroups) {
        current = child;
        await fn();
        // Ancestors already finished collecting their synchronous children.
        for (let parent = child.parent; parent; parent = parent.parent) {
          parent.runnable += child.runnable;
          parent.skipped += child.skipped;
        }
      }
    } finally {
      current = root;
      pendingGroups = undefined;
    }
  }
  function describe(name, fn) {
    group(name, fn, false);
  }
  describe.skip = (name, fn) => group(name, fn, true);
  // Only --test-ids replaces the registration functions. Record every leaf in
  // source order, including repeated titles and tests that never run.
  let cases, outcomes, recordedCases;
  const recordCase = testIds
    ? (titles, status) => {
        const entry = { titles: titles.map(title), status };
        recordedCases.push(entry);
        return entry;
      }
    : undefined;
  if (testIds) {
    cases = [];
    outcomes = new Map();
    recordedCases = [];
    const addTest = add;
    add = (name, fn, skip) => {
      const target = current, count = target.items.length;
      addTest(name, fn, skip);
      (target.cases ?? cases).push({
        titles: [...(target.titles ?? []), title(name)],
        item: target.items.length > count ? target.items[count] : undefined,
      });
    };
  }
  function title(name) {
    return typeof name === "function" ? name.name || "<anonymous>" : String(name);
  }
  function reportWithIds() {
    // A file that failed to load never selected its tests.
    const listed = collecting ? [] : cases.flat(Infinity);
    const selected = new Set();
    const visit = (s) => {
      for (const item of s.items) if (item.items) visit(item); else selected.add(item);
    };
    visit(current);
    // Focus filters remove items after registration. A selected test blocked
    // by a beforeAll failure counts as failed, just like in the totals.
    const titles = [];
    const statuses = [];
    for (const c of listed) {
      titles.push(c.titles);
      statuses.push(!selected.has(c.item) ? "skipped" : (outcomes.get(c.item) ?? "failed"));
    }
    if (!collecting) {
      for (const c of recordedCases) {
        titles.push(c.titles);
        statuses.push(c.status);
      }
    }
    // The host maps path:line: in diagnostics to the source. Escape the colons
    // so that a title with the same text stays exact.
    const names = JSON.stringify(titles).replaceAll(":", "\\u003a");
    return JSON.stringify({ ...report, statuses }).slice(0, -1) + ',"titles":' + names + "}";
  }
  // Vitest displays object fields with quoted strings and signed zero.
  // Only $ substitutions use the default 40-character display limit.
  function eachDisplay(value, limit = Infinity, parents = []) {
    if (typeof value === "string") {
      const text = value.replace(/['\x00-\x1f]/g, c =>
        c === "'" ? "\\'" : JSON.stringify(c).slice(1, -1));
      return "'" + (text.length > limit - 2 ? text.slice(0, limit - 3) + "…" : text) + "'";
    }
    if (Object.is(value, 0)) return "+0";
    if (typeof value === "function") return value.name ? `[Function ${value.name}]` : "[Function]";
    if (value instanceof Date) return isNaN(+value) ? "Invalid Date" : value.toISOString();
    if (value === null || typeof value !== "object" || value instanceof RegExp || value instanceof Error)
      return show(value);
    const array = isArray(value);
    if (!array && prototypeOf(value) !== Object.prototype && prototypeOf(value) !== null)
      return inspectValue(value, { compact: true, breakLength: Infinity });
    if (parents.includes(value)) return "[Circular]";
    const keys = keysOf(value);
    if (!keys.length) return array ? "[]" : "{}";
    parents.push(value);
    const items = keys.map(key => {
      const item = eachDisplay(value[key], Infinity, parents);
      if (array) return item;
      return (/^[\w$]+$/.test(key) ? key : eachDisplay(key)) + ": " + item;
    });
    parents.pop();
    let text = items.join(", ");
    if (text.length + 4 > limit) {
      // Keep whole fields when there is room for the omitted item count.
      let prefix = "";
      for (let i = 0; i < items.length; i++) {
        prefix += (i ? ", " : "") + items[i];
        const shorter = prefix + ", …(" + (items.length - i - 1) + ")";
        if (shorter.length + 4 > limit) break;
        text = shorter;
      }
    }
    if (text.length + 4 >= limit)
      return array ? `[ Array(${value.length}) ]`
        : `{ Object (${keys.slice(0, 2).join(", ")}${keys.length > 2 ? ", ..." : ""}) }`;
    return array ? `[ ${text} ]` : `{ ${text} }`;
  }
  function vitestEachTitle(template, args, index) {
    const first = args[0];
    const object = first != null && typeof first === "object" && !isArray(first);
    // Vitest 3 counts percent signs after index substitution. Unknown tokens
    // such as %p reserve a row value but leave it for format's trailing args.
    const trailing = template.includes("%p");
    let pos = 0, count = 0;
    const formatted = template.replace(/%[%#$sifdjoOc]?|\$([$\w.]+)/g, (token, path) => {
      if (path) {
        const numeric = /^\d+$/.test(path);
        if (!object && !numeric) return token;
        let value = object ? path.split(".").reduce((v, k) => v?.[k], first) : undefined;
        if (numeric && value === undefined) value = args[path];
        if (typeof value === "string" && !settings?.quoteEachStrings) {
          if (value.length <= 40) return value;
          const end = /[\uD800-\uDBFF]/.test(value[38]) ? 38 : 39;
          return value.slice(0, end) + "…";
        }
        return eachDisplay(value, 40);
      }
      if (token === "%#") return String(index);
      if (token === "%$") return String(index + 1);
      count += token === "%%" ? 2 : 1;
      if (token === "%") return token;
      if (trailing && token === "%%") return "%";
      if (trailing && pos >= args.length) return token;
      const value = args[pos++];
      if (token === "%c") return "";
      // Vitest 4 formats each percent token with one argument, including %%.
      if (token === "%%") return "% " + (typeof value === "object" ? eachDisplay(value) : String(value));
      if (token === "%f") return Object.is(value, -0) ? "-0" : String(parseFloat(String(value)));
      if (typeof value === "bigint" && token !== "%j") return show(value);
      if (token === "%i") return String(parseInt(String(value)));
      if (token === "%d") return typeof value === "symbol" ? "NaN" : String(Number(value));
      if (token === "%s") {
        if (Object.is(value, -0)) return "-0";
        if (value === null || typeof value !== "object") return String(value);
        if (typeof value.toString === "function" && value.toString !== Object.prototype.toString)
          return String(value);
        return eachDisplay(value);
      }
      if (token === "%o" || token === "%O") return eachDisplay(value);
      return show(value);
    });
    if (!trailing || pos >= count) return formatted;
    return formatted + args.slice(pos, count).map(value =>
      " " + (typeof value === "object" ? eachDisplay(value) : String(value))).join("");
  }
  // The callback of a test.for row, for its fixtures.
  const eachSources = new WeakMap();
  function each(register, withContext = false, vitestRows = false) {
    return (rows, ...values) => (template, fn, options) => {
      if (vitestRows) {
        if (typeof template === "function") template = template.name || "<anonymous>";
        if (typeof fn !== "function") [fn, options] = [options, fn];
        if (fn === undefined) {
          fn = () => {};
          options = { ...options, todo: true };
        }
      }
      // Keep the argument order, which decides how options are read.
      const add = (name, run) => vitestRows && typeof options === "object"
        ? register(name, options, run) : register(name, run, options);
      if (vitestRows && isArray(rows) && hasOwn(rows, "raw")) {
        const keys = rows[0].trim().split("|").map(key => key.trim());
        if (!values.length || values.length % keys.length || keys.some(k => !k || /[\r\n]/.test(k)) ||
            new Set(keys).size !== keys.length || rows.length !== values.length + 1 ||
            rows.slice(1).some((separator, i) => (i + 1) % keys.length
              ? separator.trim() !== "|"
              : separator.trim() || (i + 1 < values.length && !separator.includes("\n"))))
          throw TypeError("Invalid Vitest each table");
        rows = Array.from({ length: values.length / keys.length }, (_, i) =>
          Object.fromEntries(keys.map((key, j) => [key, values[i * keys.length + j]])));
      }
      if (!isArray(rows) || (!vitestRows && !rows.length) || hasOwn(rows, "raw"))
        throw TypeError("each requires a non-empty array of rows");
      if (typeof fn !== "function") throw TypeError("each requires a callback");
      const spread = !vitestRows || rows.every(isArray);
      for (const [i, row] of rows.entries()) {
        const args = isArray(row) ? row : [row];
        // Validate the callback before the wrapper hides its arity.
        checkCallback(
          fn,
          vitestRows ? Infinity : withContext ? 2 : spread ? args.length : 1,
          register === test.skip,
        );
        let pos = 0;
        const name = vitestRows ? vitestEachTitle(template, args, i) : template.replace(
          /%[%#sifdjoO]|\$([a-zA-Z_]\w*(?:\.\w+)*)/g,
          (token, path) => {
            if (path)
              return String(path.split(".").reduce((v, k) => v?.[k], row));
            if (token === "%%") return "%";
            if (token === "%#") return String(i);
            const v = args[pos++];
            return token === "%s" ? String(v) : show(v);
          },
        );
        const isAsync = Object.prototype.toString.call(fn) === "[object AsyncFunction]";
        const run = withContext === "test"
          ? (isAsync ? async (ctx) => fn(row, ctx) : (ctx) => fn(row, ctx))
          : spread && !withContext
            ? (isAsync ? async () => fn(...args) : () => fn(...args))
            : (isAsync ? async () => fn(row) : () => fn(row));
        if (withContext === "test") eachSources.set(run, fn);
        add(name, run);
      }
    };
  }
  for (const register of [test, describe, test.skip, describe.skip])
    register.each = each(register);
  const hook = (key) => (fn) => {
    checkCallback(fn);
    current[key].push(fn);
  };
  const beforeEach = hook("beforeEach"),
    afterEach = hook("afterEach");
  const beforeAll = hook("beforeAll"),
    afterAll = hook("afterAll");
  const api = {
    get expectTypeOf() {
      types ??= loadTypes();
      return types.expectTypeOf;
    },
    test,
    it,
    describe,
    expect,
    beforeEach,
    afterEach,
    beforeAll,
    afterAll,
  };
  installAsymmetric(expect, equal);
  for (const [name, test] of Object.entries({
    toSatisfy: satisfies,
    toBeOneOf: oneOf,
    closeTo,
  })) {
    const create =
      (neg) =>
      (...args) =>
        new Asymmetric(name, (value) => test(value, ...args), neg);
    expect[name] = create(false);
    expect.not[name] = create(true);
  }
  let node, ava, mocha, paths, fs, vitest, activeName, activeChain;
  const modules = Object.create(null);
  // The runtime loads some modules for itself at startup. Finish a module
  // only when a project asks for it, so that a small file never pays for it.
  const finished = new Set();
  function nodeModule(name) {
    const value = (modules[name] ??= framework(name));
    if (value && !finished.has(name) && /^node:(?!test$|assert|fs|crypto$)/.test(name)) {
      finished.add(name);
      getExtras().complete(name, value);
    }
    return value;
  }
  loadBuiltin = (id) => {
    if (typeof id !== "string" || !framework("node:module").isBuiltin(id)) return undefined;
    return nodeModule(id.startsWith("node:") ? id : "node:" + id);
  };
  const getExtras = () => (nodeExtras ??= createNodeModules({
    internals: nodeInternals(), metadata: nodeMetadata(), load: (id) => loadBuiltin(id), defer: (fn) => realNextTick(fn),
    info: (operation) => systemCall(operation, null),
    canonicalAddress: (address) => systemCall(address)[0],
    addressBits: (address) => systemCall(address)[1],
    globMatcher: () => createGlobMatcher(),
    win32: (matchGlob) => createWin32Path(nodeInternals(), cwd, matchGlob),
    legacyURL: (url) => createLegacyURL(nodeInternals(), {
      URL: url.URL, toASCII: url.domainToASCII, formatURL: url.format,
      querystring: loadBuiltin("node:querystring"),
    }),
    readline: (tools) => createReadline(tools, {
      EventEmitter: nodeEvents().EventEmitter, StringDecoder: nodeDecoders().StringDecoder,
      inspect: loadBuiltin("node:util").inspect, promisify: loadBuiltin("node:util").promisify,
    }),
    v8: (tools) => createV8(tools, {
      Buffer: getBuffer(), heapCall, flags: engineFlags, totalMemory: () => systemCall("machine", null)[2],
    }),
    util: (util) => completeUtil(util, nodeInternals(), {
      systemErrors: nodeMetadata().errors, signals: nodeMetadata().os.signals,
      isNodeStream: (stream) => stream != null && typeof stream === "object" &&
        ["write", "pipe", "getReader", "getWriter"].some((key) => typeof stream[key] === "function"),
      parseArgs: (tools) => createParseArgs(tools), mime: (tools) => createMIME(tools),
    }),
    lazy(object, key, read) {
      const define = (value) => Object.defineProperty(object, key, {
        value, writable: true, enumerable: true, configurable: true,
      });
      Object.defineProperty(object, key, {
        enumerable: true, configurable: true, set: define,
        get() { const value = read(); define(value); return value; },
      });
    },
  }));
  let jestAdapter, bun;
  let rstest;
  let nodeTimers;
  let http, home, loopback, nodeHTTP;
  const capture = (fn) => asyncHooks ? asyncHooks.capture(fn) : fn;
  function systemError(code, syscall, address, port) {
    const [errno, , text] = nodeMetadata().errors.find((entry) => entry[1] === code) ?? [];
    const at = address === undefined ? "" : " " + address + (port ? ":" + port : "");
    const message = syscall + " " + code + (syscall === "listen" ? ": " + text : "") + at;
    return Object.assign(Error(message), { errno, code, syscall }, address === undefined ? {} : { address, port });
  }
  function localNetwork() {
    return loopback ??= createLoopback(
      systemModules().net, framework("node:stream"), nodeEvents().EventEmitter, getBuffer(), {
        internals: nodeInternals(), capture, systemError, nextTick: realNextTick, turn: realImmediate, now: clock,
        timer: state.hostTimer, clear: state.clearHostTimer,
        offline: () => Object.assign(Error("Native network is offline outside the VM loopback"), { code: "ENETUNREACH" }),
      },
    );
  }
  function localHTTP() {
    if (nodeHTTP) return nodeHTTP;
    const { METHODS, STATUS_CODES, maxHeaderSize } = loadHTTP(framework("node:events")).http;
    const network = localNetwork();
    // Share the module that tests see, so that a spy on it takes effect.
    const net = nodeModule("node:net");
    const dc = nodeModule("node:diagnostics_channel");
    return nodeHTTP = createNodeHTTP({
      ...createHTTPParser(METHODS, buffer, { capture, now: clock }), METHODS, STATUS_CODES, maxHeaderSize,
      net, dc, stream: framework("node:stream"), events: nodeEvents(), Buffer: buffer, internals: nodeInternals(),
      nextTick: realNextTick, capture, now: clock, timer: state.hostTimer, clear: state.clearHostTimer,
      AbortController: getWeb().AbortController, urlToHttpOptions: urlModule().urlToHttpOptions,
      isStale: network.isStale, resetContext: network.resetContext,
    });
  }
  // Built on the first call. A test that stubs fetch never pays for it.
  let localFetch;
  networkFetch = settings && ((...args) => (localFetch ??= createFetch({
    ...localHTTP(), https: () => nodeModule("node:https"), zlib: nodeModule("node:zlib"),
    Readable: framework("node:stream").Readable, Buffer: buffer, web: getWeb(), NodeFormData: getForms().FormData,
    isLocalHost: localNetwork().isLocalHost, isIntercepted: localNetwork().isIntercepted, offline: offlineFetch,
    channel: (name) => nodeModule("node:diagnostics_channel").channel(name),
  }))(...args));
  function framework(name) {
    if (name === "node:test" || name === "node:timers" || name === "node:timers/promises") {
      if (!nodeTimers) {
        state.keepTimers = () => node?.runner?.waitingForPlan;
        nodeTimers = state.nodeTimers((fn) => node?.runner?.captureTimer(fn) ?? fn);
      }
      if (name !== "node:test") return name === "node:timers" ? nodeTimers : nodeTimers.promises;
    }
    if (name === "bun:jsc") {
      framework("bun:test");
      return bun.jsc;
    }
    if (name === "bun:test") {
      bun ??= createBunTest(api, mocks, {
        hostTime, equal, show, Asymmetric, AssertionPromise, createBunExpect, createBunMocks,
        state, timerIds: state.timerIds, track, heapCall,
        nextTick: (fn) => realNextTick(fn),
        url: urlModule, modules: bunModules,
        register(name, fn) {
          const previous = current.runnable;
          test(name, fn);
          return current.runnable > previous;
        },
        invoke: (fn) => asyncHooks ? asyncHooks.invoke(fn) : fn(),
      });
      bun.installHost();
      return bun.api;
    }
    if (name === "@jest/globals") {
      if (!jestAdapter) {
        jestAdapter = createJest(api, {
          createJestExpect, createJestMocks, validateCallback, hostTime, begin: beginCallback, warn: console.warn,
          createJestSnapshots, snapshotUse, getFS: () => framework("node:fs"), RealError,
          settings: jestSettings, snapshotFormat: jestSettings?.snapshotFormat,
          registry: jestRegistry,
          mocks, equal, Asymmetric, show, track, getPath: () => testPath, matcherUtils, checkSerializer,
        });
        if (activeName !== undefined) jestAdapter.begin(activeName);
      }
      return jestAdapter.api;
    }
    if (name === "vitest") {
      if (vitest) return vitest.api;
      vitest = createVitest(api, (register, ctx) => each(register, ctx, true), validateCallback, mocks, settings, promiseMatcher,
        (file) => {
          const path = framework("node:path");
          const name = path.resolve(path.dirname(testPath), file);
          return framework("node:fs").readFileSync(name, "utf8");
        }, equal, {
          cwd, Match, matcherNames: matchers, track, unawaited, diagnostic, equalWith,
          loadChai, createVitestChai, createVitestPoll, createVitestFixtures,
          equalityTesters: () => equalityTesters ?? [],
          addEqualityTesters(testers) { equalityTesters = [...(equalityTesters ?? []), ...testers]; },
          realTimers: () => mocks.timers().host,
          eachSource: (fn) => eachSources.get(fn),
          around(key, fn) {
            checkCallback(fn, 1);
            (current[key] ??= []).push(fn);
          },
          Asymmetric, matcherUtils, checkSerializer, createJestSnapshots, snapshotUse, forgetSnapshots, checkInline: checkInlineSnapshot, RealError,
          getFS: () => framework("node:fs"), getPath: () => testPath,
        });
      defaultMode = "vitest";
      // A CommonJS helper may first require Vitest inside a test.
      if (activeName !== undefined) vitest.begin(activeName, activeChain);
      droppedAssertions = !!settings && !settings.quoteEachStrings;
      return vitest.api;
    }
    if (name === "@rstest/core")
      return (rstest ??= createRstest({
        api, vi: mocks.vi, equal, Asymmetric, UnsupportedComparison,
        invoke, track, hostTime, path: () => testPath, settings: rstestSettings,
      })).api;
    if (hasOwn(mocks.modules, name)) {
      const tools = mocks.modules[name];
      return Object.defineProperties(
        { ...tools },
        Object.getOwnPropertyDescriptors(api),
      );
    }
    if (name === "ava")
      return (ava ??= createAva(api, equal, {
        collecting: () => collecting,
        invoke: (fn) => asyncHooks ? asyncHooks.invoke(fn) : fn(),
        now: hostTime,
        begin: beginCallback,
        show,
        path: () => testPath,
        readFile: (path) => framework("node:fs").readFileSync(path, "utf8"),
        fileURL: (path) => urlModule().pathToFileURL(path).href,
        snapshots: (path, chunks) =>
          createAvaSnapshots(framework("node:fs").readFileSync(path), binaryCall, chunks),
      })).test;
    if (name === "mocha") {
      mocha ??= createMocha({
        current() {
          if (!collecting) throw Error("Cannot register Mocha callbacks after collection");
          return current;
        },
        describe, file: () => testPath, invoke, diagnostic, filter,
        now: hostTime, begin: beginCallback, state, schedule: setTimeout, cancel: clearTimeout,
      });
      return mocha.api;
    }
    if (name === "node:async_hooks") {
      if (!trackContext)
        throw Error("async_hooks requires a literal import or require");
      return asyncHooks.module;
    }
    if (name === "node:perf_hooks")
      return perfModule();
    if (name === "node:net") return settings ? localNetwork().net : systemModules().net;
    if (name === "node:tls") {
      const tls = loadTLS(getBuffer());
      if (settings) Object.assign(tls, localNetwork().tls);
      return tls;
    }
    if (name === "node:tty") {
      // stdout and stderr go to the reporter. Neither is a terminal.
      function unavailable() { throw Error("Native terminal streams are unsupported"); }
      return { isatty: () => false, ReadStream: unavailable, WriteStream: unavailable };
    }
    if (name === "node:child_process") {
      // Dependencies may import an optional transport at module scope.
      // A call must fail before any command or callback can run.
      function unavailable() {
        throw Object.assign(Error("Native child processes are unsupported"), {
          code: "ERR_NOT_IMPLEMENTED",
        });
      }
      return {
        ChildProcess: unavailable, exec: unavailable, execSync: unavailable,
        execFile: unavailable, execFileSync: unavailable, fork: unavailable,
        spawn: unavailable, spawnSync: unavailable,
      };
    }
    if (name === "node:os") {
      const os = systemModules().os;
      if (!settings && !jestSettings && selectedFramework !== "bun") return os;
      // An SDK may probe config files in the home directory. Never resolve
      // its default against the account running Bloodtest.
      return {
        ...os,
        homedir() {
          return process.env.HOME || (home ??= framework("node:fs").mkdtempSync(
            framework("node:path").join(os.tmpdir(), "bloodtest-home-"),
          ));
        },
      };
    }
    if (name === "node:dns") return systemModules().dns;
    if (name === "node:dns/promises") return systemModules().dns.promises;
    if (name === "node:url") return urlModule();
    if (name === "node:punycode") return createIDNA().punycode;
    if (name === "node:diagnostics_channel")
      return createDiagnostics(realNextTick, nodeEvents);
    if (name === "node:querystring")
      return createQueryString(getBuffer);
    if (name === "node:buffer")
      return Object.defineProperties(bufferModule(), {
        // jsdom replaces the window constructors, but node:buffer retains its own.
        Blob: { configurable: true, enumerable: true, get: () => getBlobs().Blob },
        File: { configurable: true, enumerable: true, get: () => getBlobs().File },
        resolveObjectURL: { configurable: true, enumerable: true, writable: true, value: resolveObjectURL },
      });
    if (name === "node:zlib")
      return createZlib(binaryCall, framework("node:stream"), buffer);
    if (name === "node:fs" || name === "node:fs/promises") {
      fs ??= createFS(
        fsCall,
        () => report.reads,
        (path) => urlModule().fileURLToPath(path),
        getBuffer,
        () => framework("node:stream").Readable,
        settings || jestSettings || selectedFramework === "bun" ? (helpers) =>
          createTempFS({
            ...helpers, path: framework("node:path"), constants: () => nodeMetadata().fs,
            getWritable: () => framework("node:stream").Writable,
            tmpdir: systemModules().os.tmpdir, random: cryptoModule().randomUUID,
          }) : undefined,
        () => nodeMetadata().fs,
        (core) => completeFS(core, {
          internals: nodeInternals(), getEvents: nodeEvents, getBlob: () => getBlobs().Blob,
          readable: () => framework("node:stream").Readable, lazyStreams: () => framework("node:stream"),
          output: (fd) => outputStream(fd),
        }),
      );
      return name === "node:fs" ? fs : fs.promises;
    }
    if (name === "node:process") return globalThis.process;
    if (name === "node:constants") return loadConstants();
    if (name === "node:module")
      return loadModule(
        (id) => {
          if (!id.startsWith("node:")) id = "node:" + id;
          const value = nodeModule(id);
          if (!value) throw Error("Unsupported import " + id);
          return value;
        },
        (url) => urlModule().fileURLToPath(url),
        {
          bind: sharpBinding,
          // Tests can replace methods of node:fs. Locate the addon on the real
          // disk and keep each probe as a watch input.
          disk(operation, path) {
            report.reads.push(path);
            return fsCall(operation, path);
          },
        },
        {
          resolve: (origin, name) => resolveModule(origin, name),
          slot: (path) => resolveModule(path) ?? extend(path)?.slot,
          // Node knows nothing about the mocks of a test.
          load: (slot) => (vitestModules?.original(slot) ?? { exports: load(slot) }).exports,
        },
      );
    if (name === "node:http" || name === "node:https" || name === "node:http2") {
      if (!http) {
        http = loadHTTP(framework("node:events"),
          settings && { ...localNetwork(), ...localHTTP(), tls: nodeModule("node:tls") });
      }
      return http[name.slice(5)];
    }
    if (name === "node:_http_common" && settings) return localHTTP().common;
    if (name === "node:events")
      return nodeEvents().EventEmitter;
    if (name === "node:stream/web") return getStreams();
    if (name === "node:string_decoder")
      return { StringDecoder: nodeDecoders().StringDecoder };
    if (name === "node:stream" || name === "node:stream/promises") {
      stream ??= createStream(
        nodeEvents(),
        getBuffer(),
        nodeDecoders(),
      );
      return name === "node:stream" ? stream : stream.promises;
    }
    if (name === "node:path" || name === "node:path/posix")
      return (paths ??= createPath(cwd));
    if (name === "node:worker_threads") return threadModule();
    if (name === "node:vm") return createVM(realmCall, () => engineFlags.gc ? gc : undefined);
    if (name === "node:console")
      return createConsole(console, (modules["node:util"] ??= framework("node:util")), hostTime,
        (method) => lazyMethods.has(method));
    if (name === "node:util/types")
      return nodeModule("node:util").types;
    if (name === "node:util") {
      const format = (...args) => inspectModule().format(...args);
      const debuglog = createDebugLog(settings?.env?.NODE_DEBUG, log, format);
      const util = {
        ...utilModule(), format, formatWithOptions: (...args) => inspectModule().formatWithOptions(...args),
        TextEncoder, TextDecoder, isDeepStrictEqual, debuglog, debug: debuglog,
        inherits(child, parent) {
          if (typeof child !== "function" || typeof parent !== "function" ||
              !child.prototype || !parent.prototype)
            throw TypeError("Expected two constructors with prototypes");
          Object.defineProperty(child, "super_", {
            value: parent, writable: true, configurable: true,
          });
          Object.setPrototypeOf(child.prototype, parent.prototype);
        },
      };
      const define = (value) => Object.defineProperty(util, "inspect", {
        value, writable: true, enumerable: true, configurable: true,
      });
      return Object.defineProperty(util, "inspect", {
        enumerable: true, configurable: true, set: define,
        get() { const { inspect } = inspectModule(); define(inspect); return inspect; },
      });
    }
    if (name === "node:crypto") return nodeCryptoModule().api;
    if (/^node:(?!test$|assert)/.test(name)) return getExtras().create(name);
    if (name.startsWith("node:") || name === "assert/strict")
      return (node ??= createNodeTest(equal, {
        runner: createNodeRunner, mocks: createNodeMocks, filter, log, diagnostic, comparison,
        invoke: (fn) => asyncHooks ? asyncHooks.invoke(fn) : fn(),
        path: () => testPath,
        begin: beginCallback,
        collecting: () => collecting,
      }))[name];
  }
  // Only install this global in a module that requests Deno tests. Some
  // libraries use the presence of Deno to choose a platform.
  const globals = Object.create(api);
  let deno;
  Object.defineProperty(globals, "Deno", {
    get() {
      deno ??= createDeno({
        collecting: () => collecting,
        origin: () => urlModule().pathToFileURL(testPath).href,
        diagnostic, filter, invoke, now: hostTime, state,
      });
      return (globalThis.Deno = deno.Deno);
    },
  });
  globals.vi = mocks.vi;
  globals.jest = mocks.fileJest;
  for (const key of [
    "context",
    "xdescribe",
    "xcontext",
    "specify",
    "xit",
    "xspecify",
    "before",
    "after",
    "suite",
    "suiteSetup",
    "suiteTeardown",
    "setup",
    "teardown",
  ]) {
    globals[key] = (...args) => framework("mocha")[key](...args);
    if (["context", "specify", "suite"].includes(key))
      for (const mode of ["skip", "only"])
        globals[key][mode] = (...args) => framework("mocha")[key][mode](...args);
  }
  // Files without isolation keep their helper modules, custom matchers and
  // serializers, while resetting file-scoped focus, timeouts and assertions.
  function renewVitest() {
    framework("vitest");
    vitest.reset();
    exposeGlobals();
  }
  function configure() {
    // JSC omits the stack entirely when libraries temporarily disable
    // frame capture. A Node error still has a name and message in that case.
    if (!hasOwn(Error.prototype, "stack")) {
      Object.defineProperty(Error.prototype, "stack", {
        configurable: true,
        get() { return Error.prototype.toString.call(this); },
        set(value) {
          Object.defineProperty(this, "stack", { value, writable: true, configurable: true });
        },
      });
    }
    // Dependencies that capture globalThis.console before the tests start
    // must observe the same spies and reporter as bare console calls.
    globalThis.console = modules["node:console"] ??= framework("node:console");
    // jsdom FileReader and Node-oriented helpers schedule immediate jobs.
    framework("node:timers");
    for (const key of keysOf(settings.defines))
      globalThis[key] = settings.defines[key];
    const { env } = globalThis.process;
    Object.assign(env, settings.processEnv);
    applyContexts(env);
    Object.assign(env, settings.env);
    exposeEnv(env);
    exposeGlobals();
  }
  // Global setups can change process.env and provide values. A project's own
  // values take precedence over those of the root.
  function applyContexts(env) {
    if (!settings.context) return;
    const { decode } = createTransfer();
    for (const { env: changed } of settings.context)
      for (const key of keysOf(changed)) if (changed[key] === null) delete env[key]; else env[key] = changed[key];
    const values = { ...settings.provide };
    // The root runs last, but its values are only defaults.
    for (const { provide, root } of settings.context)
      for (const key of keysOf(provide))
        if (!root || !settings.ownProvide?.includes(key) && !settings.context.some((c) => !c.root && hasOwn(c.provide, key)))
          values[key] = decode(provide[key]);
    settings.provide = values;
  }
  function exposeEnv(env) {
    // The compiler replaces import.meta.env. Three flags are booleans there.
    const flag = (key) => key === "DEV" || key === "PROD" || key === "SSR";
    Object.defineProperty(globalThis, "__vitest_env__", {
      value: new Proxy(env, {
        get: (_, key) => (flag(key) ? !!env[key] : env[key]),
        set(_, key, value) {
          env[key] = flag(key) ? (value ? "1" : "") : String(value);
          return true;
        },
      }),
    });
  }
  function exposeGlobals() {
    if (!settings.globals) return;
    const available = framework("vitest");
    for (const key of [
      "suite",
      "test",
      "describe",
      "it",
      "chai",
      "expect",
      "assert",
      "expectTypeOf",
      "assertType",
      "vitest",
      "vi",
      "beforeAll",
      "afterAll",
      "beforeEach",
      "afterEach",
      "onTestFinished",
      "onTestFailed",
    ]) {
      const property = Object.getOwnPropertyDescriptor(available, key);
      if (property)
        Object.defineProperty(globalThis, key, {
          ...property,
          configurable: true,
        });
    }
    if (!("suite" in globalThis)) globalThis.suite = describe;
  }
  function resetMocks() {
    const changed = mocks.config; // From vi.setConfig.
    const enabled = (key) => changed?.[key] ?? settings?.[key];
    if (enabled("restoreMocks")) mocks.vi.restoreAllMocks();
    if (enabled("mockReset")) mocks.vi.resetAllMocks();
    if (enabled("clearMocks")) mocks.vi.clearAllMocks();
    if (enabled("unstubEnvs")) mocks.vi.unstubAllEnvs();
    if (enabled("unstubGlobals")) mocks.vi.unstubAllGlobals();
  }
  // Only what a file loads at once is linked before it runs. The slot of any
  // other module has no row until something needs it, for example an import().
  let linkTime = 0;
  function extend(request) {
    const start = hostTime();
    const added = expandGraph(request);
    linkTime += hostTime() - start;
    if (!added) return;
    if (added.error) throw Error(added.error);
    for (const slot of keysOf(added.rows))
      defineProperty(links, slot, { __proto__: null, value: added.rows[slot], writable: true, enumerable: true, configurable: true });
    return added;
  }
  function linksOf(index) {
    if (!links[index]) extend(`${index}`);
    // The factory of a mock stands in for a module that isn't installed.
    if (!links[index]) throw Error("Cannot load an original module before its vi.mock registration");
    return links[index];
  }
  // A fresh CommonJS module table on every run, even in --hot mode.
  let cache = [];
  const bunModules = bunPaths && createBunModules({
    links, paths: bunPaths, cached: (i) => cache[i], pending: (i) => evaluations?.has(i),
    path: framework("node:path"),
    isBuiltin: framework("node:module").isBuiltin,
    fileURLToPath: (url) => urlModule().fileURLToPath(url),
    unsupported(name) {
      if (bun) bun.unsupported(name);
      throw Error("Unsupported bun:test API: " + name);
    },
  });
  let importModule;
  const importer = () => (importModule ??= createImporter(
    (target) => evaluations?.get(target), (value) => namespaces.has(value),
  ));
  let dataModules;
  const data = () => (dataModules ??= createDataModules({
    compileSource, compileLibrary, importer, URL: urlModule().URL, Buffer: framework("node:buffer").Buffer,
    builtin: (name) => framework("node:module").isBuiltin(name),
    host: (id) => modules[id] ??= framework(id),
  }));
  let rstestModules;
  let vitestModules;
  let jestModules;
  function jestRegistry() {
    return jestModules ??= createJestModules(framework("@jest/globals").jest, {
      links, load, automock: jestSettings?.automock,
      builtin: nodeModule,
      swap() {
        const previous = cache, importer = importModule, pending = evaluations;
        cache = [];
        importModule = undefined;
        evaluations = undefined;
        return () => {
          cache = previous;
          importModule = importer;
          evaluations = pending;
        };
      },
    });
  }
  function hoisted(factory) {
    if (typeof factory !== "function" || arguments.length !== 1)
      throw TypeError("Expected a synchronous factory");
    const value = factory();
    if (value && typeof value.then === "function")
      throw TypeError("Asynchronous module factories are unsupported");
    return value;
  }
  // Static importers can also suspend after the graph has been linked.
  // Never treat arbitrary CommonJS exports (including thenables) as jobs.
  let evaluations, linking, failedEvaluations, environment;
  // Load the entry again after its DOM environment is ready. See bootstrap()
  // in vite_dom.go.
  function enter(use) {
    const entry = load(0, true);
    const ready = environment?.ready;
    if (!ready) return use(entry);
    environment.ready = undefined;
    delete cache[0];
    const again = () => enter(use);
    return ready.then(() => asyncHooks ? asyncHooks.invoke(again) : again());
  }
  mocks.whenImportsSettle(async () => {
    const { turn } = mocks.timers().host;
    await turn();
    while (evaluations?.size) {
      const jobs = [...evaluations.values()].filter((job) => !failedEvaluations?.has(job));
      if (!jobs.length) return;
      await Promise.allSettled(jobs);
      await turn();
    }
  });
  function trackModule(index, promise) {
    const jobs = (evaluations ??= new Map());
    const job = promise.then(() => { jobs.delete(index); }, (error) => {
      // Keep rejections observable on repeat imports, but a settled
      // failure must not block a later doUnmock or resetModules.
      (failedEvaluations ??= new WeakSet()).add(job);
      throw error;
    });
    jobs.set(index, job);
  }
  // Vitest shares one extensible namespace between all importers of a module,
  // so a spy on an export reaches each of them. See viteNamespaces.
  const namespaces = new WeakSet();
  function moduleNamespace(exports) {
    Object.defineProperties(exports, {
      __esModule: { value: true }, [Symbol.toStringTag]: { value: "Module" },
    });
    namespaces.add(exports);
    return Object.setPrototypeOf(exports, null);
  }
  // import.meta of a configured Vitest file.
  function moduleMeta(filename) {
    const { href } = urlModule().pathToFileURL(filename);
    return {
      __proto__: null, url: href, dirname: framework("node:path").dirname(filename), filename,
      env: globalThis.__vitest_env__, main: false,
      resolve(name) {
        name = `${name}`;
        if (framework("node:module").isBuiltin(name)) return name.startsWith("node:") ? name : "node:" + name;
        if (/^(?:\.{0,2}\/|[a-z][a-z\d+.-]*:)/i.test(name)) return new (urlModule().URL)(name, href).href;
        const path = resolveModule(filename, name, true);
        if (path) return urlModule().pathToFileURL(path).href;
        throw Object.assign(Error(`Cannot find package '${name}' imported from ${filename}`), { code: "ERR_MODULE_NOT_FOUND" });
      },
    };
  }
  // CommonJS files can read more of their module than its exports.
  class LoadedModule {
    #index;
    exports = {};
    children = [];
    constructor(index) { this.#index = index; }
    get filename() { return resolveModule(this.#index); }
    get id() { return this.filename; }
    get path() { return framework("node:path").dirname(this.filename); }
    get paths() { return nodeModule("node:module")._nodeModulePaths(this.path); }
    get loaded() { return "require" in this; }
  }
  function load(index, canAwait = false) {
    if (cache[index]) {
      const original = !canAwait && vitestModules?.resolving(index);
      if (original) return original.exports;
      if (!canAwait && evaluations?.has(index))
        throw Error("Cannot synchronously load a module with pending top-level await");
      return cache[index].exports;
    }
    const module = (cache[index] = new LoadedModule(index));
    try {
      if (rstestModules) return rstestModules.initialize(index, module, canAwait);
      if (vitestModules) return vitestModules.instantiate(index, module, canAwait);
      return initialize(index, module, canAwait);
    } catch (error) {
      // Partial exports are observable during a cycle, never after failure.
      delete cache[index];
      throw error;
    }
  }
  function initialize(index, module, canAwait, original = false) {
    const external = hasOwn(linksOf(index), "\0\0X");
    let cyclic;
    function require(name, dynamic = false) {
      const replacement = bunModules?.find(index, name);
      if (replacement) return bunModules.read(replacement, false);
      const stub = rstestModules?.find(index, name);
      if (stub) return stub.read();
      if (hasOwn(links[index], name)) {
        const target = links[index][name];
        if (jestModules && (!jestSettings || index !== 0) && jestModules.wants(target))
          return jestModules.get(target);
        if (target !== null) {
          const real = external && vitestModules?.original(target);
          return real ? real.exports : load(target, dynamic || cyclic?.has(target));
        }
        const path = name.replace(/ \((?:require|import)\)$/, "");
        const error = Error("Cannot resolve " + path);
        error.code = dynamic ? "ERR_MODULE_NOT_FOUND" : "MODULE_NOT_FOUND";
        throw error;
      }
      if (
        [
          "path",
          "path/posix",
          "url",
          "querystring",
          "punycode",
          "diagnostics_channel",
          "fs",
          "fs/promises",
          "buffer",
          "crypto",
          "async_hooks",
          "perf_hooks",
          "events",
          "stream",
          "stream/promises",
          "stream/web",
          "string_decoder",
          "constants",
          "zlib",
          "module",
          "http",
          "https",
          "http2",
          "_http_common",
          "timers",
          "timers/promises",
          "process",
          "net",
          "tls",
          "tty",
          "child_process",
          "os",
          "dns",
          "dns/promises",
          "util",
          "util/types",
          "console",
          "worker_threads",
          "vm",
          "assert",
          "cluster", "dgram", "domain", "inspector", "inspector/promises", "path/win32",
          "readline", "readline/promises", "repl", "stream/consumers", "sys", "trace_events",
          "v8", "wasi",
        ].includes(name)
      )
        name = "node:" + name;
      if (typeof name === "string" && name.startsWith("data:")) {
        const entry = data().load(name, "json");
        if (entry.pending) throw Error("Cannot synchronously load a data: module with top-level await");
        return entry.exports;
      }
      if (jestModules?.wants(name)) return jestModules.get(name);
      if (typeof name === "string" && name.startsWith("bloodtest:jest:virtual:")) {
        const error = Error("Cannot resolve " + name.slice("bloodtest:jest:virtual:".length));
        error.code = dynamic ? "ERR_MODULE_NOT_FOUND" : "MODULE_NOT_FOUND";
        throw error;
      }
      // A computed path to data, such as a package reading its own version.
      if (typeof name === "string" && /^\/.*\.json$/.test(name)) {
        const fs = framework("node:fs");
        if (fs.existsSync(name)) return JSON.parse(fs.readFileSync(name, "utf8"));
      }
      const value = nodeModule(name);
      if (!value)
        throw Error("Unsupported import " + name +
          (/^@img\/sharp-.*\.node$/.test(name) ? ". The native engine only supports sharp " + sharpVersions.join(" or ") : ""));
      if (bunModules && name.startsWith("node:")) bunModules.loaded(name, value);
      return value;
    }
    module.require = (name) =>
      require(
        typeof name === "string" && hasOwn(links[index], name + " (require)")
          ? name + " (require)"
          : name,
      );
    if (bunModules) {
      require.resolve = (name) => bunModules.resolve(index, name);
      require.bunExports = (getters, descriptors) => bunModules.exportsFor(index, getters, descriptors);
      require.bunAlias = (namespace, name) => bunModules.alias(index, name, namespace);
    } else {
      require.resolve = (name) => {
        if (typeof name !== "string") throw TypeError("Expected a module name");
        if (framework("node:module").isBuiltin(name)) return name;
        const path = resolveModule(index, name);
        if (path) return path;
        throw Object.assign(Error("Cannot resolve " + name), { code: "MODULE_NOT_FOUND" });
      };
    }
    // A DOM finishes loading in later turns. Report whether the caller has to
    // return and wait for that. See enter().
    require.environment = (install) => {
      if (environment) return false;
      environment = { ready: install() };
      return !!environment.ready;
    };
    let bunMeta;
    Object.defineProperty(require, "bunMeta", {
      get() {
        if (selectedFramework !== "bun" && !modules["bun:test"] && !modules["bun:jsc"])
          return {};
        return (bunMeta ??= bun.moduleMeta(require.resolve));
      },
    });
    require.namespace = moduleNamespace;
    require.isNamespace = (value) => namespaces.has(value);
    let meta;
    Object.defineProperty(require, "meta", { get: () => (meta ??= moduleMeta(resolveModule(index))) });
    require.hoisted = hoisted;
    Object.defineProperty(require, "jest", { get: () => framework("@jest/globals").jest });
    require.jestModule = (...args) => jestRegistry().invoke(index, ...args);
    require.rstest = (...args) => {
      if (!rstest) throw Error("Rstest module API used outside @rstest/core");
      rstestModules ??= rstest.modules({
        links, load, cache, initialize,
        evaluation: (id) => evaluations?.get(id),
        clear() {
          if (evaluations?.size) throw Error("Cannot reset modules during top-level await");
          cache.length = 1;
          importModule = undefined;
        },
      });
      return rstestModules.request(index, ...args);
    };
    function importDependency(name) {
      return (
        rstestModules?.find(index, name)?.dynamic() ??
        jestModules?.dynamic(index, name) ??
        importer()(
          links[index], require, name, !!jestSettings && typeof name === "string" && name.endsWith(".cjs"),
        )
      );
    }
    require.dynamic = (name, options) => {
      if (name !== null && typeof name === "object") name = String(name);
      if (typeof name === "string" && name.startsWith("data:")) return data().import(name, options);
      if (bunModules) {
        const replacement = bunModules.find(index, name);
        if (replacement) return bunModules.dynamic(replacement);
        return importDependency(name).then((value) => bunModules.alias(index, name, value, true));
      }
      if (vitestModules) {
        const inside = vitestModules.insideFactory(index);
        return Promise.resolve().then(() => vitestModules.prepare(links[index][name], false, inside))
          .then(() => importDependency(name));
      }
      return importDependency(name);
    };
    require.staticImports = (names) => {
      linking ??= new Set();
      linking.add(index);
      const pending = [];
      try {
        for (const name of names) {
          const slot = links[index][name];
          // Inside a mock factory, the original graph sees the original.
          const original = vitestModules?.resolving(slot);
          if (original) {
            if (original.pending && !linking.has(slot)) pending.push(original.pending);
            continue;
          }
          // A cycle cannot wait for itself. As in Vitest, the module that
          // closes it reads the live exports of the one still loading.
          if (linking.has(slot)) {
            (cyclic ??= new Set()).add(slot);
            continue;
          }
          // Start siblings in source order. Only evaluation jobs are awaited,
          // never a value exported by a CommonJS thenable.
          require(name, true);
          const job = evaluations?.get(slot);
          if (job) pending.push(job);
        }
      } finally {
        linking.delete(index);
      }
      return Promise.all(pending);
    };
    require.asyncModule = (start) => {
      if (!canAwait)
        throw Error("Cannot synchronously require a module with top-level await");
      if (original) module.pending = start();
      else trackModule(index, start());
    };
    if ((settings || jestSettings || rstestSettings) && index === 0) require.sequence = (names) => {
      let i = 0;
      function next() {
        while (i < names.length) {
          const slot = links[index][names[i++]];
          // A file declaring its own mocks prepares the graph immediately
          // after hoisting. An earlier pass could run a superseded factory.
          const wait = vitestModules && !hasOwn(links[slot], "\0\0M")
            ? vitestModules.prepare(slot) : undefined;
          if (wait) return wait.then(() => {
            load(slot, true);
            return evaluations?.get(slot);
          }).then(next);
          load(slot, true);
          const pending = evaluations?.get(slot);
          if (pending) return pending.then(next);
        }
      }
      const pending = next();
      if (pending) trackModule(index, pending);
    };
    function vitestRegistry() {
      return vitestModules ??= createVitestModules({
        links, linksOf, load, cache, initialize, vi: mocks.vi, trackModule,
        mockObject: mocks.mockObject,
        markNamespace: (value) => namespaces.add(value),
        evaluation: (id) => evaluations?.get(id),
        pending(id) {
          if (!evaluations?.size) return false;
          if (id !== undefined) return evaluations.has(id) && !failedEvaluations?.has(evaluations.get(id));
          for (const job of evaluations.values()) if (!failedEvaluations?.has(job)) return true;
          return false;
        },
        forget(id) {
          if (id === undefined) evaluations?.clear();
          else evaluations?.delete(id);
          importModule?.forget(id);
        },
      });
    }
    require.vitest = (...args) => vitestRegistry().request(index, ...args);
    require.mock = (name, factory, delayed) => {
      if (!collecting) throw Error("vi.mock must be registered before tests run");
      vitestRegistry().register(index, name, factory, delayed);
    };
    require.unmock = (name) => vitestRegistry().unregister(index, name);
    require.prepareMocks = () => vitestModules.prepare(index);
    const factory = typeof factories === "function" ? factories(index) : factories[index];
    factory(rstestSettings ? globalThis : globals, console)(module, module.exports, require);
    if (bunModules) bunModules.loaded(index, module.exports);
    return module.exports;
  }
  let lastFailure, activeItem;
  const titlesOf = (chain) => chain.slice(1).map((s) => s.title);
  // The titles name the test or suite that failed. By default that is the
  // running test, if there is one.
  function diagnostic(name, error, titles = activeItem ? [...titlesOf(activeChain), activeItem.title] : []) {
    lastFailure = error;
    vitest?.failed(error);
    let text = "Unprintable thrown value";
    try {
      text = String(error);
      const index = report.errors.length;
      // A retry can discard an earlier diagnostic at this index.
      if (report.comparisons) report.comparisons.length = index;
      if (report.stacks) report.stacks.length = index;
      const pair = comparisons?.get(error);
      if (pair) {
        const { actual, phrase, expected } = pair;
        const suffix = actual + phrase + expected;
        if (text.endsWith(suffix))
          text = text.slice(0, -suffix.length) + brief(actual) + phrase + brief(expected);
        if (/^[{\[]|\\n/.test(actual) || /^[{\[]|\\n/.test(expected))
          (report.comparisons ??= [])[index] = { expected: pretty(expected), received: pretty(actual) };
      }
      const stack = error?.stack;
      if (typeof stack === "string" && stack !== text)
        (report.stacks ??= [])[index] = stack.split("\n").filter(line => line.includes("@/")).slice(0, 10).join("\n");
    } catch {
      // A broken toString or stack getter must not abort the remaining tests.
    }
    // Retries remove errors again. Their owners end here at the latest.
    const owners = (report.owners ??= []);
    while (owners.length < report.errors.length) owners.push("[]");
    owners.length = report.errors.length;
    // Without colons, see reportWithIds.
    owners.push(JSON.stringify(titles.map(title)).replaceAll(":", "\\u003a"));
    report.errors.push(name + ": " + text);
  }
  // Each hook receives a function that runs everything inside it. Failures in
  // there are already recorded, so only the hook itself can reject.
  async function wrap(hooks, name, inner) {
    async function next(i) {
      if (i === hooks.length) return inner();
      let calls = 0;
      await invoke(() => hooks[i](async () => {
        if (calls++) throw Error("The `" + name[1] + "` callback was called multiple times in the `" + name[0] + "` hook.");
        await next(i + 1);
        acceptingAssertions = true;
      }));
      if (!calls)
        throw Error("The `" + name[1] + "` callback was not called in the `" + name[0] + "` hook. " +
          "Make sure to call `" + name[1] + "` to run the " + (name[0] === "aroundEach" ? "test" : "suite") + ".");
    }
    await next(0);
  }
  async function run(s, parents) {
    if (!s.runnable) return;
    if (!s.aroundAll) return runSuite(s, parents);
    const failedBefore = report.failed;
    let started = false;
    try {
      await wrap(s.aroundAll, ["aroundAll", "runSuite()"], () => {
        started = true;
        return runSuite(s, parents);
      });
    } catch (e) {
      diagnostic(s.name + "aroundAll", e, titlesOf(parents.concat(s)));
      if (!started) report.failed += s.runnable;
      else if (report.failed === failedBefore) report.failed++;
    }
  }
  // Run one attempt of a test with its hooks. Returns whether it was skipped.
  function attempt(item, chain, before, after, around) {
    vitest?.begin(activeName, chain, item.fn);
    return around ? runAround(item, before, after, around) : runHooksAndTest(item, before, after);
  }
  async function runHooksAndTest(item, before, after, inside = false) {
    let skipped = false;
    let setup = true;
    let cleanups;
    try {
      if (settings || mocks.config) resetMocks();
      jestAdapter?.beforeEach();
      if (before.length)
        for (const f of before) {
          const cleanup = await invokeHook(f);
          if (typeof cleanup === "function") (cleanups ??= []).push(cleanup);
        }
      setup = false;
      const work = invokeTest(item.fn);
      if (work) await work;
      vitest?.complete();
    } catch (e) {
      if (vitest?.isSkip(e)) skipped = true;
      else diagnostic(setup ? item.name + " (beforeEach)" : item.name, e);
    }
    if (after.length || cleanups)
      for (const f of cleanups ? after.concat(unwindCleanups(cleanups)) : after) {
        try {
          await invokeHook(f);
        } catch (e) {
          diagnostic(item.name + " (afterEach)", e);
        }
      }
    if (vitest && !inside) {
      const ending = finishAttempt(item);
      if (ending) await ending;
    }
    return skipped;
  }
  const releaseFixtures = (item, from) =>
    vitest.release((error) => diagnostic(item.name + " (fixture)", error), from);
  function finishAttempt(item) {
    const end = () => vitest.end(invoke, (key, error) => diagnostic(item.name + " (" + key + ")", error));
    const releasing = releaseFixtures(item);
    return releasing ? releasing.then(end) : end();
  }
  async function runAround(item, before, after, around) {
    let skipped = false;
    try {
      await wrap(around, ["aroundEach", "runTest()"], async () => {
        // Fixtures of the outer hooks outlive the ones that start in here.
        const started = vitest.startedFixtures();
        skipped = await runHooksAndTest(item, before, after, true);
        await releaseFixtures(item, started);
      });
    } catch (e) {
      if (vitest.isSkip(e)) skipped = true;
      else diagnostic(item.name + " (aroundEach)", e);
    }
    const ending = finishAttempt(item);
    if (ending) await ending;
    return skipped;
  }
  // Only a Vitest test with options can take more than one attempt. The errors
  // of a failed attempt disappear once a later one passes.
  async function attemptAll(plan, item, chain, before, after, around) {
    const { errors } = report;
    for (let repeat = 0; repeat <= plan.repeats; repeat++) {
      const start = errors.length;
      for (let retry = 0; ; retry++) {
        const previous = errors.length;
        if (await attempt(item, chain, before, after, around)) return true;
        if (plan.fails) {
          if (errors.length === previous) diagnostic(item.name, Error("Expect test to fail"));
          else errors.length = previous;
        }
        if (errors.length === previous) {
          errors.length = start;
          break;
        }
        const { condition } = plan;
        if (retry >= plan.retry || (condition && !(typeof condition === "function"
          ? condition(lastFailure) : matches(String(lastFailure?.message ?? lastFailure), condition)))) break;
        // Only the errors of the last attempt are of interest.
        vitest.retry(item.name);
        errors.length = previous;
        if (plan.delay) {
          beginCallback(plan.delay);
          await new Promise((done) => mocks.timers().host.setTimeout(done, plan.delay));
        }
      }
    }
    return false;
  }
  async function runSuite(s, parents) {
    const failedBefore = report.failed;
    const suiteCleanups = [];
    const chain = parents.concat(s);
    const before = chain.flatMap((g) => g.beforeEach);
    const after = chain
      .slice()
      .reverse()
      .flatMap((g) => unwind(g.afterEach));
    const around = chain.some((g) => g.aroundEach) && chain.flatMap((g) => g.aroundEach ?? []);
    try {
      for (const f of s.beforeAll) {
        try {
          const cleanup = await invokeHook(f);
          if (typeof cleanup === "function") suiteCleanups.push(cleanup);
        } catch (e) {
          diagnostic(s.name + "beforeAll", e, titlesOf(chain));
          report.failed += s.runnable;
          return;
        }
      }
      for (let i = 0; i < s.items.length; i++) {
        const item = s.items[i];
        if (item.items) {
          await run(item, chain);
          continue;
        }
        const previous = report.errors.length;
        activeName = item.name.slice(s.name.length);
        activeChain = chain;
        activeItem = item;
        jestAdapter?.begin(item.name, item.fn);
        const plan = vitest?.plan(item.fn);
        const skipped = plan && (plan.retry || plan.repeats || plan.fails)
          ? await attemptAll(plan, item, chain, before, after, around)
          : await attempt(item, chain, before, after, around);
        if (jestAdapter) {
          try { jestAdapter.end(); }
          catch (e) { diagnostic(item.name, e); }
        }
        activeName = activeItem = undefined;
        if (previous !== report.errors.length) report.failed++;
        else if (skipped) {
          report.skipped++;
          outcomes?.set(item, "skipped");
        } else {
          report.passed++;
          outcomes?.set(item, "passed");
        }
      }
    } finally {
      for (const f of unwind(s.afterAll).concat(
        unwindCleanups(suiteCleanups),
      )) {
        try {
          await invokeHook(f);
        } catch (e) {
          diagnostic(s.name + "afterAll", e, titlesOf(chain));
          // A suite-only failure still needs a nonzero exit status.
          if (report.failed === failedBefore) report.failed++;
        }
      }
    }
  }
  async function runFile(load) {
    try {
      mocha?.reset();
      ava?.reset();
      deno?.reset();
      if (selectedFramework === "deno") void globals.Deno;
      const ready = asyncHooks ? asyncHooks.invoke(load) : load();
      if ((jestSettings || environment) && ready) await ready;
      const startup = evaluations?.get(0);
      if (startup) await startup;
      deno?.load();
      if (bun) await bun.collect();
      if (pendingGroups) await collectGroups();
      collecting = false;
      if (rstest?.registered) {
        if (current.items.length || current.skipped || deno?.size || ava?.hasTests || node?.runner?.registered)
          throw Error("Cannot mix Rstest and other test registrations in one file");
        if (testIds) cases = [];
        await rstest.run(report, filter, diagnostic, recordCase);
        return;
      }
      jestAdapter?.select(current);
      if (vitest?.select(current, report) === false) return;
      if (!current.items.length && !current.skipped && !deno?.size && !ava?.hasTests && !node?.runner?.registered)
        throw Error("No tests registered");
      report.skipped = current.skipped;
      if (mocha?.registered) {
        if (testIds) cases = [];
        await mocha.run(current, report, recordCase);
      } else await run(current, []);
      const teardown = vitest?.teardown((error) => {
        report.failed++;
        diagnostic("Fixture cleanup", error);
      });
      if (teardown) await teardown;
      if (ava?.hasTests) await ava.run(report, filter, diagnostic, recordCase);
      if (deno?.size) await deno.run(report, recordCase);
      if (node?.runner) await node.runner.run(report, recordCase);
    } catch (e) {
      report.failed++;
      diagnostic("suite", e);
    } finally {
      try {
        deno?.unload();
      } catch (e) {
        report.failed++;
        diagnostic("Deno unload", e);
      }
      try {
        jestAdapter?.cleanup(report);
      } catch (e) {
        report.failed++;
        diagnostic("Jest cleanup", e);
      }
      try {
        vitest?.cleanup(report);
      } catch (e) {
        report.failed++;
        diagnostic("Vitest cleanup", e);
      }
      try {
        rstest?.reset();
      } catch (e) {
        report.failed++;
        diagnostic("Rstest cleanup", e);
      }
      if (bun) {
        bun.reset();
        delete modules["bun:test"];
        delete modules["bun:jsc"];
        try {
          bun.restore();
        } catch (e) {
          report.failed++;
          diagnostic("Bun cleanup", e);
        }
      }
      try {
        try {
          objectURLs?.clear();
          node?.runner?.reset();
        } finally {
          try {
            mocks.restoreFileState();
          } finally {
            bun?.restoreHost();
          }
        }
      } catch (e) {
        report.failed++;
        diagnostic("restoreFileState", e);
      }
      // Leftover timers and the next file in a shared realm must not inherit
      // the limit of the last callback.
      if (jestAdapter || mocha || ava || node?.runner) beginCallback(0);
    }
  }
  // The host maps error locations unless it finds "failed":0, which any other
  // file of a group can contribute. An unescaped quote is never inside a string.
  function groupReport(text) {
    return /"failed":[1-9]/.test(text) ? text.replaceAll('"failed":0', '"failed": 0') : text;
  }
  // Configured files also need their own results, failures and adapter state.
  async function closeDOM() {
    try {
      await globalThis.__bloodtest_dom__?.close?.();
    } catch (error) {
      report.failed++;
      diagnostic("DOM teardown", error);
    }
  }
  async function runShared(reports) {
    const paths = links[0]["*"];
    let entries;
    Object.defineProperty(state, "report", { get: () => groupReport("[" + reports.join() + "]") });
    try {
      configure();
      await enter((value) => { entries = value; });
    } catch (error) {
      entries = paths.map(() => () => { throw error; });
    }
    // A late error fails the file that is running, not the whole group.
    const late = (kind) => (error) => {
      report.failed++;
      diagnostic(kind, error);
    };
    execute.fileRejection = late("Unhandled promise rejection");
    state.onTimerError = late("Uncaught timer error");
    // The host reports a rejection once the microtask queue is empty. Return
    // to it after each file. Like finishTimers, include the first timer turn.
    const sleep = setTimeout;
    const turn = () => new Promise((done) =>
      [...state.timerIds()].length ? sleep(done, 1) : realNextTick(done));
    for (const file of entries) {
      testPath = paths[reports.length];
      report = emptyReport();
      current = suite("", false);
      pendingGroups = undefined;
      collecting = true;
      if (testIds) {
        cases = [];
        outcomes = new Map();
        recordedCases = [];
      }
      beginCallback(0);
      renewVitest();
      await runFile(file);
      await turn();
      if (reports.length === paths.length - 1) {
        // A leaked interval must not keep the finished group alive.
        beginCallback(0);
        await closeDOM();
        state.finishTimers();
        execute.fileRejection = state.onTimerError = undefined;
      }
      reports.push(testIds ? reportWithIds() : JSON.stringify(report));
    }
  }
  async function runHost() {
    // Vitest sets no limit here. This one only ends a run that hangs.
    beginCallback(300000);
    hostReport = report;
    try {
      globalThis.console = modules["node:console"] ??= framework("node:console");
      framework("node:timers");
      if (host.phase === "setup") {
        for (const key of keysOf(settings.defines)) globalThis[key] = settings.defines[key];
        exposeEnv({ ...settings.env });
      }
      runHostPhase ??= createHost({
        builtin: nodeModule,
        request: configRequest, clone: structuredClone,
        fileURLToPath: (url) => urlModule().fileURLToPath(url),
        pathToFileURL: (path) => urlModule().pathToFileURL(path),
        transfer: createTransfer(),
        invoke: (fn) => asyncHooks ? asyncHooks.invoke(fn) : fn(),
      });
      const entry = async () => {
        const value = load(0, true);
        await evaluations?.get(0);
        return value;
      };
      report.host = await runHostPhase(host, entry);
    } catch (error) {
      report.failed++;
      report.errors.push(String(error));
    }
    // Timers of a finished phase must not keep the run waiting.
    beginCallback(0);
    state.finishTimers();
    state.report = JSON.stringify(report);
  }
  async function start() {
    if (host) return runHost();
    if (!links[0]["*"]) {
      await runFile(() => {
        if (settings) configure();
        if (selectedFramework === "rstest") {
          const selected = framework("@rstest/core");
          if (!rstestSettings || rstestSettings.globals) {
            Object.assign(globals, selected);
            Object.assign(globalThis, selected);
          }
        }
        if (selectedFramework === "bun") {
          framework("bun:test");
          bun.install(globals);
        }
        if (selectedFramework === "jest") {
          framework("@jest/globals");
          return jestAdapter.start(globals, (path) => {
            const slot = links[0][path];
            load(slot, true);
            return { pending: evaluations?.get(slot), exports: () => load(slot) };
          }, () => {
            const entry = load(0, true);
            if (selector) entry[selector - 1]();
            return entry;
          });
        }
        if (selectedFramework === "mocha") {
          const api = framework("mocha");
          Object.assign(globals, api);
          Object.assign(globalThis, api);
          // Mocha provides no assertion library. A missing plugin must not
          // silently call the built-in expect with a different signature.
          Object.defineProperty(globals, "expect", { get: () => globalThis.expect });
        }
        return enter((entry) => { if (selector) entry[selector - 1](); });
      });
      if (settings) {
        beginCallback(0);
        await closeDOM();
        state.finishTimers();
      } else if (jestSettings?.dom) {
        beginCallback(0);
        try {
          globalThis.jsdom?.window?.close?.();
        } catch {}
        state.disposeTimers();
      }
      if (mocha)
        Object.defineProperty(state, "report", {
          get: () => (testIds ? reportWithIds() : JSON.stringify(report)),
        });
      else state.report = testIds ? reportWithIds() : JSON.stringify(report);
      return;
    }
    // Without isolation, several files share one global and their modules.
    const reports = [];
    if (settings) return runShared(reports);
    // The host reads once, after draining promises and timers. Keep completed
    // results available even if a later file never settles. Encoding each
    // prefix here would serialize the first file once per file in the group.
    Object.defineProperty(state, "report", {
      get: () => groupReport(JSON.stringify(reports)),
    });
    for (const file of load(0)) {
      testPath = links[0]["*"][reports.length];
      report = emptyReport();
      current = suite("", false);
      pendingGroups = undefined;
      collecting = true;
      await runFile(file);
      reports.push(report);
    }
  }
  start();
  return state;
}
// JSC reports unhandled rejections at the end of a microtask checkpoint.
// The native host still fails the file if no listener handles the event and
// the promise has no handler by the time the file is done.
execute.handleRejection = (promise, reason) => {
  const emitter = globalThis.process;
  if (!events || !emitter?._events?.unhandledRejection) {
    execute.fileRejection?.(reason);
    return !!execute.fileRejection;
  }
  return events.EventEmitter.prototype.emit.call(emitter, "unhandledRejection", reason, promise);
};
return execute;
