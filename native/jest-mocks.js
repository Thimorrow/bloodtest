// The framework handle is local to this file. The call log and timer queue
// belong to the VM so that the ordinary spy matchers see the very same calls.
function createJestMocks(mocks, guard, setTimeoutLimit, defaults, registry) {
  const base = mocks.jest;
  const restorers = new Set();
  const replaced = new WeakMap();
  function decorate(mock) {
    if (Object.hasOwn(mock, "withImplementation")) return mock;
    Object.defineProperties(mock, {
      _isMockFunction: { value: true },
      withImplementation: {
        value(fn, callback) {
          if (typeof fn !== "function" || typeof callback !== "function")
            throw TypeError("withImplementation requires two functions");
          const state = mocks.load().states.get(mock);
          const saved = { fn: state.fn, once: state.once };
          state.fn = fn;
          state.once = [];
          const restore = () => {
            Object.assign(state, saved);
          };
          try {
            const value = callback();
            if (typeof value?.then === "function")
              return Promise.resolve(value)
                .then(() => {})
                .finally(restore);
          } catch (error) {
            restore();
            throw error;
          }
          restore();
        },
      },
    });
    return mock;
  }

  function descriptor(object, key) {
    if (object === null || !["object", "function"].includes(typeof object))
      throw TypeError("Expected an object");
    for (
      let target = object;
      target !== null;
      target = Object.getPrototypeOf(target)
    ) {
      const d = Object.getOwnPropertyDescriptor(target, key);
      if (!d) continue;
      if (!d.configurable)
        throw TypeError("Property is not configurable: " + String(key));
      return d;
    }
    throw Error("Property does not exist: " + String(key));
  }
  function change(object, key, restore) {
    const own = Object.getOwnPropertyDescriptor(object, key);
    function undo() {
      if (!restorers.delete(undo)) return;
      if (own) Object.defineProperty(object, key, own);
      else if (!Reflect.deleteProperty(object, key))
        throw Error("Cannot restore " + String(key));
      restore?.();
    }
    restorers.add(undo);
    return undo;
  }
  function replaceProperty(object, key, value) {
    if (typeof key !== "symbol") key = String(key);
    const d = descriptor(object, key);
    if (!("value" in d) || !d.writable || typeof d.value === "function")
      throw TypeError(
        "replaceProperty requires a writable data property, use spyOn for functions or accessors",
      );
    let keys = replaced.get(object);
    if (!keys) replaced.set(object, (keys = new Map()));
    if (keys.has(key)) return keys.get(key).replaceValue(value);
    const handle = {
      replaceValue(next) {
        Object.defineProperty(object, key, { ...d, value: next });
        return handle;
      },
      restore: change(object, key, () => keys.delete(key)),
    };
    keys.set(key, handle);
    return handle.replaceValue(value);
  }
  function spyOn(object, key, access) {
    if (access === undefined) return decorate(base.spyOn(object, key));
    const d = descriptor(object, key);
    if (
      (access !== "get" && access !== "set") ||
      typeof d[access] !== "function"
    )
      throw TypeError("spyOn requires an existing getter or setter");
    if (base.isMockFunction(d[access])) return d[access];
    const spy = decorate(base.fn(d[access]));
    const other = access === "get" ? "set" : "get";
    const original = Object.getOwnPropertyDescriptor(object, key);
    Object.defineProperty(object, key, { ...d, [access]: spy });
    // Preserve a second spy installed on the other half of the descriptor.
    function restore() {
      if (!restorers.delete(restore)) return;
      const current = Object.getOwnPropertyDescriptor(object, key);
      if (!original && current?.[other] === d[other]) {
        if (!Reflect.deleteProperty(object, key))
          throw Error("Cannot restore " + String(key));
      } else
        Object.defineProperty(object, key, { ...d, [other]: current?.[other] });
    }
    restorers.add(restore);
    spy.mockRestore = () => {
      spy.mockReset();
      restore();
    };
    return spy;
  }
  function restoreProperties() {
    let first;
    for (const restore of [...restorers].reverse()) {
      try {
        restore();
      } catch (error) {
        first ??= error;
      }
    }
    if (first) throw first;
  }
  function restoreAllMocks() {
    try {
      restoreProperties();
    } finally {
      base.restoreAllMocks();
    }
    return jest;
  }
  function useFakeTimers(options = {}) {
    const { enableGlobally, ...clock } = defaults ?? {};
    const { now, timerLimit, doNotFake, ...other } = { ...clock, ...options };
    if (Object.keys(other).length)
      throw Error("Unsupported Jest timer configuration");
    const keys = [
      "Date",
      "setTimeout",
      "clearTimeout",
      "setInterval",
      "clearInterval",
    ];
    if (
      doNotFake !== undefined &&
      (!Array.isArray(doNotFake) || doNotFake.some((k) => !keys.includes(k)))
    )
      throw TypeError("Unsupported doNotFake selection");
    const toFake = keys.filter((k) => !doNotFake?.includes(k));
    if (!toFake.length) throw Error("Cannot exclude every fake timer");
    mocks.vi.useFakeTimers({ now, loopLimit: timerLimit ?? 100000, toFake });
    return jest;
  }
  function advance(steps, async) {
    if (!Number.isSafeInteger(steps) || steps < 0)
      throw RangeError("Expected a non-negative timer count");
    const timers = mocks.timers();
    if (async)
      return (async function () {
        for (let i = 0; i < steps && timers.getTimerCount(); i++)
          await timers.pending(false, true);
      })();
    for (let i = 0; i < steps && timers.getTimerCount(); i++)
      timers.pending(false, false);
    return jest;
  }
  const api = {
    ...base,
    fn: (fn) => decorate(base.fn(fn)),
    spyOn,
    replaceProperty,
    resetModules: () => registry().reset(),
    isolateModules: (fn) => registry().isolate(fn, false),
    isolateModulesAsync: (fn) => registry().isolate(fn, true),
    restoreAllMocks,
    clearAllMocks() {
      base.clearAllMocks();
      return jest;
    },
    resetAllMocks() {
      base.resetAllMocks();
      return jest;
    },
    setTimeout(ms) {
      setTimeoutLimit(ms);
      return jest;
    },
    now: () => Date.now(),
    useFakeTimers,
    getTimerCount: mocks.vi.getTimerCount,
    getRealSystemTime: mocks.vi.getRealSystemTime,
    runOnlyPendingTimers() {
      mocks.timers().pending(true, false);
      return jest;
    },
    async runOnlyPendingTimersAsync() {
      await mocks.timers().pending(true, true);
    },
    advanceTimersToNextTimer: (steps = 1) => advance(steps, false),
    advanceTimersToNextTimerAsync: (steps = 1) => advance(steps, true),
  };
  for (const name of [
    "advanceTimersByTime",
    "runAllTimers",
    "clearAllTimers",
    "useRealTimers",
    "setSystemTime",
  ]) {
    api[name] = (...args) => {
      mocks.vi[name](...args);
      return jest;
    };
  }
  for (const name of ["advanceTimersByTimeAsync", "runAllTimersAsync"]) {
    api[name] = async (...args) => {
      await mocks.vi[name](...args);
    };
  }
  const jest = guard(api, "jest");
  return { jest, restoreProperties };
}
