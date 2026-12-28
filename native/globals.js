// Unlike the fallback in compiled helpers, the real symbols are not registered.
for (const name of ["dispose", "asyncDispose"])
  if (!(name in Symbol))
    Object.defineProperty(Symbol, name, { value: Symbol("Symbol." + name) });

{
  const iterProto = Object.getPrototypeOf(Object.getPrototypeOf([][Symbol.iterator]()));
  if (iterProto && typeof iterProto[Symbol.dispose] !== "function") {
    Object.defineProperty(iterProto, Symbol.dispose, {
      writable: true,
      configurable: true,
      value() {
        const ret = this.return;
        if (ret != null) ret.call(this);
      },
    });
  }
  const asyncIterProto = Object.getPrototypeOf(
    Object.getPrototypeOf(Object.getPrototypeOf((async function* () {})())),
  );
  if (asyncIterProto && typeof asyncIterProto[Symbol.asyncDispose] !== "function") {
    Object.defineProperty(asyncIterProto, Symbol.asyncDispose, {
      writable: true,
      configurable: true,
      async value() {
        const ret = this.return;
        if (ret != null) await ret.call(this);
      },
    });
  }
}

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

// Configured Vitest runs install a fetch for the servers of the same file.
let networkFetch;
const offlineFetch = () => Error("fetch is unsupported: there is no network. Mock it.");

// A subset of the WHATWG fetch classes, built on first use. There is no
// network. Input outside the subset throws instead of being approximated.
// Buffers of a file share one pool. Detaching it would break all of them.
const untransferable = new WeakSet();

function installWeb(abortTimer) {
  let web, blobs, forms, clone, workers;
  const getBlobs = () => (blobs ??= createBlobs());
  const getForms = () => (forms ??= createForms(getBlobs));
  const getWeb = () => (web ??= createWeb(getBlobs, getForms, abortTimer));
  const getClone = () => (clone ??= createClone(() => blobs, () => workers, untransferable, (value) => isProxy(value)));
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
      async function fetch(...args) {
        if (networkFetch) return networkFetch(...args);
        throw offlineFetch();
      },
      true,
    );
  return {
    threadModule,
    getBlobs,
    getWeb,
    getForms,
    loadedWeb: () => ({ ...web, ...blobs, ...forms }),
    eventTargetListeners: (target, type) => getWeb().eventTargetListeners(target, type),
  };
}

// JSC materializes stack as an own data property, bypassing prototype
// getters. Keep the native constructor on the ordinary, unformatted path.
{
  const NativeError = Error;
  const capture = NativeError.captureStackTrace;
  let formatter, wrapped;

  class CallSite {
    constructor(frame) {
      const at = frame.indexOf("@");
      this.name = frame.slice(0, at) || null;
      this.location = frame.slice(at + 1);
      const match = /^(.*):(\d+):(\d+)$/.exec(this.location);
      this.file = match ? match[1] : null;
      this.line = match ? +match[2] : null;
      this.column = match ? +match[3] : null;
    }
    getFileName() { return this.file; }
    getLineNumber() { return this.line; }
    getColumnNumber() { return this.column; }
    getFunctionName() { return this.name; }
    getMethodName() { return this.name?.split(".").pop() ?? null; }
    getTypeName() { return this.name?.includes(".") ? this.name.slice(0, this.name.lastIndexOf(".")) : null; }
    isNative() { return this.location === "[native code]"; }
    isEval() { return this.name === "eval code"; }
    getEvalOrigin() { return this.isEval() ? this.location : undefined; }
    isToplevel() { return !this.getTypeName() && !this.isConstructor(); }
    isConstructor() { return this.name === "constructor"; }
    toString() { return this.name ? this.name + " (" + this.location + ")" : this.location; }
  }

  function prepare(target, stack = "") {
    function save(value) {
      Object.defineProperty(target, "stack", { value, writable: true, configurable: true });
      return value;
    }
    Object.defineProperty(target, "stack", {
      configurable: true,
      set: save,
      get() {
        if (typeof formatter !== "function") return save(stack);
        const sites = stack.split("\n").filter(frame => frame.includes("@"))
          .map(frame => new CallSite(frame));
        return save(formatter.call(Error, target, sites));
      },
    });
    return target;
  }

  function captureStackTrace(target, constructorOpt) {
    if (capture) {
      capture(target, constructorOpt || captureStackTrace);
      prepare(target, target.stack);
    } else {
      const frames = (new NativeError().stack ?? "").split("\n").slice(1);
      if (typeof constructorOpt === "function") {
        const index = frames.findIndex(frame => frame.startsWith(constructorOpt.name + "@"));
        frames.splice(0, index < 0 ? frames.length : index + 1);
      }
      const stack = frames.join("\n");
      if (typeof formatter === "function") prepare(target, stack);
      else Object.defineProperty(target, "stack", { value: stack, writable: true, configurable: true });
    }
  }
  if (!capture) Object.defineProperty(NativeError, "captureStackTrace", {
    value: captureStackTrace, writable: true, configurable: true,
  });
  Object.defineProperty(NativeError, "prepareStackTrace", {
    configurable: true,
    get() { return formatter; },
    set(value) {
      formatter = value;
      if (typeof value !== "function") {
        if (globalThis.Error === wrapped) globalThis.Error = NativeError;
        return;
      }
      wrapped ??= new Proxy(NativeError, {
        get(target, key, receiver) {
          return key === "captureStackTrace" ? captureStackTrace : Reflect.get(target, key, receiver);
        },
        deleteProperty(target, key) {
          if (key !== "prepareStackTrace") return Reflect.deleteProperty(target, key);
          target.prepareStackTrace = undefined;
          return true;
        },
        construct(target, args, newTarget) {
          const error = Reflect.construct(target, args, newTarget);
          return prepare(error, error.stack);
        },
        apply(target, receiver, args) {
          const error = Reflect.apply(target, receiver, args);
          return prepare(error, error.stack?.replace(/^apply@.*\n@\[native code\]\n/, ""));
        },
      });
      globalThis.Error = wrapped;
    },
  });
}
