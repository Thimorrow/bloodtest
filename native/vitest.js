// Each native file executes tests serially. Only the Vitest adapter supplies
// a context; the other adapters keep their own callback arity rules.
function createVitest(api, each, checkCallback, mocks, settings, promiseMatcher, readSnapshot, equal, host) {
  let active;
  const { Asymmetric } = host;

  // Snapshots of asymmetric matchers print the sample, not the predicate.
  const samples = new WeakMap();
  const statics = { ...api.expect, not: { ...api.expect.not } };
  for (const inverse of [false, true]) {
    const target = inverse ? statics.not : statics;
    for (const name of ["any", "anything", "arrayContaining", "closeTo", "objectContaining", "stringContaining", "stringMatching"]) {
      const create = target[name];
      if (create)
        target[name] = (arg, precision = 2) => {
          const matcher = create(arg, precision);
          samples.set(matcher, { name, arg, inverse, precision });
          return matcher;
        };
    }
  }

  const snapshotMethods = new Set([
    "toMatchSnapshot",
    "toMatchInlineSnapshot",
    "toThrowErrorMatchingSnapshot",
    "toThrowErrorMatchingInlineSnapshot",
  ]);
  // Newest first. Like custom matchers they last as long as this realm.
  const serializers = [];
  let snapshotFile;
  function snapshots() {
    return (snapshotFile ??= host.createJestSnapshots(
      { ...host, equal }, samples, (error) => error, serializers, true,
    ));
  }
  function title() {
    return active && active.chain.at(-1).name + active.name;
  }
  function snapshot(name, match, args, promise) {
    if (match.neg) throw Error("Snapshot matchers cannot be used with not");
    const currentTestName = title();
    // The built-in check covers a smaller set of values and rejects property
    // matchers and hints. Registered serializers and DOM nodes need the full
    // printer.
    if (name.endsWith("InlineSnapshot") &&
        !((serializers.length || globalThis.__bloodtest_dom__) && args.length === 1 && typeof args[0] === "string")) {
      // Inline and external snapshots of a test share one counter.
      if (active) snapshots().increment(currentTestName);
      return match[name](...args);
    }
    snapshots().match(name, match.x, args, promise, { currentTestName });
  }

  const custom = new Map();
  function matcherContext(isNot, promise) {
    return {
      currentTestName: title(),
      testPath: host.getPath(),
      assertionCalls: active ? active.local.count + active.global.count : 0,
      isNot,
      promise,
      equals: (a, b, _, strict) => equal(a, b, strict ? "strict" : "vitest"),
      utils: host.matcherUtils,
      expand: false,
    };
  }
  function passed(name, result) {
    if (result === null || typeof result !== "object" || !("pass" in result))
      throw TypeError(name + " must return a matcher result with pass");
    return Boolean(result.pass);
  }
  function checkCustom(name, match, args, promise) {
    function judge(result) {
      if (passed(name, result) !== match.neg) return;
      const { message } = result;
      throw Error((typeof message === "function" ? message() : message) ?? "Matcher failed: " + name);
    }
    const result = custom.get(name).call(matcherContext(match.neg, promise), match.x, ...args);
    return typeof result?.then === "function" ? Promise.resolve(result).then(judge) : judge(result);
  }
  statics.extend = (matchers) => {
    for (const [name, fn] of Object.entries(matchers)) {
      // import * from a CommonJS file adds its exports object as default.
      if (typeof fn !== "function") continue;
      if (["not", "resolves", "rejects", "__proto__", "then"].includes(name))
        throw TypeError("Invalid matcher: " + name);
      custom.set(name, fn);
      const asymmetric = (neg) => (...args) =>
        new Asymmetric(name, (value) => {
          const result = fn.call(matcherContext(neg, ""), value, ...args);
          if (typeof result?.then === "function") {
            Promise.resolve(result).catch(() => {});
            throw TypeError("Asymmetric matchers must be synchronous");
          }
          return passed(name, result);
        }, neg);
      // Later contexts copy the statics. Update the live functions as well.
      for (const target of [statics, exports.expect, active?.expect])
        if (target) target[name] = asymmetric(false);
      statics.not[name] = asymmetric(true);
    }
  };
  statics.addSnapshotSerializer = (plugin) => {
    serializers.unshift(host.checkSerializer(plugin));
  };

  // The promise wrapper tracks its own result, including unawaited
  // mismatches. Keep the comparison synchronous to avoid tracking it twice.
  const promiseSnapshot = promiseMatcher("toMatchFileSnapshot", checkSnapshot);
  function checkSnapshot(match, file, ...extra) {
    if (match.neg || typeof match.x !== "string" || typeof file !== "string" || extra.length)
      throw TypeError("toMatchFileSnapshot requires text and a file path");
    if (active) snapshots().increment(title());
    let expected = readSnapshot(file);
    if (!match.x.includes("\r\n")) expected = expected.replace(/\r\n/g, "\n");
    if (match.x !== expected) throw Error("File snapshot mismatch: " + file);
  }

  const promiseEqual = promiseMatcher("toEqual", checkEqual);
  function checkEqual(match, expected) {
    match.check(equal(match.x, expected, "vitest"), "toEqual", expected);
  }

  function guard(target, label) {
    return new Proxy(target, {
      get(object, key, receiver) {
        if (label === "expect()" && (custom.has(key) || snapshotMethods.has(key))) {
          const check = custom.has(key) ? checkCustom : snapshot;
          if ("x" in object)
            return (...args) => {
              const pending = check(key, object, args, "");
              if (pending) return object.track(pending);
            };
          // Built-in names adapt the settled value for toThrow. A custom
          // matcher always receives it unchanged.
          const promise = object.rejectsExpected ? "rejects" : "resolves";
          return promiseMatcher(
            check === snapshot ? key : "custom",
            (match, ...args) => check(key, match, args, promise),
          ).bind(object);
        }
        if (label === "expect()" && key === "instanceOf")
          return object.toBeInstanceOf.bind(object);
        if (label === "expect()" && key === "toHaveProperty" && "x" in object)
          return (path, ...args) => object.toHaveProperty(
            typeof path === "string" && object.x != null && Object.hasOwn(object.x, path)
              ? [path] : path, ...args,
          );
        if (label === "expect()" && key === "toEqual")
          return "x" in object
            ? (expected) => checkEqual(object, expected)
            : promiseEqual.bind(object);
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
    Object.assign(expect, statics);
    expect.not = guard(statics.not, "expect.not");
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
  // Use collection boundaries so titles containing " > " stay intact.
  function ancestry(chain) {
    let suite;
    for (let i = 1; i < chain.length; i++) {
      const name = chain[i].name.slice(chain[i - 1].name.length, -3);
      suite = guard({ name, type: "suite", suite }, "task.suite");
    }
    return suite;
  }
  function context() {
    const test = running();
    return (test.context ??= guard(
      {
        get expect() {
          return (test.expect ??= makeExpect(test));
        },
        skip(condition, note) {
          running(test);
          if (test.finishing) throw Error("Cannot skip a finishing test");
          if (condition === false) return;
          test.result.pending = true;
          test.result.note = typeof condition === "string" ? condition : note;
          throw (test.skipSignal ??= Error("test is skipped; abort execution"));
        },
        task: guard(
          {
            name: test.name, type: "test", result: test.result,
            get suite() { return (test.suite ??= ancestry(test.chain)); },
          },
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
  let focus = { parent: null };
  let branch = focus;
  let membership = new WeakMap();
  function mark(only) {
    if (only)
      for (let group = branch; group; group = group.parent) group.focused = true;
    return { only, parent: branch };
  }
  let timeouts = new WeakMap();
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
    // Capture the file override before a later resetConfig.
    timeouts.set(invoke, timeoutOption(options) ?? branch.timeout ?? mocks.testTimeout);
    membership.set(invoke, mark(only));
    api.test(name, invoke);
  }
  function group(name, fn, options, only, skip) {
    if (typeof options === "function" && typeof fn !== "function")
      [fn, options] = [options, fn];
    const timeout = timeoutOption(options) ?? branch.timeout;
    checkCallback(fn, 0);
    const register = skip ? api.describe.skip : api.describe;
    const child = mark(only);
    child.name = name;
    child.timeout = timeout;
    if (Object.prototype.toString.call(fn) === "[object AsyncFunction]") {
      return register(name, async () => {
        const parent = branch;
        branch = child;
        try {
          await fn();
        } finally {
          branch = parent;
        }
      });
    }
    return register(name, () => {
      const parent = branch;
      branch = child;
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
    { ...mocks.modules.vitest },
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
    begin(name, chain) {
      active = {
        chain,
        name,
        result: { state: "run" },
        local: { count: 0 },
        global: { count: 0 },
      };
    },
    retry(name) {
      snapshotFile?.restart(name);
    },
    failed(error) {
      if (!active) return;
      active.result.state = "fail";
      (active.result.errors ??= []).push(error);
    },
    isSkip(error) {
      return !!active?.skipSignal && active.skipSignal === error;
    },
    complete() {
      if (active.skipSignal) throw active.skipSignal;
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
    // A file without snapshot assertions pays nothing for this check.
    cleanup(report) {
      try {
        if (snapshotFile && !report.skipped && !report.failed)
          snapshotFile.verify();
      } finally {
        snapshotFile = undefined;
      }
    },
    // Shared-realm files keep custom matchers and serializers, while resetting
    // file-scoped focus, timeouts and assertion state on the same API object.
    reset() {
      active = undefined;
      snapshotFile = undefined;
      focus = { parent: null };
      branch = focus;
      membership = new WeakMap();
      timeouts = new WeakMap();
    },
    end(invoke, fail) {
      active.finishing = true;
      if (active.onTestFinished || active.onTestFailed)
        return finish(active, invoke, fail);
      active = undefined;
    },
  };
}
