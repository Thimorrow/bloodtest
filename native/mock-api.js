// Module factories always bind vi and jest. Keep their public handles and
// matcher methods stable across hot runs, but load the implementation on use.
function createMockApi(Match, equal, UnsupportedComparison) {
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
    host.bunJest = undefined;
    try {
      host.fake?.useRealTimers();
    } finally {
      mocks?.restoreFileState();
    }
  }
  // Vitest compiles these away. Any that remain at run time have a form that
  // cannot be linked, such as a computed path or a call inside a function.
  const compiled = [
    "hoisted", "mock", "unmock", "doMock", "doUnmock", "importActual", "importMock", "resetModules",
  ];
  // Fail on every missing feature, even behind an optional call. The surface of
  // vi is complete, so a name it lacks is undefined there, as in Vitest.
  function guard(target, name, missing) {
    return new Proxy(Object.freeze(target), {
      get(object, key) {
        // Chainable timer methods also return vi through promises. Libraries
        // probe returned values for iterators and thenables.
        if (
          typeof key === "string" &&
          !(key in object) &&
          (missing ? missing.includes(key) : !["toJSON", "then", "next"].includes(key))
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
  let extras, importsSettled;
  const tools = () => (extras ??= createVitestExtras({
    create: load().create, states: load().states, equal, show,
  }));
  function chain(method) {
    return (...args) => {
      method(...args);
      return vi;
    };
  }
  function makeApi(name, vitest) {
    return guard(
      {
        fn: (fn) => vitest && isMockFunction(fn) ? fn : load().create(fn, vitest, name + ".fn()"),
        spyOn: (...args) => load().spyOn(vitest, ...args),
        isMockFunction,
        mocked: (x) => x,
        clearAllMocks,
        resetAllMocks,
        restoreAllMocks,
        ...(vitest && {
          clearAllMocks: chain(clearAllMocks),
          resetAllMocks: chain(resetAllMocks),
          restoreAllMocks: chain(restoreAllMocks),
          mockObject: (value, options) => tools().mockObject(value, options?.spy),
          when: (spy, options) => tools().when(spy, options),
          isWhenChain: (value) => tools().isWhenChain(value),
          defineHelper: (fn) => function (...args) {
            return Reflect.apply(fn, this, args);
          },
          dynamicImportSettled: () => importsSettled(),
          setConfig: (config) => load().setConfig(config),
          resetConfig: () => mocks?.resetConfig(),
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
          runOnlyPendingTimers: () => timers().pending(true, false),
          runOnlyPendingTimersAsync: () => timers().pending(true, true),
          advanceTimersToNextTimer: () => timers().pending(false, false),
          advanceTimersToNextTimerAsync: () => timers().pending(false, true),
          advanceTimersToNextFrame: () => timers().advanceTimersToNextFrame(),
          runAllTicks: () => timers().runAllTicks(),
          setTimerTickMode: (mode, interval) => timers().setTickMode(mode, interval),
          waitFor: (fn, options) => timers().waitFor(fn, options),
          waitUntil: (fn, options) => timers().waitUntil(fn, options),
          stubGlobal: (key, value) => load().stub("global", root, key, value),
          unstubAllGlobals: () => load().restoreChanges("global"),
          stubEnv: (key, value) =>
            load().stub("env", root.process.env, key, value),
          unstubAllEnvs: () => load().restoreChanges("env"),
        }),
      },
      name,
      vitest && compiled,
    );
  }
  const vi = makeApi("vi", true);
  const jest = makeApi("jest", false);
  // Factories bind the global before evaluating imports. Keep that handle
  // stable and direct only the current file's Bun alias to bun:test.
  const fileJest = new Proxy({ ...jest }, {
    get: (_, key) => {
      const target = host?.bunJest;
      return (typeof target === "function" ? target() : (target ?? jest))[key];
    },
    set: (_, key) => { throw TypeError("Cannot replace jest." + String(key)); },
    defineProperty: () => false,
    deleteProperty: () => false,
  });
  const mock = guard(
    Object.assign((fn) => jest.fn(fn), {
      restore: restoreAllMocks,
      clearAllMocks,
    }),
    "mock",
  );

  function stateOf(mock, method) {
    const state = mocks?.states.get(mock);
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
    new Match(subject, match.neg, match.track, match.message).check(ok, method, expected);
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
  function anyEqual(values, expected) {
    let failure;
    for (const value of values) {
      try {
        if (equal(value, expected)) return true;
      } catch (error) {
        // A later match must never hide a throwing predicate or getter.
        if (!(error instanceof UnsupportedComparison)) throw error;
        failure ??= error;
      }
    }
    if (failure) throw failure;
    return false;
  }
  function order(match, other, required, before) {
    const method = before ? "toHaveBeenCalledBefore" : "toHaveBeenCalledAfter";
    const state = stateOf(match.x, method),
      target = stateOf(other, method);
    if (typeof required !== "boolean")
      throw TypeError(method + " requires a boolean invocation flag");
    const first = (before ? state : target).log.invocationCallOrder[0];
    const second = (before ? target : state).log.invocationCallOrder[0];
    const ok = first === undefined ? !required : first < second;
    check(
      match,
      state,
      ok,
      before ? "to have been called before" : "to have been called after",
      target.name,
    );
  }
  function returned(result) {
    return result.type === "return";
  }
  const matchers = {
    toHaveBeenCalledBefore(other, required = true) {
      order(this, other, required, true);
    },
    toHaveBeenCalledAfter(other, required = true) {
      order(this, other, required, false);
    },
    toHaveReturned(...args) {
      const state = stateOf(this.x, "toHaveReturned");
      noArguments(args, "toHaveReturned");
      check(
        this,
        state,
        state.log.results.some(returned),
        "to have returned",
        "",
      );
    },
    toHaveReturnedTimes(times) {
      const state = stateOf(this.x, "toHaveReturnedTimes");
      count(times, 0, "toHaveReturnedTimes");
      check(
        this,
        state,
        state.log.results.filter(returned).length === times,
        "to have returned times",
        times,
      );
    },
    toHaveReturnedWith(value) {
      const state = stateOf(this.x, "toHaveReturnedWith");
      const values = state.log.results
        .filter(returned)
        .map((result) => result.value);
      check(this, state, anyEqual(values, value), "to have returned", value);
    },
    toHaveLastReturnedWith(value) {
      const state = stateOf(this.x, "toHaveLastReturnedWith");
      const result = state.log.results.at(-1);
      check(
        this,
        state,
        result?.type === "return" && equal(result.value, value),
        "to have last returned",
        value,
      );
    },
    toHaveNthReturnedWith(n, value) {
      const state = stateOf(this.x, "toHaveNthReturnedWith");
      count(n, 1, "toHaveNthReturnedWith");
      const result = state.log.results[n - 1];
      check(
        this,
        state,
        result?.type === "return" && equal(result.value, value),
        "to have returned on call " + n,
        value,
      );
    },
    toHaveBeenCalled(...args) {
      const state = stateOf(this.x, "toHaveBeenCalled");
      noArguments(args, "toHaveBeenCalled");
      const { calls } = state.log;
      check(this, state, calls.length > 0, "to have been called", "");
    },
    toHaveBeenCalledOnce(...args) {
      const state = stateOf(this.x, "toHaveBeenCalledOnce");
      noArguments(args, "toHaveBeenCalledOnce");
      const { calls } = state.log;
      check(this, state, calls.length === 1, "to have been called times", 1);
    },
    toHaveBeenCalledTimes(times) {
      const state = stateOf(this.x, "toHaveBeenCalledTimes");
      count(times, 0, "toHaveBeenCalledTimes");
      const ok = state.log.calls.length === times;
      check(this, state, ok, "to have been called times", times);
    },
    toHaveBeenCalledWith(...expected) {
      const state = stateOf(this.x, "toHaveBeenCalledWith");
      const ok = anyEqual(state.log.calls, expected);
      check(this, state, ok, "to have been called with", expected);
    },
    toHaveBeenCalledExactlyOnceWith(...expected) {
      const state = stateOf(this.x, "toHaveBeenCalledExactlyOnceWith");
      const { calls } = state.log;
      const ok = calls.length === 1 && equal(calls[0], expected);
      check(this, state, ok, "to have been called exactly once with", expected);
    },
    toHaveBeenLastCalledWith(...expected) {
      const state = stateOf(this.x, "toHaveBeenLastCalledWith");
      const { calls } = state.log;
      const ok = calls.length > 0 && equal(calls[calls.length - 1], expected);
      check(this, state, ok, "to have been last called with", expected);
    },
    toHaveBeenNthCalledWith(n, ...expected) {
      const state = stateOf(this.x, "toHaveBeenNthCalledWith");
      count(n, 1, "toHaveBeenNthCalledWith");
      const { calls } = state.log;
      const ok = calls.length >= n && equal(calls[n - 1], expected);
      check(this, state, ok, `to have call ${n} with`, expected);
    },
  };
  // Settled results wait for a returned promise.
  function settled(name, select) {
    matchers[name] = function (...args) {
      const state = stateOf(this.x, name);
      const { settledResults } = state.log;
      if (!settledResults) throw TypeError(name + " requires a Vitest mock");
      const values = settledResults.map((result) => result.type === "fulfilled" ? [result.value] : undefined);
      select(this, state, values, ...args);
    };
  }
  const matchesValue = (item, value) => !!item && equal(item[0], value);
  settled("toHaveResolved", (match, state, values) =>
    check(match, state, values.some(Boolean), "to have resolved", ""));
  settled("toHaveResolvedTimes", (match, state, values, times) => {
    count(times, 0, "toHaveResolvedTimes");
    check(match, state, values.filter(Boolean).length === times, "to have resolved times", times);
  });
  settled("toHaveResolvedWith", (match, state, values, value) =>
    check(match, state, anyEqual(values.filter(Boolean).map(([item]) => item), value), "to have resolved", value));
  settled("toHaveLastResolvedWith", (match, state, values, value) =>
    check(match, state, matchesValue(values.at(-1), value), "to have last resolved", value));
  settled("toHaveNthResolvedWith", (match, state, values, n, value) => {
    count(n, 1, "toHaveNthResolvedWith");
    check(match, state, matchesValue(values[n - 1], value), "to have resolved on call " + n, value);
  });
  matchers.toHaveBeenExhausted = function () {
    const { exhausted, pending } = tools().diagnose(this.x);
    this.check(exhausted, "to have been exhausted", pending);
  };
  Object.assign(matchers, {
    toBeCalled: matchers.toHaveBeenCalled,
    toBeCalledTimes: matchers.toHaveBeenCalledTimes,
    toBeCalledWith: matchers.toHaveBeenCalledWith,
    toReturn: matchers.toHaveReturned,
    toReturnTimes: matchers.toHaveReturnedTimes,
    toReturnWith: matchers.toHaveReturnedWith,
  });
  for (const name of Object.keys(matchers))
    Object.defineProperty(Match.prototype, name, {
      value: matchers[name],
      configurable: true,
      writable: true,
    });

  return {
    load,
    timers,
    get testTimeout() { return mocks?.config.testTimeout; },
    get config() { return mocks?.config; },
    whenImportsSettle(wait) { importsSettled = wait; },
    mockObject: (value, spy) => tools().mockObject(value, spy),
    // Calls made through an import namespace have to change its module.
    useNamespaces(find) { load().useNamespaces(find); },
    beginTimers(state) {
      // A detached real callback can install a clock after file cleanup.
      host?.fake?.useRealTimers();
      host = installTimers(state);
    },
    vi,
    jest,
    fileJest,
    useBunJest(api) { host.bunJest = api; },
    mock,
    spyOn: jest.spyOn,
    clearAllMocks,
    resetAllMocks,
    restoreAllMocks,
    restoreFileState,
    // What each framework module exports in addition to the test API.
    modules: {
      vitest: { vi, vitest: vi },
      "@jest/globals": { jest },
      bloodtest: { vi, jest, mock, spyOn: jest.spyOn },
    },
  };
}
