// A file has a fresh registry even when --hot reuses its global object.
// The graph is resolved by Blood; neither mock factories nor importOriginal
// translate names or use a second filesystem resolver.
function createVitestModules({ links, linksOf, load, cache, initialize, vi, evaluation, trackModule, forget, pending, mockObject, markNamespace }) {
  const registry = new Map();
  const functions = new WeakMap();
  let async = false;
  function register(index, name, factory, delayed) {
    const id = links[index][name];
    if (!Number.isInteger(id))
      throw Error("Cannot resolve " + name + " for vi.mock");
    if (cache[id]) throw Error("Module already loaded before vi.mock: " + name);
    if (factory === undefined) registry.set(id, { automock: true });
    else if (typeof factory !== "function") {
      if (!factory || factory.spy !== true || Object.keys(factory).some(k => k !== "spy"))
        throw TypeError("vi.mock needs a factory or { spy: true }");
      registry.set(id, { spy: true });
    } else {
      delayed ||= Object.prototype.toString.call(factory) === "[object AsyncFunction]";
      async ||= delayed;
      registry.set(id, { factory, delayed, owner: index, name });
    }
  }
  function unregister(index, name) {
    const id = links[index][name];
    if (Number.isInteger(id)) registry.delete(id);
  }
  // While its factory runs, a mocked module has to be available to the graph
  // that the factory loads. Vitest then resolves it to the original.
  let starting;
  function resolving(id) {
    const item = registry.get(id);
    if (!item?.resolving) return;
    // vi.importActual leaves the cycle on the mock, whose exports appear in
    // place once the factory is done. importOriginal closes it on the original.
    if (item.actual) {
      if (!cache[id].exports.__esModule) {
        Object.defineProperty(cache[id].exports, "__esModule", { value: true });
        markNamespace(cache[id].exports);
      }
      return { exports: cache[id].exports };
    }
    const known = item.original;
    const original = actual(id, item);
    if (!known && original.pending)
      throw Error("Cannot synchronously load the original of a mock with top-level await");
    return original;
  }
  // An import() in the module that registered a mock belongs to the factory
  // while the module itself waits for its mocks, and during the factory's call.
  const insideFactory = (index) =>
    starting !== undefined || [...registry.values()].some((item) => item.resolving && item.owner === index && pending(index));
  function instrument(value) {
    if (value && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) {
      if (!functions.has(value)) functions.set(value, mockObject(value, true));
      return functions.get(value);
    }
    if (typeof value !== "function" || vi.isMockFunction(value)) return value;
    let spy = functions.get(value);
    if (!spy) {
      spy = vi.fn(value);
      functions.set(value, spy);
    }
    return spy;
  }
  function spies(value) {
    if (typeof value === "function") return instrument(value);
    if (value === null || typeof value !== "object") return value;
    const result = {};
    // ESM exports can be read-only accessors. Keep their live bindings and
    // share one spy for every alias of the same original function.
    for (const key of Reflect.ownKeys(value)) {
      Object.defineProperty(result, key, {
        enumerable: Object.prototype.propertyIsEnumerable.call(value, key),
        configurable: true, get: () => instrument(value[key]),
      });
    }
    return result;
  }
  // Original exports have their own slot. A partial replacement must not
  // leak the original into a concurrent import or evaluate it twice.
  function actual(id, item) {
    if (!item.original) {
      const original = (item.original = { exports: {} });
      try {
        initialize(id, original, true, true);
      } catch (error) {
        item.error = error;
      }
    }
    if ("error" in item) throw item.error;
    return item.original;
  }
  async function importOriginal(id, item) {
    if (!item.original) await prepare(id, true);
    const source = actual(id, item);
    if (source.pending) await source.pending;
    return namespaceOf(source);
  }
  function namespaceOf(source) {
    const value = source.exports;
    return value?.__esModule ? value : (source.namespace ??= { ...value, default: value });
  }
  async function imported(id) {
    await prepare(id);
    load(id, true);
    await evaluation(id);
    return namespaceOf(cache[id]);
  }
  function request(index, op, name, factory, manual) {
    if (op === "resetModules") {
      if (pending()) throw Error("Cannot reset modules during top-level await");
      // Existing imports retain their references. Mock registrations and
      // their factory results survive a reset, ordinary modules do not.
      for (let id = 1; id < links.length; id++) {
        // Vitest leaves this package to Node, whose module cache stays as it is.
        const kept = links[id] && Object.hasOwn(links[id], "\0\0X"), item = registry.get(id);
        if (item) {
          if (item.failed) delete cache[id];
          delete item.failed;
          if (!kept) delete item.original, delete item.error;
        } else if (!kept) delete cache[id];
        if (!kept || item) forget(id);
      }
      // Slots added by a later import() may exceed the table.
      for (const [id, item] of registry) if (id >= links.length && item.failed) {
        delete cache[id];
        delete item.failed;
        forget(id);
      }
      return vi;
    }
    const id = links[index][name];
    if (!Number.isInteger(id)) {
      const error = Error("Cannot resolve " + name + " for vi." + op);
      if (op === "importActual") return Promise.reject(error);
      throw error;
    }
    const previous = registry.get(id);
    if (op === "importActual") {
      if (previous) {
        previous.actual = previous.resolving && !previous.original;
        return importOriginal(id, previous);
      }
      return imported(id);
    }
    // The compiler found a file in __mocks__ for a call without a factory.
    if (manual !== undefined) manual = links[index][manual];
    if (op === "importMock") {
      if (previous?.factory) return imported(id);
      if (!previous && manual !== undefined) return imported(manual);
      return (async () => {
        const item = previous ?? { original: undefined };
        // A module that was already loaded need not run again.
        if (!previous && cache[id] && !pending(id)) item.original = cache[id];
        return mockObject(await importOriginal(id, item), item.spy);
      })();
    }
    if (pending(id)) throw Error("Cannot change a mock during module evaluation");
    const original = previous ? previous.original : cache[id];
    if (op === "doMock") {
      if (manual !== undefined) factory = () => imported(manual);
      if (factory === undefined) registry.set(id, { automock: true, original });
      else if (factory?.spy === true) registry.set(id, { spy: true, original });
      else if (typeof factory !== "function") throw TypeError("vi.doMock requires a factory or { spy: true }");
      else {
        registry.set(id, { factory, delayed: true, original, owner: index, name });
        async = true;
      }
      delete cache[id];
    } else if (op === "doUnmock") {
      if (!previous) return;
      registry.delete(id);
      if (original && !("error" in previous)) cache[id] = original;
      else delete cache[id];
    } else throw Error("Unknown Vitest module operation: " + op);
    forget(id);
  }
  function instantiate(id, module, canAwait) {
    const item = registry.get(id);
    if (!item) return initialize(id, module, canAwait);
    function save(value) {
      if (item.spy) module.exports = spies(value);
      if (item.automock) {
        module.exports = mockObject(namespaceOf(item.original));
        if (!module.exports.__esModule) Object.defineProperty(module.exports, "__esModule", { value: true });
      }
      if (item.spy || item.automock) {
        markNamespace(module.exports);
        return module.exports;
      }
      if (!value || typeof value !== "object")
        throw TypeError("vi.mock factory must return an exports object");
      const exports = item.actual ? module.exports : {};
      for (const key of Reflect.ownKeys(value))
        if (!Object.hasOwn(exports, key)) Object.defineProperty(exports, key, Object.getOwnPropertyDescriptor(value, key));
      if (!exports.__esModule) Object.defineProperty(exports, "__esModule", { value: true });
      // A forgotten export must not reach the test as undefined.
      const checked = new Proxy(exports, {
        get(target, key, receiver) {
          if (key in target || key === "then" || typeof key === "symbol") return Reflect.get(target, key, receiver);
          throw Error(`[vitest] No "${key}" export is defined on the "${item.name}" mock. ` +
            'Did you forget to return it from "vi.mock"?\n' +
            'If you need to partially mock a module, you can use "importOriginal" helper inside');
        },
      });
      markNamespace(checked);
      return (module.exports = checked);
    }
    if (item.spy || item.automock) {
      const source = actual(id, item);
      if (!source.pending) return save(source.exports);
      if (!canAwait) throw Error("Cannot synchronously spy on an asynchronous module");
      trackModule(id, source.pending.then(() => save(source.exports)));
    } else {
      const factory = item.factory;
      const outer = starting;
      let value;
      item.resolving = true;
      starting = id;
      try {
        value = factory(() => importOriginal(id, item));
      } finally {
        starting = outer;
        if (typeof value?.then !== "function") item.resolving = false;
      }
      if (typeof value?.then !== "function") return save(value);
      if (!canAwait)
        throw Error("Async vi.mock requires an async factory or a dynamic import");
      trackModule(id, Promise.resolve(value).then((value) => {
        item.resolving = false;
        return save(value);
      }).catch(error => {
        item.resolving = false;
        item.failed = true;
        throw error;
      }));
    }
    return module.exports;
  }
  function prepare(root, original = false, inside = false) {
    if (!async || !Number.isInteger(root)) return;
    const seen = new Set();
    const stack = [root];
    function visit() {
      while (stack.length) {
        const id = stack.pop();
        if (seen.has(id)) continue;
        seen.add(id);
        const item = original && id === root ? undefined : registry.get(id);
        if (item?.delayed && !(item.resolving && (inside || original))) {
          load(id, true);
          const pending = evaluation(id);
          if (pending) return pending.then(visit);
          continue;
        }
        // A replaced module need not run its real dependencies. They
        // participate only if the factory explicitly asks for the original.
        if (item && !item.spy && !item.automock && !item.resolving) continue;
        // A setup may start preparing an entry before the entry's own
        // full replacements are registered. Such modules are not linked.
        // The entry prepares them again after hoisting its declarations.
        if (id !== root && !links[id]) continue;
        const row = linksOf(id);
        const names = Object.keys(row);
        for (let i = names.length - 1; i >= 0; --i) {
          const key = names[i];
          if (Number.isInteger(row[key]) && !Object.hasOwn(row, "\0" + key))
            stack.push(row[key]);
        }
      }
    }
    return visit();
  }
  // The real module behind a mock, for packages that Vitest leaves to Node.
  function original(id) {
    const item = registry.get(id);
    if (!item) return;
    const source = actual(id, item);
    if (source.pending) throw Error("A package cannot require a mocked module with top-level await");
    return source;
  }
  return { register, unregister, resolving, insideFactory, instantiate, prepare, request, original };
}
