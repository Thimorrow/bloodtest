// Loaded by test.extend, and by suite hooks that name a parameter. Fixtures
// are started only if a callback names them, so read its binding pattern.
function createVitestFixtures({ file, inject, sourceOf }) {
  const builtin = new Set([
    "task", "signal", "onTestFailed", "onTestFinished", "skip", "annotate", "bench", "expect",
  ]);
  const scopes = ["test", "file", "worker"];
  const parsed = new WeakMap();
  function split(text) {
    const parts = [];
    let depth = 0, start = 0;
    for (let i = 0; i < text.length; i++) {
      if ("{[(".includes(text[i])) depth++;
      else if ("}])".includes(text[i])) depth--;
      else if (!depth && text[i] === ",") {
        parts.push(text.slice(start, i));
        start = i + 1;
      }
    }
    return [...parts, text.slice(start)].map((part) => part.trim()).filter(Boolean);
  }
  function parameters(text) {
    const start = text.indexOf("(");
    let depth = 0;
    for (let i = start; start >= 0 && i < text.length; i++) {
      if ("{[(".includes(text[i])) depth++;
      else if ("}])".includes(text[i]) && !--depth) return split(text.slice(start + 1, i));
    }
    return [];
  }
  function usedNames(fn, index = 0) {
    const source = sourceOf(fn);
    if (source) [fn, index] = [source, 1];
    if (parsed.has(fn)) return parsed.get(fn);
    let text = Function.prototype.toString.call(fn)
      .replace(/\/\*[^]*?\*\/|\/\/[^\n]*/g, "");
    // An async function that was lowered passes its arguments on.
    const lowered = /__async\((?:this|null), (?:null|arguments|\[[_0-9, ]*\]), (function\*[^]*)/.exec(text);
    if (lowered) text = lowered[1];
    const bare = /^(?:async\s+)?([$\w]+)\s*=>/.exec(text);
    const argument = bare ? (index ? undefined : bare[1]) : parameters(text)[index];
    let names = [];
    if (argument) {
      if (!argument.startsWith("{") || !argument.endsWith("}"))
        throw Error("The " + ["first", "second"][index] + " argument inside a fixture must use object " +
          'destructuring pattern, e.g. ({ task } => {}). Instead, received "' + argument + '".');
      names = split(argument.slice(1, -1)).map((item) => item.replace(/[\s:=][^]*/, ""));
      if (names.at(-1)?.startsWith("..."))
        throw Error('Rest parameters are not supported in fixtures, received "' + names.at(-1) + '".');
    }
    names = new Set(names);
    parsed.set(fn, names);
    return names;
  }

  const isOptions = (value) => value !== null && typeof value === "object" && !Array.isArray(value) &&
    ["auto", "injected", "scope"].some((key) => key in value);
  // extend(name, options?, value) returns its value, extend({name: fn}) calls use.
  function definitionsOf(args) {
    const [name, second, third] = args;
    if (typeof name !== "string") return name;
    let options, value = second;
    if (third !== undefined) [options, value] = [second, third];
    else if (isOptions(second)) [options, value] = [second, {}];
    if (typeof value === "function") {
      const create = value;
      value = async (context, use) => {
        let cleanup;
        const onCleanup = (fn) => {
          if (cleanup) throw Error("onCleanup can only be called once per fixture.");
          cleanup = fn;
        };
        await use(await create(context, { onCleanup }));
        await cleanup?.();
      };
      parsed.set(value, usedNames(create));
    }
    return { [name]: options ? [value, options] : value };
  }
  function register(previous, fixtures, branch) {
    const registry = new Map(previous);
    for (const [name, entry] of Object.entries(fixtures)) {
      const tuple = Array.isArray(entry) && entry.length >= 2 && isOptions(entry[1]);
      const parent = registry.get(name);
      const given = tuple ? entry[1] : {};
      const { auto = false, scope = "test" } = tuple ? given : parent ?? {};
      if (!scopes.includes(scope)) throw Error(`The "${name}" fixture has unknown scope "${scope}".`);
      if (tuple && parent && parent.scope !== scope)
        throw Error(`The "${name}" fixture was already registered with a "${scope}" scope.`);
      if (scope !== "test" && branch !== file())
        throw Error(`The "${name}" fixture cannot be defined with a ${scope} scope inside the describe block. ` +
          "Define it at the top level of the file instead.");
      let value = tuple ? entry[0] : entry;
      if (given.injected) value = inject(name) ?? value;
      const deps = typeof value === "function" ? usedNames(value) : new Set();
      registry.set(name, { name, value, auto, scope, deps, parent });
    }
    for (const { name, scope, deps, parent } of registry.values())
      for (const key of deps) {
        if (builtin.has(key)) continue;
        const dependency = registry.get(key);
        if (!dependency) throw Error(`The "${name}" fixture depends on unknown fixture "${key}".`);
        if (key === name && !parent)
          throw Error(`The "${name}" fixture depends on itself, but does not have a base implementation.`);
        if (scopes.indexOf(scope) > scopes.indexOf(dependency.scope))
          throw Error(`The ${scope} "${name}" fixture cannot depend on a ${dependency.scope} fixture "${key}".`);
      }
    return registry;
  }
  // Suites can replace fixtures for the tests that they contain.
  function lookup(definitions, branch) {
    for (let suite = branch; suite; suite = suite.parent)
      if (definitions.overrides.has(suite)) return definitions.overrides.get(suite);
    return definitions.registry;
  }

  function ordered(registry, names, all) {
    const result = [], path = [];
    function visit(fixture) {
      if (result.includes(fixture)) return;
      if (path.includes(fixture))
        throw Error("Circular fixture dependency detected: " + [...path, fixture].map((f) => f.name).join(" <- "));
      path.push(fixture);
      for (const key of fixture.deps) {
        const dependency = key === fixture.name ? fixture.parent : registry.get(key);
        if (dependency) visit(dependency);
      }
      path.pop();
      result.push(fixture);
    }
    for (const fixture of registry.values())
      if (names.has(fixture.name) || (fixture.auto && (all || fixture.scope !== "test"))) visit(fixture);
    return result;
  }
  // The provider stops inside use() until the fixture is released.
  function start({ name, value }, context, cleanups) {
    if (typeof value !== "function") return value;
    return new Promise((resolve, reject) => {
      let used = false;
      const work = (async () => {
        await value(context, (result) => {
          used = true;
          return new Promise((release) => {
            cleanups.push(() => {
              release();
              return work;
            });
            resolve(result);
          });
        });
        if (!used)
          throw Error(`Fixture "${name}" returned without calling "use". Make sure to call "use" in every ` +
            "code path of the fixture function.");
      })();
      // Later failures belong to the release.
      work.catch((error) => { if (!used) reject(error); });
    });
  }

  const running = new WeakMap();
  const shared = new Map();
  const sharedCleanups = [];
  async function prepare(definitions, registry, context, fixtures) {
    if (!running.has(context)) running.set(context, { ready: new Set(), cleanups: [] });
    const { ready, cleanups } = running.get(context);
    for (const fixture of fixtures) {
      if (fixture.scope === "test") {
        if (ready.has(fixture)) continue;
        context[fixture.name] = await start(fixture, context, cleanups);
        ready.add(fixture);
        continue;
      }
      if (!shared.has(definitions)) shared.set(definitions, { context: {}, values: new Map() });
      const common = shared.get(definitions);
      if (!common.values.has(fixture))
        common.values.set(fixture, start(fixture, common.context, sharedCleanups));
      context[fixture.name] = common.context[fixture.name] = await common.values.get(fixture);
    }
  }
  async function call(definitions, branch, context, fn, rest, run) {
    const registry = lookup(definitions, branch);
    if (registry.size)
      await prepare(definitions, registry, context, ordered(registry, usedNames(fn, run ? 1 : 0), true));
    return run ? fn(run, context, ...rest) : fn(context, ...rest);
  }
  async function suiteHook(definitions, branch, fn, hook, run) {
    const names = usedNames(fn, run ? 1 : 0);
    const context = {};
    if (!definitions) {
      if (names.size)
        throw Error(`The ${hook} hook uses fixtures "${[...names].join('", "')}", but has no access to context. ` +
          `Did you forget to call it as "test.${hook}()" instead of "${hook}()"?`);
    } else {
      const registry = lookup(definitions, branch);
      const fixtures = ordered(registry, names, false);
      const wrong = fixtures.filter((fixture) => fixture.scope === "test");
      if (wrong.length)
        throw Error(`Test-scoped fixtures cannot be used inside ${hook} hook. The following fixtures are ` +
          `test-scoped: ${wrong.map((f) => `"${f.name}"`).join(", ")}. Use { scope: 'file' } or ` +
          "{ scope: 'worker' } fixtures instead, or move the logic to a test hook.");
      await prepare(definitions, registry, context, fixtures);
    }
    return run ? fn(run, context) : fn(context);
  }
  async function drain(cleanups, fail, from = 0) {
    while (cleanups.length > from)
      try {
        await cleanups.pop()();
      } catch (error) {
        fail(error);
      }
  }
  return {
    extend: (definitions, branch, args) => ({
      registry: register(definitions ? lookup(definitions, branch) : [], definitionsOf(args), branch),
      overrides: new WeakMap(),
    }),
    override(definitions, branch, args) {
      if (!definitions) throw Error("test.override() requires fixtures from test.extend()");
      definitions.overrides.set(branch, register(lookup(definitions, branch), definitionsOf(args), branch));
    },
    call,
    suiteHook,
    started: (context) => context && running.get(context)?.cleanups.length,
    release(context, fail, from = 0) {
      const state = running.get(context);
      if (state?.cleanups.length > from) return drain(state.cleanups, fail, from);
    },
    teardown: (fail) => drain(sharedCleanups, fail),
  };
}
