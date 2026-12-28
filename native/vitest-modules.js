// A file has a fresh registry even when --hot reuses its global object.
// The graph is resolved by Blood; neither mock factories nor importOriginal
// translate names or use a second filesystem resolver.
function createVitestModules({ links, load, cache, initialize, vi, evaluation, trackModule, forget, pending }) {
  const registry = new Map();
  const functions = new WeakMap();
  let async = false;
  function register(index, name, factory, delayed) {
    const id = links[index][name];
    if (!Number.isInteger(id))
      throw Error("Cannot resolve " + name + " for vi.mock");
    if (cache[id]) throw Error("Module already loaded before vi.mock: " + name);
    if (typeof factory !== "function") {
      if (!factory || factory.spy !== true || Object.keys(factory).some(k => k !== "spy"))
        throw TypeError("vi.mock needs a factory or { spy: true }");
      registry.set(id, { spy: true });
    } else {
      delayed ||= Object.prototype.toString.call(factory) === "[object AsyncFunction]";
      async ||= delayed;
      registry.set(id, { factory, delayed });
    }
  }
  function instrument(value) {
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
    const value = source.exports;
    if (value?.__esModule) return value;
    return (source.namespace ??= { ...value, default: value });
  }
  function request(index, op, name, factory) {
    if (op === "resetModules") {
      if (pending()) throw Error("Cannot reset modules during top-level await");
      // Existing imports retain their references. Mock registrations and
      // their factory results survive a reset, ordinary modules do not.
      for (let id = 1; id < cache.length; id++) {
        if (!registry.has(id) || registry.get(id).failed) delete cache[id];
      }
      for (const item of registry.values()) {
        delete item.original;
        delete item.error;
        delete item.failed;
      }
      forget();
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
      if (previous) return importOriginal(id, previous);
      return (async () => {
        await prepare(id);
        load(id, true);
        await evaluation(id);
        const source = cache[id];
        const value = source.exports;
        return value?.__esModule ? value : (source.namespace ??= { ...value, default: value });
      })();
    }
    if (pending(id)) throw Error("Cannot change a mock during module evaluation");
    const original = previous ? previous.original : cache[id];
    if (op === "doMock") {
      if (typeof factory !== "function") throw TypeError("vi.doMock requires a factory");
      registry.set(id, { factory, delayed: true, original });
      async = true;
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
      if (item.spy) return (module.exports = spies(value));
      if (!value || typeof value !== "object")
        throw TypeError("vi.mock factory must return an exports object");
      const exports = Object.defineProperties({}, Object.getOwnPropertyDescriptors(value));
      if (!exports.__esModule) Object.defineProperty(exports, "__esModule", { value: true });
      return (module.exports = exports);
    }
    if (item.spy) {
      const source = actual(id, item);
      if (!source.pending) return save(source.exports);
      if (!canAwait) throw Error("Cannot synchronously spy on an asynchronous module");
      trackModule(id, source.pending.then(() => save(source.exports)));
    } else {
      const factory = item.factory;
      const value = factory(() => importOriginal(id, item));
      if (typeof value?.then !== "function") return save(value);
      if (!canAwait)
        throw Error("Async vi.mock requires an async factory or a dynamic import");
      trackModule(id, Promise.resolve(value).then(save).catch(error => {
        item.failed = true;
        throw error;
      }));
    }
    return module.exports;
  }
  function prepare(root, original = false) {
    if (!async || !Number.isInteger(root)) return;
    const seen = new Set();
    const stack = [root];
    function visit() {
      while (stack.length) {
        const id = stack.pop();
        if (seen.has(id)) continue;
        seen.add(id);
        const item = original && id === root ? undefined : registry.get(id);
        if (item?.delayed) {
          load(id, true);
          const pending = evaluation(id);
          if (pending) return pending.then(visit);
          continue;
        }
        // A replaced module need not run its real dependencies. They
        // participate only if the factory explicitly asks for the original.
        if (item && !item.spy) continue;
        // A setup may start preparing an entry before the entry's own
        // full replacements are registered. Such IDs have no disk edges.
        // The entry prepares them again after hoisting its declarations.
        if (id >= links.length) continue;
        const row = links[id];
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
  return { register, instantiate, prepare, request, original };
}
