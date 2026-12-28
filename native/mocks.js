// Loaded once per VM when a test first uses a mock or a spy.
function createMocks(vi, intrinsics) {
  const {
    WeakMap,
    Set,
    Map: PropertyMap,
    String: stringify,
    defineProperty,
    getOwnPropertyDescriptor,
    deleteProperty,
  } = intrinsics;
  const states = new WeakMap();
  // Weak references keep hot reruns from retaining the mocks of earlier runs.
  const mocks = new Set();
  // A spy and a stub can cover the same property in either order.
  const changes = new PropertyMap();
  const layers = new WeakMap();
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
  function remember(kind, object, key, original, mock, access) {
    let properties = layers.get(object);
    if (!properties) layers.set(object, (properties = new PropertyMap()));
    let stack = properties.get(key);
    if (!stack) properties.set(key, (stack = []));
    // Repeated stubs must keep the descriptor from before the first call.
    if (!mock && stack.at(-1)?.kind === kind) return;
    const change = { kind, object, key, original, stack, access };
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
    // Vitest accessor spies restore the entire descriptor they observed,
    // including the opposite half if it had already been spied on.
    if (index < stack.length && !(change.access && stack[index].access)) {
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
  let testTimeout;
  function setConfig(config) {
    if (!config || typeof config !== "object" || Array.isArray(config))
      throw TypeError("vi.setConfig requires an object");
    for (const key of Reflect.ownKeys(config))
      if (key !== "testTimeout")
        throw Error("vi.setConfig does not support " + stringify(key));
    if (!Object.hasOwn(config, "testTimeout")) return;
    const limit = config.testTimeout;
    if (!Number.isSafeInteger(limit) || limit < 0)
      throw TypeError("vi.setConfig testTimeout requires a non-negative integer");
    testTimeout = limit;
  }
  function resetConfig() {
    testTimeout = undefined;
  }
  function restoreFileState() {
    resetConfig();
    restoreChanges();
  }

  function create(initial, vitest, defaultName) {
    checkImplementation(initial, true);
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
    const own = Object.getOwnPropertyDescriptor(object, key);
    const found = own ?? findDescriptor(object, key);
    if (!found) throw Error("spyOn cannot find the property " + label);
    if (accessType !== undefined) {
      if (!vitest || (accessType !== "get" && accessType !== "set") || "value" in found)
        throw TypeError("spyOn requires an existing getter or setter: " + label);
      if (states.has(found[accessType])) return found[accessType];
      if (own && !own.configurable)
        throw TypeError("spyOn cannot replace the read-only property " + label);
      const spy = create(found[accessType], true, label);
      defineProperty(object, key, { ...found, configurable: true, [accessType]: spy });
      remember("spy", object, key, own, spy, accessType);
      return spy;
    }
    // The globals of a DOM environment read their methods from its window.
    const accessor = !("value" in found);
    const original = !accessor ? found.value : object === globalThis && object[key];
    if (accessor && (typeof original !== "function" || !found.configurable))
      throw Error(
        "spyOn does not support accessors or module exports: " + label,
      );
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
      accessor
        ? { ...found, get: () => spy }
        : own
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

  return {
    create,
    spyOn,
    states,
    stub,
    restoreChanges,
    clearAllMocks,
    resetAllMocks,
    restoreAllMocks,
    setConfig,
    resetConfig,
    get testTimeout() { return testTimeout; },
    restoreFileState,
  };
}
