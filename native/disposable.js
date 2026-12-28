// Explicit resource management for engines without it, as in Node 24. The
// compiler lowers `using` itself and only needs SuppressedError from here.
function createDisposables() {
  class SuppressedError extends Error {
    constructor(error, suppressed, message, options) {
      super(message === undefined ? undefined : `${message}`, options);
      for (const [key, value] of [["error", error], ["suppressed", suppressed]])
        Object.defineProperty(this, key, { value, writable: true, configurable: true });
    }
  }
  function describe(prototype, name, properties) {
    for (const [key, value] of Object.entries(properties))
      Object.defineProperty(prototype, key, { value, writable: true, configurable: true });
    Object.defineProperty(prototype, Symbol.toStringTag, { value: name, configurable: true });
  }
  describe(SuppressedError.prototype, undefined, { name: "SuppressedError", message: "" });
  delete SuppressedError.prototype[Symbol.toStringTag];

  // Later failures wrap the ones before them, in the order of disposal.
  const suppress = (state, error) => {
    state.error = state.failed ? new SuppressedError(error, state.error, "An error was suppressed during disposal.") : error;
    state.failed = true;
  };
  function resource(value, key, fallback) {
    if (value == null) return;
    if (typeof value !== "object" && typeof value !== "function")
      throw TypeError(String(value) + " is not an object");
    const method = value[key] ?? (fallback && value[fallback]);
    if (typeof method !== "function") throw TypeError("Object is not disposable.");
    return () => method.call(value);
  }
  function stack(name, dispose, key, fallback) {
    const Class = { [name]: class {
      #items = [];
      #disposed = false;
      #open(method) {
        if (this.#disposed)
          throw ReferenceError(`Cannot call ${name}.prototype.${method} on an already-disposed ${name}`);
      }
      get disposed() { return this.#disposed; }
      use(value) {
        this.#open("use");
        const release = resource(value, key, fallback);
        // An asynchronous stack still waits once for a missing resource.
        if (release || fallback) this.#items.push(release);
        return value;
      }
      adopt(value, onDispose) {
        this.#open("adopt");
        if (typeof onDispose !== "function") throw TypeError(String(onDispose) + " is not a function");
        this.#items.push(() => onDispose(value));
        return value;
      }
      defer(onDispose) {
        this.#open("defer");
        if (typeof onDispose !== "function") throw TypeError(String(onDispose) + " is not a function");
        this.#items.push(() => onDispose());
      }
      move() {
        this.#open("move");
        const next = new Class();
        next.#items = this.#items;
        this.#items = [];
        this.#disposed = true;
        return next;
      }
      static take(target) {
        if (target.#disposed) return [];
        target.#disposed = true;
        const items = target.#items.reverse();
        target.#items = [];
        return items;
      }
    } }[name];
    const { take } = Class;
    delete Class.take;
    const method = fallback ? "disposeAsync" : "dispose";
    const release = { [method]() { return dispose(take(this)); } }[method];
    describe(Class.prototype, name, { [method]: release });
    Object.defineProperty(Class.prototype, key, { value: release, writable: true, configurable: true });
    return Class;
  }
  return {
    SuppressedError,
    DisposableStack: stack("DisposableStack", (items) => {
      const state = { failed: false };
      for (const item of items)
        try { item(); } catch (error) { suppress(state, error); }
      if (state.failed) throw state.error;
    }, Symbol.dispose),
    AsyncDisposableStack: stack("AsyncDisposableStack", async (items) => {
      const state = { failed: false };
      for (const item of items)
        try { await item?.(); } catch (error) { suppress(state, error); }
      if (state.failed) throw state.error;
    }, Symbol.asyncDispose, Symbol.dispose),
  };
}
