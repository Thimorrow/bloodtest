// esbuild has already stripped TypeScript. Read only the binding pattern,
// never names from the callback body. Reject unsupported patterns instead
// of eagerly running every fixture, which can hide setup/cleanup errors.
const rstestContextKeys = new Set([
  "task",
  "expect",
  "skip",
  "onTestFailed",
  "onTestFinished",
  "signal",
  "_useLocalExpect",
]);
function rstestDependencies(fn, position = 0) {
  if (!fn) return [];
  const text = Function.prototype.toString.call(fn);
  if (/^(?:async\s+)?[$\w]+\s*=>/.test(text)) return [];
  const start = text.indexOf("(");
  let depth = 0,
    field = "",
    arg = 0;
  for (let i = start + 1; i < text.length; i++) {
    const ch = text[i];
    if (!depth && (ch === ")" || ch === ",")) {
      if (arg === position || ch === ")") break;
      field = "";
      arg++;
      continue;
    }
    if ("{[(".includes(ch)) depth++;
    else if ("}])".includes(ch)) depth--;
    field += ch;
  }
  if (arg !== position || !field.trim().startsWith("{")) return [];
  const source = field.trim();
  if (!source.endsWith("}")) throw new RstestUnsupported("Fixture binding " + source);
  const keys = [];
  for (const item of source.slice(1, -1).split(",")) {
    if (!item.trim()) continue;
    const match = /^\s*([$\w]+)\s*(?::\s*[$\w]+\s*)?(?:=[^{}]*)?$/.exec(item);
    if (!match) throw new RstestUnsupported("Fixture binding " + item);
    keys.push(match[1]);
  }
  return keys;
}

function rstestExtend(previous, args, top) {
  const fixtures = new Map(previous);
  function define(name, value, options, named) {
    const scope = options.scope ?? "test";
    if (named && (!/^[$a-zA-Z_][$\w]*$/.test(name) || rstestContextKeys.has(name)))
      throw TypeError("Invalid named fixture name " + name);
    if (scope !== "test" && scope !== "file")
      throw new RstestUnsupported("Fixture scope " + scope);
    if (scope === "file" && !top)
      throw Error("File fixtures must be declared at file scope");
    if (fixtures.get(name)?.scope === "file" || (scope === "file" && fixtures.has(name)))
      throw Error("Cannot override file fixture " + name);
    const deps = typeof value === "function" ? rstestDependencies(value) : [];
    if (scope === "file") {
      for (const dependency of deps) {
        if (dependency === name) throw Error("Circular fixture dependency: " + name);
        if (fixtures.get(dependency)?.scope !== "file")
          throw Error("File fixture " + name + " depends on " + dependency);
      }
    }
    fixtures.set(name, { name, value, scope, named, auto: options.auto, deps });
  }
  if (typeof args[0] === "string") {
    if (![2, 3].includes(args.length)) throw TypeError("Invalid named fixture");
    define(args[0], args.at(-1), args.length === 3 ? args[1] : {}, true);
  } else {
    if (args.length !== 1 || !args[0] || typeof args[0] !== "object")
      throw TypeError("Expected a fixture object");
    for (const [name, value] of Object.entries(args[0])) {
      if (
        Array.isArray(value) &&
        ((value.length === 1 && typeof value[0] === "function") ||
          (value[1] && Object.hasOwn(value[1], "auto")))
      )
        define(name, value[0], value[1] ?? {}, false);
      else define(name, value, {}, false);
    }
  }
  return fixtures;
}

function rstestFixtures(definitions, context, file) {
  const ready = new Set(),
    pending = new Set(),
    failed = new Set();
  const cleanups = [];
  async function setup(def, cleanups) {
    if (typeof def.value !== "function") return def.value;
    const fn = def.value;
    if (def.named) {
      let registered = false;
      return fn(context, {
        onCleanup(cb) {
          if (registered) throw Error("Duplicate cleanup for " + def.name);
          rstestCallback(cb);
          registered = true;
          cleanups.push(cb);
        },
      });
    }
    // The test may run only after use(value). Releasing its promise resumes
    // the provider, and teardown waits for the rest of that same function.
    let publish,
      release,
      used = false;
    const available = new Promise((resolve) => {
      publish = resolve;
    });
    const resume = new Promise((resolve) => {
      release = resolve;
    });
    const work = Promise.resolve()
      .then(() =>
        fn(context, (value) => {
          if (used) throw Error("Duplicate use() for fixture " + def.name);
          used = true;
          publish({ value });
          return resume;
        }),
      )
      .then(() => {
        if (!used) throw Error("Fixture " + def.name + " did not call use()");
      });
    const { value } = await Promise.race([available, work]);
    cleanups.push(() => {
      release();
      return work;
    });
    return value;
  }
  async function resolve(name) {
    if (ready.has(name)) return;
    if (pending.has(name)) throw Error("Circular fixture dependency: " + name);
    const def = definitions?.get(name);
    if (!def) {
      if (!rstestContextKeys.has(name)) throw Error("Unknown Rstest fixture: " + name);
      return;
    }
    pending.add(name);
    try {
      const shared = def.scope === "file";
      for (const dependency of def.deps) await resolve(dependency);
      const value =
        shared && file.values.has(def)
          ? file.values.get(def)
          : await setup(def, shared ? file.cleanups : cleanups);
      if (shared) file.values.set(def, value);
      Object.defineProperty(context, name, {
        value,
        writable: true,
        enumerable: true,
        configurable: true,
      });
      ready.add(name);
    } catch (error) {
      failed.add(name);
      throw error;
    } finally {
      pending.delete(name);
    }
  }
  return {
    cleanups,
    async prepare(test) {
      if (!definitions) return;
      for (const def of definitions.values()) if (def.auto) await resolve(def.name);
      if (test.row && !test.row.context) return;
      for (const key of rstestDependencies(test.fn, test.row ? 1 : 0)) await resolve(key);
    },
    async hook(fn) {
      for (const key of rstestDependencies(fn)) {
        if (failed.has(key)) return false;
        await resolve(key);
      }
      return true;
    },
  };
}
