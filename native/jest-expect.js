// Each file owns its matchers. Never patch the shared Match prototype:
// in a reused VM a different file may import another framework.
function createJestExpect(base, host, guard) {
  const { equal, Asymmetric, show, track, getPath, matcherUtils: utils } = host;
  const samples = new WeakMap();
  const snapshotMethods = new Set([
    "toMatchSnapshot",
    "toMatchInlineSnapshot",
    "toThrowErrorMatchingSnapshot",
    "toThrowErrorMatchingInlineSnapshot",
  ]);
  let snapshots;
  const serializers = [];
  function snapshotFile() {
    return (snapshots ??= host.createJestSnapshots(
      host, samples, mismatch, serializers,
    ));
  }
  // test.failing is deliberately conservative. Invert verified assertion
  // mismatches only. Missing APIs, malformed snapshots, timeouts and host
  // errors must never turn an unsupported suite green.
  let anticipated;
  function mismatch(error) {
    anticipated?.add(error);
    return error;
  }
  async function failing(body) {
    const errors = state.suppressedErrors;
    const start = errors.length;
    const known = (anticipated = new WeakSet());
    let caught = false;
    try {
      await body();
    } catch (error) {
      if (!known.has(error)) throw error;
      caught = true;
    } finally {
      anticipated = undefined;
    }
    const suppressed = errors.splice(start);
    for (const error of suppressed) if (!known.has(error)) throw error;
    if (!caught && !suppressed.length)
      throw Error("Failing test passed even though it was expected to fail");
  }
  function finish(report) {
    try {
      if (!report.skipped && !report.failed) snapshotFile().verify();
    } finally {
      snapshots = undefined;
    }
  }
  let state;
  const custom = new Map();
  const prototype = Object.getPrototypeOf(base(undefined));
  const methods = new Set(
    Object.getOwnPropertyNames(prototype).filter((key) => key.startsWith("to")),
  );
  function begin(currentTestName) {
    state = {
      currentTestName,
      testPath: getPath(),
      assertionCalls: 0,
      numPassingAsserts: 0,
      expectedAssertionsNumber: null,
      isExpectingAssertions: false,
      suppressedErrors: [],
    };
  }
  begin();
  function end() {
    const {
      expectedAssertionsNumber,
      assertionCalls,
      isExpectingAssertions,
      suppressedErrors,
    } = state;
    begin();
    if (suppressedErrors.length) throw suppressedErrors[0];
    if (
      expectedAssertionsNumber !== null &&
      expectedAssertionsNumber !== assertionCalls
    )
      throw Error(
        "Expected " +
          expectedAssertionsNumber +
          " assertions, got " +
          assertionCalls,
      );
    if (isExpectingAssertions && !assertionCalls)
      throw Error("Expected at least one assertion");
  }
  function assertions(count) {
    if (!Number.isSafeInteger(count) || count < 0)
      throw TypeError("expect.assertions requires a non-negative integer");
    state.expectedAssertionsNumber = count;
  }
  function hasAssertions(...args) {
    if (args.length) throw TypeError("expect.hasAssertions takes no arguments");
    state.isExpectingAssertions = true;
  }
  function context(isNot, promise) {
    return {
      ...state,
      isNot,
      promise,
      equals: (a, b) => equal(a, b),
      utils,
      expand: false,
    };
  }
  function checked(name, result) {
    if (
      typeof result?.pass !== "boolean" ||
      (result.message !== undefined &&
        !["string", "function"].includes(typeof result.message))
    )
      throw TypeError(
        name + " must return a matcher result with a boolean pass",
      );
    return result;
  }
  function extend(matchers) {
    for (const [name, fn] of Object.entries(matchers)) {
      if (
        typeof fn !== "function" ||
        ["not", "resolves", "rejects", "__proto__", "then"].includes(name)
      )
        throw TypeError("Invalid matcher: " + name);
      custom.set(name, fn);
      const asymmetric =
        (neg) =>
        (...args) =>
          new Asymmetric(
            name,
            (value) => {
              const result = fn.call(context(neg, ""), value, ...args);
              if (typeof result?.then === "function") {
                Promise.resolve(result).catch(() => {});
                throw TypeError("Asymmetric matchers must be synchronous");
              }
              return checked(name, result).pass;
            },
            neg,
          );
      expect[name] = asymmetric(false);
      expect.not[name] = asymmetric(true);
    }
  }
  function validateResult(name, neg, result) {
    if (checked(name, result).pass === neg) {
      const msg =
        typeof result.message === "function"
          ? result.message()
          : result.message;
      throw mismatch(Error(msg ?? "Matcher failed: " + name));
    }
  }
  function run(name, received, args, neg, promise) {
    const owner = state;
    owner.assertionCalls++;
    if (custom.has(name)) {
      const result = custom
        .get(name)
        .call(context(neg, promise), received, ...args);
      if (typeof result?.then === "function")
        return Promise.resolve(result).then((value) => {
          validateResult(name, neg, value);
          owner.numPassingAsserts++;
        });
      validateResult(name, neg, result);
    } else if (snapshotMethods.has(name)) {
      if (neg) throw Error("Snapshot matchers cannot be used with not");
      try {
        snapshotFile().match(name, received, args, promise, owner);
      } catch (error) {
        owner.suppressedErrors.push(error);
        return;
      }
    } else {
      if (
        promise === "rejects" &&
        (name === "toThrow" || name === "toThrowError")
      ) {
        const reason = received;
        received = () => {
          if (reason instanceof Error) throw reason;
        };
      }
      const match = base(received);
      const target = neg ? match.not : match;
      if (anticipated)
        target.track = Object.assign((job) => track(job), { mismatch });
      if (name === "toContain" && typeof received !== "string") {
        // Jest uses strict equality here. In particular NaN is never found.
        target.check(
          [...received].indexOf(args[0]) >= 0,
          "to contain",
          args[0],
        );
      } else if (name === "toMatchObject") {
        const expected = args[0];
        if (
          !received ||
          !expected ||
          typeof received !== "object" ||
          typeof expected !== "object"
        )
          throw TypeError("toMatchObject requires two objects");
        target.check(
          equal(received, expected, "jestSubset"),
          "toMatchObject",
          expected,
        );
      } else {
        target[name](...args);
      }
    }
    owner.numPassingAsserts++;
  }
  function matcher(received, neg = false, promise = "") {
    return new Proxy(Object.create(null), {
      get(_, name) {
        if (name === "not" && !neg) return matcher(received, true, promise);
        if (!neg && !promise && (name === "resolves" || name === "rejects"))
          return matcher(received, false, name);
        if (typeof name !== "string" || name === "then" || name === "toJSON")
          return;
        if (
          !methods.has(name) &&
          !custom.has(name) &&
          !snapshotMethods.has(name)
        )
          throw Error("Unsupported Jest matcher: " + name);
        return (...args) => {
          if (!promise) {
            const result = run(name, received, args, neg, promise);
            if (result) return track(result);
            return;
          }
          const input =
            promise === "rejects" && typeof received === "function"
              ? received()
              : received;
          const then = input?.then;
          if (typeof then !== "function")
            throw TypeError(promise + " requires a promise");
          const value = new Promise((ok, fail) => then.call(input, ok, fail));
          const check = (v) => run(name, v, args, neg, promise);
          const wrong = (v) => {
            throw mismatch(
              Error(
                "Expected promise to " +
                  (promise === "rejects" ? "reject" : "resolve") +
                  ", got the opposite with " +
                  show(v),
              ),
            );
          };
          return track(
            promise === "rejects"
              ? value.then(wrong, check)
              : value.then(check, wrong),
          );
        };
      },
    });
  }
  function expect(received) {
    if (arguments.length > 1)
      throw TypeError("expect takes at most one argument");
    return matcher(received);
  }
  Object.assign(expect, base, {
    assertions,
    hasAssertions,
    extend,
    addSnapshotSerializer(plugin) {
      serializers.unshift(host.checkSerializer(plugin));
    },
    getState: () => state,
    setState: (extra) => {
      Object.assign(state, extra);
    },
    not: {},
  });
  const isString = (value) =>
    typeof value === "string" || value instanceof String;
  const isNumber = (value) =>
    typeof value === "number" || value instanceof Number;
  for (const neg of [true, false]) {
    const dest = neg ? expect.not : expect;
    function remember(matcher, name, arg, precision) {
      samples.set(matcher, { name, arg, inverse: neg, precision });
      return matcher;
    }
    function sample(name, arg, test, precision) {
      return remember(new Asymmetric(name, test, neg), name, arg, precision);
    }
    if (!neg) {
      dest.anything = () => remember(base.anything(), "anything");
      dest.any = (type) => {
        if (type === Object)
          return sample("any", type, (value) => typeof value === "object");
        if (type === Array) return sample("any", type, Array.isArray);
        return remember(base.any(type), "any", type);
      };
    }
    dest.objectContaining = (arg) => {
      const matcher = (neg ? base.not : base).objectContaining(arg);
      const matches = matcher.asymmetricMatch;
      // The input guard precedes inversion in Jest. A null value has no
      // properties but still matches an empty object sample.
      matcher.asymmetricMatch = (value) =>
        typeof value === "object" &&
        !Array.isArray(value) &&
        matches(value ?? Object.create(null));
      return remember(matcher, "objectContaining", arg);
    };
    dest.arrayContaining = (arg) => {
      if (!Array.isArray(arg))
        throw TypeError("arrayContaining requires an array");
      return sample(
        "arrayContaining",
        arg,
        (value) =>
          arg.length === 0 ||
          (Array.isArray(value) &&
            arg.every((item) => value.some((entry) => equal(entry, item)))),
      );
    };
    dest.arrayOf = (arg) =>
      sample(
        "arrayOf",
        arg,
        (value) =>
          Array.isArray(value) && value.every((item) => equal(item, arg)),
      );
    dest.stringMatching = (arg) => {
      if (!isString(arg) && !(arg instanceof RegExp))
        throw TypeError("stringMatching requires a string or RegExp");
      // The copy owns lastIndex across repeated matches. Do not reset the
      // cursor or write back to the caller's RegExp.
      const pattern = new RegExp(arg);
      return sample(
        "stringMatching",
        pattern,
        (value) => isString(value) && pattern.test(value),
      );
    };
    dest.stringContaining = (arg) => {
      if (!isString(arg)) throw TypeError("stringContaining requires a string");
      return sample(
        "stringContaining",
        arg,
        (value) => isString(value) && value.includes(arg),
      );
    };
    dest.closeTo = (number, precision = 2) => {
      if (!isNumber(number) || !isNumber(precision))
        throw TypeError("expect.closeTo requires numbers");
      return sample(
        "closeTo",
        number,
        (value) => {
          if (!isNumber(value)) return neg;
          return (
            ((number === Infinity || number === -Infinity) &&
              value === number) ||
            Math.abs(value - number) < 10 ** -precision / 2
          );
        },
        precision,
      );
    };
  }
  expect.not = guard(expect.not, "expect.not");
  return { expect: guard(expect, "expect"), begin, end, finish, failing };
}
