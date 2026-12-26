// Match esbuild's fallback keys on engines without explicit resource management.
for (const name of ["dispose", "asyncDispose"])
  if (!(name in Symbol))
    Object.defineProperty(Symbol, name, { value: Symbol.for("Symbol." + name) });

function installEncoding() {
  function lazy(name, create) {
    if (name in globalThis) return;
    function set(value) {
      Object.defineProperty(globalThis, name, {
        value,
        writable: true,
        configurable: true,
      });
    }
    Object.defineProperty(globalThis, name, {
      configurable: true,
      set,
      get() {
        const ctor = create();
        Object.defineProperty(ctor.prototype, Symbol.toStringTag, {
          value: name,
          configurable: true,
        });
        for (const key of Object.getOwnPropertyNames(ctor.prototype))
          if (key !== "constructor")
            Object.defineProperty(ctor.prototype, key, { enumerable: true });
        set(ctor);
        return ctor;
      },
    });
  }
  lazy("TextEncoder", () => createEncoding().encoder());
  lazy("TextDecoder", () =>
    createEncoding().decoder(typeof loadDecoderTables === "function" ? loadDecoderTables : undefined),
  );
}

// A subset of the WHATWG fetch classes, built on first use. There is no
// network. Input outside the subset throws instead of being approximated.
function installWeb(abortTimer) {
  let web, blobs, forms, clone, workers;
  const getBlobs = () => (blobs ??= createBlobs());
  const getForms = () => (forms ??= createForms(getBlobs));
  const getWeb = () => (web ??= createWeb(getBlobs, getForms, abortTimer));
  const getClone = () => (clone ??= createClone(() => blobs, () => workers));
  const threadModule = () => (workers ??= createWorkerThreads(
    getWeb(), getClone, fn => realNextTick(fn),
    fn => asyncHooks ? asyncHooks.capture(fn) : fn,
  )).api;
  function define(key, value, enumerable) {
    Object.defineProperty(globalThis, key, {
      value,
      enumerable,
      configurable: true,
      writable: true,
    });
  }
  function lazy(key, load, enumerable = false) {
    if (!(key in globalThis))
      Object.defineProperty(globalThis, key, {
        configurable: true,
        enumerable,
        get() {
          const value = load();
          define(key, value, enumerable);
          return value;
        },
        set(value) {
          define(key, value, enumerable);
        },
      });
  }
  for (const key of [
    "AbortController",
    "AbortSignal",
    "DOMException",
    "Event",
    "EventTarget",
    "CustomEvent",
    "MessageEvent",
    "CloseEvent",
    "Headers",
    "Request",
    "Response",
  ]) lazy(key, () => getWeb()[key]);
  for (const key of ["Blob", "File"]) lazy(key, () => getBlobs()[key]);
  lazy("FormData", () => getForms().FormData);
  lazy("structuredClone", getClone, true);
  if (typeof createWorkerThreads === "function")
    for (const key of ["MessageChannel", "MessagePort"])
      lazy(key, () => threadModule()[key]);
  for (const key of ["atob", "btoa"])
    lazy(key, () => createEncoding()[key], true);
  if (!("fetch" in globalThis))
    define(
      "fetch",
      async function fetch() {
        throw Error("fetch is unsupported: there is no network. Mock it.");
      },
      true,
    );
  return { threadModule, getBlobs };
}
