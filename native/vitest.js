// Each native file executes tests serially. Only the Vitest adapter supplies
// a context; the other adapters keep their own callback arity rules.
function createVitest(api, each, checkCallback, tools, settings, promiseMatcher, readSnapshot) {
  let active;

  // The promise wrapper tracks its own result, including unawaited
  // mismatches. Keep the comparison synchronous to avoid tracking it twice.
  const promiseSnapshot = promiseMatcher("toMatchFileSnapshot", checkSnapshot);
  function checkSnapshot(match, file, ...extra) {
    if (match.neg || typeof match.x !== "string" || typeof file !== "string" || extra.length)
      throw TypeError("toMatchFileSnapshot requires text and a file path");
    let expected = readSnapshot(file);
    if (!match.x.includes("\r\n")) expected = expected.replace(/\r\n/g, "\n");
    if (match.x !== expected) throw Error("File snapshot mismatch: " + file);
  }

  function guard(target, label) {
    return new Proxy(target, {
      get(object, key, receiver) {
        if (label === "expect()" && key === "toHaveProperty" && "x" in object)
          return (path, ...args) => object.toHaveProperty(
            typeof path === "string" && object.x != null && Object.hasOwn(object.x, path)
              ? [path] : path, ...args,
          );
        if (label === "expect()" && key === "toMatchFileSnapshot") {
          if (!("x" in object)) return promiseSnapshot.bind(object);
          return (...args) => object.track(Promise.resolve().then(() => checkSnapshot(object, ...args)));
        }
        if (
          typeof key === "string" &&
          !(key in object) &&
          key !== "then" &&
          key !== "toJSON" &&
          key !== "__esModule"
        )
          throw Error(label + "." + key + " is unsupported");
        const value = Reflect.get(object, key, receiver);
        if (
          label === "expect()" &&
          (key === "not" || key === "resolves" || key === "rejects")
        )
          return guard(value, label);
        return value;
      },
    });
  }
  function running(owner = active) {
    if (!owner || active !== owner)
      throw Error("Vitest context requires its own running test");
    return owner;
  }
  function callback(fn, args = 1) {
    if (typeof fn !== "function" || fn.length > args)
      throw TypeError(
        "Invalid Vitest callback, expected at most " + args + " arguments",
      );
    checkCallback(fn, args);
  }
  function register(key, owner, fn, options) {
    const test = running(owner);
    if (test.finishing || options !== undefined)
      throw Error(key + " requires a running test and no timeout");
    callback(fn);
    (test[key] ??= []).push(fn);
  }
  function makeExpect(owner) {
    function plan() {
      const test = running(owner);
      if (test.done) throw Error("Assertion plans must be set before teardown");
      return owner ? test.local : test.global;
    }
    function expect(value) {
      if (owner) running(owner);
      if (active) (owner ? active.local : active.global).count++;
      return guard(api.expect(value), "expect()");
    }
    Object.assign(expect, api.expect);
    expect.not = guard(api.expect.not, "expect.not");
    expect.assertions = (n) => {
      if (!Number.isSafeInteger(n) || n < 0)
        throw TypeError("expect.assertions requires a non-negative integer");
      plan().required = n;
    };
    expect.hasAssertions = (...args) => {
      if (args.length)
        throw TypeError("expect.hasAssertions takes no arguments");
      plan().some = true;
    };
    return guard(expect, "expect");
  }
  function context() {
    const test = running();
    return (test.context ??= guard(
      {
        get expect() {
          return (test.expect ??= makeExpect(test));
        },
        task: guard(
          { name: test.name, type: "test", result: test.result },
          "task",
        ),
        onTestFinished: (fn, options) =>
          register("onTestFinished", test, fn, options),
        onTestFailed: (fn, options) =>
          register("onTestFailed", test, fn, options),
      },
      "Vitest context",
    ));
  }
  // Keep the focus tree separate from the shared runner. Each level can
  // narrow selection again, even inside a focused describe block.
  const focus = { parent: null };
  let branch = focus;
  const membership = new WeakMap();
  function mark(only) {
    if (only)
      for (let group = branch; group; group = group.parent) group.focused = true;
    return { only, parent: branch };
  }
  const timeouts = new WeakMap();
  function timeoutOption(options) {
    if (options === undefined) return;
    if (options && typeof options === "object" && !Array.isArray(options) &&
        Object.keys(options).length === 1 && Object.hasOwn(options, "timeout"))
      options = options.timeout;
    if (!Number.isSafeInteger(options) || options < 0)
      throw TypeError("Expected a non-negative Vitest timeout");
    return options;
  }
  function test(name, fn, options, only = false) {
    if (typeof options === "function" && typeof fn !== "function")
      [fn, options] = [options, fn];
    callback(fn);
    const invoke = () => fn(context());
    timeouts.set(invoke, timeoutOption(options) ?? branch.timeout);
    membership.set(invoke, mark(only));
    api.test(name, invoke);
  }
  function group(name, fn, options, only, skip) {
    if (typeof options === "function" && typeof fn !== "function")
      [fn, options] = [options, fn];
    const timeout = timeoutOption(options) ?? branch.timeout;
    checkCallback(fn, 0);
    const register = skip ? api.describe.skip : api.describe;
    return register(name, () => {
      const parent = branch;
      branch = mark(only);
      branch.name = name;
      branch.timeout = timeout;
      try {
        return fn();
      } finally {
        branch = parent;
      }
    });
  }
  function selected(item) {
    if (!item) return false;
    for (; item.parent; item = item.parent)
      if (item.parent.focused && !item.only && !item.focused) return false;
    return true;
  }
  function narrow(suite, failures) {
    const previous = suite.runnable;
    suite.runnable = 0;
    suite.items = suite.items.filter((item) => {
      if (item.items) {
        narrow(item, failures);
        suite.runnable += item.runnable;
        return true;
      }
      const leaf = membership.get(item.fn);
      if (!selected(leaf)) return false;
      if (failures) {
        const reason = ": Unexpected .only modifier (test.allowOnly is false)";
        for (let group = leaf.parent; group; group = group.parent) {
          if (!group.only) continue;
          if (!group.reported) failures.push(group.name + reason);
          group.reported = true;
          return false;
        }
        failures.push(item.name + reason);
      }
      suite.runnable++;
      return true;
    });
    suite.skipped += previous - suite.runnable;
  }
  function hook(register, suite = false) {
    return (fn, options) => {
      callback(fn, suite ? 0 : 1);
      const invoke = suite ? () => fn() : () => fn(context());
      timeouts.set(invoke, timeoutOption(options));
      register(invoke);
    };
  }
  function conditional(register, skip) {
    register.skip = skip;
    register.skipIf = (condition) => (condition ? skip : register);
    register.runIf = (condition) => (condition ? register : skip);
    register.each = each(register);
    return guard(register, "Vitest registration");
  }
  test.todo = api.test.todo;
  test.for = each(test, true);
  test.only = (name, fn, options) => test(name, fn, options, true);
  test.only.each = each(test.only);
  test.only.for = each(test.only, true);
  const it = conditional(test, api.test.skip);
  const describe = conditional(
    (name, fn, options) => group(name, fn, options, false, false),
    (name, fn, options) => group(name, fn, options, false, true),
  );
  describe.only = (name, fn, options) => group(name, fn, options, true, false);
  describe.only.each = each(describe.only);
  describe.skip.each = each(describe.skip);
  const exports = Object.defineProperties(
    { ...tools },
    Object.getOwnPropertyDescriptors(api),
  );
  function assert(value, message) {
    if (!value) throw Error(message || "Assertion failed");
  }
  assert.ok = assert;
  assert.fail = (message) => { throw Error(message || "Explicit failure"); };
  Object.assign(exports, {
    assert: guard(assert, "assert"),
    beforeAll: hook(api.beforeAll, true),
    afterAll: hook(api.afterAll, true),
    test: it,
    it,
    describe,
    suite: describe,
    beforeEach: hook(api.beforeEach),
    afterEach: hook(api.afterEach),
    onTestFinished: (fn, options) =>
      register("onTestFinished", active, fn, options),
    onTestFailed: (fn, options) =>
      register("onTestFailed", active, fn, options),
    expect: makeExpect(),
    inject(key) {
      const values = settings?.provide;
      return values && Object.hasOwn(values, key) ? values[key] : undefined;
    },
  });

  async function finish(test, invoke, fail) {
    for (const key of ["onTestFinished", "onTestFailed"]) {
      if (
        !test[key] ||
        (key === "onTestFailed" && test.result.state !== "fail")
      )
        continue;
      for (const fn of test[key].reverse()) {
        try {
          await invoke(() => fn(context()));
        } catch (error) {
          fail(key, error);
        }
      }
    }
    active = undefined;
  }
  return {
    api: guard(exports, "vitest"),
    timeout: (fn) => timeouts.get(fn),
    select(suite, report) {
      if (!focus.focused) return;
      const forbidden = settings?.allowOnly === false;
      narrow(suite, forbidden ? report.errors : null);
      if (forbidden) {
        if (!report.errors.length) report.errors.push("Unexpected .only modifier (test.allowOnly is false)");
        report.failed += suite.runnable || 1;
        report.skipped = suite.skipped;
        return false;
      }
    },
    begin(name) {
      active = {
        name,
        result: { state: "run" },
        local: { count: 0 },
        global: { count: 0 },
      };
    },
    failed(error) {
      if (!active) return;
      active.result.state = "fail";
      (active.result.errors ??= []).push(error);
    },
    complete() {
      active.done = true;
      if (active.result.state === "fail") return;
      for (const { count, required, some } of [active.global, active.local]) {
        if (required !== undefined && required !== count)
          throw Error("Expected " + required + " assertions, got " + count);
        if (some && !count) throw Error("Expected at least one assertion");
      }
      if (settings?.requireAssertions && !active.global.count && !active.local.count)
        throw Error("Expected at least one assertion (test.expect.requireAssertions)");
      active.result.state = "pass";
    },
    end(invoke, fail) {
      active.finishing = true;
      if (active.onTestFinished || active.onTestFailed)
        return finish(active, invoke, fail);
      active = undefined;
    },
  };
}
