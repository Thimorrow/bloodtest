// Loaded when a file uses vi.when, vi.mockObject or an automatic module mock.
function createVitestExtras({ create, states, equal, show }) {
  const type = (value) => Object.prototype.toString.call(value).slice(8, -1);
  function properties(object) {
    const found = new Map();
    for (let o = object; o && ![Object, Function, RegExp].some((c) => c.prototype === o); o = Object.getPrototypeOf(o))
      for (const key of Reflect.ownKeys(o)) found.set(key, Object.getOwnPropertyDescriptor(o, key));
    return found;
  }
  function methodsOf(prototype) {
    return [...properties(prototype)]
      .filter(([key, d]) => key !== "constructor" && typeof d.value === "function")
      .map(([key]) => key);
  }

  // Functions become mocks and keep their implementation only when spied on.
  // Classes and plain objects are mocked in depth, arrays become empty and
  // primitive values stay. References inside the object keep their identity.
  function mockObject(source, spy = false) {
    const seen = new Map();
    const callable = (value) => typeof value === "function" && !states.has(value);
    function mockFunction(value) {
      const members = value.prototype ? methodsOf(value.prototype) : [];
      const mock = create(spy ? value : undefined, true, value.name || "vi.fn()", { members });
      Object.defineProperty(mock, "name", { value: value.name, configurable: true });
      seen.set(value, mock);
      copy(value, mock, ["length", "name", "arguments", "caller", "prototype"]);
      if (value.prototype && typeof value.prototype === "object") {
        const prototype = Object.create(spy ? value.prototype : Object.prototype);
        copy(value.prototype, prototype, ["constructor"]);
        Object.defineProperty(prototype, "constructor", { value: mock, writable: true, configurable: true });
        mock.prototype = prototype;
      }
      return mock;
    }
    function convert(value) {
      if (seen.has(value)) return seen.get(value);
      if (callable(value)) return mockFunction(value);
      if (Array.isArray(value)) return spy ? value.map((item) => convert(item)) : [];
      if (value === null || typeof value !== "object" || !["Object", "Module"].includes(type(value))) return value;
      const result = {};
      seen.set(value, result);
      copy(value, result, []);
      return result;
    }
    function copy(from, to, skipped) {
      const module = type(from) === "Module" || !!from.__esModule;
      for (const [key, descriptor] of properties(from)) {
        if (skipped.includes(key)) continue;
        const { enumerable, get, set } = descriptor;
        let result;
        // The exports of a module are getters. Any other getter is inert.
        if (get && !module || !get && set)
          result = spy ? descriptor : { get: () => undefined, set: set && (() => {}) };
        else result = { value: convert(module ? from[key] : descriptor.value), writable: true };
        const present = Object.getOwnPropertyDescriptor(to, key);
        if (!present || present.configurable)
          Object.defineProperty(to, key, { ...result, enumerable, configurable: true });
      }
    }
    return convert(source);
  }

  const chains = new WeakMap();
  const isWhenChain = (value) => chains.has(value);
  function when(spy, options) {
    if (!states.has(spy))
      throw TypeError("vi.when: the argument must be a mock function created with `vi.fn()` or `vi.spyOn()`");
    const behaviors = [];
    const original = spy.getMockImplementation();
    const consumed = (action) => action.remaining === 0 || (action.remaining === Infinity && action.called);
    spy.mockImplementation(function (...args) {
      const action = behaviors.find((b) => equal(args, b.args, "vitest"))
        ?.actions.findLast((a) => !(a.remaining === 0 && a.called));
      if (!action) {
        const unmatched = options?.onUnmatched;
        if (unmatched === "throw")
          throw Error("vi.when: no behavior defined when called with [" + args.map(show).join(", ") + "]");
        return typeof unmatched === "function" ? unmatched(...args) : original?.(...args);
      }
      action.remaining--;
      action.called = true;
      return action.run();
    });
    const actions = {
      Return: (value) => () => value,
      Throw: (error) => () => { throw error; },
      Resolve: (value) => () => Promise.resolve(value),
      Reject: (error) => () => Promise.reject(error),
    };
    function register(chain) {
      chains.set(chain, behaviors);
      return chain;
    }
    const output = register({
      calledWith(...args) {
        let behavior = behaviors.find((b) => equal(args, b.args, "vitest"));
        if (!behavior) behaviors.push((behavior = { args, actions: [] }));
        const chain = register({ ...output });
        for (const [name, create] of Object.entries(actions)) {
          const add = (value, times) => {
            if (typeof times === "number" && times <= 0)
              throw RangeError("vi.when: `times` option must be greater than 0");
            behavior.actions.push({ name, value, run: create(value), remaining: times ?? Infinity, called: false });
            return chain;
          };
          chain["then" + name] = (value, options) => add(value, options?.times);
          chain["then" + name + "Once"] = (value) => add(value, 1);
        }
        return chain;
      },
      [Symbol.dispose]() {
        spy.mockImplementation(original ?? (() => {}));
      },
    });
    behaviors.pending = () => behaviors.filter((b) => !b.actions.length || !b.actions.every(consumed));
    return output;
  }
  function diagnose(chain) {
    const behaviors = chains.get(chain);
    if (!behaviors) throw TypeError("toHaveBeenExhausted requires a vi.when() chain");
    const pending = behaviors.pending();
    return { exhausted: behaviors.length > 0 && !pending.length, pending: pending.map((b) => b.args) };
  }
  return { mockObject, when, isWhenChain, diagnose };
}
