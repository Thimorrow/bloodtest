// The framework handle is local to this file. The call log and timer queue
// belong to the VM so that the ordinary spy matchers see the very same calls.
function createJestMocks(
  mocks,
  guard,
  setTimeoutLimit,
  defaults,
  registry,
  warn,
) {
  const base = mocks.jest;
  const startInterval = globalThis.setInterval,
    stopInterval = globalThis.clearInterval;
  const cancelReal = globalThis.clearTimeout;
  let driver;
  const restorers = new Set();
  const replaced = new WeakMap();
  const accessors = new WeakMap();
  function decorate(mock) {
    if (Object.hasOwn(mock, "withImplementation")) return mock;
    const details = mocks.load().states.get(mock);
    if (!details.vitest) {
      details.defaultName = details.name = "jest.fn()";
      Object.defineProperty(mock, "name", {
        value: "mockConstructor",
        configurable: true,
      });
    }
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
    let keys = accessors.get(object);
    if (!keys) accessors.set(object, (keys = new Map()));
    const record = keys.get(key) ?? {
      own: Object.getOwnPropertyDescriptor(object, key),
      original: d,
    };
    Object.defineProperty(object, key, { ...d, [access]: spy });
    keys.set(key, record);
    record[access] = spy;
    // Keep the first descriptor until both halves are restored. An
    // inherited accessor should not leave an own property behind.
    function restore() {
      if (!restorers.delete(restore)) return;
      delete record[access];
      if (record[other]) {
        Object.defineProperty(object, key, {
          ...record.original,
          [other]: record[other],
        });
        return;
      }
      keys.delete(key);
      if (record.own) Object.defineProperty(object, key, record.own);
      else if (!Reflect.deleteProperty(object, key))
        throw Error("Cannot restore " + String(key));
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
  // These timers are driven by the host queue, even when the global
  // scheduler is faked. No interval may outlive its clock or the file.
  function stopDriver() {
    if (driver !== undefined) stopInterval(driver);
    driver = undefined;
  }
  function setTimerTickMode({ mode, delta = 20 }) {
    if (!enabled("setTimerTickMode")) return;
    if (!["manual", "nextAsync", "interval"].includes(mode))
      throw TypeError("Invalid Jest timer tick mode");
    if (
      mode === "interval" &&
      (!Number.isSafeInteger(delta) || delta < 1 || delta > 2147483647)
    )
      throw TypeError("Expected a positive timer interval");
    stopDriver();
    if (mode === "manual") return;
    driver = startInterval(
      () => {
        if (!mocks.vi.isFakeTimers()) return stopDriver();
        if (mode === "nextAsync") mocks.timers().pending(false, false);
        else mocks.vi.advanceTimersByTime(delta);
      },
      mode === "nextAsync" ? 1 : delta,
    );
  }
  function nextFrame() {
    return 16 - (mocks.timers().elapsed() % 16);
  }
  const fakeTimerMark = Symbol.for("bloodtest.fakeTimer");
  let legacyTimers = false;
  function installClockExtras(exclude, legacy) {
    const timers = mocks.timers();
    const clock = globalThis.setTimeout?.clock ?? {};
    function mark(fn) {
      if (legacy) {
        const mocked = decorate(base.fn(fn));
        Object.defineProperty(mocked, fakeTimerMark, {
          value: true,
          configurable: true,
        });
        return mocked;
      }
      Object.defineProperty(fn, "clock", {
        value: clock,
        configurable: true,
      });
      Object.defineProperty(fn, fakeTimerMark, {
        value: true,
        configurable: true,
      });
      return fn;
    }
    function replace(key, value) {
      if (!exclude?.includes(key))
        mocks.load().stub("timer", globalThis, key, value);
    }
    if (legacy) {
      for (const key of ["setTimeout", "setInterval"]) {
        if (!exclude?.includes(key) && typeof globalThis[key] === "function")
          replace(key, mark(globalThis[key]));
      }
    }
    function clear(id) {
      if (!timers.cancel(id)) cancelReal(id);
    }
    replace("clearTimeout", mark((id) => clear(id)));
    replace("clearInterval", mark((id) => clear(id)));
    replace("setImmediate", mark((fn, ...args) => timers.scheduleImmediate(fn, ...args)));
    replace("clearImmediate", mark((id) => clear(id)));
    if (typeof globalThis.requestAnimationFrame === "function") {
      replace("requestAnimationFrame", mark((fn) => {
        if (typeof fn !== "function")
          throw TypeError("Expected a frame callback");
        return timers.schedule(() => fn(timers.elapsed()), nextFrame());
      }));
      replace("cancelAnimationFrame", mark((id) => clear(id)));
    }
    if (!exclude?.includes("performance")) {
      let entries = [];
      replace("performance", {
        timeOrigin: +timers.getMockedSystemTime(),
        now: timers.elapsed,
        mark(name, options = {}) {
          const startTime = options.startTime ?? timers.elapsed();
          if (!Number.isFinite(startTime) || startTime < 0)
            throw TypeError("Invalid mark time");
          const mark = {
            name: String(name),
            entryType: "mark",
            startTime,
            duration: 0,
            detail: options.detail ?? null,
          };
          entries.push(mark);
          return mark;
        },
        clearMarks(name) {
          entries =
            name === undefined
              ? []
              : entries.filter((mark) => mark.name !== String(name));
        },
        getEntries: () => entries.slice(),
        getEntriesByName: (name, type) =>
          entries.filter(
            (mark) =>
              mark.name === name &&
              (type === undefined || type === mark.entryType),
          ),
        getEntriesByType: (type) =>
          entries.filter((mark) => type === mark.entryType),
      });
    }
  }
  function useFakeTimers(options = {}) {
    if (options === "modern") options = {};
    else if (options === "legacy") options = { legacyFakeTimers: true };
    else if (
      options === null ||
      typeof options !== "object" ||
      Array.isArray(options)
    )
      throw TypeError("Expected Jest timer options");
    const { enableGlobally, ...clock } = defaults ?? {};
    const {
      now,
      timerLimit,
      doNotFake,
      advanceTimers = false,
      legacyFakeTimers = false,
      ...other
    } = { ...clock, ...options };
    if (typeof legacyFakeTimers !== "boolean")
      throw TypeError("legacyFakeTimers must be a boolean");
    if (Object.keys(other).length)
      throw Error("Unsupported Jest timer configuration");
    const keys = [
      "Date",
      "setTimeout",
      "clearTimeout",
      "setInterval",
      "clearInterval",
    ];
    const supported = [
      ...keys,
      "performance",
      "requestAnimationFrame",
      "cancelAnimationFrame",
      "setImmediate",
      "clearImmediate",
    ];
    if (
      doNotFake !== undefined &&
      (!Array.isArray(doNotFake) ||
        doNotFake.some((k) => !supported.includes(k)))
    )
      throw TypeError("Unsupported doNotFake selection");
    const toFake = keys.filter((k) => !doNotFake?.includes(k));
    if (!toFake.length) throw Error("Cannot exclude every fake timer");
    if (
      typeof advanceTimers !== "boolean" &&
      (!Number.isSafeInteger(advanceTimers) ||
        advanceTimers < 1 ||
        advanceTimers > 2147483647)
    )
      throw TypeError("advanceTimers must be a boolean or a positive interval");
    mocks.vi.useFakeTimers({ now, loopLimit: timerLimit ?? 100000, toFake, basic: true });
    legacyTimers = legacyFakeTimers;
    stopDriver();
    try {
      installClockExtras(doNotFake, legacyFakeTimers);
      if (advanceTimers !== false)
        setTimerTickMode({
          mode: "interval",
          delta: advanceTimers === true ? 20 : advanceTimers,
        });
    } catch (error) {
      legacyTimers = false;
      mocks.vi.useRealTimers();
      throw error;
    }
    return jest;
  }
  function enabled(name) {
    if (mocks.vi.isFakeTimers()) return true;
    warn(
      "jest." +
        name +
        "() was called without fake timers. Call jest.useFakeTimers() first.",
    );
    return false;
  }
  function advance(steps, async) {
    if (!enabled("advanceTimersToNextTimer"))
      return async ? Promise.resolve() : jest;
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
    now: () =>
      mocks.vi.isFakeTimers()
        ? +mocks.timers().getMockedSystemTime()
        : Date.now(),
    setTimerTickMode,
    advanceTimersToNextFrame() {
      if (enabled("advanceTimersToNextFrame"))
        mocks.vi.advanceTimersByTime(nextFrame());
    },
    useFakeTimers,
    getTimerCount: () =>
      enabled("getTimerCount") ? mocks.vi.getTimerCount() : 0,
    runAllImmediates() {
      if (!legacyTimers)
        throw TypeError(
          "`jest.runAllImmediates()` is only available when using legacy fake timers.",
        );
      if (enabled("runAllImmediates")) mocks.timers().runAllImmediates();
      return jest;
    },
    getRealSystemTime: mocks.vi.getRealSystemTime,
    runOnlyPendingTimers() {
      if (enabled("runOnlyPendingTimers")) mocks.timers().pending(true, false);
      return jest;
    },
    async runOnlyPendingTimersAsync() {
      if (enabled("runOnlyPendingTimersAsync"))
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
      if (name === "useRealTimers") {
        legacyTimers = false;
        stopDriver();
      }
      if (name === "useRealTimers" || enabled(name)) mocks.vi[name](...args);
      return jest;
    };
  }
  for (const name of ["advanceTimersByTimeAsync", "runAllTimersAsync"]) {
    api[name] = async (...args) => {
      if (enabled(name)) await mocks.vi[name](...args);
    };
  }
  const jest = guard(api, "jest");
  return { jest, restoreProperties, stopDriver };
}
