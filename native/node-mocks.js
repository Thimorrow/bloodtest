// Node spies expose a per-function .mock context, even when the target is
// inherited. Never attach metadata to the original function or to a prototype.
function createNodeMocks(errors) {
  "use strict";
  const { invalid, unsupported } = errors;
  const { getOwnPropertyDescriptor: descriptor, defineProperty: define } =
    Object;
  const RealDate = Date;
  const states = new WeakMap();
  const enabled = new Set();

  function invalidValue(message) {
    return Object.assign(TypeError(message), { code: "ERR_INVALID_ARG_VALUE" });
  }
  function checkFunction(value, name) {
    if (typeof value !== "function") throw invalid(name, "a function", value);
  }
  function integer(value, name, minimum) {
    if (typeof value !== "number") throw invalid(name, "a number", value);
    if (!Number.isSafeInteger(value) || value < minimum)
      throw Object.assign(RangeError(name + " is out of range"), {
        code: "ERR_OUT_OF_RANGE",
      });
    return value;
  }
  function checkTarget(object, key) {
    if (
      object === null ||
      (typeof object !== "object" && typeof object !== "function")
    )
      throw invalid("object", "an object or function", object);
    if (typeof key !== "string" && typeof key !== "symbol")
      throw invalid("methodName", "a string or symbol", key);
  }
  function config(options) {
    if (
      options === null ||
      typeof options !== "object" ||
      Array.isArray(options)
    )
      throw invalid("options", "an object", options);
    const { times = Infinity } = options;
    if (times !== Infinity) integer(times, "options.times", 1);
    return times;
  }
  function next(state, index) {
    if (state.once.has(index)) {
      const value = state.once.get(index);
      state.once.delete(index);
      return value;
    }
    return state.implementation;
  }
  class MockFunctionContext {
    get calls() {
      return states.get(this).events.slice();
    }
    callCount() {
      return states.get(this).events.length;
    }
    mockImplementation(fn) {
      checkFunction(fn, "implementation");
      states.get(this).implementation = fn;
    }
    mockImplementationOnce(fn, index = this.callCount()) {
      checkFunction(fn, "implementation");
      states.get(this).once.set(integer(index, "onCall", this.callCount()), fn);
    }
    resetCalls() {
      states.get(this).events.length = 0;
    }
    restore() {
      const state = states.get(this);
      if (state.restore) state.restore();
      else state.implementation = state.original;
    }
  }
  function spy(tracker, original, implementation, options, restore) {
    checkFunction(original, "original");
    checkFunction(implementation, "implementation");
    const context = new MockFunctionContext();
    const state = {
      original,
      implementation,
      restore,
      times: config(options),
      events: [],
      once: new Map(),
    };
    states.set(context, state);
    tracker.push(context);
    function call(receiver, args, newTarget) {
      const index = state.events.length;
      const fn = next(state, index);
      if (index + 1 === state.times) context.restore();
      const entry = {
        __proto__: null,
        arguments: args,
        error: undefined,
        result: undefined,
        stack: Error(),
        target: newTarget ? original : undefined,
        this: receiver,
      };
      try {
        if (newTarget)
          entry.result = entry.this = Reflect.construct(fn, args, newTarget);
        else entry.result = Reflect.apply(fn, receiver, args);
        return entry.result;
      } catch (error) {
        entry.error = error;
        throw error;
      } finally {
        // Recursive calls complete before their caller.
        state.events.push(entry);
      }
    }
    return new Proxy(original, {
      get: (target, key, receiver) =>
        key === "mock" ? context : Reflect.get(target, key, receiver),
      apply: (target, receiver, args) => call(receiver, args),
      construct: (target, args, newTarget) => call(undefined, args, newTarget),
    });
  }

  class MockPropertyContext {
    get accesses() {
      return states.get(this).events.slice();
    }
    accessCount() {
      return states.get(this).events.length;
    }
    mockImplementation(value) {
      const state = states.get(this);
      const n = state.events.length;
      state.implementation = state.once.has(n) ? next(state, n) : value;
      state.events.push({
        __proto__: null,
        type: "set",
        value: state.implementation,
        stack: Error(),
      });
    }
    mockImplementationOnce(value, index = this.accessCount()) {
      states
        .get(this)
        .once.set(integer(index, "onAccess", this.accessCount()), value);
    }
    resetAccesses() {
      states.get(this).events.length = 0;
    }
    restore() {
      states.get(this).restore();
    }
  }
  class MockTracker {
    #entries = [];
    #timers;
    get timers() {
      return (this.#timers ??= new MockTimers());
    }
    fn(original = function original() {}, implementation, options = {}) {
      if (original && typeof original === "object") {
        options = original;
        original = function original() {};
      } else if (implementation && typeof implementation === "object") {
        options = implementation;
        implementation = undefined;
      }
      return spy(
        this.#entries,
        original,
        implementation === undefined ? original : implementation,
        options,
      );
    }
    method(object, key, implementation, options = {}) {
      checkTarget(object, key);
      if (implementation && typeof implementation === "object") {
        options = implementation;
        implementation = undefined;
      }
      config(options);
      const { getter = false, setter = false } = options;
      if (typeof getter !== "boolean" || typeof setter !== "boolean")
        throw invalid("getter and setter", "booleans", options);
      if (getter && setter)
        throw invalidValue("Cannot mock a getter and setter together");
      let owner = object,
        original;
      while (owner && !(original = descriptor(owner, key)))
        owner = Object.getPrototypeOf(owner);
      const kind = getter ? "get" : setter ? "set" : "value";
      const fn = original?.[kind];
      if (typeof fn !== "function")
        throw invalidValue(String(key) + " must be a method");
      const replacement = spy(
        this.#entries,
        fn,
        implementation === undefined ? fn : implementation,
        options,
        () => define(object, key, original),
      );
      try {
        define(object, key, { ...original, [kind]: replacement });
      } catch (error) {
        this.#entries.pop();
        throw error;
      }
      return replacement;
    }
    #accessor(kind, object, key, implementation, options) {
      if (implementation && typeof implementation === "object") {
        options = implementation;
        implementation = undefined;
      }
      return this.method(object, key, implementation, {
        ...options,
        [kind]: true,
      });
    }
    getter(...args) {
      return this.#accessor("getter", ...args);
    }
    setter(...args) {
      return this.#accessor("setter", ...args);
    }
    property(object, key, value) {
      checkTarget(object, key);
      const original = descriptor(object, key);
      if (!original)
        throw invalidValue(String(key) + " is not an own property");
      if (!("value" in original))
        throw invalidValue("Use mock.getter or mock.setter for an accessor");
      const context = new MockPropertyContext();
      const state = {
        events: [],
        once: new Map(),
        implementation: arguments.length > 2 ? value : original.value,
        restore: () => define(object, key, original),
      };
      states.set(context, state);
      define(object, key, {
        enumerable: original.enumerable,
        configurable: original.configurable,
        get() {
          const value = next(state, state.events.length);
          state.events.push({
            __proto__: null,
            type: "get",
            value,
            stack: Error(),
          });
          return value;
        },
        set: context.mockImplementation.bind(context),
      });
      this.#entries.push(context);
      return new Proxy(object, {
        get: (target, name, receiver) =>
          name === "mock" ? context : Reflect.get(target, name, receiver),
      });
    }
    module() {
      throw unsupported("mock.module");
    }
    restoreAll() {
      // Unwind in reverse order so a second spy cannot resurrect a first
      // spy on the same descriptor during file cleanup.
      let failed;
      for (let i = this.#entries.length - 1; i >= 0; i--) {
        try {
          this.#entries[i].restore();
        } catch (error) {
          failed ??= error;
        }
      }
      if (failed) throw failed;
    }
    reset() {
      try {
        this.restoreAll();
      } finally {
        this.#entries.length = 0;
        this.#timers?.reset();
      }
    }
  }

  // Node jumps the clock first. Every due callback sees the end of the tick.
  // Intervals reschedule from their previous deadline, not the current time.
  let id = 0;
  class Timeout {
    constructor(queue, callback, runAt, args, interval) {
      this.id = ++id;
      this.callback = callback;
      this.runAt = runAt;
      this.interval = interval;
      this.args = args;
      this.#queue = queue;
      queue.add(this);
    }
    #queue;
    ref() {
      return this;
    }
    unref() {
      return this;
    }
    hasRef() {
      return true;
    }
    refresh() {
      return this;
    }
    close() {
      this.#queue.delete(this);
      return this;
    }
  }
  const apis = ["Date", "setTimeout", "setInterval", "setImmediate"];
  const stateError = (message) =>
    Object.assign(Error(message), { code: "ERR_INVALID_STATE" });
  function time(value) {
    if (typeof value !== "number") throw invalid("time", "a number", value);
    if (value < 0) throw invalidValue("time must be non-negative");
    return value;
  }
  class MockTimers {
    #clock;
    #current() {
      if (!this.#clock)
        throw stateError("Enable MockTimers before advancing time");
      return this.#clock;
    }
    enable(options) {
      if (this.#clock) throw stateError("MockTimers is already enabled");
      const { apis: selected = apis, now = 0 } = options ?? {};
      if (!Array.isArray(selected))
        throw invalid("options.apis", "an array", selected);
      const unique = new Set();
      for (const name of selected) {
        if (!apis.includes(name))
          throw invalidValue("Unsupported timer API: " + String(name));
        if (enabled.has(name) || unique.has(name))
          throw stateError(name + " is already being mocked");
        unique.add(name);
      }
      if (Number.isNaN(now)) throw invalidValue("Invalid initial epoch");
      const clock = {
        now: time(now instanceof RealDate ? now.getTime() : now),
        queue: new Set(),
        saved: new Map(),
        selected: unique,
      };
      // References saved by the test follow this tracker across reset and
      // re-enable. They must not keep an old timer queue alive.
      const currentTime = () => this.#clock?.now ?? 0;
      function Date(...args) {
        if (!new.target) return new RealDate(currentTime()).toString();
        return Reflect.construct(
          RealDate,
          args.length ? args : [currentTime()],
          new.target,
        );
      }
      Date.prototype = RealDate.prototype;
      for (const key of ["length", "parse", "UTC"])
        define(Date, key, descriptor(RealDate, key));
      define(Date, "now", {
        ...descriptor(RealDate, "now"),
        value: function now() {
          return currentTime();
        },
      });
      Date.toString = function toString() {
        return RealDate.toString();
      };
      define(Date, "isMock", { value: true, enumerable: true });
      function schedule(callback, delay, args, repeat) {
        checkFunction(callback, "callback");
        const ms = Number(delay) || 0;
        return new Timeout(
          clock.queue,
          callback,
          clock.now + ms,
          args,
          repeat ? Math.max(ms, 1) : undefined,
        );
      }
      const replacements = {
        Date,
        setTimeout: (fn, delay, ...args) => schedule(fn, delay, args, false),
        setInterval: (fn, delay, ...args) => schedule(fn, delay, args, true),
        setImmediate: (fn, ...args) => schedule(fn, -1, args, false),
      };
      function replace(name, value) {
        clock.saved.set(name, descriptor(globalThis, name));
        define(globalThis, name, {
          value,
          configurable: true,
          writable: true,
          enumerable: name !== "Date",
        });
      }
      const clear = (handle) => {
        clock.queue.delete(handle);
      };
      this.#clock = clock;
      try {
        for (const name of unique) {
          enabled.add(name);
          replace(name, replacements[name]);
          if (name !== "Date") replace("clear" + name.slice(3), clear);
        }
      } catch (error) {
        this.reset();
        throw error;
      }
    }
    setTime(value) {
      this.#current().now = time(value);
    }
    tick(milliseconds = 1) {
      const clock = this.#current();
      clock.now += time(milliseconds);
      for (let count = 0; this.#clock === clock; count++) {
        let first;
        for (const timer of clock.queue)
          if (
            timer.runAt <= clock.now &&
            (!first ||
              timer.runAt < first.runAt ||
              (timer.runAt === first.runAt && timer.id < first.id))
          )
            first = timer;
        if (!first) return;
        if (count >= 100000)
          throw Error("Too many mock timer callbacks in a single tick");
        if (first.interval === undefined) clock.queue.delete(first);
        else first.runAt += first.interval;
        Reflect.apply(first.callback, undefined, first.args);
      }
    }
    runAll() {
      const clock = this.#current();
      if (!clock.queue.size) return;
      // Only deadlines scheduled at the start of this call set its horizon.
      let last = -Infinity;
      for (const timer of clock.queue) last = Math.max(last, timer.runAt);
      this.tick(last - clock.now);
    }
    reset() {
      const clock = this.#clock;
      if (!clock) return;
      this.#clock = undefined;
      clock.queue.clear();
      for (const name of clock.selected) enabled.delete(name);
      let failed;
      for (const [name, original] of clock.saved) {
        try {
          if (original) define(globalThis, name, original);
          else delete globalThis[name];
        } catch (error) {
          failed ??= error;
        }
      }
      if (failed) throw failed;
    }
  }
  if (Symbol.dispose) {
    Timeout.prototype[Symbol.dispose] = function () {
      this.close();
    };
    MockTimers.prototype[Symbol.dispose] = MockTimers.prototype.reset;
  }
  return () => new MockTracker();
}
