// Mock functions and method spies for the native runtime. Call this once per
// VM, before the promise matchers are derived from Match.prototype.
function createMocks(Match, equal) {
  const states = new WeakMap();
  // Weak references keep hot reruns from retaining the mocks of earlier runs.
  const mocks = new Set();
  // A spy and a stub can cover the same property in either order.
  const changes = new Map();
  const layers = new WeakMap();
  const root = globalThis;
  const PropertyMap = Map;
  const stringify = String;
  const { defineProperty, getOwnPropertyDescriptor } = Object;
  const { deleteProperty } = Reflect;
  let order = 0;

  function checkImplementation(fn, optional) {
    if (typeof fn !== "function" && !(optional && fn === undefined))
      throw TypeError("A mock implementation must be a function");
    return fn;
  }
  function isConstructor(fn) {
    try {
      Reflect.construct(Object, [], fn);
      return true;
    } catch {
      return false;
    }
  }
  function clear(state) {
    const fresh = {
      calls: [],
      contexts: [],
      instances: [],
      invocationCallOrder: [],
      results: [],
    };
    // Vitest keeps the identity of mock.mock. Jest and Bun replace it.
    if (state.vitest && state.log) Object.assign(state.log, fresh);
    else
      state.log = Object.defineProperty(fresh, "lastCall", {
        get() {
          return this.calls[this.calls.length - 1];
        },
      });
  }
  function reset(state) {
    clear(state);
    state.once = [];
    // Vitest returns to the initial implementation, Jest and Bun drop it.
    state.fn = state.vitest ? state.initial : undefined;
    state.name = state.defaultName;
  }
  function remember(kind, object, key, original, mock) {
    let properties = layers.get(object);
    if (!properties) layers.set(object, (properties = new PropertyMap()));
    let stack = properties.get(key);
    if (!stack) properties.set(key, (stack = []));
    // Repeated stubs must keep the descriptor from before the first call.
    if (!mock && stack.at(-1)?.kind === kind) return;
    const change = { kind, object, key, original, stack };
    stack.push(change);
    changes.set(mock ?? change, change);
  }
  function restore(id) {
    const change = changes.get(id);
    if (!change) return;
    changes.delete(id);
    const { object, key, original, stack } = change;
    const index = stack.lastIndexOf(change);
    stack.splice(index, 1);
    // Removing a covered layer changes what the next restore should expose.
    if (index < stack.length) {
      stack[index].original = original;
      return;
    }
    if (!stack.length) layers.get(object).delete(key);
    if (original) defineProperty(object, key, original);
    else if (!deleteProperty(object, key))
      throw TypeError("Cannot restore the property " + String(key));
  }
  function stub(kind, object, key, value) {
    if (typeof key !== "symbol") key = stringify(key);
    const original = getOwnPropertyDescriptor(object, key);
    if (kind === "env" && value === undefined) {
      if (!deleteProperty(object, key))
        throw TypeError("Cannot remove the environment variable " + key);
    } else {
      defineProperty(object, key, {
        value: kind === "env" ? stringify(value) : value,
        configurable: true,
        enumerable: true,
        writable: true,
      });
    }
    remember(kind, object, key, original);
    return vi;
  }
  function each(visit) {
    for (const ref of mocks) {
      const mock = ref.deref();
      if (mock) visit(states.get(mock));
      else mocks.delete(ref);
    }
  }
  function clearAllMocks() {
    each(clear);
  }
  function resetAllMocks() {
    each(reset);
  }
  // Continue cleanup after a failed restore, then report the first error.
  function restoreChanges(kind) {
    let failure;
    for (const [id, change] of [...changes].reverse()) {
      if (kind && change.kind !== kind) continue;
      try {
        restore(id);
      } catch (error) {
        failure ??= { error };
      }
    }
    if (!kind || kind === "spy") each(() => {});
    if (failure) throw failure.error;
    return vi;
  }
  function restoreAllMocks() {
    restoreChanges("spy");
  }
  function restoreFileState() {
    restoreChanges();
  }

  function create(initial, vitest, defaultName) {
    const state = { initial, vitest, defaultName, log: undefined };
    reset(state);
    state.fn = initial;

    function mock(...args) {
      // Clearing during a call must not write into the new history.
      const { calls, contexts, instances, invocationCallOrder, results } =
        state.log;
      const index = calls.length;
      calls.push(args);
      contexts.push(this);
      instances.push(this);
      invocationCallOrder.push(++order);
      results.push({ type: "incomplete", value: undefined });
      const fn = state.once.length ? state.once.shift() : state.fn;
      try {
        let value;
        // Jest and Bun also accept arrow functions here, Vitest does not.
        if (new.target && fn && (vitest || isConstructor(fn))) {
          // A class passed to mockImplementation brings its own prototype.
          const target = new.target === mock ? fn : new.target;
          value = Reflect.construct(fn, args, target);
          contexts[index] = instances[index] = value;
        } else if (fn) value = Reflect.apply(fn, this, args);
        results[index] = { type: "return", value };
        return value;
      } catch (error) {
        results[index] = { type: "throw", value: error };
        throw error;
      }
    }

    const returns = (value) => () => value;
    const resolves = (value) => () => Promise.resolve(value);
    // Create the rejection on demand. An unused one must not be reported.
    const rejects = (error) => () => Promise.reject(error);
    const always = (fn) => {
      state.fn = fn;
      return mock;
    };
    const once = (fn) => {
      state.once.push(fn);
      return mock;
    };
    const methods = {
      mockImplementation: (fn) => always(checkImplementation(fn, true)),
      mockImplementationOnce: (fn) => once(checkImplementation(fn)),
      mockReturnValue: (value) => always(returns(value)),
      mockReturnValueOnce: (value) => once(returns(value)),
      mockResolvedValue: (value) => always(resolves(value)),
      mockResolvedValueOnce: (value) => once(resolves(value)),
      mockRejectedValue: (error) => always(rejects(error)),
      mockRejectedValueOnce: (error) => once(rejects(error)),
      mockReturnThis: () =>
        always(function () {
          return this;
        }),
      mockClear() {
        clear(state);
        return mock;
      },
      mockReset() {
        reset(state);
        return mock;
      },
      mockRestore() {
        reset(state);
        restore(mock);
      },
      mockName(name) {
        state.name = String(name);
        return mock;
      },
      getMockName: () => state.name,
      getMockImplementation: () => (vitest && state.once[0]) || state.fn,
    };
    for (const name of Object.keys(methods))
      Object.defineProperty(mock, name, {
        value: methods[name],
        configurable: true,
        writable: true,
      });
    Object.defineProperty(mock, "mock", {
      get: () => state.log,
      set() {
        throw TypeError("Cannot replace the mock property. Use mockClear()");
      },
    });
    Object.defineProperty(mock, "length", {
      value: initial?.length ?? 0,
      configurable: true,
    });
    if (initial?.prototype && isConstructor(initial))
      mock.prototype = initial.prototype;
    states.set(mock, state);
    mocks.add(new WeakRef(mock));
    return mock;
  }

  function findDescriptor(object, key) {
    for (let o = object; o !== null; o = Object.getPrototypeOf(o)) {
      const descriptor = Object.getOwnPropertyDescriptor(o, key);
      if (descriptor) return descriptor;
    }
  }
  function spyOn(vitest, object, key, accessType) {
    if (
      object === null ||
      (typeof object !== "object" && typeof object !== "function")
    )
      throw TypeError("spyOn requires an object or function");
    const label = String(key);
    if (typeof key !== "symbol") key = label;
    if (accessType !== undefined)
      throw Error("spyOn does not support getters or setters: " + label);
    const own = Object.getOwnPropertyDescriptor(object, key);
    const found = own ?? findDescriptor(object, key);
    if (!found) throw Error("spyOn cannot find the property " + label);
    if (!("value" in found))
      throw Error(
        "spyOn does not support accessors or module exports: " + label,
      );
    const original = found.value;
    if (states.has(original)) return original;
    if (typeof original !== "function")
      throw TypeError("spyOn requires a function property: " + label);
    if (own ? !own.configurable && !own.writable : !Object.isExtensible(object))
      throw TypeError("spyOn cannot replace the read-only property " + label);

    const spy = create(original, vitest, label);
    // Expose static members, such as those of a spied class.
    Object.setPrototypeOf(spy, original);
    Object.defineProperty(spy, "name", {
      value: original.name,
      configurable: true,
    });
    Object.defineProperty(
      object,
      key,
      own
        ? { ...own, value: spy }
        : {
            value: spy,
            configurable: true,
            enumerable: found.enumerable,
            writable: true,
          },
    );
    remember("spy", object, key, own, spy);
    return spy;
  }

  // Fail on every missing feature, even behind an optional call.
  function guard(target, name) {
    return new Proxy(Object.freeze(target), {
      get(object, key) {
        if (typeof key === "string" && !(key in object) && key !== "toJSON")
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
  const isMockFunction = (x) => states.has(x);
  function makeApi(name, vitest) {
    return guard(
      {
        fn: (fn) =>
          create(checkImplementation(fn, true), vitest, name + ".fn()"),
        spyOn: (...args) => spyOn(vitest, ...args),
        isMockFunction,
        mocked: (x) => x,
        clearAllMocks,
        resetAllMocks,
        restoreAllMocks,
        ...(vitest && {
          stubGlobal: (key, value) => stub("global", root, key, value),
          unstubAllGlobals: () => restoreChanges("global"),
          stubEnv: (key, value) => stub("env", root.process.env, key, value),
          unstubAllEnvs: () => restoreChanges("env"),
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
    const state = states.get(match.x);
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
