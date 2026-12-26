// Rstest has one assertion plan per sequential attempt, shared between the
// imported expect and the test's own expect. Extensions are local to the file.
function rstestExpect(host, rs, active, config) {
  const { api, equal, track, Asymmetric } = host;
  const aliases = {
    nthCalledWith: "toHaveBeenNthCalledWith",
    lastCalledWith: "toHaveBeenLastCalledWith",
    nthReturnedWith: "toHaveNthReturnedWith",
    lastReturnedWith: "toHaveLastReturnedWith",
  };
  const extensions = new Map();
  const testers = [];
  function equals(a, b, mode) {
    for (const test of testers) {
      const result = test.call({ equals }, a, b, testers);
      if (result !== undefined) return result;
    }
    return equal(a, b, mode);
  }
  function resolution(match, key, args) {
    if (!rs.isMockFunction(match.x) || !match.x.mock.settledResults)
      throw TypeError(key + " requires an Rstest mock");
    const calls = match.x.mock.settledResults;
    const ok = (call) => call?.type === "fulfilled";
    const withValue = (call, expected) => ok(call) && equals(call.value, expected);
    const [arg, value] = args;
    let pass;
    switch (key) {
      case "toHaveResolved":
        pass = calls.some(ok);
        break;
      case "toHaveResolvedTimes":
        if (!Number.isSafeInteger(arg) || arg < 0) throw TypeError("Invalid call count");
        pass = calls.filter(ok).length === arg;
        break;
      case "toHaveResolvedWith":
        pass = calls.some((c) => withValue(c, arg));
        break;
      case "toHaveLastResolvedWith":
        pass = withValue(calls.at(-1), arg);
        break;
      case "toHaveNthResolvedWith":
        if (!Number.isSafeInteger(arg) || arg <= 0) throw TypeError("Invalid call number");
        pass = withValue(calls[arg - 1], value);
        break;
      default:
        throw new RstestUnsupported(key);
    }
    match.check(pass, key, args);
  }

  function extension(key, actual, args, isNot) {
    const state = active()?.state;
    return extensions.get(key).call(
      {
        ...state,
        isNot,
        promise: "",
        equals,
        customTesters: testers,
        utils: { printReceived: rstestRender, printExpected: rstestRender },
      },
      actual,
      ...args,
    );
  }
  function extend(methods) {
    for (const [key, fn] of Object.entries(methods)) {
      if (typeof fn !== "function") throw TypeError("Expected a matcher function");
      extensions.set(key, fn);
      for (const neg of [false, true]) {
        const target = neg ? expect.not : expect;
        Object.defineProperty(target, key, {
          enumerable: true,
          configurable: true,
          value: (...args) =>
            new Asymmetric(
              key,
              (actual) => {
                const result = extension(key, actual, args, neg);
                if (typeof result?.pass !== "boolean")
                  throw TypeError("Expected a synchronous custom matcher");
                return result.pass;
              },
              neg,
            ),
        });
      }
    }
  }

  function inspect(value) {
    if (value && typeof value === "object") {
      for (const key of ["chai/inspect", "nodejs.util.inspect.custom"]) {
        const stringify = value[Symbol.for(key)];
        if (typeof stringify === "function") return String(stringify.call(value));
      }
      const prototype = Object.getPrototypeOf(value);
      if (prototype && prototype !== Object.prototype && !Array.isArray(value) &&
          Object.prototype.toString.call(value) === "[object Object]")
        return (prototype.constructor?.name ?? "") + rstestRender(value);
    }
    return rstestRender(value);
  }
  function matcher(match, owner, soft, message, deep = false) {
    return new Proxy(match, {
      get(target, key) {
        if (typeof key !== "string" || ["then", "toJSON"].includes(key))
          return Reflect.get(target, key);
        if (["not", "resolves", "rejects"].includes(key))
          return matcher(target[key], owner, soft, message, deep);
        if (["to","be","been","is","that","which","and","has","have","with","at","of","same","deep"].includes(key))
          return matcher(target, owner, soft, message, deep || key === "deep");
        const method = aliases[key] ?? key;
        const custom = extensions.has(key);
        const resolved = /^toHave(?:Nth|Last)?Resolved(?:With|Times)?$/.test(key);
        if (
          !custom &&
          !resolved &&
          !["equal","equals","eq","eql"].includes(key) &&
          key !== "returned" &&
          typeof target[method] !== "function"
        )
          throw new RstestUnsupported("expect()." + key);
        return (...args) => {
          function failure(error) {
            if (
              error instanceof RstestUnsupported ||
              error instanceof host.UnsupportedComparison
            )
              throw error;
            if (message) error = Error(message + ": " + error);
            if (!soft) throw error;
            owner.soft.push(error);
          }
          function check(result) {
            if (typeof result?.pass !== "boolean")
              throw TypeError("Custom matcher must return {pass, message}");
            if (result.pass === target.neg)
              throw Error(
                typeof result.message === "function"
                  ? result.message()
                  : (result.message ?? key),
              );
          }
          try {
            if (owner && owner !== active())
              throw Error("Rstest assertion outlived its test");
            if (!custom && ["equal","equals","eq","eql"].includes(key)) {
              if (!("x" in target)) throw new RstestUnsupported("Promise modifiers for " + key);
              const isDeep = deep || key === "eql";
              const pass = isDeep ? equals(target.x, args[0], "strict") : target.x === args[0];
              if (pass === target.neg)
                throw Error("expected " + inspect(target.x) + (target.neg ? " not" : "") +
                  (isDeep ? " to deeply equal " : " to equal ") + inspect(args[0]));
              return;
            }
            if (custom || resolved) {
              if (!("x" in target))
                throw new RstestUnsupported("Promise modifiers for " + key);
              if (resolved) return resolution(target, key, args);
              const result = extension(key, target.x, args, target.neg);
              if (typeof result?.then === "function")
                return track(Promise.resolve(result).then(check).catch(failure));
              return check(result);
            }
            if (
              testers.length &&
              (method === "toEqual" || method === "toStrictEqual") &&
              "x" in target
            )
              return target.check(
                equals(
                  target.x,
                  args[0],
                  method === "toStrictEqual" ? "strict" : undefined,
                ),
                method,
                args[0],
              );
            const name =
              key !== "returned"
                ? method
                : args.length
                  ? "toHaveReturnedWith"
                  : "toHaveReturned";
            const result = target[name](...args);
            if ((soft || message) && typeof result?.then === "function")
              return track(result.catch(failure));
            return result;
          } catch (error) {
            return failure(error);
          }
        };
      },
    });
  }
  function make(owner) {
    function current() {
      const test = active();
      if (owner && test !== owner) throw Error("Rstest context outlived its test");
      return test;
    }
    function required() {
      const test = current();
      if (!test) throw Error("Rstest assertion requires a running test");
      return test;
    }
    function expect(value, message) {
      const test = current();
      if (test) test.state.assertionCalls++;
      return matcher(api.expect(value), test, false, message);
    }
    Object.assign(expect, api.expect, {
      not: { ...api.expect.not },
      extend,
      addEqualityTesters(list) {
        if (!Array.isArray(list) || list.some((test) => typeof test !== "function"))
          throw TypeError("Expected an array of equality testers");
        testers.push(...list);
      },
      assertions(count) {
        if (!Number.isSafeInteger(count) || count < 0)
          throw TypeError("Invalid assertion count");
        required().state.expectedAssertionsNumber = count;
      },
      hasAssertions() {
        required().state.isExpectingAssertions = true;
      },
      getState: () => current()?.state ?? { testPath: host.path() },
      setState: (fields) => Object.assign(required().state, fields),
      soft(value, message) {
        const test = required();
        test.state.assertionCalls++;
        return matcher(api.expect(value), test, true, message);
      },
      poll(callback, options = {}) {
        const test = required();
        const { timeout, interval, message } = { ...config().expect.poll, ...options };
        if (typeof callback !== "function") throw TypeError("Expected a poll callback");
        function poll(negative) {
          return new Proxy(
            {},
            {
              get(_, key) {
                if (key === "not") return poll(!negative);
                if (typeof key !== "string" || key === "then") return;
                if (key === "resolves" || key === "rejects")
                  throw new RstestUnsupported("expect.poll." + key);
                return (...args) => {
                  test.state.assertionCalls++;
                  return track(
                    rs
                      .waitFor(
                        async () => {
                          const value = api.expect(await callback());
                          return matcher(negative ? value.not : value, test, false)[key](
                            ...args,
                          );
                        },
                        { timeout, interval },
                      )
                      .catch((error) => {
                        if (error instanceof RstestUnsupported) throw error;
                        throw Error(
                          message ?? "Matcher did not succeed in " + timeout + "ms",
                          { cause: error },
                        );
                      }),
                  );
                };
              },
            },
          );
        }
        return poll(false);
      },
    });
    return rstestGuard(expect, "expect");
  }
  const expect = make();
  function local(test) {
    const local = make(test);
    for (const name of extensions.keys()) {
      local[name] = expect[name];
      local.not[name] = expect.not[name];
    }
    return local;
  }
  function assert(value, message = "Assertion failed") {
    if (!value) throw Error(message);
  }
  Object.assign(assert, {
    fail(message) {
      throw Error(message ?? "Assertion failed");
    },
    isTrue: (value) => expect(value).toBe(true),
    isFalse: (value) => expect(value).toBe(false),
    isDefined: (value) => expect(value).toBeDefined(),
    isUndefined: (value) => expect(value).toBeUndefined(),
    isNull: (value) => expect(value).toBeNull(),
    equal: (a, b, message) => assert(a == b, message),
    notEqual: (a, b, message) => assert(a != b, message),
    strictEqual: (a, b, message) => assert(a === b, message),
    notStrictEqual: (a, b, message) => assert(a !== b, message),
    deepEqual: (a, b, message) => expect(a, message).toStrictEqual(b),
    notDeepEqual: (a, b, message) => expect(a, message).not.toStrictEqual(b),
    throws: (fn, error) => expect(fn).toThrow(error),
  });
  return { expect, local, assert: rstestGuard(assert, "assert") };
}
