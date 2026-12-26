// Module factories always bind vi and jest. Keep their public handles and
// matcher methods stable across hot runs, but load the implementation on use.
function createMockApi(Match, equal) {
  const root = globalThis;
  const intrinsics = {
    WeakMap,
    Set,
    Map,
    String,
    defineProperty: Object.defineProperty,
    getOwnPropertyDescriptor: Object.getOwnPropertyDescriptor,
    deleteProperty: Reflect.deleteProperty,
  };
  let mocks;
  let host;
  function timers() {
    return (host.fake ??= createFakeTimers(vi, host, load()));
  }
  function load() {
    return (mocks ??= createMocks(vi, intrinsics));
  }
  function clearAllMocks() {
    mocks?.clearAllMocks();
  }
  function resetAllMocks() {
    mocks?.resetAllMocks();
  }
  function restoreAllMocks() {
    mocks?.restoreAllMocks();
  }
  function restoreFileState() {
    try {
      host.fake?.useRealTimers();
    } finally {
      mocks?.restoreFileState();
    }
  }
  // Fail on every missing feature, even behind an optional call.
  function guard(target, name) {
    return new Proxy(Object.freeze(target), {
      get(object, key) {
        // Chainable timer methods also return vi through promises.
        if (
          typeof key === "string" &&
          !(key in object) &&
          key !== "toJSON" &&
          key !== "then"
        )
          throw Error(
            name + "." + key + " is unsupported. Use the project's runner.",
          );
        return Reflect.get(object, key);
      },
      // Test files can run in sloppy mode, which ignores failed writes.
      set(_, key) {
        throw TypeError("Cannot replace " + name + "." + String(key));
      },
    });
  }
  const isMockFunction = (x) => mocks?.states.has(x) ?? false;
  function makeApi(name, vitest) {
    return guard(
      {
        fn: (fn) => load().create(fn, vitest, name + ".fn()"),
        spyOn: (...args) => load().spyOn(vitest, ...args),
        isMockFunction,
        mocked: (x) => x,
        clearAllMocks,
        resetAllMocks,
        restoreAllMocks,
        ...(vitest && {
          useFakeTimers: (options) => timers().useFakeTimers(options),
          useRealTimers: () => timers().useRealTimers(),
          isFakeTimers: () => timers().isFakeTimers(),
          getTimerCount: () => timers().getTimerCount(),
          clearAllTimers: () => timers().clearAllTimers(),
          setSystemTime: (time) => timers().setSystemTime(time),
          getMockedSystemTime: () => timers().getMockedSystemTime(),
          getRealSystemTime: () => host.now(),
          advanceTimersByTime: (ms) => timers().advanceTimersByTime(ms),
          advanceTimersByTimeAsync: (ms) =>
            timers().advanceTimersByTimeAsync(ms),
          runAllTimers: () => timers().runAllTimers(),
          runAllTimersAsync: () => timers().runAllTimersAsync(),
          waitFor: (fn, options) => timers().waitFor(fn, options),
          stubGlobal: (key, value) => load().stub("global", root, key, value),
          unstubAllGlobals: () => load().restoreChanges("global"),
          stubEnv: (key, value) =>
            load().stub("env", root.process.env, key, value),
          unstubAllEnvs: () => load().restoreChanges("env"),
        }),
      },
      name,
    );
  }
  const vi = makeApi("vi", true);
  const jest = makeApi("jest", false);
  const mock = guard(
    Object.assign((fn) => jest.fn(fn), {
      restore: restoreAllMocks,
      clearAllMocks,
    }),
    "mock",
  );

  function stateOf(match, method) {
    const state = mocks?.states.get(match.x);
    if (!state) throw TypeError(method + " requires a mock function or spy");
    return state;
  }
  function check(match, state, ok, method, expected) {
    const { calls } = state.log;
    const subject = {
      mock: state.name,
      count: calls.length,
      calls: calls.slice(0, 10),
    };
    new Match(subject, match.neg, match.track).check(ok, method, expected);
  }
  function count(value, minimum, method) {
    if (!Number.isSafeInteger(value) || value < minimum)
      throw TypeError(method + " requires an integer of at least " + minimum);
  }
  function noArguments(args, method) {
    if (args.length) throw TypeError(method + " takes no arguments");
  }
  // Equality rejects objects that it cannot compare. That only matters if no
  // other call matches, and then it must not decide a negated assertion.
  function anyCall(calls, expected) {
    let failure;
    for (const call of calls) {
      try {
        if (equal(call, expected)) return true;
      } catch (error) {
        failure ??= { error };
      }
    }
    if (failure) throw failure.error;
    return false;
  }
  const matchers = {
    toHaveBeenCalled(...args) {
      const state = stateOf(this, "toHaveBeenCalled");
      noArguments(args, "toHaveBeenCalled");
      const { calls } = state.log;
      check(this, state, calls.length > 0, "to have been called", "");
    },
    toHaveBeenCalledOnce(...args) {
      const state = stateOf(this, "toHaveBeenCalledOnce");
      noArguments(args, "toHaveBeenCalledOnce");
      const { calls } = state.log;
      check(this, state, calls.length === 1, "to have been called times", 1);
    },
    toHaveBeenCalledTimes(times) {
      const state = stateOf(this, "toHaveBeenCalledTimes");
      count(times, 0, "toHaveBeenCalledTimes");
      const ok = state.log.calls.length === times;
      check(this, state, ok, "to have been called times", times);
    },
    toHaveBeenCalledWith(...expected) {
      const state = stateOf(this, "toHaveBeenCalledWith");
      const ok = anyCall(state.log.calls, expected);
      check(this, state, ok, "to have been called with", expected);
    },
    toHaveBeenCalledExactlyOnceWith(...expected) {
      const state = stateOf(this, "toHaveBeenCalledExactlyOnceWith");
      const { calls } = state.log;
      const ok = calls.length === 1 && equal(calls[0], expected);
      check(this, state, ok, "to have been called exactly once with", expected);
    },
    toHaveBeenLastCalledWith(...expected) {
      const state = stateOf(this, "toHaveBeenLastCalledWith");
      const { calls } = state.log;
      const ok = calls.length > 0 && equal(calls[calls.length - 1], expected);
      check(this, state, ok, "to have been last called with", expected);
    },
    toHaveBeenNthCalledWith(n, ...expected) {
      const state = stateOf(this, "toHaveBeenNthCalledWith");
      count(n, 1, "toHaveBeenNthCalledWith");
      const { calls } = state.log;
      const ok = calls.length >= n && equal(calls[n - 1], expected);
      check(this, state, ok, `to have call ${n} with`, expected);
    },
  };
  for (const name of Object.keys(matchers))
    Object.defineProperty(Match.prototype, name, {
      value: matchers[name],
      configurable: true,
      writable: true,
    });

  return {
    beginTimers(state) {
      // A detached real callback can install a clock after file cleanup.
      host?.fake?.useRealTimers();
      host = installTimers(state);
    },
    vi,
    jest,
    mock,
    spyOn: jest.spyOn,
    clearAllMocks,
    resetAllMocks,
    restoreAllMocks,
    restoreFileState,
    // What each framework module exports in addition to the test API. Under
    // bun:test, vi resets mocks like jest.
    modules: {
      vitest: { vi, vitest: vi },
      "@jest/globals": { jest },
      "bun:test": { vi: makeApi("vi", false), jest, mock, spyOn: jest.spyOn },
      bloodtest: { vi, jest, mock, spyOn: jest.spyOn },
    },
  };
}
