// Jest-specific registration and lifetime. Keep the common scheduler, suite
// tree, promise tracking, diagnostics and the file isolation policy intact.
function createJest(api, host) {
  const { validateCallback, hostTime, show, begin } = host;
  const settings = host.settings ?? {};
  // Keep the host scheduler independent of jest.useFakeTimers().
  const schedule = globalThis.setTimeout,
    cancel = globalThis.clearTimeout;
  let timeout = settings.testTimeout ?? 5000;
  let context;
  let focused = false;
  let hasFocus = false;
  const only = new WeakSet();
  const names = new WeakMap();
  const ancestors = [];
  function guard(target, label) {
    return new Proxy(target, {
      get(object, key, receiver) {
        if (
          typeof key === "string" &&
          !(key in object) &&
          !["toJSON", "then", "next", "__esModule"].includes(key)
        )
          throw Error(label + "." + key + " is unsupported");
        return Reflect.get(object, key, receiver);
      },
    });
  }
  function duration(ms) {
    if (!Number.isFinite(ms) || ms < 0)
      throw TypeError("Expected a non-negative timeout");
    return ms;
  }
  let bound;
  const assertions = host.createJestExpect(
    api.expect,
    {
      ...host,
      track: (job) => host.track(bound ? bound(job) : job),
    },
    guard,
  );
  const spies = host.createJestMocks(
    host.mocks,
    guard,
    (ms) => {
      timeout = duration(ms);
    },
    settings.fakeTimers,
    host.registry,
    host.warn,
  );

  // Keep the call outside the promise executor. A synchronous exception
  // after done() must still fail the test, as must a second completion.
  async function withDone(fn, args, receiver) {
    let calls = 0,
      finished = false,
      error,
      signal;
    const completion = new Promise((ok) => {
      signal = ok;
    });
    function done(reason) {
      if (++calls > 1) {
        error = Error("Jest done() called more than once");
        if (finished) throw error;
      } else error = reason;
      signal();
    }
    done.fail = (reason) => done(reason || Error("done.fail()"));
    const returned = fn.call(receiver, ...args, done);
    if (returned !== undefined) {
      if (typeof returned?.then === "function")
        Promise.resolve(returned).catch(() => {});
      throw Error("Jest callbacks cannot both take done and return a value");
    }
    await completion;
    finished = true;
    if (error) throw error instanceof Error ? error : Error(String(error));
  }

  function runnable(fn, args, ms, hook) {
    validateCallback(fn, args.length + 1);
    if (ms !== undefined) duration(ms);
    return () => {
      const limit = ms ?? timeout;
      // Leave the host limit a second behind, so Jest reports its own timeout.
      const start = begin(limit + 1000);
      const expired = () =>
        Error(
          "Jest " + (hook ? "hook" : "test") + " timed out in " + limit + "ms",
        );
      const check = () => {
        if (limit && hostTime() - start >= limit) throw expired();
      };
      // Bound the callback and each tracked assertion. A pending
      // unobserved assertion would otherwise stall the scheduler's drain.
      const wait = (job) => {
        if (!limit) return Promise.resolve(job);
        let id;
        const deadline = new Promise((_, reject) => {
          id = schedule(
            () => reject(expired()),
            Math.max(1, limit - (hostTime() - start)),
          );
        });
        return Promise.race([job, deadline]).finally(() => cancel(id));
      };
      const receiver = context ?? {};
      bound = wait;
      let asynchronous = false;
      try {
        const value =
          fn.length > args.length
            ? withDone(fn, args, receiver)
            : fn.call(receiver, ...args);
        if (typeof value?.then === "function") {
          asynchronous = true;
          return wait(value)
            .then(check)
            .finally(() => {
              bound = undefined;
            });
        }
        if (!hook && value !== undefined)
          throw Error("Jest tests must return a Promise or undefined");
        check();
      } finally {
        if (!asynchronous) bound = undefined;
      }
    };
  }
  function title(value) {
    if (typeof value === "function" && value.name) return value.name;
    if (!["string", "number"].includes(typeof value))
      throw TypeError("Expected a Jest test name");
    return String(value);
  }
  function rowsOf(rows, values) {
    if (!Array.isArray(rows) || !rows.length)
      throw TypeError("each requires a non-empty table");
    if (!Object.hasOwn(rows, "raw")) return rows;
    const keys = rows[0]
      .trim()
      .split("|")
      .map((k) => k.trim());
    if (!values.length || values.length % keys.length || keys.some((k) => !k))
      throw TypeError("Incomplete Jest each table");
    const result = [];
    for (let i = 0; i < values.length; i += keys.length)
      result.push(
        Object.fromEntries(keys.map((key, j) => [key, values[i + j]])),
      );
    return result;
  }
  // The rendered name is also the key for external snapshots. Keep
  // nested values shallow and substitute object keys literally, even if
  // they contain punctuation that would have meaning in a regexp.
  function pretty(v, nested = false) {
    if (typeof v === "function")
      return "[Function " + (v.name || "anonymous") + "]";
    if (typeof v === "string") return JSON.stringify(v);
    if (typeof v === "bigint") return v + "n";
    if (Object.is(v, -0)) return "-0";
    if (v === null || typeof v !== "object") return String(v);
    if (v instanceof RegExp) return String(v);
    if (v instanceof Date)
      return Number.isNaN(+v) ? "Date { NaN }" : v.toISOString();
    if (Array.isArray(v))
      return nested
        ? "[Array]"
        : "[" + v.map((item) => pretty(item, true)).join(", ") + "]";
    if (nested) return "[Object]";
    return (
      "{" +
      Object.keys(v)
        .sort()
        .map((key) => JSON.stringify(key) + ": " + pretty(v[key], true))
        .join(", ") +
      "}"
    );
  }
  function variables(text, row, index) {
    const keys = Object.keys(row)
      .filter(Boolean)
      .sort((a, b) => b.length - a.length);
    let result = "";
    for (let i = 0; i < text.length; ) {
      const start = text.indexOf("$", i);
      if (start < 0) return result + text.slice(i);
      result += text.slice(i, start);
      i = start + 1;
      if (text[i] === "#") {
        result += index;
        i++;
        continue;
      }
      const key = keys.find((k) => text.startsWith(k, i));
      if (!key) {
        result += "$";
        continue;
      }
      i += key.length;
      let value = row[key];
      while (text[i] === ".") {
        const part = /^\.(\w+)/.exec(text.slice(i));
        if (!part) break;
        i += part[0].length;
        if (value != null && Object.hasOwn(value, part[1]))
          value = value[part[1]];
      }
      result +=
        value !== null && ["object", "function"].includes(typeof value)
          ? pretty(value)
          : String(value);
    }
    return result;
  }
  function format(template, row, args, index) {
    let pos = 0;
    const text = title(template);
    if (
      row !== null &&
      typeof row === "object" &&
      !Array.isArray(row) &&
      !/%[sifdjopO]/.test(text)
    )
      return variables(text, row, index).replaceAll("%%", "%");
    return text.replace(/%[%#$sifdjopO]/g, (token) => {
      if (token === "%#") return String(index);
      if (token === "%$") return String(index + 1);
      if (token === "%%") return "%";
      if (pos >= args.length) return token;
      const value = args[pos++];
      switch (token) {
        case "%p":
          return pretty(value);
        case "%j":
          try {
            return String(
              JSON.stringify(value, (_, v) =>
                typeof v === "bigint" ? v + "n" : v,
              ),
            );
          } catch (error) {
            if (
              error instanceof TypeError &&
              /cyclic|circular/i.test(error.message)
            )
              return "[Circular]";
            throw error;
          }
        case "%s":
          return String(value);
        case "%i":
          return String(parseInt(value, 10));
        case "%f":
          return String(parseFloat(value));
        case "%d":
          return String(Number(value));
        default:
          return show(value);
      }
    });
  }
  function registration(suite, mode, failing = false) {
    function add(name, fn, ms, args) {
      name = title(name);
      const skip = mode === "skip",
        focus = focused || mode === "only";
      if (suite) {
        validateCallback(fn, args.length);
        const register = skip ? api.describe.skip : api.describe;
        return register(name, () => {
          const prior = focused;
          focused = focus;
          ancestors.push(name);
          try {
            if (fn(...args) !== undefined)
              throw Error("Jest describe must return undefined");
          } finally {
            ancestors.pop();
            focused = prior;
          }
        });
      }
      if (skip) return api.test.skip(name);
      const body = runnable(fn, args, ms, false);
      const invoke = failing ? () => assertions.failing(body) : body;
      if (focus) {
        hasFocus = true;
        only.add(invoke);
      }
      names.set(invoke, [...ancestors, name].join(" "));
      api.test(name, invoke);
    }
    const register = (name, fn, ms) => add(name, fn, ms, []);
    register.each =
      (rows, ...values) =>
      (template, fn, ms) => {
        const table = rowsOf(rows, values);
        const tuples = table.every(Array.isArray);
        table.forEach((row, i) => {
          const args = tuples ? row : [row];
          add(format(template, row, args, i), fn, ms, args);
        });
      };
    if (!suite && !failing) register.failing = registration(false, mode, true);
    if (!mode && !failing) {
      register.skip = registration(suite, "skip");
      register.only = registration(suite, "only");
      if (!suite)
        register.todo = (name, ...args) => {
          if (args.length) throw TypeError("Jest todo accepts only a name");
          api.test.todo(title(name));
        };
    }
    return guard(register, suite ? "describe" : "test");
  }
  const test = registration(false);
  const describe = registration(true);
  const exports = {
    jest: spies.jest,
    expect: assertions.expect,
    test,
    it: test,
    describe,
    fit: test.only,
    fdescribe: describe.only,
    xtest: test.skip,
    xit: test.skip,
    xdescribe: describe.skip,
  };
  for (const key of ["beforeAll", "beforeEach", "afterEach", "afterAll"])
    exports[key] = (fn, ms) => api[key](runnable(fn, [], ms, true));

  // Recount nested groups before running beforeAll. A focused test in one
  // group must not cause another group's setup to run, even on failure.
  function select(suite) {
    if (!hasFocus) return;
    suite.items = suite.items.filter((item) => {
      if (item.items) {
        select(item);
        return true;
      }
      return only.has(item.fn);
    });
    const previous = suite.runnable;
    suite.runnable = suite.items.reduce(
      (n, item) => n + (item.items ? item.runnable : 1),
      0,
    );
    suite.skipped += previous - suite.runnable;
  }
  return {
    api: guard(exports, "@jest/globals"),
    async start(globals, load, entry) {
      // setupFiles see the configured data and module-local jest, but the
      // test environment and hooks do not exist until the second phase.
      async function setup(files) {
        for (const path of files) {
          const setup = load(path);
          if (setup.pending) await setup.pending;
          const value = setup.exports();
          if (typeof value === "function") await value();
        }
      }
      globalThis.process.env.JEST_WORKER_ID = "1";
      const startTests = settings.dom ? entry() : entry;
      if (settings.automock) host.registry();
      for (const [key, value] of Object.entries(settings.globals ?? {}))
        Object.defineProperty(globalThis, key, {
          value,
          writable: true,
          configurable: true,
          enumerable: true,
        });
      for (const key of [...Object.keys(globals), ...Object.keys(exports)])
        globals[key] = undefined;
      if (settings.injectGlobals) globals.jest = spies.jest;
      if (settings.setupFiles) await setup(settings.setupFiles);
      if (settings.injectGlobals) {
        Object.assign(globals, exports);
        for (const [key, value] of Object.entries(exports))
          if (key !== "jest") globalThis[key] = value;
      }
      if (settings.fakeTimers?.enableGlobally) spies.jest.useFakeTimers();
      // addSnapshotSerializer prepends. Give the first configured plugin
      // priority and let later setup files override the configured list.
      for (let i = settings.snapshotSerializers?.length ?? 0; i > 0; i--) {
        const serializer = load(settings.snapshotSerializers[i - 1]);
        if (serializer.pending) await serializer.pending;
        const mod = serializer.exports();
        exports.expect.addSnapshotSerializer(mod?.default ?? mod);
      }
      if (settings.setupFilesAfterEnv) await setup(settings.setupFilesAfterEnv);
      startTests();
    },
    select,
    begin(name, fn) {
      context = {};
      assertions.begin(names.get(fn) ?? name.replaceAll(" > ", " "));
    },
    beforeEach() {
      if (settings.resetModules) spies.jest.resetModules();
      if (settings.clearMocks) spies.jest.clearAllMocks();
      if (settings.resetMocks) spies.jest.resetAllMocks();
      if (settings.restoreMocks) spies.jest.restoreAllMocks();
    },
    end() {
      context = undefined;
      assertions.end();
    },
    cleanup(report) {
      try {
        assertions.finish(report);
      } finally {
        spies.stopDriver();
        spies.restoreProperties();
        hasFocus = false;
      }
    },
  };
}
