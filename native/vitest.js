// Each native file executes tests serially. Only the Vitest adapter supplies
// a context; the other adapters keep their own callback arity rules.
function createVitest(api, each, checkCallback, tools) {
  let active;

  function guard(target, label) {
    return new Proxy(target, {
      get(object, key, receiver) {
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
  function test(name, fn, options) {
    if (options !== undefined)
      throw TypeError("Vitest test options are unsupported");
    callback(fn);
    api.test(name, () => fn(context()));
  }
  function hook(register) {
    return (fn, options) => {
      if (options !== undefined)
        throw TypeError("Vitest hook options are unsupported");
      callback(fn);
      register(() => fn(context()));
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
  const it = conditional(test, api.test.skip);
  const describe = conditional(
    (...args) => api.describe(...args),
    api.describe.skip,
  );
  const exports = Object.defineProperties(
    { ...tools },
    Object.getOwnPropertyDescriptors(api),
  );
  Object.assign(exports, {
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
