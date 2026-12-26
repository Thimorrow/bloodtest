// Jest-specific registration and lifetime. Keep the common scheduler, suite
// tree, promise tracking, diagnostics and the file isolation policy intact.
function createJest(api, host) {
  const { validateCallback, hostTime, show } = host;
  let timeout = 5000;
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
          !["toJSON", "then", "__esModule"].includes(key)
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
  const assertions = host.createJestExpect(api.expect, host, guard);
  const spies = host.createJestMocks(host.mocks, guard, (ms) => {
    timeout = duration(ms);
  });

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
      const start = hostTime(),
        limit = ms ?? timeout;
      const check = () => {
        if (limit && hostTime() - start >= limit)
          throw Error(
            "Jest " +
              (hook ? "hook" : "test") +
              " timed out in " +
              limit +
              "ms",
          );
      };
      const receiver = context ?? {};
      const value =
        fn.length > args.length
          ? withDone(fn, args, receiver)
          : fn.call(receiver, ...args);
      if (typeof value?.then === "function")
        return Promise.resolve(value).then(check);
      if (!hook && value !== undefined)
        throw Error("Jest tests must return a Promise or undefined");
      check();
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
  function format(template, row, args, index) {
    let pos = 0;
    return title(template).replace(
      /%[%#$sifdjopO]|\$(#|[a-zA-Z_]\w*(?:\.\w+)*)/g,
      (token, path) => {
        if (path === "#" || token === "%#") return String(index);
        if (token === "%$") return String(index + 1);
        if (token === "%%") return "%";
        if (path) {
          let v = row;
          for (const key of path.split(".")) {
            if (v == null || !Object.hasOwn(v, key)) return token;
            v = v[key];
          }
          return typeof v === "object" ? show(v) : String(v);
        }
        if (pos >= args.length) return token;
        const value = args[pos++];
        switch (token) {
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
      },
    );
  }
  function registration(suite, mode) {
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
      const invoke = runnable(fn, args, ms, false);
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
    if (!mode) {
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
    select,
    begin(name, fn) {
      context = {};
      assertions.begin(names.get(fn) ?? name.replaceAll(" > ", " "));
    },
    end() {
      context = undefined;
      assertions.end();
    },
    cleanup(report) {
      try {
        assertions.finish(report);
      } finally {
        spies.restoreProperties();
        hasFocus = false;
      }
    },
  };
}
