// Adapt the existing VM queue. The scheduler still uses real deadlines. The
// public modules follow the globals replaced by node:test's selected mocks.
function createNodeTimers(queue) {
  "use strict";
  const { schedule, immediate, cancel, reference } = queue;
  const timers = {};
  const promises = {};
  const invalid = (name, type) =>
    Object.assign(TypeError('The "' + name + '" argument must be ' + type), {
      code: "ERR_INVALID_ARG_TYPE",
    });
  class Timeout {
    #id;
    #ref = true;
    #start;
    constructor(fn, delay, args, kind) {
      if (typeof fn !== "function") throw invalid("callback", "a function");
      const run = queue.capture(() => Reflect.apply(fn, this, args));
      this.#start = () =>
        kind === "setImmediate"
          ? immediate(run)
          : schedule(kind === "setInterval", run, delay, []);
      this.#id = this.#start();
    }
    [Symbol.toPrimitive]() {
      return this.#id;
    }
    hasRef() {
      return this.#ref;
    }
    ref() {
      this.#ref = true;
      reference(this.#id, true);
      return this;
    }
    unref() {
      this.#ref = false;
      reference(this.#id, false);
      return this;
    }
    refresh() {
      cancel(this.#id);
      this.#id = this.#start();
      if (!this.#ref) this.unref();
      return this;
    }
    close() {
      cancel(this.#id);
      return this;
    }
  }
  if (Symbol.dispose)
    Timeout.prototype[Symbol.dispose] = function () {
      this.close();
    };
  // happy-dom checks the class name before it cancels an animation frame.
  class Immediate extends Timeout {}
  const clear = (handle) => {
    if (handle instanceof Timeout) handle.close();
    else if (typeof handle === "number" || typeof handle === "string")
      cancel(handle);
  };
  const api = {
    setTimeout: (fn, delay, ...args) =>
      new Timeout(fn, delay, args, "setTimeout"),
    clearTimeout: clear,
    setInterval: (fn, delay, ...args) =>
      new Timeout(fn, delay, args, "setInterval"),
    clearInterval: clear,
    setImmediate: (fn, ...args) => new Immediate(fn, 0, args, "setImmediate"),
    clearImmediate: clear,
  };
  const fakeTimerMark = Symbol.for("bloodtest.fakeTimer");
  for (const [name, fn] of Object.entries(api)) {
    // Leave preinstalled user replacements alone.
    if (globalThis[name] === queue.original[name]) globalThis[name] = fn;
    let assigned = false,
      override;
    Object.defineProperty(timers, name, {
      enumerable: true,
      configurable: true,
      get() {
        if (assigned) return override;
        const current = globalThis[name];
        // Vitest/Jest fake timers replace globalThis timers without replacing
        // node:timers (React 19's act() relies on module.require("timers").setImmediate).
        // Ordinary jest.spyOn(globalThis, "setTimeout") spies do not carry the
        // fake clock mark, so node:timers still forwards to them.
        if (
          current &&
          (Object.hasOwn(current, "clock") ||
            Object.hasOwn(current, fakeTimerMark))
        )
          return fn;
        return current;
      },
      set(value) {
        assigned = true;
        override = value;
      },
    });
  }

  function options(value) {
    if (value === null || typeof value !== "object" || Array.isArray(value))
      throw invalid("options", "an object");
    const { signal, ref = true } = value;
    if (signal !== undefined && !(signal instanceof AbortSignal))
      throw invalid("options.signal", "an instance of AbortSignal");
    if (typeof ref !== "boolean") throw invalid("options.ref", "a boolean");
    return { signal, ref };
  }
  function abort(signal) {
    return Object.assign(
      Error("The operation was aborted", { cause: signal.reason }),
      { name: "AbortError", code: "ABORT_ERR" },
    );
  }
  function delay(kind, ms, value, opts) {
    return new Promise((resolve, reject) => {
      const { signal, ref } = options(opts);
      if (signal?.aborted) throw abort(signal);
      const stop = timers["clear" + kind];
      function done() {
        signal?.removeEventListener("abort", cancel);
        resolve(value);
      }
      const handle =
        kind === "Immediate"
          ? timers.setImmediate(done)
          : timers.setTimeout(done, ms);
      function cancel() {
        stop(handle);
        reject(abort(signal));
      }
      if (!ref) handle.unref?.();
      signal?.addEventListener("abort", cancel, { once: true });
    });
  }
  promises.setTimeout = (ms = 1, value, opts = {}) =>
    delay("Timeout", ms, value, opts);
  promises.setImmediate = (value, opts = {}) =>
    delay("Immediate", 0, value, opts);
  promises.setInterval = async function* (ms = 1, value, opts = {}) {
    const { signal, ref } = options(opts);
    if (signal?.aborted) throw abort(signal);
    let queued = 0,
      wake;
    const stop = timers.clearInterval;
    const handle = timers.setInterval(() => {
      queued++;
      wake?.();
    }, ms);
    function cancel() {
      stop(handle);
      wake?.();
    }
    if (!ref) handle.unref?.();
    signal?.addEventListener("abort", cancel, { once: true });
    try {
      for (;;) {
        if (!queued && !signal?.aborted)
          await new Promise((resolve) => {
            wake = resolve;
          });
        wake = undefined;
        if (!queued && signal?.aborted) throw abort(signal);
        queued--;
        yield value;
      }
    } finally {
      signal?.removeEventListener("abort", cancel);
      stop(handle);
    }
  };
  promises.scheduler = {
    wait(ms, options) {
      return promises.setTimeout(ms, undefined, options);
    },
    yield() {
      return promises.setImmediate();
    },
  };
  timers.promises = promises;
  return timers;
}
