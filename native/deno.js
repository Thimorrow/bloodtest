// A Deno file owns its hooks and tests. Shared bundles retain the same public
// handle but must start collection again for each entry, even after a load error.
function createDeno({
  collecting,
  diagnostic,
  filter,
  invoke,
  now,
  origin,
  state,
}) {
  const unsupported = (name) =>
    Error(name + " is not supported by the native runner");
  const checkCollection = () => {
    if (!collecting())
      throw TypeError(
        "Cannot register Deno tests or hooks after collection. Use t.step() for nested tests.",
      );
  };
  function callback(fn) {
    if (typeof fn !== "function") throw TypeError("Missing test function");
    if (Object.prototype.toString.call(fn).endsWith("GeneratorFunction]"))
      throw TypeError("Generator callbacks are unsupported");
    return fn;
  }
  let tests, hooks, defaults;
  function reset() {
    tests = [];
    hooks = { beforeAll: [], beforeEach: [], afterEach: [], afterAll: [] };
    defaults = {
      sanitizeOps: false,
      sanitizeResources: false,
      sanitizeExit: true,
    };
  }
  reset();

  function register(mode, first, second, third) {
    checkCollection();
    let options = {},
      name,
      fn;
    if (typeof first === "string") {
      name = first;
      if (typeof second === "function") fn = second;
      else {
        options = second;
        fn = third;
      }
    } else if (typeof first === "function") {
      if (second !== undefined) throw TypeError("Unexpected second argument");
      fn = first;
    } else {
      options = first;
      fn = second;
    }
    if (!options || typeof options !== "object")
      throw TypeError("Deno.test options must be an object");
    if (options.name != null && name !== undefined)
      throw TypeError("Deno.test received two names");
    if (options.fn != null && fn !== undefined)
      throw TypeError("Deno.test received two test functions");
    fn = callback(fn ?? options.fn);
    name ??= options.name ?? fn.name;
    if (!name || typeof name !== "string")
      throw TypeError("Deno.test requires a non-empty name");
    for (const key of Object.keys(options)) {
      if (
        [
          "name",
          "fn",
          "only",
          "ignore",
          "sanitizeExit",
          "sanitizeOps",
          "sanitizeResources",
        ].includes(key)
      )
        continue;
      const value = options[key];
      if (["retry", "repeats", "timeout"].includes(key)) {
        if (value != null && (!Number.isSafeInteger(value) || value < 0))
          throw TypeError("Test " + key + " must be a non-negative integer");
      } else if (key !== "permissions" || (value ?? "inherit") !== "inherit") {
        throw unsupported("Deno.test option " + key);
      }
    }
    tests.push({
      ...options,
      name,
      fn,
      only: mode === "only" || options.only,
      ignore: mode === "ignore" || options.ignore,
      ...sanitizers(options, defaults),
    });
  }

  function title(template, row, args, index) {
    let pos = 0;
    return template.replace(
      /%[%#sdifjoO]|\$([\w]+(?:\.[\w]+)*)/g,
      (token, key) => {
        if (key) return String(key.split(".").reduce((v, k) => v?.[k], row));
        if (token === "%%") return "%";
        if (token === "%#") return String(index);
        const value = args[pos++];
        if (token === "%d" || token === "%i")
          return String(Math.trunc(Number(value)));
        if (token === "%f") return String(Number(value));
        if (token !== "%s" && typeof value === "object")
          return JSON.stringify(value);
        return String(value);
      },
    );
  }
  function registrar(mode) {
    const test = (...args) => register(mode, ...args);
    test.each = (rows) => (template, options, fn) => {
      if (!Array.isArray(rows) || typeof template !== "string")
        throw TypeError("Deno.test.each expects an array and a name template");
      if (typeof options === "function") {
        fn = options;
        options = {};
      }
      callback(fn);
      for (const [i, row] of rows.entries()) {
        const args = Array.isArray(row) ? row : [row];
        test(title(template, row, args, i), options, (t) => fn(...args, t));
      }
    };
    return test;
  }
  const test = registrar();
  test.ignore = registrar("ignore");
  test.only = registrar("only");
  for (const key of Object.keys(hooks)) {
    test[key] = (fn) => {
      checkCollection();
      const list = hooks[key];
      if (key.startsWith("after")) list.unshift(callback(fn));
      else list.push(callback(fn));
    };
  }
  test.sanitizer = (options) => {
    checkCollection();
    for (const key of Object.keys(options))
      if (key !== "ops" && key !== "resources")
        throw unsupported("Deno.test.sanitizer option " + key);
    defaults.sanitizeOps = options.ops ?? defaults.sanitizeOps;
    defaults.sanitizeResources =
      options.resources ?? defaults.sanitizeResources;
  };
  function sanitizers(options, parent) {
    return {
      sanitizeExit: options.sanitizeExit ?? parent.sanitizeExit,
      sanitizeOps: options.sanitizeOps ?? parent.sanitizeOps,
      sanitizeResources: options.sanitizeResources ?? parent.sanitizeResources,
    };
  }
  function sanitized(options) {
    return (
      options.sanitizeExit || options.sanitizeOps || options.sanitizeResources
    );
  }

  // Capture real timer functions before a test can replace them. The deadline
  // is deliberately independent of any virtual clock installed by a test.
  const schedule = setTimeout;
  const cancel = clearTimeout;
  function timerScope(options) {
    if (!options.sanitizeOps && !options.sanitizeResources && !options.timeout)
      return;
    const existing = new Set(state.timerIds());
    return (timedOut) => {
      if (!timedOut && !options.sanitizeOps && !options.sanitizeResources)
        return;
      let leaks = 0;
      for (const id of state.timerIds()) {
        if (existing.has(id)) continue;
        cancel(id);
        leaks++;
      }
      if (leaks && !timedOut)
        throw Error("Leaks detected: " + leaks + " pending timer(s)");
    };
  }

  // Steps are real report entries. A rejected body resolves step() to false,
  // but cannot be swallowed by a parent that disregards the return value.
  function scope(options, results, parent) {
    const node = {
      options,
      parent,
      pending: new Set(),
      failed: 0,
      closed: false,
      label: parent ? parent.label + " > " + options.name : options.name,
    };
    node.context = {
      [Symbol.toStringTag]: "TestContext",
      name: options.name,
      parent: parent?.context,
      origin: parent ? parent.context.origin : results.origin,
      assertSnapshot() {
        throw unsupported("Deno.TestContext.assertSnapshot");
      },
      async step(first, second) {
        if (node.closed)
          throw TypeError(
            "Cannot run test step after parent scope has finished execution",
          );
        let def;
        if (typeof first === "string")
          def = { name: first, fn: callback(second) };
        else if (typeof first === "function") {
          if (second !== undefined || !first.name)
            throw TypeError("Expected one named step function");
          def = { name: first.name, fn: callback(first) };
        } else {
          if (typeof first?.name !== "string")
            throw TypeError("Expected a step definition with a name");
          def = first;
        }
        if (def.ignore) {
          results.skipped++;
          return false;
        }
        const child = scope(
          { ...def, ...sanitizers(def, options) },
          results,
          node,
        );
        // Parallel branches are only permitted if both disable all sanitizers.
        for (let at = node, branch; at; branch = at, at = at.parent) {
          for (const other of at.pending) {
            if (
              other !== branch &&
              (sanitized(other.options) || sanitized(child.options))
            ) {
              node.failed++;
              results.errors.push([
                child.label,
                Error("Overlapping test steps with sanitizers"),
              ]);
              return false;
            }
          }
        }
        node.pending.add(child);
        const error = await body(child, results);
        if (!node.pending.has(child)) return false; // Parent already reported it.
        child.reported = true;
        if (error) {
          node.failed++;
          results.errors.push([child.label, error.value]);
        } else results.passed++;
        // Reporting the body and settling step() are distinct promise jobs.
        // A parent can finish in between, leaving a completed body unawaited.
        await Promise.resolve();
        node.pending.delete(child);
        return !error;
      },
    };
    return node;
  }
  function close(node, results) {
    node.closed = true;
    for (const child of node.pending) {
      if (child.reported) continue;
      close(child, results);
      results.errors.push([
        child.label,
        Error("Didn't complete before parent"),
      ]);
    }
    node.pending.clear();
  }
  async function body(node, results) {
    const { fn } = node.options;
    const finish = node.parent && timerScope(node.options);
    let error;
    try {
      await callback(fn)(node.context);
      if (node.pending.size)
        throw Error("Completed while steps were still running");
      if (node.failed)
        throw Error(
          node.failed +
            " test step" +
            (node.failed === 1 ? "" : "s") +
            " failed",
        );
    } catch (value) {
      error = { value }; // Includes throw undefined.
    } finally {
      close(node, results);
      try {
        finish?.(false);
      } catch (value) {
        error ??= { value };
      }
    }
    return error;
  }

  async function hook(key) {
    for (const fn of hooks[key]) await invoke(fn);
  }
  async function attempt(item, url) {
    const result = { origin: url, errors: [], passed: 0, skipped: 0 };
    const root = scope(item, result);
    const finish = timerScope(item);
    const limit = item.timeout;
    const timeout = () => Error("Timed out after " + limit + "ms");
    let timer,
      expired = false;
    try {
      if (hooks.beforeEach.length) await hook("beforeEach");
      const start = limit && now();
      // The alarm must exist before a nested step snapshots its timers.
      const alarm =
        limit &&
        new Promise((_, reject) => {
          timer = schedule(() => {
            expired = true;
            reject(timeout());
          }, limit);
        });
      const work = invoke(async () => {
        const error = await body(root, result);
        if (error) throw error.value;
      });
      if (!limit) await work;
      else {
        await Promise.race([work, alarm]);
        if (now() - start >= limit) throw timeout();
      }
    } catch (value) {
      result.error = { value };
    } finally {
      if (timer !== undefined) cancel(timer);
      if (!root.closed) close(root, result);
      if (hooks.afterEach.length) {
        try {
          await hook("afterEach");
        } catch (value) {
          result.error ??= { value };
        }
      }
      try {
        finish?.(expired);
      } catch (value) {
        result.error ??= { value };
      }
    }
    return result;
  }

  async function run(report) {
    const url = origin();
    const matches = (item) => !filter || item.name.includes(filter);
    const only = tests.some((item) => item.only && matches(item));
    function fail(name, error) {
      report.failed++;
      diagnostic(name, error);
    }
    try {
      if (hooks.beforeAll.length) await hook("beforeAll");
    } catch (error) {
      fail("Deno.test.beforeAll", error);
      report.skipped += tests.length;
      tests = [];
    }
    for (const item of tests) {
      if (item.ignore || (only && !item.only) || !matches(item)) {
        report.skipped++;
        continue;
      }
      let result;
      for (let round = 0; round <= (item.repeats ?? 0); round++) {
        result = await attempt(item, url);
        for (let i = 0; result.error && i < (item.retry ?? 0); i++) {
          report.logs.push(item.name + ": retry " + (i + 1));
          result = await attempt(item, url);
        }
        report.passed += result.passed;
        report.skipped += result.skipped;
        for (const [name, error] of result.errors) fail(name, error);
        if (result.error) break;
      }
      if (result.error) fail(item.name, result.error.value);
      else report.passed++;
    }
    try {
      if (hooks.afterAll.length) await hook("afterAll");
    } catch (error) {
      fail("Deno.test.afterAll", error);
    }
    // Deno reports focused tests normally but sets a failing exit status.
    if (only)
      fail("Deno.test.only", Error("Test suite contains focused tests"));
  }
  const Deno = new Proxy(
    {
      test,
      noColor: true,
      exit(code = 0) {
        throw Error("Test case attempted to exit with exit code: " + code);
      },
    },
    {
      get(target, key) {
        // @std/internal/format explicitly handles hosts without an inspector.
        if (typeof key === "symbol" || key in target || key === "inspect")
          return target[key];
        throw unsupported("Deno." + key);
      },
    },
  );
  return {
    Deno,
    reset,
    run,
    get size() {
      return tests.length;
    },
  };
}
