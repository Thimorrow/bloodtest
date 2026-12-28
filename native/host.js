// The part of Vitest that runs outside of tests: a configuration that the
// compiler cannot read statically, and global setup files. One VM holds the
// session of a global setup until its teardown.
function createHost({ builtin, request, fileURLToPath, pathToFileURL, transfer, clone, invoke }) {
  // process.env holds only strings in Node.
  function environment(values) {
    return new Proxy(Object.assign(Object.create(null), values), {
      set(target, key, value) {
        target[key] = String(value);
        return true;
      },
      defineProperty: (target, key, descriptor) =>
        Reflect.defineProperty(target, key, "value" in descriptor
          ? { ...descriptor, value: String(descriptor.value) } : descriptor),
    });
  }
  function changes(before, after) {
    const changed = {};
    for (const key of Object.keys(after)) if (after[key] !== before[key]) changed[key] = after[key];
    for (const key of Object.keys(before)) if (!(key in after)) changed[key] = null;
    return changed;
  }

  // Tests never receive the host's variables unless a configuration selects
  // them. Copying a whole environment is not a selection. A copy asks for the
  // descriptor of each key before its value, while a single lookup does not. It
  // also takes the extra key along, which names every later copy as such.
  const whole = "BLOODTEST_WHOLE_ENVIRONMENT";
  const selected = new Set(), fromFiles = new Set(), originals = new WeakMap();
  function tracked(target) {
    let copying, listing;
    const proxy = new Proxy(target, {
      ownKeys(target) {
        copying = undefined;
        return Reflect.ownKeys(target);
      },
      getOwnPropertyDescriptor(target, key) {
        // Object.keys asks for all descriptors before anyone reads a value.
        listing = copying !== undefined;
        copying = key;
        return Reflect.getOwnPropertyDescriptor(target, key);
      },
      get(target, key) {
        if ((copying !== key || listing) && typeof key === "string") selected.add(key);
        copying = undefined;
        return target[key];
      },
    });
    originals.set(proxy, target);
    return proxy;
  }

  // A value for the evaluator in compiler/vitest_runtime.go. See decode there.
  const marker = Symbol("plugin");
  function describe(value, parents = []) {
    if (value === undefined) return ["undefined"];
    if (typeof value === "string" && value.includes(whole) ||
        value !== null && typeof value === "object" && Object.hasOwn(value, whole))
      return ["unknown", "process.env as a whole. Read single variables instead"];
    if (value === null || typeof value === "string" || typeof value === "boolean") return value;
    if (typeof value === "number") return Number.isFinite(value) ? value : ["number", String(value)];
    if (typeof value === "function" && !stubs.has(value))
      return ["function", Function.prototype.toString.call(value)];
    if (typeof value !== "object") return ["unknown", stubs.get(value) ?? "a " + typeof value];
    if (parents.includes(value)) return ["unknown", "a circular value"];
    if (parents.length > 200) return ["unknown", "a deeply nested value"];
    parents = [...parents, value];
    if (value[marker]) {
      const [module, name, args] = value[marker];
      return ["plugin", module, name, describe(args, parents)];
    }
    if (Array.isArray(value)) return ["array", ...Array.from(value, (item) => describe(item, parents))];
    if (value instanceof RegExp) return ["regex", value.source, value.flags];
    if (value instanceof URL) return ["url", value.href];
    const prototype = Object.getPrototypeOf(value);
    if (prototype !== null && prototype !== Object.prototype)
      return ["unknown", "an instance of " + (prototype.constructor?.name || "a class")];
    return ["object", ...Object.keys(value).flatMap((key) => [key, describe(value[key], parents)])];
  }

  // Reporters and sequencers can extend classes of Vitest. Neither decides
  // about a result, so an inert class is enough. Everything else must fail.
  const stubs = new Map();
  function stub(module, name) {
    const label = module + "." + String(name);
    const value = new Proxy(function () {}, {
      apply() {
        throw Error(label + " is unsupported while the native engine runs a configuration");
      },
      construct: (target, args, type) => Object.create(type.prototype ?? Object.prototype),
    });
    stubs.set(value, label);
    return value;
  }
  // ES module interop copies the own keys and leaves the rest to the prototype.
  function surface(module, known, missing = (key) => stub(module, key)) {
    const proxy = new Proxy(known, {
      get(target, key) {
        if (key in target) return target[key];
        if (key === "default") return proxy;
        if (typeof key === "symbol" || key === "then" || key === "__esModule" || key === "toJSON") return;
        return missing(key);
      },
      getPrototypeOf: () => proxy,
    });
    return proxy;
  }

  // These follow the functions of the same name in Vite.
  const list = (value) => (Array.isArray(value) ? value : [value]);
  const isObject = (value) => Object.prototype.toString.call(value) === "[object Object]";
  function mergeAlias(a, b) {
    if (!a) return b;
    if (!b) return a;
    if (isObject(a) && isObject(b)) return { ...a, ...b };
    const entries = (value) => Array.isArray(value) ? value
      : Object.keys(value).map((find) => ({ find, replacement: value[find] }));
    return [...entries(b), ...entries(a)];
  }
  function merge(defaults, overrides, path) {
    const merged = { ...defaults };
    for (const key in overrides) {
      const value = overrides[key], existing = merged[key];
      if (value == null) continue;
      if (existing == null) merged[key] = value;
      else if (key === "alias" && (path === "resolve" || path === "")) merged[key] = mergeAlias(existing, value);
      else if ((key === "noExternal" || key === "external") && (path === "ssr" || path === "resolve") &&
               (existing === true || value === true)) merged[key] = true;
      else if (Array.isArray(existing) || Array.isArray(value)) merged[key] = [...list(existing), ...list(value)];
      else if (isObject(existing) && isObject(value))
        merged[key] = merge(existing, value, path ? path + "." + key : key);
      else merged[key] = value;
    }
    return merged;
  }
  function mergeConfig(defaults, overrides, isRoot = true) {
    if (typeof defaults === "function" || typeof overrides === "function")
      throw Error("Cannot merge config in form of callback");
    return merge(defaults, overrides, isRoot ? "" : ".");
  }
  function ask(op, fields) {
    const reply = JSON.parse(request(JSON.stringify({ op, ...fields })));
    if (reply.error) throw Error(reply.error);
    return reply;
  }
  function loadEnv(mode, dir, prefixes = "VITE_") {
    const { values } = ask("env", { mode, dir: builtin("node:path").resolve(dir) });
    const env = {}, host = originals.get(process.env);
    prefixes = list(prefixes);
    for (const source of [values, host])
      for (const key of Object.keys(source))
        if (prefixes.some((prefix) => key.startsWith(prefix))) env[key] = source[key];
    for (const key of Object.keys(values)) fromFiles.add(key);
    return tracked(env);
  }
  const same = (value) => value;

  function createRequire(origin) {
    const from = String(origin).startsWith("file:") ? fileURLToPath(origin) : String(origin);
    function resolve(name) {
      if (known(name)) return name;
      const { path } = ask("resolve", { from, name });
      if (!path) throw Object.assign(Error("Cannot find module '" + name + "'"), { code: "MODULE_NOT_FOUND" });
      return path;
    }
    function require(name) {
      const path = resolve(name);
      if (known(name)) return load(name);
      if (path.endsWith(".json")) return JSON.parse(builtin("node:fs").readFileSync(path, "utf8"));
      throw Error("createRequire supports builtins and JSON in a configuration, but not " + name);
    }
    return Object.assign(require, { resolve });
  }

  let options;
  const plain = (name) => name.replace(/^node:/, "");
  const known = (name) => name.startsWith("node:") || options.builtins.includes(name);
  const loaded = new Map();
  function load(name) {
    if (!loaded.has(name)) loaded.set(name, create(name));
    return loaded.get(name);
  }
  function create(name) {
    const include = ["**/*.{test,spec}.?(c|m)[jt]s?(x)"];
    if (known(name)) {
      if (plain(name) === "module") {
        const module = builtin("node:module");
        return Object.assign(Object.create(module), { createRequire, builtinModules: module.builtinModules, isBuiltin: module.isBuiltin });
      }
      // Report a missing module or function once the configuration needs it.
      const missing = (key) => {
        throw Error("node:" + plain(name) + "." + key + " is unsupported by the native engine");
      };
      return builtin("node:" + plain(name)) ?? surface(name, {}, missing);
    }
    switch (name) {
      case "vite":
        return surface(name, {
          defineConfig: same, mergeConfig, mergeAlias, loadEnv, createLogger: () => ({
            hasWarned: false, info() {}, warn() {}, warnOnce() {}, error() {}, clearScreen() {}, hasErrorLogged: () => false,
          }),
          normalizePath: (path) => builtin("node:path").normalize(path),
        });
      case "vitest/config":
        return surface(name, {
          defineConfig: same, defineProject: same, defineWorkspace: same, mergeConfig,
          defaultInclude: include, defaultExclude: options.excludes,
          configDefaults: Object.freeze({
            include, exclude: options.excludes, globals: false, environment: "node", isolate: true, setupFiles: [],
            reporters: ["default"], css: { include: [] }, maxConcurrency: 5, teardownTimeout: 10000,
            coverage: { provider: "v8", enabled: false, reportsDirectory: "./coverage", exclude: [], reporter: ["text", "html", "clover", "json"] },
            typecheck: { checker: "tsc", include: ["**/*.{test,spec}-d.?(c|m)[jt]s?(x)"], exclude: options.excludes },
          }),
          coverageConfigDefaults: {
            provider: "v8", enabled: false, reportsDirectory: "./coverage", exclude: [], reporter: ["text", "html", "clover", "json"],
          },
        });
      case "vitest": case "vitest/node": case "vitest/reporters": case "vitest/browser":
        return surface(name, {});
    }
    // The evaluator decides which options of these plugins it understands.
    const declare = (key) => (...args) => ({ [marker]: [name, key, args] });
    return surface(name, Object.assign(declare("default"), { default: declare("default") }), declare);
  }

  async function settle(plugins) {
    const settled = await plugins;
    return Array.isArray(settled) ? Promise.all(settled.map(settle)) : settled;
  }
  // Resolve what Vite awaits, and drop unselected host variables.
  let withheld = false;
  async function resolved(value, env) {
    value = await (typeof value === "function" ? invoke(() => value({ ...env })) : value);
    if (value === null || typeof value !== "object" || Array.isArray(value)) return value;
    value = { ...value };
    if (value.plugins) value.plugins = await settle(value.plugins);
    if (value.test && typeof value.test === "object") {
      const test = value.test = { ...value.test };
      if (Array.isArray(test.projects))
        test.projects = await Promise.all(test.projects.map((project) => resolved(project, env)));
      if (test.env && typeof test.env === "object") {
        const source = originals.get(test.env) ?? test.env;
        test.env = {};
        for (const key of Object.keys(source)) {
          if (key === whole) withheld = true;
          else if (whole in source && options.env[key] === source[key] && !selected.has(key) && !fromFiles.has(key)) continue;
          else test.env[key] = source[key];
        }
      }
    }
    return value;
  }
  async function config(host, entry) {
    options = host;
    const env = environment({ ...host.env, [whole]: "1" });
    const before = { ...env };
    process.env = tracked(env);
    const api = globalThis.__bloodtest_config = {
      module: load,
      resolveURL: (from, name) => name.startsWith(".")
        ? new URL(name, pathToFileURL(from)).href : pathToFileURL(createRequire(from).resolve(name)).href,
    };
    await (await entry())();
    if (!("default" in api.exports)) throw Error("the configuration has no default export");
    const value = await resolved(api.exports.default,
      { mode: host.mode, command: "serve", isSsrBuild: false, isPreview: false });
    return {
      value: describe(value), env: changes(before, env),
      notes: withheld ? ["host variables copied into test.env as a whole (select them by name)"] : [],
    };
  }

  // Offer the documented part of a TestProject and refuse the rest by name.
  function limited(name, fields) {
    return new Proxy(fields, {
      get(target, key) {
        if (key in target || typeof key === "symbol" || key === "then" || key === "toJSON") return target[key];
        throw Error(name + "." + key + " is unsupported by the native engine");
      },
    });
  }
  let session;
  // The tests start with the values as they are by then.
  // main.blood passes both texts on to the test files without reading them.
  const report = () => ({
    env: JSON.stringify(changes(session.before, session.env)),
    provide: JSON.stringify(Object.fromEntries(
      Object.entries(session.provided).map(([key, value]) => [key, transfer.encode(clone(value))]))),
  });
  async function setup(host, entry) {
    const env = environment(ask("environ").values);
    for (const context of host.context ?? [])
      for (const key of Object.keys(context.env))
        if (context.env[key] === null) delete env[key];
        else env[key] = context.env[key];
    process.env = env;
    session = { env, before: { ...env }, provided: {}, files: [], reruns: [] };
    const values = { ...host.provide };
    const project = limited("project", {
      name: host.name,
      config: limited("project.config", host.config),
      provide(key, value) {
        try {
          transfer.encode(clone(value));
        } catch (cause) {
          throw Error(`Cannot provide "${key}" because it's not serializable. ${cause.message}`, { cause });
        }
        session.provided[key] = values[key] = value;
      },
      getProvidedContext: () => ({ ...values }),
      isRootProject: () => host.root,
      onTestsRerun: (fn) => { session.reruns.push(fn); },
    });
    // Load and check every file before the first one has an effect.
    const modules = (await entry())();
    for (const [i, module] of modules.entries()) {
      const file = host.files[i];
      const api = typeof module === "function" ? { default: module } : module;
      for (const key of ["default", "setup", "teardown"])
        if (api[key] != null && typeof api[key] !== "function")
          throw Error(`invalid export in globalSetup file ${file}: ${key} must be a function`);
      if (!api.default && !api.setup && !api.teardown)
        throw Error(`invalid globalSetup file ${file}. Must export setup, teardown or have a default export`);
      modules[i] = api;
    }
    session.files = modules.map((api, i) => ({
      file: host.files[i], setup: api.default ?? api.setup, teardown: api.default ? undefined : api.teardown,
    }));
    for (const item of session.files) {
      const teardown = await invoke(() => item.setup?.(project));
      if (teardown == null || item.teardown) continue;
      if (typeof teardown !== "function")
        throw TypeError(`invalid return value in globalSetup file ${item.file}. Must return a function`);
      item.teardown = teardown;
    }
    return report();
  }
  async function rerun() {
    for (const fn of session.reruns) await invoke(fn);
    return report();
  }
  async function teardown() {
    for (const item of [...(session?.files ?? [])].reverse()) await invoke(() => item.teardown?.());
    return {};
  }
  const phases = { config, setup, rerun, teardown };
  return (host, entry) => phases[host.phase](host, entry);
}
