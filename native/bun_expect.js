// Keep Bun's assertion counts and matcher extensions local to bun:test.
function createBunExpect(base, host) {
  const { equal, guard, show, unsupported } = host;
  const aliases = {
    toReturn: "toHaveReturned",
    toReturnTimes: "toHaveReturnedTimes",
    lastCalledWith: "toHaveBeenLastCalledWith",
    nthCalledWith: "toHaveBeenNthCalledWith",
    lastReturnedWith: "toHaveLastReturnedWith",
    nthReturnedWith: "toHaveNthReturnedWith",
  };
  function empty(x) {
    if (x == null) return true;
    if (typeof x.length === "number") return x.length === 0;
    if (x instanceof Map || x instanceof Set) return x.size === 0;
    if (typeof x[Symbol.iterator] === "function")
      return x[Symbol.iterator]().next().done;
    return Object.keys(x).length === 0;
  }
  function text(value) {
    if (typeof value !== "string") throw TypeError("Expected text");
    return value;
  }
  const tests = {
    toBeTrue: (x) => x === true,
    toBeFalse: (x) => x === false,
    toBeNil: (x) => x == null,
    toBeBoolean: (x) => typeof x === "boolean",
    toBeFunction: (x) => typeof x === "function",
    toBeObject: (x) => Object(x) === x,
    toBeSymbol: (x) => typeof x === "symbol",
    toBeString: (x) => typeof x === "string" || x instanceof String,
    toBeNumber: (x) => typeof x === "number",
    toBeInteger: Number.isInteger,
    toBeFinite: Number.isFinite,
    toBePositive: (x) => Number.isFinite(x) && x > 0,
    toBeNegative: (x) => Number.isFinite(x) && x < 0,
    toBeEven: (x) =>
      typeof x === "bigint"
        ? x % 2n === 0n
        : Number.isInteger(x) && x % 2 === 0,
    toBeOdd: (x) =>
      typeof x === "bigint"
        ? x % 2n !== 0n
        : Number.isInteger(x) && x % 2 !== 0,
    toBeWithin: (x, start, end) => {
      if (typeof start !== "number" || typeof end !== "number")
        throw TypeError("toBeWithin requires two numbers");
      return typeof x === "number" && start <= x && x < end;
    },
    toBeArray: Array.isArray,
    toBeArrayOfSize: (x, n) => {
      if (!Number.isSafeInteger(n) || n < 0)
        throw TypeError("Expected an array size");
      return Array.isArray(x) && x.length === n;
    },
    toBeDate: (x) => x instanceof Date,
    toBeValidDate: (x) => x instanceof Date && Number.isFinite(+x),
    toBeEmpty: empty,
    toBeEmptyObject: (x) =>
      Object(x) === x &&
      (Array.isArray(x) ||
        Object.prototype.toString.call(x) === "[object Object]") &&
      !Object.keys(x).length,
    toBeOneOf: (x, choices) => {
      if (!Array.isArray(choices))
        throw TypeError("toBeOneOf requires an array");
      return choices.some((item) => equal(x, item));
    },
    toStartWith: (x, s) => text(x).startsWith(text(s)),
    toEndWith: (x, s) => text(x).endsWith(text(s)),
    toInclude: (x, s) => text(x).includes(text(s)),
    toIncludeRepeated: (x, s, n) => {
      if (!Number.isSafeInteger(n) || n < 0 || !text(s))
        throw TypeError("Expected a non-empty substring and count");
      return text(x).split(s).length - 1 === n;
    },
    toEqualIgnoringWhitespace: (x, s) =>
      text(x).replace(/\s/g, "") === text(s).replace(/\s/g, ""),
    toContainKey: (x, key) => Object.hasOwn(x, key),
    toContainValue: (x, value) =>
      Object.values(x).some((item) => equal(item, value)),
  };
  function returns(value, neg, name, args) {
    if (!host.isMock(value))
      throw TypeError("Expected value must be a mock function");
    const count = name === "toHaveReturnedTimes";
    if (
      count
        ? args.length !== 1 || !Number.isSafeInteger(args[0]) || args[0] < 0
        : args.length
    )
      throw TypeError("Invalid arguments for " + name);
    const { results, calls } = value.mock;
    const returned = results.filter(
      (result) => result.type === "return",
    ).length;
    if ((count ? returned === args[0] : returned > 0) !== neg) return;
    const op = count ? (neg ? "!=" : "==") : neg ? "<" : ">=";
    // Bun 1.3 spells this label "succesful" in its public diagnostics.
    // Keep the text and column alignment for tests snapshotting the failure.
    const expected =
      "Expected number of succesful returns: " +
      op +
      " " +
      (count ? args[0] : 1);
    const row = (label, n) => label.padEnd(expected.length - 1) + n + "\n";
    throw Error(
      "expect(received)." +
        (neg ? "not." : "") +
        name +
        "(expected)\n\n" +
        expected +
        "\n" +
        row("Received number of succesful returns:", returned) +
        row("Received number of calls:", calls.length),
    );
  }
  const extensions = new Map();
  const inverse = Object.assign(Object.create(null), base.not);
  const utils = Object.freeze({
    printReceived: show,
    printExpected: show,
    stringify: show,
    matcherHint: (name, value = "received", expected = "expected") =>
      "expect(" + value + ")." + name + "(" + expected + ")",
  });
  function context(isNot, promise) {
    return { isNot, promise, equals: (a, b) => equal(a, b), utils };
  }
  function checked(name, result) {
    if (result === null || typeof result !== "object" || !("pass" in result))
      throw TypeError("Unexpected return from matcher function " + name);
    return Boolean(result.pass);
  }
  function extend(matchers) {
    if (!matchers || typeof matchers !== "object" || Array.isArray(matchers))
      throw TypeError("expect.extend expects an object of matcher functions");
    const entries = Object.entries(matchers);
    for (const [name, fn] of entries) {
      if (typeof fn !== "function" || ["__proto__", "prototype", "constructor",
          "then", "toJSON", "not", "resolves", "rejects", "extend", "assertions", "hasAssertions"].includes(name) ||
          Object.getOwnPropertyDescriptor(expect, name)?.configurable === false)
        throw TypeError("Invalid matcher: " + name);
    }
    for (const [name, fn] of entries) {
      extensions.set(name, fn);
      const asymmetric = (neg) => (...args) => new host.Asymmetric(
        name,
        (actual) => {
          const result = fn.call(context(neg, ""), actual, ...args);
          if (typeof result?.then === "function") {
            Promise.resolve(result).catch(() => {});
            unsupported("async asymmetric matcher " + name);
          }
          return checked(name, result);
        },
        neg,
      );
      Object.defineProperty(expect, name, {
        value: asymmetric(false), writable: true, enumerable: true, configurable: true,
      });
      inverse[name] = asymmetric(true);
    }
  }
  function apply(value, neg, name, args, label, mode = "") {
    if (extensions.has(name)) {
      const result = extensions.get(name).call(context(neg, mode), value, ...args);
      const validate = (outcome) => {
        if (checked(name, outcome) !== neg) return;
        const message = typeof outcome.message === "function" ? outcome.message() : outcome.message;
        throw Error((label || "") + "\n\n" + (message ?? "No message was specified for this matcher."));
      };
      if (typeof result?.then === "function") return Promise.resolve(result).then(validate);
      return validate(result);
    }
    const original = base(value);
    const match = neg ? original.not : original;
    if (Object.hasOwn(aliases, name)) name = aliases[name];
    if (name === "toHaveReturned" || name === "toHaveReturnedTimes")
      return returns(value, neg, name, args);
    if (name === "pass" || name === "fail") {
      const [message] = args;
      if (message !== undefined && typeof message !== "string")
        throw TypeError("Expected message to be a string for '" + name + "'.");
      if ((name === "pass") === neg)
        throw Error(
          message ??
            name + (neg ? "es" : "s") + " by ." + name + "() assertion",
        );
      return;
    }
    if (Object.hasOwn(tests, name))
      return match.check(tests[name](value, ...args), name, args);
    if (
      (name === "toEqual" || name === "toStrictEqual") &&
      (ArrayBuffer.isView(value) || value instanceof ArrayBuffer)
    )
      return match.check(equal(value, args[0], "node"), name, args[0]);
    if (
      [
        "toHaveReturnedWith",
        "toHaveLastReturnedWith",
        "toHaveNthReturnedWith",
      ].includes(name)
    ) {
      if (!host.isMock(value))
        throw TypeError("Expected value must be a mock function");
      // Bun compares an omitted return value with undefined. The shared
      // matcher still validates the call number for the Nth variant.
    }
    try {
      if (name === "toEqual" || name === "toStrictEqual") {
        const mode = name === "toEqual" ? "bun" : "bunStrict";
        return match.check(equal(value, args[0], mode), name, args[0]);
      }
      // Bun tests the caller's RegExp, including its current lastIndex.
      if (name === "toMatch" && typeof value === "string" && args[0] instanceof RegExp)
        return match.check(args[0].test(value), "to match", args[0]);
      return match[name](...args);
    } catch (error) {
      if (!label || !(error instanceof Error)) throw error;
      throw Error(
        label + "\n\nExpected: " + show(args[0]) + "\nReceived: " + show(value),
        { cause: error },
      );
    }
  }
  function chain(value, neg, mode, label) {
    return new Proxy(
      {},
      {
        get(_, key) {
          if (typeof key !== "string" || key === "then" || key === "toJSON")
            return;
          if (key === "not") return chain(value, !neg, mode, label);
          if (!mode && (key === "resolves" || key === "rejects"))
            return chain(value, neg, key, label);
          if (
            !extensions.has(key) &&
            !Object.hasOwn(tests, key) &&
            !Object.hasOwn(aliases, key) &&
            key !== "pass" &&
            key !== "fail" &&
            (!key.startsWith("to") ||
              typeof base(undefined)[key] !== "function")
          )
            unsupported("expect()." + key);
          return (...args) => {
            const state = host.state();
            if (state) state.count++;
            if (!mode) {
              const result = apply(value, neg, key, args, label);
              return typeof result?.then === "function" ? host.track(result) : result;
            }
            const rejects = mode === "rejects";
            const pending =
              rejects && typeof value === "function" ? value() : value;
            if (!pending || typeof pending.then !== "function")
              throw TypeError(mode + " requires a promise");
            function check(x) {
              if (rejects && (key === "toThrow" || key === "toThrowError")) {
                const reason = x;
                x = () => {
                  throw reason;
                };
              }
              return apply(x, neg, key, args, label, mode);
            }
            function wrong(x) {
              throw Error("Expected " + mode + " but received " + show(x));
            }
            return host.track(
              Promise.resolve(pending).then(
                rejects ? wrong : check,
                rejects ? check : wrong,
              ),
            );
          };
        },
      },
    );
  }
  function plan() {
    const state = host.state();
    if (!state) throw Error("Assertion plans require a running test");
    return state;
  }
  function expect(value, label) {
    return chain(
      value,
      false,
      undefined,
      typeof label === "string" ? label : "",
    );
  }
  Object.assign(expect, base, {
    not: guard(inverse, "expect.not"),
    extend,
    assertions(n) {
      if (!Number.isSafeInteger(n) || n < 0)
        throw TypeError("expect.assertions requires a non-negative integer");
      plan().required = n;
    },
    hasAssertions() {
      plan().some = true;
    },
    unreachable(reason) {
      if (reason instanceof Error) throw reason;
      throw Error(reason ?? "reached unreachable code");
    },
  });
  return guard(expect, "expect");
}
