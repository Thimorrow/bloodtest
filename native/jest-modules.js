// The compiler supplies literal edges relative to each importer. Use the
// resolved slot (or canonical host name) to share mock identity across files
// within one VM, without sharing state across isolated tests.
function createJestModules(jest, { links, load, builtin, swap, automock }) {
  const rules = new Map(),
    esm = new Map(),
    active = new Set();
  let mocks = new Map(),
    jsonModules = new Map(),
    namespaces = new Map();
  let isolated = false;
  function actual(id) {
    if (Number.isInteger(id)) return load(id);
    const value = builtin(id);
    if (!value) throw Error("Unsupported Jest module " + id);
    return value;
  }
  function generated(original, seen = new Map()) {
    if (original === null || !["object", "function"].includes(typeof original))
      return original;
    if (seen.has(original)) return seen.get(original);
    const fn = typeof original === "function";
    const copy = fn
      ? jest.fn()
      : Array.isArray(original)
        ? []
        : original instanceof RegExp
          ? new RegExp("")
          : {};
    seen.set(original, copy);
    if (Array.isArray(copy) || copy instanceof RegExp) return copy;
    if (fn && original.name)
      Object.defineProperty(copy, "name", {
        value: original.name,
        configurable: true,
      });
    const es =
      Object.getOwnPropertyDescriptor(original, "__esModule")?.value === true;
    for (const key of Object.getOwnPropertyNames(original)) {
      if (
        (fn && ["arguments", "caller", "name", "length"].includes(key)) ||
        key === "__proto__"
      )
        continue;
      const d = Object.getOwnPropertyDescriptor(original, key);
      // esbuild uses getters for ESM live bindings. Getters on ordinary
      // objects are user code and must not run when creating a mock.
      if (
        !d ||
        (!("value" in d) && !es) ||
        (key === "constructor" && typeof d.value === "function")
      )
        continue;
      const value = generated("value" in d ? d.value : original[key], seen);
      if (fn && key === "prototype") {
        copy.prototype = value;
        if (value && typeof value === "object")
          Object.defineProperty(value, "constructor", {
            value: copy,
            configurable: true,
            writable: true,
          });
      } else {
        const old = Object.getOwnPropertyDescriptor(copy, key);
        if (!old || old.configurable)
          Object.defineProperty(copy, key, {
            value,
            writable: true,
            configurable: true,
            enumerable: true,
          });
      }
    }
    return copy;
  }
  function mocked(id, rule) {
    if (mocks.has(id)) return mocks.get(id);
    if (active.has(id))
      throw Error("Recursive Jest mock factory; use jest.requireActual");
    active.add(id);
    try {
      let value;
      if (rule?.factory) {
        const factory = rule.factory;
        value = factory();
        if (typeof value?.then === "function") {
          Promise.resolve(value).catch(() => {});
          throw TypeError("jest.mock requires a synchronous module factory");
        }
      } else if (Number.isInteger(rule?.manual)) value = load(rule.manual);
      else value = generated(actual(id));
      mocks.set(id, value);
      return value;
    } finally {
      active.delete(id);
    }
  }
  function wants(id) {
    if (esm.has(id)) return true;
    const rule = rules.get(id);
    return rule === undefined ? automock && Number.isInteger(id) : rule.enabled;
  }
  function external(name) {
    return (
      name.startsWith("node:") || name.startsWith("bloodtest:jest:virtual:")
    );
  }
  function target(index, name) {
    if (external(name)) return name;
    const id = Object.hasOwn(links[index], name)
      ? links[index][name]
      : undefined;
    if (!Number.isInteger(id))
      throw Error("Cannot resolve Jest module " + name);
    return id;
  }
  function jsonData(name) {
    if (jsonModules.has(name)) return jsonModules.get(name);
    const comma = name.indexOf(",");
    const [mime, ...parameters] = name.slice(5, comma).toLowerCase().split(";");
    if (comma < 0 || mime !== "application/json")
      throw TypeError("Unsupported data module " + mime);
    let text = decodeURIComponent(name.slice(comma + 1));
    if (parameters.includes("base64"))
      text = builtin("node:buffer")
        .Buffer.from(text, "base64")
        .toString("utf8");
    const entry = jsonNamespace(JSON.parse(text));
    jsonModules.set(name, entry);
    return entry;
  }
  function jsonNamespace(value) {
    return Object.freeze(
      Object.create(null, {
        default: { value, enumerable: true },
        [Symbol.toStringTag]: { value: "Module" },
      }),
    );
  }
  // Reject invalid metadata before evaluating the target. JSON is parsed
  // as data and has a default export only, even when it has a "default" key.
  async function importWith(index, name, options, loadDynamic) {
    name = String(name);
    if (
      options !== undefined &&
      (options === null || typeof options !== "object")
    )
      throw TypeError("Expected an object for import options");
    const attributes =
      options && "with" in options ? options.with : options?.assert;
    const data = /^data:application\/json(?:;|,)/i.test(name);
    const json = data || name.endsWith(".json");
    if (attributes !== undefined) {
      if (attributes === null || typeof attributes !== "object")
        throw TypeError("Expected an import attributes object");
      for (const key of Object.keys(attributes)) {
        const value = attributes[key];
        if (typeof value !== "string")
          throw TypeError("Expected a string import attribute");
        if (key !== "type")
          throw Object.assign(
            TypeError("Unsupported import attribute " + key),
            { code: "ERR_IMPORT_ATTRIBUTE_UNSUPPORTED" },
          );
        if (value !== "json" || !json)
          throw Object.assign(
            TypeError(
              "Module " + name + " is not of type " + JSON.stringify(value),
            ),
            { code: "ERR_IMPORT_ATTRIBUTE_TYPE_INCOMPATIBLE" },
          );
      }
    }
    if (data) return jsonData(name);
    if (!json) return loadDynamic(name);
    const id = Object.hasOwn(links[index], name)
      ? links[index][name]
      : undefined;
    if (!Number.isInteger(id) || esm.has(id)) return loadDynamic(name);
    if (!jsonModules.has(id)) {
      const value = wants(id) ? mocked(id, rules.get(id)) : load(id);
      jsonModules.set(id, jsonNamespace(value));
    }
    return jsonModules.get(id);
  }
  function invoke(index, action, name, manual, arg) {
    if (action === "jsonData") return jsonData(name).default;
    if (action === "import") return importWith(index, name, manual, arg);
    if (action === "enableAutomock" || action === "disableAutomock") {
      automock = action === "enableAutomock";
      return jest;
    }
    const id = target(index, name);
    const file =
      manual && Object.hasOwn(links[index], manual)
        ? links[index][manual]
        : undefined;
    const old = rules.get(id);
    switch (action) {
      case "requireActual":
        return actual(id);
      case "createMockFromModule":
        return generated(actual(id));
      case "requireMock":
        return mocked(id, old ?? { manual: file });
      case "manual":
        if (!old) rules.set(id, { enabled: true, manual: file });
        return jest;
      case "unmock":
      case "dontMock":
        rules.set(id, { ...old, enabled: false });
        return jest;
      case "setMock":
        rules.set(id, { enabled: true, factory: () => arg });
        return jest;
      case "mock":
      case "doMock":
        if (arg !== undefined && typeof arg !== "function")
          throw TypeError("jest." + action + " requires a factory function");
        rules.set(id, { enabled: true, manual: file, factory: arg });
        return jest;
      case "unstable_mockModule":
        if (typeof arg !== "function")
          throw TypeError("Expected an ESM mock factory");
        esm.set(id, arg);
        return jest;
      case "unstable_unmockModule":
        esm.delete(id);
        namespaces.delete(id);
        return jest;
      default:
        throw Error("Unsupported Jest module action " + action);
    }
  }

  // Static re-exports use the same namespace as dynamic imports. The native
  // loader is synchronous; never substitute the real dependency if an
  // asynchronous factory cannot be consumed by a static re-export.
  function namespace(id, async) {
    let entry = namespaces.get(id);
    if (!entry) {
      entry = {};
      namespaces.set(id, entry);
      function publish(value) {
        if (!value || typeof value !== "object")
          throw TypeError("Expected Jest ESM mock exports");
        const result = Object.create(null);
        for (const key of Object.keys(value).sort())
          Object.defineProperty(result, key, {
            enumerable: true,
            value: value[key],
          });
        Object.defineProperty(result, Symbol.toStringTag, { value: "Module" });
        entry.value = Object.preventExtensions(result);
        return entry.value;
      }
      try {
        const factory = esm.get(id);
        const exports = factory();
        if (typeof exports?.then === "function")
          entry.pending = Promise.resolve(exports).then(publish);
        else publish(exports);
      } catch (error) {
        entry.error = error;
      }
    }
    if ("error" in entry) throw entry.error;
    if (entry.value) return entry.value;
    if (async && entry.pending) return entry.pending;
    entry.pending?.catch(() => {});
    throw Error("A static Jest import requires a synchronous mock factory");
  }
  function dynamic(index, name) {
    if (!esm.size) return;
    let id = links[index][name];
    if (id === undefined) id = external(name) ? name : "node:" + name;
    if (!esm.has(id)) return;
    return Promise.resolve().then(() => namespace(id, true));
  }
  function reset() {
    swap();
    mocks = new Map();
    jsonModules = new Map();
    namespaces = new Map();
    return jest;
  }
  function isolate(callback, async) {
    if (isolated) throw Error("Nested Jest module isolation is unsupported");
    if (typeof callback !== "function") throw TypeError("Expected a callback");
    const restore = swap();
    const previous = mocks,
      previousJSON = jsonModules,
      previousNamespaces = namespaces;
    mocks = new Map();
    jsonModules = new Map();
    namespaces = new Map();
    isolated = true;
    function finish() {
      restore();
      mocks = previous;
      jsonModules = previousJSON;
      namespaces = previousNamespaces;
      isolated = false;
    }
    if (async)
      return (async function () {
        try {
          await callback();
        } finally {
          finish();
        }
      })();
    try {
      const value = callback();
      if (typeof value?.then === "function") {
        Promise.resolve(value).catch(() => {});
        throw Error("Use jest.isolateModulesAsync with an async callback");
      }
    } finally {
      finish();
    }
    return jest;
  }
  return {
    invoke,
    wants,
    get: (id) =>
      esm.has(id) ? namespace(id, false) : mocked(id, rules.get(id)),
    dynamic,
    reset,
    isolate,
  };
}
