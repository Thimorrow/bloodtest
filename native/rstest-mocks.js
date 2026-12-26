// Use the VM's native call log so existing spy matchers and timers can
// recognize these functions too. Implementation queues belong to Rstest:
// a temporary replacement hides the whole queue until its callback settles.
function rstestMocks(vi, config) {
  const functions = new Set(),
    accessors = new Map();
  function each(method) {
    for (const ref of functions) {
      const mock = ref.deref();
      if (mock) mock[method]();
      else functions.delete(ref);
    }
    return rs;
  }
  function decorate(mock, initial, name) {
    const { mockClear, mockRestore, mockImplementation } = mock;
    const fresh = () => ({ fn: initial, once: [] });
    let state = fresh();
    let settled = [];
    Object.defineProperties(mock, {
      _isMockFunction: { value: true },
      [Symbol.dispose]: {
        value: () => mock.mockRestore(),
      },
    });
    Object.defineProperty(mock.mock, "settledResults", {
      get: () => settled.slice(),
    });
    function dispatch(...args) {
      const calls = settled,
        index = mock.mock.calls.length - 1;
      const fn = state.once.length ? state.once.shift() : state.fn;
      let value;
      if (fn) {
        if (new.target && fn.prototype) value = Reflect.construct(fn, args);
        else value = Reflect.apply(fn, this, args);
      }
      if (
        value &&
        (value instanceof Promise ||
          Object.prototype.toString.call(value) === "[object Promise]")
      ) {
        const then = value.then;
        if (typeof then === "function")
          then.call(
            value,
            (value) => {
              calls[index] = { type: "fulfilled", value };
            },
            (value) => {
              calls[index] = { type: "rejected", value };
            },
          );
      }
      return value;
    }
    dispatch.prototype = mock.prototype;
    mockImplementation(dispatch);
    const set = (fn, once) => {
      if (typeof fn !== "function" && (once || fn !== undefined))
        throw TypeError("Expected a mock implementation");
      if (once) state.once.push(fn);
      else state.fn = fn;
      return mock;
    };
    const types = {
      Implementation: (fn) => fn,
      ReturnValue: (value) => () => value,
      ResolvedValue: (value) => () => Promise.resolve(value),
      RejectedValue: (value) => () => Promise.reject(value),
      Throw: (error) => () => {
        throw error;
      },
    };
    for (const [type, factory] of Object.entries(types)) {
      mock["mock" + type] = (value) => set(factory(value), false);
      mock["mock" + type + "Once"] = (value) => set(factory(value), true);
    }
    Object.assign(mock, {
      mockReturnThis: () =>
        set(function () {
          return this;
        }, false),
      getMockImplementation: () => state.once[0] ?? state.fn,
      withImplementation(fn, cb) {
        if (typeof fn !== "function" || typeof cb !== "function")
          throw TypeError("withImplementation needs two functions");
        const saved = state;
        const temporary = (state = { fn, once: [] });
        const restore = () => {
          if (state === temporary) state = saved;
        };
        try {
          const value = cb();
          if (typeof value?.then === "function")
            return Promise.resolve(value)
              .finally(restore)
              .then(() => mock);
          restore();
          return mock;
        } catch (error) {
          restore();
          throw error;
        }
      },
      mockClear() {
        settled = [];
        return mockClear();
      },
      mockReset() {
        state = fresh();
        return mock.mockClear();
      },
      mockRestore() {
        mockRestore();
        accessors.get(mock)?.();
        mockImplementation(dispatch);
        mock.mockReset().mockName(name);
      },
    });
    functions.add(new WeakRef(mock));
    return mock.mockName(name);
  }
  function fn(impl) {
    if (impl !== undefined && typeof impl !== "function")
      throw TypeError(
        "rs.fn() expects a function or no argument. Received: " +
          (impl === null ? "null" : typeof impl),
      );
    return decorate(vi.fn(impl), impl, impl?.name || "rstest.fn()");
  }
  function spyOn(obj, key, access) {
    const own = Object.getOwnPropertyDescriptor(obj, key);
    let descriptor = own;
    for (let p = Object.getPrototypeOf(obj); !descriptor && p; p = Object.getPrototypeOf(p))
      descriptor = Object.getOwnPropertyDescriptor(p, key);
    if (!descriptor) throw Error("Cannot find property " + String(key));
    if (own && !own.configurable && !own.writable) {
      if (Object.prototype.toString.call(obj) === "[object Module]")
        throw Error(
          "[Rstest] Cannot spy on a frozen export. Use rs.mock('<module>', { spy: true })",
        );
      throw TypeError("Cannot redefine property: " + String(key));
    }
    if (access === undefined && "value" in descriptor) {
      const original = descriptor.value;
      if (vi.isMockFunction(original)) return original;
      return decorate(vi.spyOn(obj, key), original, String(key));
    }
    if (access !== undefined && access !== "get" && access !== "set")
      throw TypeError("Expected 'get' or 'set'");
    const original = access ? descriptor[access] : obj[key];
    if (typeof original !== "function") throw TypeError("Expected a callable property");
    if (vi.isMockFunction(original)) return original;
    const spy = fn(original).mockName(String(key));
    const slot = access ?? "get";
    const replacement = access ? spy : () => spy;
    Object.defineProperty(obj, key, {
      ...descriptor,
      [slot]: replacement,
      configurable: true,
    });
    accessors.set(spy, () => {
      accessors.delete(spy);
      const now = Object.getOwnPropertyDescriptor(obj, key);
      if (now?.[slot] !== replacement) return;
      const restored = { ...now, [slot]: descriptor[slot] };
      const inherited = Object.getOwnPropertyDescriptor(
        Object.getPrototypeOf(obj) ?? {},
        key,
      );
      if (!own && restored.get === inherited?.get && restored.set === inherited?.set)
        delete obj[key];
      else Object.defineProperty(obj, key, restored);
    });
    return spy;
  }
  function restoreAllMocks() {
    for (const restore of [...accessors.values()].reverse()) restore();
    vi.restoreAllMocks();
    return rs;
  }
  function mockObject(source, { spy = false } = {}) {
    const seen = new Map();
    function copy(value) {
      if (!value || !["object", "function"].includes(typeof value)) return value;
      if (seen.has(value)) return seen.get(value);
      const callable = typeof value === "function";
      const array = Array.isArray(value);
      if (
        !array &&
        !callable &&
        Object.prototype.toString.call(value) !== "[object Object]"
      )
        return value;
      const result = callable
        ? fn(
            spy
              ? function (...args) {
                  if (!new.target) return Reflect.apply(value, this, args);
                  const instance = Reflect.construct(value, args);
                  Object.setPrototypeOf(instance, result.prototype);
                  return instance;
                }
              : undefined,
          ).mockName(value.name)
        : array
          ? []
          : {};
      seen.set(value, result);
      if (array && !spy) return result;
      for (const key of Reflect.ownKeys(value)) {
        if (callable && ["name", "length", "caller", "arguments"].includes(key)) continue;
        if (array && key === "length") continue;
        const desc = Object.getOwnPropertyDescriptor(value, key);
        if ("value" in desc) desc.value = copy(desc.value);
        else {
          if (desc.get) desc.get = fn(spy ? desc.get : undefined);
          if (desc.set) desc.set = fn(spy ? desc.set : undefined);
        }
        if (callable && key === "prototype") result.prototype = desc.value;
        else Object.defineProperty(result, key, desc);
      }
      return result;
    }
    return copy(source);
  }
  async function waitUntil(cb, options = {}) {
    if (typeof options === "number") options = { timeout: options };
    const pending = Error("not ready");
    try {
      const result = await vi.waitFor(async () => {
        let value;
        try {
          value = await cb();
        } catch (error) {
          return { error };
        }
        if (!value) throw pending;
        return { value };
      }, options);
      if ("error" in result) throw result.error;
      return result.value;
    } catch (error) {
      if (error !== pending) throw error;
      throw Error("waitUntil timed out in " + (options.timeout ?? 1000) + "ms");
    }
  }
  // A scoped stub can be disposed while a newer stub still covers the
  // property. In that case the newer one inherits its saved descriptor.
  const stringify = String;
  const stubs = new Set();
  function disposable(dispose) {
    const handle = Object.create(rs);
    const undo = [dispose];
    for (const method of ["stubEnv", "stubGlobal", "useFakeTimers"]) {
      handle[method] = (...args) => {
        const next = rs[method](...args);
        undo.push(() => next[Symbol.dispose]());
        return handle;
      };
    }
    handle[Symbol.dispose] = () => {
      while (undo.length) undo.pop()();
    };
    return handle;
  }
  function stub(env, key, value) {
    const obj = env ? process.env : globalThis;
    if (typeof key !== "symbol") key = stringify(key);
    const entry = { env, key, original: Object.getOwnPropertyDescriptor(obj, key) };
    if (env && value === undefined) delete obj[key];
    else
      Object.defineProperty(obj, key, {
        value,
        writable: true,
        enumerable: true,
        configurable: true,
      });
    entry.restore = () => {
      if (!stubs.has(entry)) return;
      let found = false;
      for (const later of stubs) {
        if (found && later.env === env && later.key === key) {
          later.original = entry.original;
          stubs.delete(entry);
          return;
        }
        found ||= later === entry;
      }
      if (entry.original) Object.defineProperty(obj, key, entry.original);
      else delete obj[key];
      stubs.delete(entry);
    };
    stubs.add(entry);
    return disposable(entry.restore);
  }
  function restoreStubs(env) {
    let failed;
    for (const stub of [...stubs].reverse()) {
      if (env !== undefined && stub.env !== env) continue;
      try {
        stub.restore();
      } catch (error) {
        failed ??= error;
      }
    }
    if (failed) throw failed;
    return rs;
  }
  let timerScope;
  const tools = {
    fn,
    spyOn,
    mockObject,
    waitUntil,
    stubEnv: (key, value) => stub(true, key, value),
    stubGlobal: (key, value) => stub(false, key, value),
    unstubAllEnvs: () => restoreStubs(true),
    unstubAllGlobals: () => restoreStubs(false),
    useFakeTimers(options) {
      if (vi.isFakeTimers()) throw new RstestUnsupported("Nested fake timers");
      vi.useFakeTimers(options);
      const current = (timerScope = {});
      return disposable(() => {
        if (timerScope === current) rs.useRealTimers();
      });
    },
    useRealTimers() {
      vi.useRealTimers();
      timerScope = undefined;
      return rs;
    },
    isMockFunction: vi.isMockFunction,
    mocked: vi.mocked,
    waitFor: vi.waitFor,
    clearAllMocks: () => each("mockClear"),
    resetAllMocks: () => each("mockReset"),
    restoreAllMocks,
    ...config,
  };
  for (const key of [
    "isFakeTimers",
    "getTimerCount",
    "clearAllTimers",
    "setSystemTime",
    "getMockedSystemTime",
    "getRealSystemTime",
    "advanceTimersByTime",
    "advanceTimersByTimeAsync",
    "runAllTimers",
    "runAllTimersAsync",
  ]) {
    tools[key] = (...args) => {
      if (key.startsWith("advanceTimersByTime") && typeof args[0] === "string") {
        if (!/^(?:\d{2}:){0,2}\d{1,2}$/.test(args[0]))
          throw TypeError("Invalid clock duration");
        args[0] = 1000 * args[0].split(":").reduce((n, part) => n * 60 + Number(part), 0);
      }
      const result = vi[key](...args);
      if (result === vi) return rs;
      return result instanceof Promise ? result.then((x) => (x === vi ? rs : x)) : result;
    };
  }
  const rs = rstestGuard(tools, "rs");
  return {
    rs,
    cleanup() {
      try {
        restoreAllMocks();
      } finally {
        restoreStubs();
      }
    },
  };
}
