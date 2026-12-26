// Separate replacement generations from the original module cache. Old
// imports keep their bindings when a later doMock changes future imports.
function rstestModules(rs, { links, load, cache, initialize, clear, evaluation }) {
  const registry = new Map();
  const initializing = new Map();
  const active = new Set();
  const asyncIds = new Set();
  const evaluations = [];
  const peek = (id) => cache[id]?.exports;
  function target(index, name) {
    const row = links[index];
    if (!Object.hasOwn(row, name)) return;
    return row[name] ?? index + ":" + name;
  }
  function syncError() {
    return Error(
      "rs.requireActual() cannot read a module whose dependency graph uses top-level await",
    );
  }
  function actual(id, name, async = false) {
    if (!Number.isInteger(id)) throw Error("Cannot resolve Rstest module " + name);
    if (!async && asyncIds.has(id)) throw syncError();
    const pending = initializing.get(id);
    if (pending) {
      const source = peek(id);
      if (!source?.__esModule) return source;
      // Object spread in a partial factory may see an incomplete namespace.
      // Keep direct reads live, including normal temporal dead zone errors.
      return new Proxy(
        {},
        {
          get: (_, key) => source[key],
          ownKeys() {
            pending.enumerated = true;
            return Object.keys(source).filter((key) => {
              try {
                void source[key];
                return true;
              } catch (error) {
                if (error instanceof ReferenceError) return false;
                throw error;
              }
            });
          },
          getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }),
        },
      );
    }
    const progress = { async };
    initializing.set(id, progress);
    try {
      const value = load(id, async);
      if (progress.enumerated) registry.get(id)?.complete(value);
      return value;
    } catch (error) {
      if (
        !async &&
        error?.message === "Static import of a module with top-level await is unsupported"
      )
        throw syncError();
      throw error;
    } finally {
      initializing.delete(id);
    }
  }
  function fillMissing(exports, source) {
    if (!exports || typeof exports !== "object" || !source) return;
    for (const key of Object.keys(source)) {
      if (!Object.hasOwn(exports, key))
        Object.defineProperty(exports, key, Object.getOwnPropertyDescriptor(source, key));
    }
  }
  // An automock inspects the original export shape. Its importer may still
  // be defining a base class that the inspected module extends. Let that
  // incomplete importer initialize in a temporary record for the probe.
  function template(id, name) {
    if (cache[id] || !active.size) return actual(id, name);
    const saved = new Map();
    for (const index of active) {
      if (!registry.has(index) && cache[index]) {
        saved.set(index, cache[index]);
        delete cache[index];
      }
    }
    try {
      return actual(id, name);
    } finally {
      for (const [index, previous] of saved) {
        if (cache[index]) delete cache[id];
        cache[index] = previous;
      }
    }
  }
  function esm(value) {
    if (value?.__esModule) return value;
    const wrapped =
      value && ["function", "object"].includes(typeof value) ? { ...value } : {};
    wrapped.default = value;
    Object.defineProperty(wrapped, "__esModule", { value: true });
    return wrapped;
  }
  function create(id, name, factory, commonjs) {
    const automatic = typeof factory !== "function";
    if (
      automatic &&
      factory !== undefined &&
      (!factory ||
        typeof factory !== "object" ||
        Object.keys(factory).length !== 1 ||
        !(factory.spy === true || factory.mock === true))
    )
      throw new RstestUnsupported("Module mock options");
    let ready = false,
      loading = false,
      result,
      namespace,
      partial,
      resolving;
    const entry = {
      factory,
      commonjs,
      name,
      read,
      complete: (source) => {
        if (ready) fillMissing(result, source);
      },
      dynamic: () => Promise.resolve().then(() => (namespace ??= esm(read()))),
    };
    function evaluate() {
      if (!automatic) {
        const value = factory();
        if (typeof value?.then === "function") {
          Promise.resolve(value).catch(() => {});
          throw new RstestUnsupported("Asynchronous Rstest mock factory");
        }
        return value;
      }
      const original = factory?.spy ? actual(id, name) : template(id, name);
      // esbuild uses getters for ESM live bindings. Automock the exported
      // values rather than turning every accessor into an empty function.
      if (original?.__esModule && typeof original === "object") {
        const mocked = rs.mockObject({ ...original }, factory);
        Object.defineProperty(mocked, "__esModule", { value: true });
        return mocked;
      }
      return rs.mockObject(original, factory);
    }
    function finish(value) {
      if (partial) {
        fillMissing(partial, value);
        value = partial;
        partial = undefined;
      }
      if (!automatic && !commonjs) {
        if (value && typeof value === "object" && !Array.isArray(value)) {
          value = Object.defineProperties({}, Object.getOwnPropertyDescriptors(value));
          if (!Object.hasOwn(value, "__esModule"))
            Object.defineProperty(value, "__esModule", { value: true });
        } else value = esm(value);
      }
      ready = true;
      return (result = value);
    }
    function read() {
      if (ready) return result;
      if (loading) {
        // A factory captured this private automock probe. Its calls and
        // partial dependencies cannot be published to a later real import.
        if (automatic && !factory?.spy) {
          for (let i = evaluations.length - 1; i >= 0; i--) {
            const evaluation = evaluations[i];
            if (evaluation.entry === entry) break;
            evaluation.private = true;
          }
        }
        // During a cycle, initialized original exports are observable. Reads
        // through the same import after initialization see the replacement.
        return new Proxy(
          {},
          {
            get(_, key) {
              if (ready) return result?.[key];
              if (automatic || resolving || typeof key !== "string" || key === "__esModule")
                return peek(id)?.[key];
              // A direct read inside the dependency can advance a cycle.
              // Side-effect-only imports must never repeat the factory.
              if (!partial) {
                resolving = true;
                try {
                  partial = evaluate();
                } finally {
                  resolving = false;
                }
              }
              return partial?.[key];
            },
          },
        );
      }
      loading = true;
      const evaluation = { entry };
      evaluations.push(evaluation);
      try {
        return finish(evaluate());
      } finally {
        evaluations.pop();
        if (evaluation.private && registry.get(id) === entry)
          registry.set(id, create(id, name, factory, commonjs));
        loading = false;
        partial = undefined;
      }
    }
    return entry;
  }
  function request(index, op, name, factory, manual) {
    if (op === "hoisted") {
      const value = name();
      if (typeof value?.then === "function") {
        Promise.resolve(value).catch(() => {});
        throw new RstestUnsupported("Asynchronous rs.hoisted");
      }
      return value;
    }
    if (op === "resetModules") {
      clear();
      for (const [id, entry] of registry)
        registry.set(id, create(id, entry.name, entry.factory, entry.commonjs));
      return;
    }
    if (typeof name !== "string") throw TypeError("Expected an Rstest module name");
    const id = target(index, name);
    if (id === undefined) {
      const error = Error('[Rstest] Cannot find module "' + name + '"');
      if (op === "importMock" || op === "importActual") return Promise.reject(error);
      throw error;
    }
    const resolveMock = (commonjs) => {
      const path = manual && target(index, manual);
      if (Number.isInteger(path)) return create(id, name, () => load(path), true);
      if (typeof factory !== "function" && !Number.isInteger(id))
        throw Error("Cannot resolve Rstest module " + name);
      return create(id, name, factory, commonjs);
    };
    switch (op) {
      case "namespace": {
        const value = registry.get(id)?.read();
        return value?.__esModule ? value : factory;
      }
      case "requireActual":
        return actual(id, name);
      case "importActual":
        return Promise.resolve().then(async () => {
          actual(id, name, true);
          const pending = evaluation(id);
          if (pending) await pending;
          return esm(peek(id));
        });
      case "mock":
      case "doMock":
      case "mockRequire":
      case "doMockRequire":
        registry.set(id, resolveMock(op.endsWith("Require")));
        return;
      case "unmock":
      case "doUnmock":
      case "unmockRequire":
      case "doUnmockRequire":
        registry.delete(id);
        return;
      case "importMock":
      case "requireMock": {
        const entry = registry.get(id) ?? resolveMock(op === "requireMock");
        if (op === "importMock") return entry.dynamic();
        const value = entry.read();
        if (value?.__esModule && !Object.hasOwn(value, "default"))
          Object.defineProperty(value, "default", { value, configurable: true });
        return value;
      }
      default:
        throw new RstestUnsupported("rs." + op);
    }
  }
  return {
    request,
    initialize(index, module, canAwait) {
      active.add(index);
      try {
        const exports = initialize(index, module, canAwait);
        if (evaluation(index)) asyncIds.add(index);
        return exports;
      } finally {
        active.delete(index);
      }
    },
    find(index, name) {
      const id = target(index, name);
      const replacement = registry.get(id);
      if (asyncIds.has(id) && initializing.size) {
        for (const progress of initializing.values())
          if (!progress.async) throw syncError();
      }
      return replacement;
    },
  };
}
