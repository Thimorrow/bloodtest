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
