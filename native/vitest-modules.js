// A file has a fresh registry even when --hot reuses its global object.
// The graph is resolved by Blood; neither mock factories nor importOriginal
// translate names or use a second filesystem resolver.
function createVitestModules({ links, load, cache, initialize, vi, evaluation, trackModule }) {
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
    // Original exports have their own slot. A partial replacement must not
    // leak the original into a concurrent import or evaluate it twice.
    function actual() {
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
    async function importOriginal() {
      const source = actual();
      if (source.pending) await source.pending;
      const value = source.exports;
      if (value?.__esModule) return value;
      return (source.namespace ??= { ...value, default: value });
    }
    if (item.spy) {
      const source = actual();
      if (!source.pending) return save(source.exports);
      if (!canAwait) throw Error("Cannot synchronously spy on an asynchronous module");
      trackModule(id, source.pending.then(() => save(source.exports)));
    } else {
      const factory = item.factory;
      const value = factory(importOriginal);
      if (typeof value?.then !== "function") return save(value);
      if (!canAwait)
        throw Error("Async vi.mock requires an async factory or a dynamic import");
      trackModule(id, Promise.resolve(value).then(save));
    }
    return module.exports;
  }
  function prepare(root) {
    if (!async || !Number.isInteger(root)) return;
    const seen = new Set();
    const stack = [root];
    function visit() {
      while (stack.length) {
        const id = stack.pop();
        if (seen.has(id)) continue;
        seen.add(id);
        const item = registry.get(id);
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
  return { register, instantiate, prepare };
}
