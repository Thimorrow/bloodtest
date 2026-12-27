// Bun collects describe callbacks after loading the module. Resolve that tree
// first, then register its leaves on the native runner for filtering/reporting.
function createBunTest(api, mocks, host) {
  const { hostTime, invoke, AssertionPromise } = host;
  const nextTurn = (fn) => globalThis.process.nextTick(fn);
  const schedule = globalThis.setTimeout,
    cancel = globalThis.clearTimeout;
  let root, current, active, only, defaultTimeout, parallel;
  class Unsupported extends Error {}
  class Timeout extends Error {}
  function unsupported(name) {
    throw new Unsupported("Unsupported bun:test API: " + name);
  }
  function guard(target, label) {
    return new Proxy(target, {
      get(object, key, receiver) {
        if (
          typeof key === "string" &&
          !(key in object) &&
          key !== "then" &&
          key !== "toJSON" &&
          key !== "__esModule"
        )
          unsupported(label + "." + key);
        return Reflect.get(object, key, receiver);
      },
    });
  }
  function suite() {
    return {
      items: [],
      beforeEach: [],
      afterEach: [],
      beforeAll: [],
      afterAll: [],
    };
  }
  function reset() {
    current = root = suite();
    only = false;
    active = undefined;
    parallel = undefined;
    defaultTimeout = 5000;
  }
  reset();

  function validate(fn, n, label) {
    if (typeof fn !== "function" || fn.length > n)
      throw TypeError(
        label + " expects a callback with at most " + n + " arguments",
      );
    if (Object.prototype.toString.call(fn).endsWith("GeneratorFunction]"))
      throw TypeError("Generator callbacks are unsupported");
  }
  function count(value, key) {
    if (!Number.isSafeInteger(value) || value < 0 || value > 2147483647)
      throw TypeError(key + " must be a non-negative integer");
    return value;
  }
  function options(value) {
    if (value == null) return {};
    if (typeof value === "number") return { timeout: count(value, "timeout") };
    if (typeof value !== "object" || Array.isArray(value))
      throw TypeError("Expected a timeout or test options");
    const result = {};
    for (const key of Object.keys(value)) {
      if (!["timeout", "retry", "repeats"].includes(key))
        unsupported("test option " + key);
      if (value[key] !== undefined) result[key] = count(value[key], key);
    }
    if (result.retry && result.repeats)
      throw Error("Cannot set both retry and repeats");
    return result;
  }
  function label(template, args, index) {
    let pos = 0;
    return template.replace(
      /%[%#sifdjop]|\$([a-zA-Z_]\w*(?:\.\w+)*)/g,
      (token, path) => {
        if (path) {
          let v = args[0];
          for (const key of path.split(".")) {
            if (v == null || !Object.hasOwn(v, key)) return token;
            v = v[key];
          }
          return typeof v === "object" ? host.show(v) : String(v);
        }
        if (token === "%%") return "%";
        if (token === "%#") return String(index);
        if (pos >= args.length) return token;
        const v = args[pos++];
        switch (token) {
          case "%s":
            return typeof v === "string" ? v : token;
          case "%i":
            return Number.isInteger(v) ? String(v) : token;
          case "%f":
          case "%d":
            return typeof v === "number" ? String(v) : token;
          case "%p":
            return host.show(v);
          default:
            return JSON.stringify(v) ?? "";
        }
      },
    );
  }
  function registrar(group, flags = {}) {
    const kind = group ? "describe" : "test";
    function add(name, fn, config, args) {
      if (!current)
        throw Error("Cannot register " + kind + " after collection");
      if (typeof name !== "string")
        throw TypeError(kind + " expects a test name");
      if (!flags.skip || fn !== undefined)
        validate(fn, args.length + (group ? 0 : 1), kind);
      if (group && config !== undefined) unsupported("describe options");
      const item = { name, fn, args, flags, ...options(config) };
      if (group) item.suite = suite();
      current.items.push(item);
      if (flags.only && !flags.skip) only = true;
    }
    function register(name, fn, config) {
      if (typeof name === "function") add("(unnamed)", name, fn, []);
      else add(name, fn, config, []);
    }
    register.each = (rows) => {
      if (!Array.isArray(rows) || Object.hasOwn(rows, "raw"))
        throw TypeError(kind + ".each requires an array");
      return (template, fn, config) => {
        if (typeof template !== "string" || typeof fn !== "function")
          throw TypeError("each requires a name and a callback");
        for (const [i, row] of rows.entries()) {
          const args = Array.isArray(row) ? row : [row];
          add(label(template, args, i), fn, config, args);
        }
      };
    };
    const next = new Map();
    function modified(key) {
      if (key === "todo") key = "skip";
      if (next.has(key)) return next.get(key);
      const newFlags = { ...flags, [key]: true };
      if (key === "serial") newFlags.concurrent = false;
      if (key === "concurrent") newFlags.serial = false;
      const result = registrar(group, newFlags);
      next.set(key, result);
      return result;
    }
    for (const key of [
      "only",
      "skip",
      "todo",
      "failing",
      "serial",
      "concurrent",
    ]) {
      Object.defineProperty(register, key, { get: () => modified(key) });
      if (key !== "only")
        register[key + "If"] = (condition) =>
          condition ? modified(key) : result;
    }
    register.if = (condition) => (condition ? result : modified("skip"));
    const result = guard(register, kind);
    return result;
  }

  const test = registrar(false),
    describe = registrar(true);
  function hook(name) {
    return (fn, timeout) => {
      validate(fn, 1, name);
      if (timeout !== undefined) count(timeout, "timeout");
      const item = { fn, args: [], timeout, name };
      if (parallel) {
        const advice =
          name === "onTestFinished"
            ? "Use test.serial or remove test.concurrent."
            : "Call it inside describe() instead.";
        throw Error(
          "Cannot call " +
            name +
            "() here. It cannot be called inside a concurrent test. " +
            advice,
        );
      }
      if (current && name !== "onTestFinished") current[name].push(item);
      else if (
        active?.test &&
        (name === "afterAll" ||
          name === "afterEach" ||
          name === "onTestFinished")
      )
        active[name].push(item);
      else throw Error("Cannot call " + name + "() here");
    };
  }
  function doneCallback(fn, args) {
    let signal, reason;
    let called = false;
    const completion = new Promise((resolve) => {
      signal = resolve;
    });
    const done = (error) => {
      if (called) return;
      called = true;
      reason = error;
      signal();
    };
    // A throw after done(), or a rejected async callback, must still fail.
    const result = fn(...args, done);
    return Promise.all([completion, result]).then(() => {
      if (reason != null) throw reason;
    });
  }
  function timed(fn, ms, label) {
    const start = hostTime();
    const existing = parallel ? null : new Set(host.timerIds());
    function discard() {
      // Remove only work started by this callback. A pending timer must not
      // resume a timed-out test in its sibling or delay the whole VM.
      if (!existing) parallel.timedOut = true;
      else for (const id of host.timerIds()) if (!existing.has(id)) cancel(id);
    }
    function timeout(reason) {
      discard();
      return new Timeout(label + (reason ?? " timed out after " + ms + "ms"));
    }
    const work = invoke(fn);
    const remaining = ms - (hostTime() - start);
    if (!work || typeof work.then !== "function") {
      if (ms && remaining <= 0) throw timeout();
      return;
    }
    if (!ms) return work;
    // Use real host timers even when a test replaces Date and setTimeout.
    return new Promise((resolve, reject) => {
      // If the default timeout would consume the entire VM budget, check for
      // an idle queue once the VM has drained promises and process.nextTick.
      let id,
        settled = false;
      const previous = host.state.onTimerError;
      function settle(failed, reason) {
        if (settled) return;
        settled = true;
        cancel(id);
        if (existing) host.state.onTimerError = previous;
        if (failed) reject(reason);
        else if (hostTime() - start >= ms) reject(timeout());
        else resolve();
      }
      if (existing)
        host.state.onTimerError = (error) => {
          discard();
          settle(true, error);
        };
      const alarm = () => settle(true, timeout());
      if (ms >= 5000) {
        id = schedule(() => {
          if (!Array.from(host.timerIds()).length)
            settle(true, timeout(" did not settle. No pending timers."));
          else
            id = schedule(
              alarm,
              Math.max(1, Math.ceil(ms - (hostTime() - start))),
            );
        }, 0);
      } else id = schedule(alarm, Math.max(1, Math.ceil(remaining)));
      Promise.resolve(work).then(
        () => settle(false),
        (error) => settle(true, error),
      );
    });
  }
  function track(assertion) {
    if (parallel && !active) return host.track(assertion);
    if (!active)
      throw Error("Promise assertions require a running test or hook");
    const promise = new AssertionPromise((ok, fail) =>
      assertion.then(ok, fail),
    );
    const outcome = Promise.prototype.then.call(
      promise,
      undefined,
      (error) => ({ error }),
    );
    (active.pending ??= []).push({ promise, outcome });
    return promise;
  }
  async function drain(state) {
    let failure;
    for (const { promise, outcome } of state.pending) {
      const result = await outcome;
      if (!promise.observed) failure ??= result;
    }
    state.pending = undefined;
    if (failure) throw failure.error;
  }
  function execute(item, state, kind) {
    const { fn, args } = item;
    const done = fn.length > args.length;
    return timed(
      () => {
        let result;
        if (parallel) active = state;
        try {
          result = done ? doneCallback(fn, args) : fn(...args);
        } finally {
          if (parallel) active = undefined;
        }
        if (result && typeof result.then === "function")
          return Promise.resolve(result).then(
            () => state.pending && drain(state),
          );
        if (state.pending) return drain(state);
      },
      item.timeout ?? defaultTimeout,
      done ? kind + " (call done() or use a zero-argument callback)" : kind,
    );
  }
  function newState() {
    return { count: 0, afterAll: [], afterEach: [], onTestFinished: [] };
  }
  async function suiteHook(item) {
    const state = (active = newState());
    try {
      await execute(item, state, item.name);
    } finally {
      active = undefined;
    }
  }
  async function attempt(item, before, after) {
    const state = newState();
    state.test = true;
    if (!parallel) active = state;
    let failure;
    try {
      for (const h of before) {
        const work = execute(h, state, h.name);
        if (work) await work;
      }
      let expected = false;
      try {
        const work = execute(item, state, "Test");
        if (work) await work;
      } catch (error) {
        if (
          !item.flags.failing ||
          error instanceof Timeout ||
          error instanceof Unsupported
        )
          throw error;
        expected = true;
      }
      if (item.flags.failing && !expected)
        throw Error("Test marked as failing passed");
    } catch (error) {
      failure = { error };
    }
    // Inner afterAll runs at the end of the body. Bun's completion hooks
    // are FIFO and run after the suite's afterEach, even on a failed attempt.
    for (const hooks of [
      state.afterAll,
      state.afterEach,
      after,
      state.onTestFinished,
    ])
      for (const h of hooks) {
        try {
          await execute(h, state, h.name);
        } catch (error) {
          failure ??= { error };
        }
      }
    active = undefined;
    if (failure) throw failure.error;
    if (state.required !== undefined && state.required !== state.count)
      throw Error(
        "Expected " + state.required + " assertions, got " + state.count,
      );
    if (state.some && !state.count)
      throw Error("Expected at least one assertion");
  }
  async function run(item, before, after) {
    for (let n = 0; ; n++) {
      try {
        await attempt(item, before, after);
        if (!item.repeats || n >= item.repeats) return;
      } catch (error) {
        if (error instanceof Unsupported || !item.retry || n >= item.retry)
          throw error;
      }
    }
  }
  async function expand(group) {
    for (const item of group.items) {
      if (!item.suite || !item.fn) continue;
      current = item.suite;
      const { fn, args } = item;
      const work = timed(() => fn(...args), defaultTimeout, "describe");
      if (work) await work;
      await expand(item.suite);
      current = group;
    }
    group.narrowed = group.items.some(
      (child) => (child.flags.only && !child.flags.skip) || child.suite?.narrowed,
    );
  }
  // The host still receives one result for every selected leaf. Start only
  // adjacent concurrent tests, bounded like Bun, and join before a serial one.
  async function runBatch(batch) {
    const existing = new Set(host.timerIds());
    parallel = batch;
    try {
      let next = 0;
      async function worker() {
        while (next < batch.items.length) {
          const index = next++;
          try {
            await batch.items[index]();
          } catch (error) {
            batch.errors.set(index, error);
          }
        }
      }
      // Bun drains already-settled Promise jobs before filling another
      // worker slot. A host tick yields to those jobs, ahead of real timers.
      const workers = [];
      while (next < batch.items.length && workers.length < 20) {
        workers.push(worker());
        if (next < batch.items.length) await new Promise(nextTurn);
      }
      await Promise.all(workers);
    } finally {
      parallel = undefined;
      if (batch.timedOut)
        for (const id of host.timerIds()) if (!existing.has(id)) cancel(id);
    }
  }
  function concurrentTest(batch, name, fn) {
    const index = batch.items.length;
    const selected = host.register(name, async () => {
      await (batch.work ??= runBatch(batch));
      if (batch.errors.has(index)) throw batch.errors.get(index);
    });
    if (selected) batch.items.push(fn);
  }
  function publish(group, before, after, flags, batches = {}) {
    for (const key of ["beforeAll", "afterAll"])
      for (const h of group[key]) api[key](() => suiteHook(h));
    before = before.concat(group.beforeEach);
    after = group.afterEach.concat(after);
    for (const item of group.items) {
      const options = item.flags;
      const skip = flags.skip || options.skip;
      const focus = options.only || (flags.only && !group.narrowed);
      const concurrent =
        options.concurrent || (flags.concurrent && !options.serial);
      const failing = flags.failing || options.failing;
      if (item.suite) {
        // beforeEach and afterEach travel with each leaf, so a plain suite
        // does not split a concurrent batch. Suite-wide hooks are barriers.
        const barrier = item.suite.beforeAll.length || item.suite.afterAll.length;
        if (barrier) batches.current = undefined;
        api.describe(item.name, () =>
          publish(item.suite, before, after, {
            skip,
            only: focus,
            concurrent,
            failing,
          }, batches),
        );
        if (barrier) batches.current = undefined;
      } else if (only && !focus) continue;
      else if (skip) api.test.skip(item.name);
      else {
        if (failing) item.flags = { ...options, failing };
        const fn = () => run(item, before, after);
        if (concurrent) {
          batches.current ??= { items: [], errors: new Map() };
          concurrentTest(batches.current, item.name, fn);
        } else {
          batches.current = undefined;
          api.test(item.name, fn);
        }
      }
    }
  }
  async function collect() {
    try {
      await expand(root);
      publish(root, [], [], {});
    } finally {
      current = undefined;
    }
  }
  const expect = host.createBunExpect(api.expect, {
    ...host,
    guard,
    unsupported,
    track,
    isMock: mocks.jest.isMockFunction,
    state: () => (!parallel && active?.test ? active : undefined),
  });
  function setDefaultTimeout(ms) {
    defaultTimeout = count(ms, "timeout");
  }
  // Keep Date and Date.now stable when the clock changes, without loading
  // bun_mocks or mocks unless a test actually touches mocks or fake timers.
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
  let tools;
  function getTools() {
    return (tools ??= host.createBunMocks(mocks, guard, setDefaultTimeout, {
      register(name, factory) {
        if (!host.modules) unsupported("mock.module without a native module graph");
        const origin = host.url().fileURLToPath(jsc.callerSourceOrigin());
        host.modules.register(origin, name, factory);
      },
      binding: (object, key) => host.modules?.binding(object, key),
      clock: {
        NativeDate,
        date,
        setClockDate(next) { clockDate = next; },
      },
    }));
  }
  const hostRestores = [];
  function trackProperty(object, key) {
    const had = Object.prototype.hasOwnProperty.call(object, key);
    const prev = had ? Object.getOwnPropertyDescriptor(object, key) : undefined;
    hostRestores.push([object, key, had, prev]);
  }
  function replaceProperty(object, key, change) {
    const current = Object.getOwnPropertyDescriptor(object, key);
    trackProperty(object, key);
    Object.defineProperty(object, key, { ...current, ...change });
  }
  function provide(name, value) {
    if (!(name in globalThis)) {
      trackProperty(globalThis, name);
      Object.defineProperty(globalThis, name, {
        value,
        writable: true,
        configurable: true,
        enumerable: true,
      });
    }
  }
  function provideLazy(name, load) {
    if (name in globalThis) return;
    trackProperty(globalThis, name);
    function set(value) {
      Object.defineProperty(globalThis, name, {
        value,
        writable: true,
        configurable: true,
      });
    }
    Object.defineProperty(globalThis, name, {
      configurable: true,
      get() {
        const value = load();
        set(value);
        return value;
      },
      set,
    });
  }
  function installClock() {
    if (clockInstalled) return;
    clockInstalled = true;
    replaceProperty(globalThis, "Date", { value: date });
    replaceProperty(NativeDate.prototype, "constructor", { value: date });
    // Default formatting uses the VM's wall clock internally, bypassing
    // Date.now. Preserve explicit timestamps and the native bound function.
    const prototype = globalThis.Intl?.DateTimeFormat?.prototype;
    if (!prototype) return;
    const getter = Object.getOwnPropertyDescriptor(prototype, "format")?.get;
    if (getter) {
      const bound = new WeakMap();
      replaceProperty(prototype, "format", {
        get() {
          const format = getter.call(this);
          if (!bound.has(format)) bound.set(format, (value) =>
            format(value === undefined ? clockDate.now() : value));
          return bound.get(format);
        },
      });
    }
    const parts = prototype.formatToParts;
    if (parts) replaceProperty(prototype, "formatToParts", {
      value: function formatToParts(value) {
        return parts.call(this, value === undefined ? clockDate.now() : value);
      },
    });
  }
  const Stack = Error;
  function heap(...args) {
    const stats = host.heapCall(...args);
    if (!stats || typeof stats.heapSize !== "number")
      unsupported("heap statistics or synchronous GC on this JavaScriptCore");
    return stats;
  }
  const jsc = guard(
    {
      heapStats: () => heap(),
      callerSourceOrigin() {
        // The per-module loader assigns the absolute source name to each JSC
        // factory. Internal frames have no URL. Keep colons in POSIX filenames.
        const trace = new Stack().stack;
        const frame = /^[^@\n]*@(\/[^\n]*):\d+:\d+$/m.exec(trace);
        if (!frame) unsupported("callerSourceOrigin without a module frame");
        return host.url().pathToFileURL(frame[1]).href;
      },
    },
    "bun:jsc",
  );
  function installHost() {
    installClock();
    mocks.useBunJest(() => getTools().jest);
    // Defer creating a shared WebAssembly.Memory (which reserves a 4 GiB
    // guard region in JSC) until a test actually reads SharedArrayBuffer.
    if (!("SharedArrayBuffer" in globalThis) && typeof globalThis.WebAssembly?.Memory === "function") {
      provideLazy("SharedArrayBuffer", () => {
        let shared;
        try {
          shared = new WebAssembly.Memory({ initial: 0, maximum: 1, shared: true }).buffer;
        } catch {
          // A platform may disable shared WebAssembly memory altogether.
        }
        if (Object.prototype.toString.call(shared) === "[object SharedArrayBuffer]" &&
            typeof shared.constructor === "function" && shared.constructor !== ArrayBuffer)
          return shared.constructor;
        return undefined;
      });
    }
    provide("setImmediate", (fn, ...args) => schedule(fn, 0, ...args));
    provide("clearImmediate", cancel);
    provide(
      "Bun",
      guard(
        {
          fileURLToPath: (url) => host.url().fileURLToPath(url),
          pathToFileURL: (path) => host.url().pathToFileURL(path),
          jest(path) {
            if (typeof path !== "string")
              throw TypeError("Bun.jest() expects a string filename");
            if (!path.startsWith("/"))
              throw Error("Bun.jest() expects an absolute file path");
            return exposed;
          },
          gc(sync = false) {
            return heap(Boolean(sync)).heapSize;
          },
          sleep(delay) {
            const ms =
              delay instanceof Date ? Math.max(0, +delay - Date.now()) : delay;
            if (!Number.isFinite(ms) || ms < 0)
              throw TypeError("Expected a sleep duration");
            return new Promise((resolve) => schedule(resolve, ms));
          },
        },
        "Bun",
      ),
    );
  }
  const lazyVi = new Proxy({}, {
    get: (_, key) => getTools().api.vi[key],
    set: (_, key) => { throw TypeError("Cannot replace vi." + String(key)); },
  });
  const exports = {
    get mock() { return getTools().api.mock; },
    get spyOn() { return getTools().api.spyOn; },
    get vi() { return getTools().api.vi; },
    get jest() { return mocks.fileJest; },
    get setSystemTime() { return getTools().api.setSystemTime; },
    test,
    it: test,
    describe,
    expect,
    xtest: test.skip,
    xit: test.skip,
    xdescribe: describe.skip,
    beforeEach: hook("beforeEach"),
    afterEach: hook("afterEach"),
    beforeAll: hook("beforeAll"),
    afterAll: hook("afterAll"),
    onTestFinished: hook("onTestFinished"),
    setDefaultTimeout,
    get expectTypeOf() {
      return api.expectTypeOf;
    },
  };
  const exposed = guard(exports, "bun:test");
  function install(globals) {
    for (const key of [
      "test",
      "it",
      "describe",
      "expect",
      "beforeEach",
      "afterEach",
      "beforeAll",
      "afterAll",
      "xtest",
      "xit",
      "xdescribe",
    ]) {
      globals[key] = globalThis[key] = exposed[key];
    }
    globals.jest = globalThis.jest = mocks.fileJest;
    globals.vi = globalThis.vi = lazyVi;
  }
  function restore() {
    clockDate = NativeDate;
    clockInstalled = false;
    try {
      tools?.finish();
    } finally {
      while (hostRestores.length) {
        const [object, key, had, prev] = hostRestores.pop();
        if (had) Object.defineProperty(object, key, prev);
        else delete object[key];
      }
    }
  }
  return {
    api: exposed,
    jsc,
    unsupported,
    moduleMeta(resolveSync) {
      const path = host.url().fileURLToPath(jsc.callerSourceOrigin());
      const slash = path.lastIndexOf("/");
      return Object.freeze({ path, dir: path.slice(0, slash) || "/", file: path.slice(slash + 1), resolveSync });
    },
    install,
    installHost,
    collect,
    reset,
    restore,
  };
}
