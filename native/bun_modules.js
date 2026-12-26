// Bun module mocks are installed at the actual call site. A previously loaded
// namespace keeps its identity. An unloaded factory runs only on first access.
function createBunModules(host) {
  const { paths, links } = host;
  const slots = new Map(), records = new Map(), bindings = new Map();
  const namespaces = new WeakMap(), imported = new Map(), initialized = new Set();
  for (let i = 0; i < links.length; i++) slots.set(paths[i], i);

  function key(index, name, edge = false) {
    if (typeof name !== "string") throw TypeError("Expected a module name");
    if (Object.hasOwn(links[index], name)) {
      const slot = links[index][name];
      if (slot !== null) return slot;
      // Only remove compiler markers from actual loader requests. A
      // user-supplied package can itself end in either suffix.
      if (edge) name = name.replace(/ \((?:require|import)\)$/, "");
    }
    if (host.isBuiltin(name)) return name.startsWith("node:") ? name : "node:" + name;
    if (name.startsWith("file:./") || name.startsWith("file:../")) name = name.slice(5);
    else if (name.startsWith("file:")) name = host.fileURLToPath(name);
    if (!name.startsWith("./") && !name.startsWith("../") && !name.startsWith("/")) return name;
    const base = host.path.resolve(host.path.dirname(paths[index]), name);
    if (slots.has(base)) return slots.get(base);
    // For a registration made in a helper, the import edge can belong to
    // another module. Only use files already resolved by the native linker.
    const candidates = base.endsWith(".js") ? [base.slice(0, -3) + ".ts"] : [];
    for (const suffix of [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", "/index.ts", "/index.js"])
      candidates.push(base + suffix);
    for (const path of candidates) if (slots.has(path)) return slots.get(path);
    return base;
  }

  function resolve(index, name) {
    const id = key(index, name);
    if (typeof id === "number") return paths[id];
    if (records.has(id) || host.isBuiltin(id)) return id;
    const error = Error("Cannot resolve " + name);
    error.code = "MODULE_NOT_FOUND";
    throw error;
  }

  // The compiler supplies actual lexical cells and the origin of forwarded
  // exports. Two exported names of one binding share one cell.
  function exportsFor(index, getters, descriptors) {
    const fields = new Map(), locals = new Map();
    for (const [name, local, setter] of descriptors) {
      if (typeof setter === "string") {
        fields.set(name, { id: key(index, local, true), name: setter });
        continue;
      }
      let cell = locals.get(local);
      if (!cell) {
        const get = getters[name];
        if (setter) cell = { get, set: setter };
        else {
          // A const must remain immutable to ordinary assignment. An
          // installed module replacement changes its exported value only.
          let changed = false, current;
          cell = {
            get: () => changed ? current : get(),
            set(value) { changed = true; current = value; },
          };
        }
        locals.set(local, cell);
      }
      fields.set(name, cell);
      getters[name] = cell.get;
    }
    bindings.set(index, fields);
    return getters;
  }

  function cellOf(id, name) {
    let cell = bindings.get(id)?.get(name);
    if (!cell) return;
    const seen = new Set();
    while (!cell.set) {
      if (seen.has(cell)) host.unsupported("cyclic Bun re-export " + name);
      seen.add(cell);
      cell = bindings.get(cell.id)?.get(cell.name);
      if (!cell) host.unsupported("unlinked Bun re-export " + name);
    }
    return cell;
  }

  function loaded(id, object) {
    initialized.add(id);
    return remember(id, object);
  }
  function remember(id, object) {
    if (object !== null && (typeof object === "object" || typeof object === "function"))
      namespaces.set(object, id);
    return object;
  }
  function alias(index, name, object, dynamic = false) {
    const id = key(index, name, true);
    if (dynamic) imported.set(id, object);
    return remember(id, object);
  }
  function binding(object, name) {
    return cellOf(namespaces.get(object), name);
  }

  function synthetic(id, value) {
    const object = Object.create(null), fields = new Map();
    for (const name of Object.keys(value).sort()) {
      let current = value[name];
      const cell = { get: () => current, set: (next) => { current = next; } };
      fields.set(name, cell);
      Object.defineProperty(object, name, { enumerable: true, get: cell.get });
    }
    Object.defineProperty(object, Symbol.toStringTag, { value: "Module" });
    if (!Object.hasOwn(object, "__esModule"))
      Object.defineProperty(object, "__esModule", { value: true });
    bindings.set(id, fields);
    return remember(id, Object.preventExtensions(object));
  }

  function install(item, value) {
    if (value === null || (typeof value !== "object" && typeof value !== "function"))
      throw TypeError("mock(module, fn) requires a function that returns an object");
    if (item.view === undefined) item.view = synthetic(item.id, value);
    else {
      const edits = [];
      for (const name of Object.keys(value)) {
        // An ESM namespace cannot acquire extra names after it is linked.
        if (!Object.hasOwn(item.view, name)) continue;
        const cell = cellOf(item.id, name);
        if (!cell) host.unsupported("Bun replacement of an unlinked export " + name);
        edits.push([cell, value[name]]);
      }
      for (const [cell, next] of edits) cell.set(next);
    }
    item.ready = true;
    return item.view;
  }

  function read(item, dynamic) {
    if (item.ready) return item.view;
    if (item.error) throw item.error.reason;
    if (item.evaluating) host.unsupported("cyclic Bun mock factory");
    if (!item.pending) {
      item.evaluating = true;
      try {
        const factory = item.factory;
        const value = factory();
        if (typeof value?.then !== "function") return install(item, value);
        item.pending = Promise.resolve(value).then((result) => install(item, result));
      } catch (reason) {
        item.error = { reason };
        throw reason;
      } finally {
        item.evaluating = false;
      }
    }
    if (!dynamic) host.unsupported("synchronous require of a pending Bun mock factory");
    return item.pending;
  }

  function register(origin, name, factory) {
    if (typeof name !== "string") throw TypeError("mock(module, fn) requires a module name string");
    if (typeof factory !== "function") throw TypeError("mock(module, fn) requires a function");
    const index = slots.get(origin);
    if (index === undefined) host.unsupported("mock.module without a linked caller");
    const id = key(index, name);
    const previous = records.get(id);
    if (previous?.evaluating || (previous?.pending && !previous.ready))
      host.unsupported("replacement of a pending Bun mock factory");
    const cached = typeof id === "number" ? host.cached(id) : undefined;
    if (cached && (!initialized.has(id) || host.pending(id) || !bindings.has(id)))
      host.unsupported("mock.module on a pending or non-ESM module");
    if (typeof id === "string" && !previous && (initialized.has(id) || imported.has(id)))
      host.unsupported("mock.module on an already loaded host module");
    const item = { id, factory, view: previous?.view ?? cached?.exports };
    records.set(id, item);
    if (item.view !== undefined) read(item, true);
  }
  function find(index, name) {
    return records.size ? records.get(key(index, name, true)) : undefined;
  }
  function dynamic(item) {
    try {
      return Promise.resolve(read(item, true)).then((value) => imported.get(item.id) ?? value);
    } catch (error) {
      return Promise.reject(error);
    }
  }
  return { register, find, dynamic, read, resolve, exportsFor, loaded, alias, binding };
}
