// Created only when a file actually evaluates import(). A fresh promise
// is returned on each call, but the namespace (or evaluation error) belongs
// to the module, even when two specifiers resolve to the same file.
function createImporter(evaluation, created = () => {}) {
  const namespaces = new Map();
  function importModule(links, require, name, nodeCJS = false) {
    return Promise.resolve().then(() => {
      if (typeof name !== "string")
        throw TypeError("Expected a literal dynamic import");
      let target = Object.hasOwn(links, name) ? links[name] : undefined;
      // Host aliases (e.g. fs and node:fs) share the same exports object.
      const host = target === undefined;
      if (host) target = require(name, true);
      if (target === null) return require(name, true);
      const known = namespaces.get(target);
      if (known) {
        if ("error" in known) throw known.error;
        return known.namespace;
      }
      function describe(value) {
        const namespace = namespaceOf(value, host && name === "vitest", nodeCJS);
        created(namespace, value);
        return namespace;
      }
      try {
        const value = host ? target : require(name, true);
        const pending = !host && evaluation(target);
        if (pending) {
          const result = pending.then(() => describe(require(name, true)));
          namespaces.set(target, { namespace: result });
          return result;
        }
        const namespace = describe(value);
        namespaces.set(target, { namespace });
        return namespace;
      } catch (error) {
        namespaces.set(target, { error });
        throw error;
      }
    });
  }
  importModule.forget = (id) => id === undefined ? namespaces.clear() : namespaces.delete(id);
  importModule.namespaceOf = namespaceOf;
  return importModule;
  function namespaceOf(value, vitest, nodeCJS) {
    const esm = (!nodeCJS && value?.__esModule === true) || vitest;
    const keys = value && ["object", "function"].includes(typeof value)
      ? Object.keys(value)
      : [];
    if (nodeCJS && value != null && Object.hasOwn(value, "__esModule") && !keys.includes("__esModule"))
      keys.push("__esModule");
    if (!esm && !keys.includes("default")) keys.push("default");
    const namespace = Object.create(null);
    for (const key of keys.sort()) {
      Object.defineProperty(namespace, key, {
        enumerable: true,
        get: !esm && key === "default" ? () => value : () => value[key],
      });
    }
    Object.defineProperty(namespace, Symbol.toStringTag, { value: "Module" });
    Object.preventExtensions(namespace);
    return namespace;
  }
}
