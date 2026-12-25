// A native subset of node:test and node:assert on top of the Bloodtest API.
// equal(a, b, "strict") is the comparison from runtime.js. The result maps
// module names to CommonJS exports. Everything outside the subset throws.
function createNodeTest(api, equal) {
  "use strict";
  const NONE = Symbol("nothing thrown");
  // Callbacks in progress, and the first unsupported use among them. Code under
  // test may catch the error, for example in assert.throws. It must fail anyway.
  let running = 0;
  let violation;

  function record(error) {
    if (running) violation ??= error;
    else
      try {
        // While collecting, a failing test survives a try block around an import.
        api.test("unsupported node:test feature", () => {
          throw error;
        });
      } catch {
        // Collection is over, so the caller reports the error itself.
      }
    return error;
  }
  function unsupported(what) {
    return record(
      Error(what + " is unsupported by native node:test. Use --project."),
    );
  }
  // Importing or passing on an unsupported value is harmless. Using it is not.
  function trap(what) {
    const handler = {};
    for (const name of Object.getOwnPropertyNames(Reflect))
      handler[name] = (target, key) => {
        const member =
          name === "get" && typeof key === "string" ? "." + key : "";
        throw unsupported(what + member);
      };
    return new Proxy(function () {}, handler);
  }

  function checkCallback(fn, what) {
    if (typeof fn !== "function")
      throw unsupported(what + " without a callback function");
    if (fn.length > 1) throw unsupported(what + " with a done callback");
    if (Object.prototype.toString.call(fn).endsWith("GeneratorFunction]"))
      throw unsupported(what + " with a generator callback");
  }
  function checkOptions(options, allowed, what) {
    if (options === undefined || options === null) return {};
    if (typeof options !== "object")
      throw unsupported(what + " with options of type " + typeof options);
    for (const key in options) {
      const value = options[key];
      if (value === undefined) continue;
      if (!allowed.includes(key)) throw unsupported(what + " option " + key);
      if (typeof value !== "boolean" && typeof value !== "string")
        throw unsupported(what + " option " + key + " of type " + typeof value);
    }
    return options;
  }
  // The return value is dropped: Bloodtest would call a function as a cleanup.
  function guard(fn, context) {
    function finish() {
      running--;
      const error = violation;
      violation = undefined;
      if (error) throw error;
    }
    function abort(error) {
      running--;
      violation = undefined;
      throw error;
    }
    async function settle(value) {
      try {
        await value;
      } catch (error) {
        abort(error);
      }
      finish();
    }
    return () => {
      let value;
      running++;
      try {
        value = fn.call(context, context);
      } catch (error) {
        abort(error);
      }
      if (value && (typeof value === "object" || typeof value === "function"))
        return settle(value);
      finish();
    };
  }

  const testContext = trap("The test context");
  const suiteContext = trap("The suite context");
  function register(what, run, forced) {
    return function (...args) {
      if (running) throw unsupported(what + " inside a running test or hook");
      let name = typeof args[0] === "string" ? args.shift() : "";
      const options = checkOptions(
        typeof args[0] === "function" ? undefined : args.shift(),
        ["skip", "todo"],
        what,
      );
      const fn = args.shift();
      if (args.length) throw unsupported(what + " with extra arguments");
      name ||= (typeof fn === "function" && fn.name) || "<anonymous>";
      // Like Node, an empty reason still skips. The body does not run, not even
      // for todo, and a suite counts as a single skipped test.
      const { skip = false, todo = false } = options;
      if (forced || skip !== false || todo !== false) {
        api.test.skip(name);
        return;
      }
      checkCallback(fn, what);
      run(name, fn);
    };
  }
  function runTest(name, fn) {
    api.test(name, guard(fn, testContext));
  }
  function runSuite(name, fn) {
    api.describe(name, () => {
      const value = fn.call(suiteContext, suiteContext);
      if (typeof value?.then === "function") {
        // Report this error instead of a later rejection.
        Promise.resolve(value).catch(() => {});
        throw unsupported("An async describe");
      }
    });
  }
  function hook(what, add) {
    return function (fn, options, ...rest) {
      if (running) throw unsupported(what + " inside a running test or hook");
      checkOptions(options, [], what);
      if (rest.length) throw unsupported(what + " with extra arguments");
      checkCallback(fn, what);
      add(guard(fn, testContext));
    };
  }
  const test = register("test", runTest);
  const describe = register("describe", runSuite);
  for (const [name, fn] of Object.entries({ test, describe })) {
    fn.skip = register(name + ".skip", undefined, true);
    fn.todo = register(name + ".todo", undefined, true);
    fn.only = trap(name + ".only");
    fn.expectFailure = trap(name + ".expectFailure");
  }
  Object.assign(test, {
    test,
    it: test,
    describe,
    suite: describe,
    before: hook("before", api.beforeAll),
    after: hook("after", api.afterAll),
    beforeEach: hook("beforeEach", api.beforeEach),
    afterEach: hook("afterEach", api.afterEach),
  });
  for (const name of ["mock", "snapshot", "assert", "run", "getTestContext"])
    test[name] = trap(name);

  function show(x) {
    try {
      if (typeof x === "bigint") return x + "n";
      if (Object.is(x, -0)) return "-0";
      if (typeof x === "number" || x instanceof Error || x instanceof RegExp)
        return String(x);
      if (typeof x === "function") return "[function " + x.name + "]";
      return JSON.stringify(x) ?? String(x);
    } catch {
      return Object.prototype.toString.call(x);
    }
  }
  class AssertionError extends Error {
    constructor(options) {
      if (options === null || typeof options !== "object")
        throw invalid("options", "an object", options);
      const { message, actual, expected, operator, stackStartFn } = options;
      super(
        message === undefined
          ? show(actual) + " " + operator + " " + show(expected)
          : String(message),
      );
      Object.defineProperty(this, "name", {
        value: "AssertionError",
        configurable: true,
        writable: true,
      });
      this.generatedMessage = message === undefined;
      this.code = "ERR_ASSERTION";
      this.actual = actual;
      this.expected = expected;
      this.operator = operator;
      // Reports keep three stack lines. Begin with the caller's. JavaScriptCore
      // only replaces a stack that has been read before.
      if (this.stack && typeof stackStartFn === "function")
        Error.captureStackTrace?.(this, stackStartFn);
    }
    toString() {
      return this.name + " [" + this.code + "]: " + this.message;
    }
  }
  function argumentError(code, message) {
    return Object.assign(TypeError(message), { code });
  }
  function invalid(name, type, value) {
    return argumentError(
      "ERR_INVALID_ARG_TYPE",
      `The "${name}" argument must be ${type}. Received ${show(value)}`,
    );
  }
  // A user's Error is thrown as is, and any other message replaces the text.
  function fail(stackStartFn, operator, actual, expected, message, text) {
    if (message instanceof Error) throw message;
    const generated = message === undefined || message === null;
    const error = new AssertionError({
      message: generated ? text : message,
      actual,
      expected,
      operator,
      stackStartFn,
    });
    error.generatedMessage = generated;
    throw error;
  }

  // equal() rejects class instances itself. Reject here what it would accept or
  // refuse in a different way from Node: cycles, exotic objects with a plain
  // prototype, and extra state on dates and regular expressions.
  function inspect(x, path, done) {
    if (x === null || typeof x !== "object" || done.has(x)) return;
    if (path.has(x)) throw unsupported("Deep equality of cyclic objects");
    const proto = Object.getPrototypeOf(x);
    const collection = x instanceof Map || x instanceof Set;
    if (x instanceof Date || x instanceof RegExp) {
      const keys = Reflect.ownKeys(x).filter((key) => key !== "lastIndex");
      if (keys.length || x.lastIndex)
        throw unsupported("Deep equality of a Date or RegExp with extra state");
      return;
    }
    if (!Array.isArray(x) && !collection) {
      if (proto !== Object.prototype && proto !== null) return;
      const tag = Object.prototype.toString.call(x);
      if (tag !== "[object Object]" && !enumerable(x, Symbol.toStringTag))
        throw unsupported("Deep equality of " + tag);
    }
    path.add(x);
    if (collection)
      for (const [key, value] of x.entries()) {
        inspect(key, path, done);
        inspect(value, path, done);
      }
    for (const key of Reflect.ownKeys(x))
      if (enumerable(x, key)) inspect(x[key], path, done);
    path.delete(x);
    done.add(x);
  }
  function enumerable(x, key) {
    return Object.prototype.propertyIsEnumerable.call(x, key);
  }
  function deep(a, b) {
    if (Object.is(a, b)) return true;
    if (!a || !b || typeof a !== "object" || typeof b !== "object")
      return false;
    const done = new Set();
    inspect(a, new Set(), done);
    inspect(b, new Set(), done);
    try {
      return equal(a, b, "strict");
    } catch (error) {
      throw record(error);
    }
  }

  function comparison(operator, compare, wanted, phrase) {
    return function assertion(actual, expected, message) {
      if (arguments.length < 2)
        throw argumentError(
          "ERR_MISSING_ARGS",
          'The "actual" and "expected" arguments must be specified',
        );
      if (compare(actual, expected) !== wanted)
        fail(
          assertion,
          operator,
          actual,
          expected,
          message,
          `Expected ${show(actual)} ${phrase} ${show(expected)}`,
        );
    };
  }
  function loose(a, b) {
    return a == b || (a !== a && b !== b);
  }
  function pattern(operator, wanted) {
    return function assertion(string, regexp, message) {
      if (!(regexp instanceof RegExp))
        throw invalid("regexp", "an instance of RegExp", regexp);
      if (typeof string !== "string" || matches(regexp, string) !== wanted)
        fail(
          assertion,
          operator,
          string,
          regexp,
          message,
          `Expected ${show(string)} ${wanted ? "to" : "not to"} match ${regexp}`,
        );
    };
  }
  function matches(regexp, text) {
    // Like Node, this honors the lastIndex of a global or sticky expression.
    return RegExp.prototype.exec.call(regexp, text) !== null;
  }

  // Arrow functions have no prototype, and instanceof would throw.
  function isInstance(error, type) {
    return type.prototype !== undefined && error instanceof type;
  }
  function isErrorClass(fn) {
    return Object.prototype.isPrototypeOf.call(Error, fn);
  }
  // Returns the reason for a mismatch, or undefined.
  function mismatch(error, expected) {
    if (typeof expected === "function") {
      if (isInstance(error, expected)) return;
      if (isErrorClass(expected))
        return `Expected an instance of ${expected.name}`;
      const result = expected.call({}, error);
      if (result === true) return;
      return `Expected the validation function to return true, not ${show(result)}`;
    }
    if (expected instanceof RegExp)
      return matches(expected, String(error))
        ? undefined
        : `Expected an error matching ${expected}`;
    if (error === null || typeof error !== "object")
      return `Expected an error like ${show(expected)}`;
    const keys = Object.keys(expected);
    if (expected instanceof Error) keys.push("name", "message");
    else if (!keys.length)
      throw argumentError(
        "ERR_INVALID_ARG_VALUE",
        "The argument 'error' may not be an empty object",
      );
    for (const key of keys) {
      const value = error[key],
        want = expected[key];
      if (
        typeof value === "string" &&
        want instanceof RegExp &&
        matches(want, value)
      )
        continue;
      if (!(key in error) || !deep(value, want))
        return `Expected error property ${key} to be ${show(want)}, not ${show(value)}`;
    }
  }
  function checkThrown(caller, operator, error, args) {
    let [, expected, message] = args;
    if (typeof expected === "string") {
      if (args.length > 2)
        throw invalid("error", "a function, Error, RegExp or object", expected);
      const text =
        error !== null && typeof error === "object" ? error.message : error;
      if (error !== NONE && text === expected)
        throw argumentError(
          "ERR_AMBIGUOUS_ARGUMENT",
          `The error message ${show(expected)} is identical to the message argument`,
        );
      message = expected;
      expected = undefined;
    } else if (
      expected !== undefined &&
      expected !== null &&
      typeof expected !== "object" &&
      typeof expected !== "function"
    )
      throw invalid("error", "a function, Error, RegExp or object", expected);
    // Unlike other assertions, Node never throws the message itself here.
    if (message instanceof Error) message = String(message);
    if (error === NONE) {
      const what = operator === "rejects" ? "rejection" : "exception";
      const type = expected?.name ? ` (${expected.name})` : "";
      const text = `Missing expected ${what}${type}`;
      fail(
        caller,
        operator,
        undefined,
        expected,
        text + (message ? ": " + message : "."),
      );
    }
    if (expected === undefined || expected === null) return;
    const reason = mismatch(error, expected);
    if (reason)
      fail(
        caller,
        operator,
        error,
        expected,
        message,
        reason + "\nReceived: " + show(error),
      );
  }
  function checkNotThrown(caller, operator, error, expected, message) {
    if (error === NONE) return;
    if (typeof expected === "string") {
      message = expected;
      expected = undefined;
    }
    if (expected) {
      let same;
      if (typeof expected === "function")
        same =
          isInstance(error, expected) ||
          (!isErrorClass(expected) && expected.call({}, error) === true);
      else if (expected instanceof RegExp)
        same = matches(expected, String(error));
      else throw invalid("expected", "a function or RegExp", expected);
      if (!same) throw error;
    }
    const what = operator === "doesNotReject" ? "rejection" : "exception";
    fail(
      caller,
      operator,
      error,
      expected,
      `Got unwanted ${what}${message ? ": " + message : "."}\nReceived: ${show(error)}`,
    );
  }
  function thrownBy(fn) {
    if (typeof fn !== "function") throw invalid("fn", "a function", fn);
    try {
      fn();
    } catch (error) {
      return error;
    }
    return NONE;
  }
  function isPromise(x) {
    return (
      x instanceof Promise ||
      (x !== null &&
        typeof x === "object" &&
        typeof x.then === "function" &&
        typeof x.catch === "function")
    );
  }
  async function rejectedBy(input) {
    let promise = input;
    if (typeof input === "function") {
      // An exception from the call itself is not a rejection.
      promise = input();
      if (!isPromise(promise))
        throw argumentError(
          "ERR_INVALID_RETURN_VALUE",
          `Expected the "promiseFn" function to return a promise, not ${show(promise)}`,
        );
    } else if (!isPromise(input))
      throw invalid("promiseFn", "a function or promise", input);
    try {
      await promise;
    } catch (error) {
      return error;
    }
    return NONE;
  }

  function truthy() {
    return function ok(value, message) {
      if (!value)
        fail(
          ok,
          "==",
          value,
          true,
          message,
          arguments.length
            ? "Expected a truthy value, not " + show(value)
            : "No value argument passed to assert.ok()",
        );
    };
  }
  const { is } = Object;
  const strictEqual = comparison("strictEqual", is, true, "to strictly equal");
  const notStrictEqual = comparison(
    "notStrictEqual",
    is,
    false,
    "not to strictly equal",
  );
  const deepStrictEqual = comparison(
    "deepStrictEqual",
    deep,
    true,
    "to strictly deep-equal",
  );
  const notDeepStrictEqual = comparison(
    "notDeepStrictEqual",
    deep,
    false,
    "not to strictly deep-equal",
  );
  const shared = {
    AssertionError,
    ok: truthy(),
    strictEqual,
    notStrictEqual,
    deepStrictEqual,
    notDeepStrictEqual,
    match: pattern("match", true),
    doesNotMatch: pattern("doesNotMatch", false),
    fail(message) {
      if (arguments.length > 1) throw unsupported("assert.fail with operands");
      fail(shared.fail, "fail", undefined, undefined, message, "Failed");
    },
    ifError(value) {
      if (value === null || value === undefined) return;
      fail(
        shared.ifError,
        "ifError",
        value,
        null,
        "ifError got unwanted exception: " +
          (typeof value.message === "string" ? value.message : show(value)),
      );
    },
    throws(fn, ...expected) {
      checkThrown(shared.throws, "throws", thrownBy(fn), [fn, ...expected]);
    },
    async rejects(input, ...expected) {
      const error = await rejectedBy(input);
      checkThrown(shared.rejects, "rejects", error, [input, ...expected]);
    },
    doesNotThrow(fn, expected, message) {
      const error = thrownBy(fn);
      checkNotThrown(
        shared.doesNotThrow,
        "doesNotThrow",
        error,
        expected,
        message,
      );
    },
    async doesNotReject(input, expected, message) {
      const error = await rejectedBy(input);
      checkNotThrown(
        shared.doesNotReject,
        "doesNotReject",
        error,
        expected,
        message,
      );
    },
  };
  for (const name of ["partialDeepStrictEqual", "CallTracker", "Assert"])
    shared[name] = trap("assert." + name);

  const strict = Object.assign(truthy(), shared, {
    equal: strictEqual,
    notEqual: notStrictEqual,
    deepEqual: deepStrictEqual,
    notDeepEqual: notDeepStrictEqual,
  });
  strict.strict = strict;
  const legacy = Object.assign(truthy(), shared, {
    equal: comparison("==", loose, true, "to loosely equal"),
    notEqual: comparison("!=", loose, false, "not to loosely equal"),
    deepEqual: trap("Loose assert.deepEqual"),
    notDeepEqual: trap("Loose assert.notDeepEqual"),
    strict,
  });
  // CommonJS exports without __esModule: a default import is the whole value.
  return {
    "node:test": test,
    "node:assert": legacy,
    "node:assert/strict": strict,
    "assert/strict": strict,
  };
}
