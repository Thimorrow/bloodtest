// Each realm has one set of async resources. The compiler lowers await to
// Promise reactions in the whole importing graph, including helper modules.
// Native JSC await bypasses .then, so distinguish the runner's empty context
// from an untracked VM job (e.g. async code compiled by eval).
function createAsyncHooks(lower) {
  const root = new Map();
  // Resource ids belong to this realm. Promise jobs share the uninstrumented
  // id 0, while explicit resources and scheduled callbacks get their own id.
  const entry = { id: 1, trigger: 0, owner: {} };
  const promiseJob = { id: 0, trigger: 0, owner: {} };
  let current, active = entry, serial = 1;
  function context() {
    if (!current)
      throw Error(
        "AsyncLocalStorage is unsupported in an untracked JavaScriptCore job",
      );
    return current;
  }
  function call(frame, fn, receiver, args, resource = active) {
    const previous = current, caller = active;
    current = frame;
    active = resource;
    try {
      return Reflect.apply(fn, receiver, args);
    } finally {
      // Restore the caller immediately, even when fn returned a pending Promise.
      current = previous;
      active = caller;
    }
  }
  function capture(fn, resource = { id: ++serial, trigger: active.id, owner: {} }) {
    const frame = current;
    return function (...args) {
      return call(frame, fn, this, args, resource);
    };
  }
  function executionAsyncId() {
    context();
    return active.id;
  }
  function triggerAsyncId() {
    context();
    return active.trigger;
  }
  function executionAsyncResource() {
    context();
    return active.owner;
  }
  function invalidType(name, type) {
    throw Object.assign(TypeError('The "' + name + '" argument must be of type ' + type), {
      code: "ERR_INVALID_ARG_TYPE",
    });
  }

  class AsyncResource {
    #frame;
    #resource;
    constructor(type, options = {}) {
      if (typeof type !== "string") invalidType("type", "string");
      const supplied = typeof options === "number" ? options : options.triggerAsyncId;
      const trigger = supplied === undefined ? executionAsyncId() : supplied;
      if (!Number.isSafeInteger(trigger) || trigger < -1)
        throw Object.assign(RangeError("Invalid triggerAsyncId value: " + trigger), {
          code: "ERR_INVALID_ASYNC_ID",
        });
      // Store scopes are immutable maps. Keep the references to their actual
      // values, so changes to a request object remain visible after scheduling.
      this.#frame = context();
      this.#resource = { id: ++serial, trigger, owner: this };
    }
    asyncId() {
      return this.#resource.id;
    }
    triggerAsyncId() {
      return this.#resource.trigger;
    }
    runInAsyncScope(fn, receiver, ...args) {
      return call(this.#frame, fn, receiver, args, this.#resource);
    }
    bind(fn, receiver) {
      if (typeof fn !== "function") invalidType("fn", "function");
      const resource = this;
      const callback = receiver === undefined
        ? function bound(...args) {
            return resource.runInAsyncScope(fn, this, ...args);
          }
        : this.runInAsyncScope.bind(this, fn, receiver);
      Object.defineProperty(callback, "length", { value: fn.length });
      // The legacy property is writable, but replacing it never redirects
      // the binding away from its original execution context.
      callback.asyncResource = resource;
      return callback;
    }
    static bind(fn, type, receiver) {
      return new AsyncResource(type || fn.name || "bound-anonymous-fn").bind(fn, receiver);
    }
    emitDestroy() {
      // No createHook observers are installed. Node keeps scope execution
      // available after this notification, including for previously bound fns.
      return this;
    }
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
      return AsyncResource.bind(fn);
    }
    static snapshot() {
      return AsyncResource.bind((fn, ...args) => Reflect.apply(fn, undefined, args));
    }
  }
  // The compiler lowers async functions, but not those built from a string.
  // Their constructors, which it reaches through these two samples, lower the
  // new function too. See keepAsyncPrototypes.
  const samples = { function: async function () {}, generator: async function* () {} };
  for (const sample of Object.values(samples)) {
    const prototype = Object.getPrototypeOf(sample);
    const { constructor } = prototype;
    function build(...args) {
      // The native constructor reports syntax errors in the original source.
      return lower("(" + Reflect.construct(constructor, args) + ")");
    }
    Object.defineProperty(build, "name", { value: constructor.name, configurable: true });
    Object.defineProperty(build, "length", { value: 1, configurable: true });
    Object.defineProperty(build, "prototype", { value: prototype, writable: false });
    Object.defineProperty(prototype, "constructor", { value: build, configurable: true });
  }
  Object.defineProperty(globalThis, "__bloodtest_async__", { value: samples, configurable: true });
  // Capture where each reaction is registered, not where the promise was
  // created or resolved. Non-functions must retain Promise pass-through.
  const originalThen = Promise.prototype.then;
  function reaction(fn) {
    return current && typeof fn === "function" ? capture(fn, promiseJob) : fn;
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
                  return call(frame, method, value, [ok, fail], promiseJob);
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
    module: { AsyncLocalStorage, AsyncResource, executionAsyncId, triggerAsyncId, executionAsyncResource },
    capture,
    invoke(fn) {
      const value = call(root, fn, undefined, [], entry);
      // Lowered async generators lose the function tag used by collection.
      // An unconsumed iterator would pass without running the test body.
      // Ask for the symbol first. A callback can also return a framework
      // object, which rejects names that it does not know.
      if (
        typeof value?.[Symbol.asyncIterator] === "function" &&
        typeof value.next === "function"
      )
        throw TypeError("Generator callbacks are unsupported");
      return value;
    },
  };
}
