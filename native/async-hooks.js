// Each realm has one set of async resources. The compiler lowers await to
// Promise reactions in the whole importing graph, including helper modules.
// Native JSC await bypasses .then, so distinguish the runner's empty context
// from an untracked VM job (e.g. async code compiled by eval).
function createAsyncHooks() {
  const root = new Map();
  let current;
  function context() {
    if (!current)
      throw Error(
        "AsyncLocalStorage is unsupported in an untracked JavaScriptCore job",
      );
    return current;
  }
  function call(frame, fn, receiver, args) {
    const previous = current;
    current = frame;
    try {
      return Reflect.apply(fn, receiver, args);
    } finally {
      // Restore the caller immediately, even when fn returned a pending Promise.
      current = previous;
    }
  }
  function capture(fn) {
    const frame = current;
    return function (...args) {
      return call(frame, fn, this, args);
    };
  }
  class AsyncLocalStorage {
    #default;
    constructor({ defaultValue, name = "" } = {}) {
      this.#default = defaultValue;
      this.name = name;
    }
    getStore() {
      const frame = context();
      return frame.has(this) ? frame.get(this) : this.#default;
    }
    run(store, fn, ...args) {
      const frame = new Map(context());
      frame.set(this, store);
      return call(frame, fn, undefined, args);
    }
    exit(fn, ...args) {
      const frame = new Map(context());
      frame.delete(this);
      return call(frame, fn, undefined, args);
    }
    static bind(fn) {
      if (typeof fn !== "function") throw TypeError("Expected a callback");
      context();
      return Object.defineProperty(capture(fn), "length", { value: fn.length });
    }
    static snapshot() {
      const frame = context();
      return (fn, ...args) => call(frame, fn, undefined, args);
    }
  }
  // Capture where each reaction is registered, not where the promise was
  // created or resolved. Non-functions must retain Promise pass-through.
  const originalThen = Promise.prototype.then;
  function reaction(fn) {
    return current && typeof fn === "function" ? capture(fn) : fn;
  }
  Promise.prototype.then = function then(fulfilled, rejected) {
    return originalThen.call(this, reaction(fulfilled), reaction(rejected));
  };
  // JSC calls a thenable's method in a separate VM job. Capture the frame
  // when the value is resolved, not when it was created or later awaited.
  // Leave native promises and accessors to JSC so identity is preserved
  // and a getter is never invoked twice by the adapter.
  const originalResolve = Promise.resolve;
  Promise.resolve = function resolve(value) {
    const frame = current;
    if (
      frame &&
      this === Promise &&
      value !== null &&
      (typeof value === "object" || typeof value === "function")
    ) {
      try {
        if (!(value instanceof Promise) && "then" in value) {
          let proto = value;
          for (let i = 0; proto && i < 64; i++, proto = Object.getPrototypeOf(proto)) {
            const descriptor = Object.getOwnPropertyDescriptor(proto, "then");
            if (!descriptor) continue;
            const method = descriptor.value;
            if (typeof method === "function")
              return originalResolve.call(this, {
                then(ok, fail) {
                  return call(frame, method, value, [ok, fail]);
                },
              });
            break;
          }
        }
      } catch {
        // A proxy can throw on inspection. Resolve the original normally.
      }
    }
    return originalResolve.call(this, value);
  };
  return {
    module: { AsyncLocalStorage },
    capture,
    invoke(fn) {
      const value = call(root, fn, undefined, []);
      // Lowered async generators lose the function tag used by collection.
      // An unconsumed iterator would pass without running the test body.
      if (
        typeof value?.next === "function" &&
        typeof value[Symbol.asyncIterator] === "function"
      )
        throw TypeError("Generator callbacks are unsupported");
      return value;
    },
  };
}
