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
    if (name.endsWith("InlineSnapshot") && !host.snapshotUse &&
        !((serializers.length || globalThis.__bloodtest_dom__) && args.length === 1 && typeof args[0] === "string")) {
      // Inline and external snapshots of a test share one counter.
      if (active) snapshots().increment(currentTestName);
      return match[name](...args);
    }
    snapshots().match(name, match.x, args, promise, { currentTestName });
  }

  const custom = new Map();
  const state = {};
  // Testers return undefined for values that they leave to the next one.
  const iterableEquality = (a, b) =>
    typeof a?.[Symbol.iterator] === "function" && typeof b?.[Symbol.iterator] === "function" &&
    typeof a === "object" && typeof b === "object" && !Array.isArray(a) && !Array.isArray(b)
      ? equal(a, b, "vitest") : undefined;
  const subsetEquality = (a, b) =>
    a && b && typeof a === "object" && typeof b === "object" && !Array.isArray(b) ? equal(a, b, "subset") : undefined;
  function matcherContext(isNot, promise, flags) {
    return {
      ...state,
      soft: !!flags?.soft,
      poll: !!flags?.poll,
      task: active && context().task,
      customTesters: host.equalityTesters(),
      currentTestName: title(),
      testPath: host.getPath(),
      assertionCalls: active ? active.local.count + active.global.count : 0,
      isNot,
      promise,
      equals: (a, b, testers, strict) =>
        host.equalWith(testers?.filter((t) => t !== iterableEquality && t !== subsetEquality), a, b, strict ? "strict" : "vitest"),
      utils: { ...host.matcherUtils, iterableEquality, subsetEquality },
      expand: false,
    };
  }
  function passed(name, result) {
    if (result === null || typeof result !== "object" || !("pass" in result))
      throw TypeError(name + " must return a matcher result with pass");
    return Boolean(result.pass);
  }
  function checkCustom(name, match, args, promise, flags) {
    function judge(result) {
      if (passed(name, result) !== match.neg) return;
      const { message, actual, expected } = result;
      const text = (typeof message === "function" ? message() : message) ?? "Matcher failed: " + name;
      const error = Error((match.message ? match.message + ": " : "") + text);
      if ("actual" in result || "expected" in result) Object.assign(error, { actual, expected });
      throw error;
    }
    const result = custom.get(name).call(matcherContext(match.neg, promise, flags), match.x, ...args);
    return typeof result?.then === "function" ? Promise.resolve(result).then(judge) : judge(result);
  }
  statics.extend = (matchers) => {
    for (const [name, fn] of Object.entries(matchers)) {
      // import * from a CommonJS file adds its exports object as default.
      if (typeof fn !== "function") continue;
      if (["not", "resolves", "rejects", "__proto__", "then"].includes(name))
        throw TypeError("Invalid matcher: " + name);
      custom.set(name, fn);
      direct.delete(name);
      bridge?.define(name);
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
  for (const inverse of [false, true])
    (inverse ? statics.not : statics).schemaMatching = (schema) => {
      const validate = schema?.["~standard"]?.validate;
      if (typeof validate !== "function")
        throw TypeError("SchemaMatching expected to receive a Standard Schema.");
      return new Asymmetric("schemaMatching", (value) => {
        const result = validate.call(schema["~standard"], value);
        if (result instanceof Promise)
          throw TypeError("Async schema validation is not supported in asymmetric matchers.");
        return !result.issues?.length;
      }, inverse);
    };
  statics.addSnapshotSerializer = (plugin) => {
    serializers.unshift(host.checkSerializer(plugin));
  };

  // The promise wrapper tracks its own result, including unawaited
  // mismatches. Keep the comparison synchronous to avoid tracking it twice.
  const promiseSnapshot = promiseMatcher("toMatchFileSnapshot", checkSnapshot, "toMatchFileSnapshot");
  function checkSnapshot(match, file, ...extra) {
    if (match.neg || typeof match.x !== "string" || typeof file !== "string" || extra.length)
      throw TypeError("toMatchFileSnapshot requires text and a file path");
    if (active) snapshots().increment(title());
    let expected = readSnapshot(file);
    if (!match.x.includes("\r\n")) expected = expected.replace(/\r\n/g, "\n");
    if (match.x !== expected) throw Error("File snapshot mismatch: " + file);
  }

  const promiseEqual = promiseMatcher("toEqual", checkEqual, "toEqual");
  function checkEqual(match, expected) {
    match.check(equal(match.x, expected, "vitest"), "toEqual", expected);
  }

  // These exist in Vitest but not here. Fail even behind an optional call.
  // Any other unknown name is undefined, so probing a value stays harmless.
  function guard(target, label, missing) {
    return new Proxy(target, {
      get(object, key, receiver) {
        if (missing.includes(key) && !(key in object))
          throw Error(label + "." + key + " is unsupported");
        return Reflect.get(object, key, receiver);
      },
    });
  }

  // Most assertions use a built-in matcher that needs no adaptation.
  const direct = new Map();
  function isDirect(key) {
    let known = direct.get(key);
    if (known === undefined) {
      known = isMatcher(key) && !custom.has(key) && !snapshotMethods.has(key) &&
        !["instanceOf", "toHaveProperty", "toEqual", "toMatchFileSnapshot"].includes(key);
      direct.set(key, known);
    }
    return known;
  }
  const isMatcher = (key) =>
    custom.has(key) || snapshotMethods.has(key) || key === "toMatchFileSnapshot" ||
    key === "instanceOf" || (key.startsWith("to") && key.length > 2 && key in host.Match.prototype);
  // The function behind a matcher name, for a value or a promise.
  function matcher(object, key, flags) {
    const value = "x" in object;
    if (custom.has(key) || snapshotMethods.has(key)) {
      const check = custom.has(key) ? checkCustom : snapshot;
      if (value)
        return (...args) => {
          const pending = check(key, object, args, "", flags);
          if (pending) return flags?.poll ? pending : object.track(pending);
        };
      // Built-in names adapt the settled value for toThrow. A custom
      // matcher always receives it unchanged.
      const promise = object.rejectsExpected ? "rejects" : "resolves";
      return promiseMatcher(
        check === snapshot ? key : "custom",
        (match, ...args) => check(key, match, args, promise, flags),
        key,
      ).bind(object);
    }
    if (key === "instanceOf") key = "toBeInstanceOf";
    if (key === "toHaveProperty" && value)
      return (path, ...args) => object.toHaveProperty(
        typeof path === "string" && object.x != null && Object.hasOwn(object.x, path)
          ? [path] : path, ...args,
      );
    if (key === "toEqual")
      return value ? (expected) => checkEqual(object, expected) : promiseEqual.bind(object);
    if (key === "toMatchFileSnapshot") {
      if (!value) return promiseSnapshot.bind(object);
      return (...args) => object.track(
        Promise.resolve().then(() => checkSnapshot(object, ...args)),
        "expect(actual).toMatchFileSnapshot(expected)",
      );
    }
    return object[key].bind(object);
  }

  let bridge;
  const chai = () => (bridge ??= host.createVitestChai(host.loadChai(), {
    matchers: [...host.matcherNames(), ...custom.keys(), ...snapshotMethods, "toMatchFileSnapshot"],
    call({ value, negated, message, promise }, name, args) {
      if (name.startsWith("toThrow") && !custom.has(name)) {
        if (promise === "rejects") {
          const reason = value;
          value = () => { throw reason; };
        } else if (promise === "resolves" && typeof value !== "function") value = () => {};
      }
      const match = new host.Match(value, negated, host.track, message);
      return matcher(match, name)(...args);
    },
  }));

  // Report a soft failure and carry on. The test still fails.
  function softly(run) {
    try {
      const result = run();
      return typeof result?.then === "function" ? result.then(() => {}, recordSoft) : result;
    } catch (error) {
      recordSoft(error);
    }
  }
  function recordSoft(error) {
    if (!active) throw Error("expect.soft() can only be used inside a test");
    host.diagnostic(title(), error);
  }
  function assertion(object, flags) {
    return new Proxy(object, {
      get(_, key) {
        if (typeof key !== "string") return Reflect.get(object, key);
        if (!flags && isDirect(key)) return object[key].bind(object);
        if (key === "not") return assertion(object.not, flags);
        if (key === "resolves" || key === "rejects") return assertion(object[key], flags);
        if (isMatcher(key)) {
          const check = matcher(object, key, flags);
          return flags?.soft ? (...args) => softly(() => check(...args)) : check;
        }
        // Chai leaves these undefined so that promises and printers work.
        if (["then", "catch", "inspect", "toJSON", "__esModule"].includes(key)) return;
        // Like Vitest, soft only covers its own matchers and settled promises.
        if ("x" in object) return chai().start(object)[key];
        const name = object.rejectsExpected ? "rejects" : "resolves";
        const run = (word, check) => {
          const work = () => promiseMatcher("chai", (match) => check(match.x), word).call(object);
          return flags?.soft ? softly(work) : work();
        };
        return chai().settle(object.match, name, run)[key];
      },
    });
  }

  let poller;
  function poll(expect, owner, fn, options) {
    if (typeof fn !== "function") throw TypeError("expect.poll() requires a function");
    if (!active || (owner && active !== owner)) throw Error("expect.poll() must be called inside a test");
    expect(null); // Counts once, however often it retries.
    poller ??= host.createVitestPoll({ host, mocks, assertion, isMatcher, snapshotMethods });
    return poller(fn, options);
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
    if (test.finishing) throw Error(key + " requires a running test");
    timeoutOption(options);
    callback(fn);
    (test[key] ??= []).push(fn);
  }
  function makeExpect(owner) {
    function plan() {
      const test = running(owner);
      if (test.done) throw Error("Assertion plans must be set before teardown");
      return owner ? test.local : test.global;
    }
    function create(value, message, flags) {
      if (owner) running(owner);
      if (active) (owner ? active.local : active.global).count++;
      const match = api.expect(value);
      if (message !== undefined) match.message = String(message);
      return assertion(match, flags);
    }
    const expect = (value, message) => create(value, message);
    Object.assign(expect, statics);
    expect.soft = (value, message) => create(value, message, { soft: true });
    expect.poll = (fn, options) => poll(expect, owner, fn, options);
    expect.not = guard(statics.not, "expect.not", ["toBeFasterThan", "toBeSlowerThan"]);
    expect.unreachable = (message) => {
      throw Error("expected" + (message ? ' "' + message + '" ' : " ") + "not to be reached");
    };
    expect.addEqualityTesters = (testers) => {
      if (!Array.isArray(testers) || testers.some((tester) => typeof tester !== "function"))
        throw TypeError("expect.addEqualityTesters requires an array of functions");
      host.addEqualityTesters(testers);
    };
    Object.defineProperties(expect, {
      assert: { configurable: true, enumerable: true, get: () => chai().chai.assert },
      fail: { configurable: true, enumerable: true, get: () => chai().chai.expect.fail },
    });
    const own = {};
    expect.getState = () => {
      const counts = active && (owner ? active.local : active.global);
      return {
        ...matcherContext(false, ""),
        assertionCalls: counts?.count ?? 0,
        expectedAssertionsNumber: counts?.required ?? null,
        isExpectingAssertions: !!counts?.some,
        snapshotState: undefined,
        ...own,
      };
    };
    // Custom matchers read this state through their context.
    expect.setState = (values) => {
      const { assertionCalls, ...rest } = values;
      Object.assign(own, rest);
      Object.assign(state, rest);
      if (assertionCalls !== undefined && active) (owner ? active.local : active.global).count = assertionCalls;
    };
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
    return guard(expect, "expect", ["toBeFasterThan", "toBeSlowerThan"]);
  }
  // Use collection boundaries so titles containing " > " stay intact.
  function ancestry(chain) {
    let suite;
    for (let i = 1; i < chain.length; i++) {
      const name = chain[i].name.slice(chain[i - 1].name.length, -3);
      suite = {
        name, type: "suite", mode: "run", suite, file: file(),
        fullName: file().name + " > " + chain[i].name.slice(0, -3),
        fullTestName: chain[i].name.slice(0, -3), meta: chain[i].meta ?? {},
      };
    }
    return suite;
  }
  function file() {
    const filepath = host.getPath();
    const base = host.cwd() + "/";
    return { type: "suite", name: filepath.startsWith(base) ? filepath.slice(base.length) : filepath, filepath };
  }
  function taskOf(test) {
    const { options = {} } = test.plan ?? {};
    return {
      id: title(), name: test.name, fullTestName: title(), type: "test", mode: "run", result: test.result,
      timeout: test.plan?.timeout ?? settings?.testTimeout, retry: options.retry, repeats: options.repeats,
      each: options.each, fails: options.fails, concurrent: options.concurrent,
      meta: { ...options.meta }, tags: options.tags ?? [], annotations: [], artifacts: [], benchmarks: [],
      shuffle: options.shuffle,
      get fullName() { return file().name + " > " + this.fullTestName; },
      get suite() { return (test.suite ??= ancestry(test.chain)); },
      get file() { return file(); },
    };
  }
  function context() {
    const test = running();
    if (test.context) return test.context;
    let controller;
    return (test.context = guard(
      {
        get expect() {
          return (test.expect ??= makeExpect(test));
        },
        get signal() {
          return (controller ??= new AbortController()).signal;
        },
        skip(condition, note) {
          running(test);
          if (test.finishing) throw Error("Cannot skip a finishing test");
          if (condition === false) return;
          test.result.pending = true;
          test.result.note = typeof condition === "string" ? condition : note;
          controller?.abort(Error("test is skipped"));
          throw (test.skipSignal ??= Error("test is skipped; abort execution"));
        },
        get task() {
          return (test.task ??= taskOf(test));
        },
        async annotate(message, type, attachment) {
          running(test);
          if (type !== null && typeof type === "object") [type, attachment] = [undefined, type];
          const annotation = { message, type: type ?? "notice", ...(attachment && { attachment }) };
          (test.task ??= taskOf(test)).annotations.push(annotation);
          return annotation;
        },
        onTestFinished: (fn, options) =>
          register("onTestFinished", test, fn, options),
        onTestFailed: (fn, options) =>
          register("onTestFailed", test, fn, options),
      },
      "Vitest context",
      ["bench"],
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
  let plans = new WeakMap();
  // The fixture library only loads for test.extend.
  let fixtures;
  const fixtureTools = () => (fixtures ??= host.createVitestFixtures({
    file: () => focus, inject: (key) => exports.inject(key), sourceOf: host.eachSource,
  }));
  function timeoutOption(value) {
    if (value === undefined) return;
    if (value === Infinity) return 0;
    if (!Number.isSafeInteger(value) || value < 0)
      throw TypeError("Expected a non-negative Vitest timeout");
    return value;
  }
  // Vitest takes (name, options, fn) and (name, fn, timeout). Version 3 also
  // accepted (name, fn, options).
  function parse(second, third) {
    let fn = second, options = third;
    if (typeof second !== "function") [fn, options] = [third, second];
    if (typeof fn === "function" && typeof options === "function")
      throw TypeError("Cannot use two functions as arguments. Please use the second argument for options.");
    if (fn !== undefined && typeof fn !== "function") throw TypeError("Expected a Vitest callback");
    if (typeof options === "number") options = { timeout: options };
    if (options !== undefined && (options === null || typeof options !== "object"))
      throw TypeError("Expected Vitest options or a timeout");
    if (fn === second && typeof third === "object" && !settings?.quoteEachStrings)
      throw TypeError('Signature "test(name, fn, { ... })" was deprecated in Vitest 3 and removed in Vitest 4. ' +
        "Please, provide options as a second argument instead.");
    return { fn, options };
  }
  const plain = Object.freeze({});
  function combine(flags, options = plain) {
    if (!branch.options && flags === plain && options === plain) return plain;
    const result = { ...branch.options };
    for (const source of [flags, options])
      for (const key of Object.keys(source))
        if (source[key] !== undefined) result[key] = source[key];
    if (branch.options?.meta && options.meta) result.meta = { ...branch.options.meta, ...options.meta };
    result.tags = [...new Set([branch.options?.tags ?? [], options.tags ?? []].flat())];
    result.timeout = timeoutOption(result.timeout);
    return result;
  }
  function attempts(value, name) {
    if (value === undefined) return 0;
    if (!Number.isSafeInteger(value) || value < 0)
      throw TypeError("Expected a non-negative Vitest " + name + " count");
    return value;
  }
  function test(name, second, third, flags, definitions) {
    const { fn, options: given } = parse(second, third);
    const options = combine(flags, given);
    if (!options.only && (options.skip || options.todo) || !fn) {
      api.test.skip(name);
      return;
    }
    // The wrapper of a test.for row keeps its callback for the fixtures.
    callback(fn);
    const invoke = () => withFixtures(fn);
    // Capture the file override before a later resetConfig.
    membership.set(invoke, mark(!!options.only));
    if (options === plain && !definitions && !mocks.config && !settings?.retry) {
      plans.set(invoke, (branch.plan ??= { options, branch }));
      return api.test(name, invoke);
    }
    const retry = options.retry ?? mocks.config?.retry ?? { count: settings?.retry, delay: settings?.retryDelay };
    const { count, delay = 0, condition } = typeof retry === "object" && retry ? retry : { count: retry };
    plans.set(invoke, {
      options, branch, definitions, delay, condition, fails: !!options.fails,
      timeout: options.timeout ?? mocks.testTimeout,
      retry: attempts(count, "retry"), repeats: attempts(options.repeats, "repeat"),
    });
    api.test(name, invoke);
  }
  function withFixtures(fn, ...rest) {
    const { plan } = running();
    return plan?.definitions
      ? fixtureTools().call(plan.definitions, plan.branch, context(), fn, rest)
      : fn(context(), ...rest);
  }
  function group(name, second, third, flags) {
    const { fn, options: given } = parse(second, third);
    const options = combine(flags, given);
    if (!fn) return api.describe.skip(name, () => {});
    checkCallback(fn, 1);
    const register = !options.only && (options.skip || options.todo) ? api.describe.skip : api.describe;
    const child = mark(!!options.only);
    child.name = name;
    // Focus and skipping belong to this suite. Its tests inherit the rest.
    child.options = options === plain
      ? undefined : { ...options, only: undefined, skip: undefined, todo: undefined };
    if (Object.prototype.toString.call(fn) === "[object AsyncFunction]") {
      return register(name, async () => {
        const parent = branch;
        branch = child;
        try {
          await fn(it);
        } finally {
          branch = parent;
        }
      });
    }
    return register(name, () => {
      const parent = branch;
      branch = child;
      try {
        return fn(it);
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
  function hook(register, name, definitions) {
    const suite = name.endsWith("All");
    return (fn, options) => {
      if (typeof options === "object" && options) options = options.timeout;
      callback(fn, 2);
      const owner = branch;
      const invoke = suite
        ? () => fixtureTools().suiteHook(definitions, owner, fn, name)
        : () => withFixtures(fn, context().task.suite ?? file());
      // Only suite hooks that name a parameter need the fixture library.
      const plain = suite && !definitions && !fn.length ? () => fn() : invoke;
      plans.set(plain, { timeout: timeoutOption(options) });
      register(plain);
    };
  }
  // aroundEach and aroundAll wrap everything inside, including other hooks.
  function around(key, definitions) {
    const suite = key === "aroundAll";
    return (fn, options) => {
      callback(fn, 3);
      timeoutOption(options);
      const owner = branch;
      host.around(key, (run) => suite
        ? fixtureTools().suiteHook(definitions, owner, fn, key, run)
        : running().plan?.definitions
          ? fixtureTools().call(active.plan.definitions, active.plan.branch, context(), fn, [], run)
          : fn(run, context(), context().task.suite ?? file()));
    };
  }
  const hooks = (definitions) => ({
    beforeAll: hook(api.beforeAll, "beforeAll", definitions),
    afterAll: hook(api.afterAll, "afterAll", definitions),
    beforeEach: hook(api.beforeEach, "beforeEach"),
    afterEach: hook(api.afterEach, "afterEach"),
    aroundAll: around("aroundAll", definitions),
    aroundEach: around("aroundEach"),
  });
  // Every modifier returns a new function with the flags so far. Tests run one
  // at a time, so concurrent and shuffle only change what a test can observe.
  function chainable(create, flags, definitions) {
    const run = (name, second, third) =>
      create(typeof name === "function" ? name.name || "<anonymous>" : String(name), second, third, flags, definitions);
    const suite = create === group;
    const words = ["concurrent", "skip", "only", "todo", suite ? "shuffle" : "fails"];
    // Vitest 5 removed sequential.
    if (settings?.quoteEachStrings) words.push("sequential");
    for (const word of words)
      Object.defineProperty(run, word, {
        configurable: true,
        enumerable: true,
        get: () => chainable(create, { ...flags, [word]: true }, definitions),
      });
    const marked = (name, second, third) =>
      create(name, second, third, { ...flags, each: true }, definitions);
    run.each = each(marked);
    run.for = each(run, suite ? "suite" : "test");
    run.skipIf = (condition) => (condition ? run.skip : run);
    run.runIf = (condition) => (condition ? run : run.skip);
    if (!suite) {
      run.extend = (...args) =>
        chainable(create, flags, fixtureTools().extend(definitions, branch, args));
      run.override = (...args) => {
        fixtureTools().override(definitions, branch, args);
        return run;
      };
      run.scoped = run.override;
      Object.assign(run, { describe, suite: describe }, hooks(definitions));
    }
    return run;
  }
  const describe = chainable(group, plain);
  const it = chainable(test, plain);
  const exports = Object.defineProperties(
    { ...mocks.modules.vitest },
    Object.getOwnPropertyDescriptors(api),
  );
  Object.assign(exports, {
    ...hooks(),
    test: it,
    it,
    describe,
    suite: describe,
    assertType() {},
    onTestFinished: (fn, options) =>
      register("onTestFinished", active, fn, options),
    onTestFailed: (fn, options) =>
      register("onTestFailed", active, fn, options),
    expect: makeExpect(),
    createExpect: () => makeExpect(),
    inject(key) {
      const values = settings?.provide;
      return values && Object.hasOwn(values, key) ? values[key] : undefined;
    },
  });
  for (const [name, get] of Object.entries({
    chai: () => chai().chai,
    assert: () => chai().chai.assert,
    should: () => chai().chai.should,
  }))
    Object.defineProperty(exports, name, { configurable: true, enumerable: true, get });
  // Until version 5 a test file could import bench and only failed on a call.
  if (settings?.quoteEachStrings) {
    const bench = () => { throw Error("`bench()` is only available in benchmark mode."); };
    exports.bench = Object.assign(bench, { skip: bench, only: bench, todo: bench, skipIf: () => bench, runIf: () => bench });
  }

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
    api: guard(exports, "vitest", ["TestRunner", "Snapshots", "EvaluatedModules", "recordArtifact"]),
    timeout: (fn) => plans.get(fn)?.timeout,
    plan: (fn) => plans.get(fn),
    teardown: (fail) => fixtures?.teardown(fail),
    startedFixtures: () => fixtures?.started(active.context) ?? 0,
    release: (fail, from) => active.context && fixtures?.release(active.context, fail, from),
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
    begin(name, chain, fn) {
      active = {
        chain,
        plan: plans.get(fn),
        name,
        result: { state: "run" },
        local: { count: 0 },
        global: { count: 0 },
      };
    },
    retry(name) {
      snapshotFile?.restart(name);
      host.forgetSnapshots(name);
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
      plans = new WeakMap();
      fixtures = undefined;
    },
    end(invoke, fail) {
      active.finishing = true;
      if (active.onTestFinished || active.onTestFailed)
        return finish(active, invoke, fail);
      active = undefined;
    },
  };
}
