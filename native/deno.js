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
  let tests, hooks, defaults, events;
  function reset() {
    events?.restore();
    events = denoFileEvents();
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
      titles: parent ? [...parent.titles, options.name] : [options.name],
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
          results.cases.push([[...node.titles, def.name], "skipped"]);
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
                child.titles,
              ]);
              results.cases.push([child.titles, "failed"]);
              return false;
            }
          }
        }
        child.entry = [child.titles, "failed"];
        results.cases.push(child.entry);
        node.pending.add(child);
        const error = await body(child, results);
        if (!node.pending.has(child)) return false; // Parent already reported it.
        child.reported = true;
        if (error) {
          node.failed++;
          results.errors.push([child.label, error.value, child.titles]);
          child.entry[1] = "failed";
        } else {
          results.passed++;
          child.entry[1] = "passed";
        }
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
        child.titles,
      ]);
      if (child.entry) child.entry[1] = "failed";
      else results.cases.push([child.titles, "failed"]);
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
    const result = { origin: url, errors: [], passed: 0, skipped: 0, cases: [] };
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

  async function run(report, recordCase) {
    const url = origin();
    const matches = (item) => !filter || item.name.includes(filter);
    const only = tests.some((item) => item.only && matches(item));
    function fail(name, error, titles) {
      report.failed++;
      diagnostic(name, error, titles);
    }
    try {
      if (hooks.beforeAll.length) await hook("beforeAll");
    } catch (error) {
      fail("Deno.test.beforeAll", error);
      report.skipped += tests.length;
      if (recordCase) {
        for (const item of tests) recordCase([item.name], "skipped");
      }
      tests = [];
    }
    for (const item of tests) {
      if (item.ignore || (only && !item.only) || !matches(item)) {
        report.skipped++;
        recordCase?.([item.name], "skipped");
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
        for (const [name, error, titles] of result.errors) fail(name, error, titles);
        if (recordCase) {
          for (const [titles, status] of result.cases) recordCase(titles, status);
        }
        if (result.error) break;
      }
      if (result.error) {
        fail(item.name, result.error.value, [item.name]);
        recordCase?.([item.name], "failed");
      } else {
        report.passed++;
        recordCase?.([item.name], "passed");
      }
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
  // Expose the VM's locale only to files using the Deno host. As in Deno,
  // user code can temporarily redefine navigator.language and restore it.
  if (!("navigator" in globalThis)) {
    let locale;
    const navigator = Object.create({
      get language() {
        return (locale ??= new Intl.NumberFormat().resolvedOptions().locale);
      },
      get languages() {
        return [this.language];
      },
    });
    Object.defineProperty(globalThis, "navigator", {
      value: navigator,
      configurable: true,
    });
  }
  const Deno = new Proxy(
    {
      test,
      inspect: denoInspect,
      noColor: true,
      exit(code = 0) {
        throw Error("Test case attempted to exit with exit code: " + code);
      },
    },
    {
      get(target, key) {
        if (typeof key === "symbol" || key in target) return target[key];
        throw unsupported("Deno." + key);
      },
    },
  );
  return {
    Deno,
    reset,
    run,
    load() {
      events?.dispatch("load");
    },
    unload() {
      try {
        try {
          events?.dispatch("beforeunload");
        } finally {
          events?.dispatch("unload");
        }
      } finally {
        events?.restore();
        events = undefined;
      }
    },
    get size() {
      return tests.length;
    },
  };
}

// @std/assert supplies its own comparison and diff. This is the inspection
// subset used for human-readable labels and plain, non-ANSI diff output.
function denoInspect(input, options = {}) {
  const {
    depth = 4,
    breakLength = 80,
    compact = true,
    sorted = false,
    trailingComma = false,
    iterableLimit = 100,
    strAbbreviateSize = 10000,
    customInspect = true,
    getters = false,
  } = options;
  if (options.colors || options.showProxy || options.showHidden)
    throw Error("Colored, proxy and hidden-property inspection is unsupported");
  const ancestors = new Map();
  let reference = 0;
  function quote(text) {
    const choices = options.quotes ?? ['"', "'", "`"];
    const mark =
      choices.find(
        (c) => !text.includes(c) && !(c === "`" && text.includes("${")),
      ) ?? choices[0];
    const short = text.slice(0, strAbbreviateSize);
    const escaped = short.replace(/[\x00-\x1f\x7f-\x9f\\"'`]/g, (c) => {
      if (c === mark || c === "\\") return "\\" + c;
      if (c === '"' || c === "'" || c === "`") return c;
      const literal = JSON.stringify(c).slice(1, -1);
      return literal.length === 2
        ? literal
        : "\\x" + c.charCodeAt(0).toString(16).padStart(2, "0");
    });
    const extra = text.length - short.length;
    return (
      mark +
      escaped +
      mark +
      (extra
        ? "... " + extra + " more character" + (extra === 1 ? "" : "s")
        : "")
    );
  }
  function visit(x, level) {
    if (typeof x === "string") return quote(x);
    if (typeof x === "bigint") return x + "n";
    if (Object.is(x, -0)) return "-0";
    if (typeof x === "function")
      return "[Function" + (x.name ? ": " + x.name : " (anonymous)") + "]";
    if (!x || typeof x !== "object") return String(x);
    if (ancestors.has(x)) {
      const ref = ancestors.get(x) || ++reference;
      ancestors.set(x, ref);
      return "[Circular *" + ref + "]";
    }
    const proto = Object.getPrototypeOf(x);
    const type = proto?.constructor?.name || "Object";
    if (level > depth) return "[" + type + "]";
    ancestors.set(x, 0);
    const child = (value) => visit(value, level + 1);
    let value;
    try {
      const custom = customInspect && x[Symbol.for("Deno.customInspect")];
      if (typeof custom === "function") {
        const rendered = custom.call(x, child, options);
        value = typeof rendered === "string" ? rendered : child(rendered);
      } else if (x instanceof Date)
        value = Number.isNaN(+x) ? "Invalid Date" : x.toISOString();
      else if (x instanceof RegExp || x instanceof Error) value = String(x);
      else {
        const array = Array.isArray(x);
        const typed = ArrayBuffer.isView(x) && !(x instanceof DataView);
        const sequence = array || typed;
        const map = x instanceof Map;
        const entries = [];
        let prefix = "";
        if (sequence || map || x instanceof Set) {
          const size = sequence ? x.length : x.size;
          if (!array) prefix = type + "(" + size + ") ";
          let i = 0;
          while (sequence && i < Math.min(size, iterableLimit)) {
            if (array && !Object.hasOwn(x, i)) {
              let start = i++;
              while (i < Math.min(size, iterableLimit) && !Object.hasOwn(x, i))
                i++;
              entries.push(
                "<" +
                  (i - start) +
                  " empty item" +
                  (i - start === 1 ? "" : "s") +
                  ">",
              );
            } else entries.push(child(x[i++]));
          }
          if (!sequence)
            for (const item of x) {
              if (i >= iterableLimit) break;
              entries.push(
                map ? child(item[0]) + " => " + child(item[1]) : child(item),
              );
              i++;
            }
          if (i < size)
            entries.push(
              "... " + (size - i) + " more item" + (size - i === 1 ? "" : "s"),
            );
        } else {
          prefix =
            proto === null
              ? "[Object: null prototype] "
              : type === "Object"
                ? ""
                : type + " ";
          for (const key of Reflect.ownKeys(x)) {
            const prop = Object.getOwnPropertyDescriptor(x, key);
            if (!prop?.enumerable) continue;
            const label =
              typeof key === "symbol"
                ? "[" + String(key) + "]"
                : /^[A-Za-z_$][\w$]*$/.test(key)
                  ? key
                  : quote(key);
            const rendered =
              "value" in prop
                ? child(prop.value)
                : !prop.get
                  ? "[Setter]"
                  : getters
                    ? child(x[key])
                    : prop.set
                      ? "[Getter/Setter]"
                      : "[Getter]";
            entries.push(label + ": " + rendered);
          }
        }
        if (sorted && !sequence) entries.sort();
        const open = prefix + (sequence ? "[" : "{"),
          end = sequence ? "]" : "}";
        const line = open + " " + entries.join(", ") + " " + end;
        if (!entries.length) value = open + end;
        else if (
          compact &&
          !line.includes("\n") &&
          line.length + level * 2 <= breakLength
        )
          value = line;
        else {
          const indent = "  ".repeat(level);
          const sep = "\n" + indent + "  ";
          value =
            open +
            sep +
            entries.join("," + sep) +
            (trailingComma ? "," : "") +
            "\n" +
            indent +
            end;
        }
      }
      const ref = ancestors.get(x);
      return ref ? "<ref *" + ref + "> " + value : value;
    } finally {
      ancestors.delete(x);
    }
  }
  return visit(input, 0);
}

// The Deno test worker dispatches these three events once per file. A callback
// registered on a shared or hot VM must not outlive the file that created it.
function denoFileEvents() {
  if ("addEventListener" in globalThis) return;
  const listeners = new Map();
  const saved = new Map();
  function install(key, props) {
    saved.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    Object.defineProperty(globalThis, key, { configurable: true, ...props });
  }
  function lookup(type) {
    const list = listeners.get(type);
    if (!list) throw Error("Unsupported Deno file event: " + type);
    return list;
  }
  function addEventListener(type, fn, options) {
    if (fn == null) return;
    if (options?.signal || options?.capture || options === true)
      throw Error("Unsupported Deno event listener options");
    if (typeof fn !== "function" && typeof fn.handleEvent !== "function")
      throw TypeError("Expected an event listener");
    const list = lookup(type);
    if (!list.has(fn)) list.set(fn, { once: !!options?.once });
  }
  function removeEventListener(type, fn) {
    lookup(type).delete(fn);
  }
  for (const type of ["load", "beforeunload", "unload"]) {
    const list = new Map();
    listeners.set(type, list);
    let listener = null;
    const dispatch = (ev) => listener.call(globalThis, ev);
    install("on" + type, {
      get: () => listener,
      set(fn) {
        listener = typeof fn === "function" ? fn : null;
        if (listener) addEventListener(type, dispatch);
        else list.delete(dispatch);
      },
    });
  }
  install("addEventListener", { value: addEventListener, writable: true });
  install("removeEventListener", {
    value: removeEventListener,
    writable: true,
  });
  return {
    dispatch(type) {
      const list = lookup(type);
      let stopped = false;
      const event = {
        type,
        target: globalThis,
        currentTarget: globalThis,
        cancelable: type === "beforeunload",
        defaultPrevented: false,
        preventDefault() {
          if (this.cancelable) this.defaultPrevented = true;
        },
        stopImmediatePropagation() {
          stopped = true;
        },
      };
      for (const [fn, entry] of [...list]) {
        if (list.get(fn) !== entry) continue;
        if (entry.once) list.delete(fn);
        if (typeof fn === "function") fn.call(globalThis, event);
        else fn.handleEvent(event);
        if (stopped) break;
      }
    },
    restore() {
      for (const [name, descriptor] of saved) {
        if (descriptor) Object.defineProperty(globalThis, name, descriptor);
        else delete globalThis[name];
      }
    },
  };
}
