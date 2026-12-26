// Bun shares the matchers' weak state table, but has its own function
// prototype, implementation queue, property spies and disposal semantics.
function createBunMocks(mocks, guard, setDefaultTimeout, modules) {
  const { states } = mocks.load();
  const functions = new Set(),
    spies = new Map();
  let order = 0;
  function state(fn) {
    const data = states.get(fn);
    if (!data?.bun) {
      const error = TypeError("Expected a Mock function as this");
      error.code = "ERR_INVALID_THIS";
      throw error;
    }
    return data;
  }
  function history() {
    return Object.defineProperty(
      {
        calls: [],
        contexts: [],
        instances: [],
        results: [],
        invocationCallOrder: [],
      },
      "lastCall",
      {
        get() {
          return this.calls.at(-1);
        },
      },
    );
  }
  function implementation(fn) {
    if (fn && typeof fn !== "function")
      throw TypeError("Expected mock implementation to be callable");
    return { fn: fn || undefined };
  }
  function configure(fn, value, once) {
    const data = state(fn);
    if (once) data.once.push(value);
    else data.default = value;
    return fn;
  }
  function restore(fn) {
    const descriptor = spies.get(fn);
    if (!descriptor) return;
    if (descriptor.cell) {
      if (descriptor.cell.get() === fn) descriptor.cell.set(descriptor.original);
      spies.delete(fn);
      return;
    }
    const { target, key, own } = descriptor;
    const object = target.deref();
    if (!object) {
      spies.delete(fn);
      return;
    }
    if (own) Object.defineProperty(object, key, own);
    else if (!Reflect.deleteProperty(object, key))
      throw TypeError("Cannot restore " + String(key));
    spies.delete(fn);
  }
  const methods = {
    get mock() {
      return state(this).log;
    },
    set mock(_) {
      throw TypeError("Cannot replace mock history");
    },
    get _protoImpl() {
      return methods.getMockImplementation.call(this);
    },
    get _isMockFunction() {
      return true;
    },
    getMockName() {
      return state(this).name;
    },
    mockName(name) {
      const data = state(this);
      if (name) {
        data.name = String(name);
        Object.defineProperty(this, "name", {
          value: data.name,
          configurable: true,
        });
      }
      return this;
    },
    getMockImplementation() {
      const data = state(this);
      return (data.once[0] ?? data.default)?.fn;
    },
    mockClear() {
      state(this).log = history();
      return this;
    },
    mockReset() {
      const data = state(this);
      data.log = history();
      data.once = [];
      data.default = undefined;
      return this;
    },
    mockRestore() {
      methods.mockReset.call(this);
      restore(this);
      return this;
    },
    mockImplementation(fn) {
      return configure(this, implementation(fn));
    },
    mockImplementationOnce(fn) {
      return configure(this, implementation(fn), true);
    },
    mockReturnValue(value) {
      return configure(this, { value });
    },
    mockReturnValueOnce(value) {
      return configure(this, { value }, true);
    },
    mockResolvedValue(value) {
      return configure(this, { resolve: true, value });
    },
    mockResolvedValueOnce(value) {
      return configure(this, { resolve: true, value }, true);
    },
    mockRejectedValue(value) {
      return configure(this, { reject: true, value });
    },
    mockRejectedValueOnce(value) {
      return configure(this, { reject: true, value }, true);
    },
    mockReturnThis() {
      return configure(this, { self: true });
    },
    withImplementation(fn, callback) {
      const data = state(this),
        temporary = implementation(fn);
      if (!temporary.fn || typeof callback !== "function")
        throw TypeError("withImplementation requires two functions");
      const original = data.default,
        queue = data.once;
      const undo = () => {
        data.default = original;
        data.once = queue;
      };
      data.default = temporary;
      data.once = [];
      try {
        const value = callback();
        if (typeof value?.then === "function")
          return Promise.resolve(value).finally(undo);
      } catch (error) {
        undo();
        throw error;
      }
      undo();
    },
  };
  Object.defineProperty(methods, Symbol.dispose, {
    value: methods.mockRestore,
  });
  Object.setPrototypeOf(methods, Function.prototype);
  function create(initial, name) {
    const callable = typeof initial === "function";
    // A callable can install throwing accessors for both metadata fields.
    const sourceName =
      callable && Object.getOwnPropertyDescriptor(initial, "name")?.value;
    const arity =
      callable && Object.getOwnPropertyDescriptor(initial, "length")?.value;
    const data = {
      bun: true,
      name:
        name ??
        (typeof sourceName === "string" ? sourceName : "mockConstructor"),
      log: history(),
      once: [],
      default: callable ? { fn: initial } : { value: initial },
    };
    function fn(...args) {
      const { calls, contexts, results, invocationCallOrder } = data.log;
      calls.push(args);
      contexts.push(this);
      invocationCallOrder.push(++order);
      // The callback can recursively invoke, clear or restore the mock.
      const result = { type: "incomplete", value: undefined };
      results.push(result);
      const next = data.once.shift() ?? data.default;
      try {
        let value;
        if (next?.fn) value = Reflect.apply(next.fn, this, args);
        else if (next?.self) value = this;
        else if (next?.resolve) value = Promise.resolve(next.value);
        else if (next?.reject) value = Promise.reject(next.value);
        else value = next?.value;
        result.type = "return";
        result.value = value;
        return value;
      } catch (error) {
        result.type = "throw";
        result.value = error;
        throw error;
      }
    }
    Object.setPrototypeOf(fn, methods);
    Object.defineProperties(fn, {
      name: { value: data.name, configurable: true },
      length: {
        value: Number.isSafeInteger(arity) && arity >= 0 ? arity : 0,
        configurable: true,
      },
    });
    states.set(fn, data);
    functions.add(new WeakRef(fn));
    return fn;
  }
  function spyOn(object, key) {
    if (Object(object) !== object || arguments.length !== 2)
      throw TypeError("spyOn requires an object and a key");
    if (typeof key !== "symbol") key = String(key);
    const cell = modules.binding(object, key);
    if (cell) {
      const original = cell.get();
      if (states.has(original)) return original;
      if (typeof original !== "function") throw TypeError("spyOn requires a callable module export");
      const spy = create(original);
      cell.set(spy);
      spies.set(spy, { cell, original });
      return spy;
    }
    const own = Object.getOwnPropertyDescriptor(object, key);
    let descriptor = own;
    for (
      let p = Object.getPrototypeOf(object);
      p && !descriptor;
      p = Object.getPrototypeOf(p)
    )
      descriptor = Object.getOwnPropertyDescriptor(p, key);
    if (descriptor && !("value" in descriptor)) {
      if (spies.has(descriptor.get)) return descriptor.get;
      throw Error(
        "spyOn(target, prop) does not support accessor properties yet",
      );
    }
    const original = descriptor?.value;
    if (states.has(original)) return original;
    const method = typeof original === "function";
    const spy = create(original, method ? undefined : "mockedFunction");
    const flags = {
      configurable: true,
      enumerable: descriptor?.enumerable ?? true,
    };
    Object.defineProperty(
      object,
      key,
      method
        ? { ...(own ?? { ...flags, writable: true }), value: spy }
        : { ...flags, get: spy, set: spy },
    );
    spies.set(spy, { target: new WeakRef(object), key, own });
    return spy;
  }
  function each(method) {
    for (const ref of functions) {
      const fn = ref.deref();
      if (fn) method.call(fn);
      else functions.delete(ref);
    }
  }
  function restoreAllMocks() {
    let failure;
    for (const fn of [...spies.keys()].reverse()) {
      try {
        methods.mockRestore.call(fn);
      } catch (error) {
        failure ??= { error };
      }
    }
    if (failure) throw failure.error;
  }
  const clearAllMocks = () => each(methods.mockClear);
  const mock = guard(
    Object.assign((fn) => create(fn), {
      restore: restoreAllMocks,
      module: modules.register,
      clearAllMocks,
    }),
    "mock",
  );
  // Bun keeps Date and Date.now stable when the clock changes. The shared
  // timer implementation owns scheduling and elapsed time. Forward calls
  // to its current constructor without exposing its replacement identity.
  const NativeDate = globalThis.Date;
  let clockDate = NativeDate, clockInstalled = false;
  const date = function Date(...args) {
    if (!new.target) return clockDate(...args);
    return Reflect.construct(clockDate, args, new.target);
  };
  Object.defineProperties(date, {
    length: { value: NativeDate.length },
    prototype: { value: NativeDate.prototype, writable: false },
    parse: Object.getOwnPropertyDescriptor(NativeDate, "parse"),
    UTC: Object.getOwnPropertyDescriptor(NativeDate, "UTC"),
    now: { ...Object.getOwnPropertyDescriptor(NativeDate, "now"),
      value: function now() { return clockDate.now(); } },
  });
  function installClock() {
    if (clockInstalled) return;
    clockInstalled = true;
    const replace = (object, key, change) => {
      const current = Object.getOwnPropertyDescriptor(object, key);
      mocks.load().stub("bun", object, key, change.value);
      Object.defineProperty(object, key, { ...current, ...change });
    };
    replace(globalThis, "Date", { value: date });
    replace(NativeDate.prototype, "constructor", { value: date });
    // Default formatting uses the VM's wall clock internally, bypassing
    // Date.now. Preserve explicit timestamps and the native bound function.
    const prototype = globalThis.Intl?.DateTimeFormat?.prototype;
    if (!prototype) return;
    const getter = Object.getOwnPropertyDescriptor(prototype, "format")?.get;
    if (getter) {
      const bound = new WeakMap();
      replace(prototype, "format", {
        get() {
          const format = getter.call(this);
          if (!bound.has(format)) bound.set(format, (value) =>
            format(value === undefined ? clockDate.now() : value));
          return bound.get(format);
        },
      });
    }
    const parts = prototype.formatToParts;
    if (parts) replace(prototype, "formatToParts", {
      value: function formatToParts(value) {
        return parts.call(this, value === undefined ? clockDate.now() : value);
      },
    });
  }
  function changeClock(key, args) {
    const old = globalThis.Date;
    const result = mocks.vi[key](...args);
    if (globalThis.Date !== date && globalThis.Date !== old) {
      clockDate = globalThis.Date;
      globalThis.Date = date;
    } else if (key === "useRealTimers" || key === "useFakeTimers") {
      clockDate = NativeDate;
    }
    return result;
  }
  function handle(name) {
    const result = {
      fn: mock,
      spyOn,
      clearAllMocks,
      restoreAllMocks,
      resetAllMocks: () => each(methods.mockReset),
      isMockFunction: (fn) => states.has(fn),
      mocked: (value) => value,
      isFakeTimers: () => mocks.vi.isFakeTimers(),
      getTimerCount: () => mocks.vi.getTimerCount(),
      runOnlyPendingTimers() {
        mocks.timers().pending(true, false);
        return self();
      },
      advanceTimersToNextTimer(steps = 1) {
        if (!Number.isSafeInteger(steps) || steps < 0)
          throw RangeError("Expected a non-negative timer count");
        const timers = mocks.timers();
        for (let i = 0; i < steps && timers.getTimerCount(); i++)
          timers.pending(false, false);
        return self();
      },
    };
    const self = () => (name === "jest" ? mocks.fileJest : vi);
    if (name === "jest") {
      result.now = () => Date.now();
      result.setTimeout = setDefaultTimeout;
      result.setSystemTime = (time) => {
        setSystemTime(time);
        return self();
      };
    }
    for (const key of [
      "useFakeTimers",
      "useRealTimers",
      "advanceTimersByTime",
      "runAllTimers",
      "clearAllTimers",
    ])
      result[key] = (...args) => {
        if (key === "useFakeTimers" || key === "useRealTimers") changeClock(key, args);
        else mocks.vi[key](...args);
        return self();
      };
    return guard(result, name);
  }
  function setSystemTime(time) {
    if (time === undefined && !mocks.vi.isFakeTimers())
      changeClock("useRealTimers", []);
    else changeClock("setSystemTime", [time]);
  }
  const vi = handle("vi"),
    jest = handle("jest");
  return {
    api: { mock, spyOn, vi, jest: mocks.fileJest, setSystemTime },
    activate() {
      installClock();
      mocks.useBunJest(jest);
    },
    restoreAllMocks,
    finish() {
      clockDate = NativeDate;
      clockInstalled = false;
      restoreAllMocks();
    },
  };
}
