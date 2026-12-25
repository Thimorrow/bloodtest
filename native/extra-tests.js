// Native subsets of AVA 8 and Deno.test on top of the runtime's test API.
// Anything outside a subset throws, so it can never count as a passing test.
function createExtraTests(api, equal) {
  const unsupported = (name) =>
    Error(name + " is not supported by the native runner");
  const reject = (target, prefix, names) => {
    for (const name of names)
      target[name] = () => {
        throw unsupported(prefix + name);
      };
  };
  const isPromise = (x) =>
    x !== null &&
    (typeof x === "object" || typeof x === "function") &&
    typeof x.then === "function";
  const isError =
    Error.isError ??
    ((x) =>
      x !== null &&
      typeof x === "object" &&
      !(Symbol.toStringTag in x) &&
      Object.prototype.toString.call(x) === "[object Error]");
  const enumerableKeys = (x) =>
    Reflect.ownKeys(x).filter((key) =>
      Object.prototype.propertyIsEnumerable.call(x, key),
    );

  // AVA compares constructor names, tags, ordered collections and enumerable
  // properties. Reduce values to plain data so that equal() decides the same.
  function constructorName(x, tag) {
    const ctor = x.constructor;
    if (ctor) return (typeof ctor.name === "string" && ctor.name) || null;
    if (ctor !== undefined || tag !== "Object" || x instanceof Object)
      return null;
    for (const key in x) if (!Object.hasOwn(x, key)) return null;
    return tag;
  }
  function plain(x, seen) {
    if (x === null || (typeof x !== "object" && typeof x !== "function"))
      return x;
    const tag = Object.prototype.toString.call(x).slice(8, -1);
    // AVA compares other kinds, such as async functions, by their properties.
    if (tag === "Function" || tag === "GeneratorFunction") return x;
    if (seen.has(x)) return seen.get(x);
    const node = { tag, ctor: constructorName(x, tag) };
    seen.set(x, node);
    let length = 0;
    if (Array.isArray(x)) length = x.length;
    else if (x instanceof Map)
      node.items = Array.from(x, ([k, v]) => [plain(k, seen), plain(v, seen)]);
    else if (x instanceof Set)
      node.items = Array.from(x, (v) => plain(v, seen));
    else if (
      /^(Uint8(Clamped)?|(Ui|I)nt(16|32)|Int8|Float(32|64))Array$/.test(tag)
    ) {
      node.items = Array.from(
        new Uint8Array(x.buffer, x.byteOffset, x.byteLength),
      );
      length = x.length;
    } else if (
      /^(Arguments|ArrayBuffer|DataView|Map|Promise|Set|global)$/.test(tag) ||
      x[Symbol.iterator] !== undefined
    )
      throw unsupported("Deep comparison of " + tag + " values");
    else {
      if (tag === "Date") node.value = x.getTime();
      else if (tag === "RegExp") node.value = String(x);
      else if (tag === "Error") {
        node.name = x.name;
        node.message = plain(x.message, seen);
      } else {
        const value = typeof x.valueOf === "function" ? x.valueOf() : x;
        if (value === null || !/^(object|function)$/.test(typeof value))
          throw unsupported("Deep comparison of boxed values");
      }
      if (
        Object.hasOwn(x, "length") &&
        Number.isSafeInteger(x.length) &&
        (x.length === 0 || (x.length > 0 && "0" in x))
      )
        length = x.length;
    }
    node.list = [];
    if (!node.items)
      for (let i = 0; i < length; i++) node.list.push(plain(x[i], seen));
    node.props = Object.create(null);
    for (const key of enumerableKeys(x)) {
      const index = typeof key === "string" ? Number(key) : NaN;
      if (Number.isInteger(index) && index >= 0 && index < length) continue;
      if (tag === "Error" && (key === "name" || key === "message")) continue;
      node.props[key] = plain(x[key], seen);
    }
    return node;
  }
  function deep(a, b) {
    if (Object.is(a, b)) return true;
    const seen = new Map();
    return equal(plain(a, seen), plain(b, seen), "strict");
  }

  function isSelector(x) {
    return (
      x !== null &&
      typeof x === "object" &&
      (Array.isArray(x) || Object.getPrototypeOf(x) === Object.prototype) &&
      enumerableKeys(x).length > 0
    );
  }
  function pick(actual, selector, parents) {
    if (actual === null || typeof actual !== "object") return actual;
    const result = Array.isArray(selector) ? [] : {};
    for (const key of enumerableKeys(selector)) {
      const value = selector[key];
      if (parents.includes(value))
        throw Error("selector must not contain circular references");
      result[key] = isSelector(value)
        ? pick(actual[key], value, parents.concat([value]))
        : actual[key];
    }
    return result;
  }

  // Each entry holds the position of the optional message and the check.
  const { expect } = api;
  const differs = (a, b) => expect(a).toBe(b);
  const pattern = (text, regex) => {
    if (typeof text !== "string" || !(regex instanceof RegExp))
      throw TypeError("requires a string and a regular expression");
    return expect(text);
  };
  const assertions = {
    is: [2, differs],
    not: [2, (a, b) => expect(a).not.toBe(b)],
    true: [1, (x) => expect(x).toBe(true)],
    false: [1, (x) => expect(x).toBe(false)],
    truthy: [1, (x) => expect(x).toBeTruthy()],
    falsy: [1, (x) => expect(x).toBeFalsy()],
    assert: [1, (x) => expect(x).toBeTruthy()],
    regex: [2, (text, regex) => pattern(text, regex).toMatch(regex)],
    notRegex: [2, (text, regex) => pattern(text, regex).not.toMatch(regex)],
    deepEqual: [
      2,
      (a, b) => {
        if (!deep(a, b)) differs(a, b);
      },
    ],
    notDeepEqual: [
      2,
      (a, b) => {
        if (deep(a, b)) throw Error("values are deeply equal");
      },
    ],
    like: [
      2,
      (actual, selector) => {
        if (!isSelector(selector))
          throw TypeError("selector must be a non-empty object");
        const picked = pick(actual, selector, [selector]);
        if (!deep(picked, selector)) differs(picked, selector);
      },
    ],
  };

  const expectationTypes = {
    any: ["boolean"],
    code: ["string", "number"],
    instanceOf: ["function"],
    message: ["string", "function"],
    name: ["string"],
  };
  function checkExpectations(args) {
    const wanted = args[1];
    if (wanted === undefined) return {};
    if (
      wanted === null ||
      typeof wanted !== "object" ||
      wanted instanceof RegExp ||
      Array.isArray(wanted) ||
      !Object.keys(wanted).length
    )
      throw TypeError("expectations must be a non-empty object");
    for (const key of Object.keys(wanted)) {
      const value = wanted[key];
      if (
        key !== "is" &&
        !(key === "message" && value instanceof RegExp) &&
        !(
          Object.hasOwn(expectationTypes, key) &&
          expectationTypes[key].includes(typeof value)
        )
      )
        throw TypeError("invalid expectation " + key);
    }
    return wanted;
  }
  function checkError(error, wanted) {
    if (!wanted.any && !isError(error))
      throw Error("threw a value that is not an error");
    if (Object.hasOwn(wanted, "is") && error !== wanted.is)
      throw Error("threw a different error: " + error);
    if (wanted.instanceOf && !(error instanceof wanted.instanceOf))
      throw Error("expected an instance of " + wanted.instanceOf.name);
    for (const key of ["name", "code"])
      if (wanted[key] !== undefined) differs(error[key], wanted[key]);
    const { message } = wanted;
    if (typeof message === "string") differs(error.message, message);
    else if (message instanceof RegExp) {
      message.lastIndex = 0;
      if (!message.test(error.message))
        throw Error("expected message to match " + message + ": " + error);
    } else if (message && message(error.message) === false)
      throw Error("message was rejected: " + error);
  }

  async function runAva(title, fn, args) {
    let failure,
      count = 0,
      pending = 0,
      plan = null,
      finishing = false;
    const teardowns = [];
    // Keep the first failure even if the test catches the thrown error.
    const save = (error) => {
      failure ??= { error };
    };
    const pass = () => {
      if (finishing) save(Error("Assertion passed after the test finished"));
      count++;
      return true;
    };
    const fail = (name, message, reason) => {
      const text = typeof message === "string" ? message + ": " : "";
      const error = Error(`t.${name}(): ${text}${reason?.message ?? reason}`);
      // Only frames with a location help. The runtime's own have none.
      if (typeof error.stack === "string")
        error.stack = error.stack
          .split("\n")
          .filter((line) => !line.endsWith("@"))
          .join("\n");
      count++;
      save(error);
      return error;
    };
    const checkMessage = (name, message) => {
      if (message !== undefined && typeof message !== "string")
        throw fail(name, undefined, "the assertion message must be a string");
    };

    const t = { title, context: {} };
    Object.defineProperty(t, "passed", { get: () => !failure });
    for (const [name, [position, check]] of Object.entries(assertions))
      t[name] = (...values) => {
        const message = values[position];
        checkMessage(name, message);
        try {
          check(...values);
        } catch (error) {
          throw fail(name, message, error);
        }
        return pass();
      };
    t.pass = () => pass();
    t.fail = (message) => {
      checkMessage("fail", message);
      throw fail("fail", message, "test failed");
    };
    t.throws = (...values) => {
      const [run, , message] = values;
      checkMessage("throws", message);
      let wanted, result, thrown;
      try {
        if (typeof run !== "function") throw TypeError("requires a function");
        wanted = checkExpectations(values);
      } catch (error) {
        throw fail("throws", message, error);
      }
      try {
        result = run();
      } catch (error) {
        thrown = { error };
      }
      adopt(result);
      try {
        if (!thrown)
          throw Error(
            isPromise(result)
              ? "function returned a promise, use t.throwsAsync()"
              : "function did not throw",
          );
        checkError(thrown.error, wanted);
      } catch (error) {
        throw fail("throws", message, error);
      }
      pass();
      return thrown.error;
    };
    t.notThrows = (run, message) => {
      checkMessage("notThrows", message);
      try {
        if (typeof run !== "function") throw TypeError("requires a function");
        run();
      } catch (error) {
        throw fail("notThrows", message, error);
      }
      return pass();
    };
    // Like AVA, count the assertion now and fail the test if it is not settled
    // by the time the test finishes.
    const track = (promise, ok, bad) => {
      if (finishing) save(Error("Assertion started after the test finished"));
      count++;
      pending++;
      const result = promise.then(ok, bad);
      const done = () => {
        pending--;
      };
      result.then(done, done);
      return result;
    };
    // Observe a rejected input even if the arguments turn out to be invalid.
    const adopt = (input) => {
      if (!isPromise(input)) return input;
      const promise = Promise.resolve(input);
      promise.catch(() => {});
      return promise;
    };
    const start = (name, input, message) => {
      try {
        const promise = typeof input === "function" ? input() : input;
        if (isPromise(promise)) return Promise.resolve(promise);
        throw TypeError("requires a promise or a function returning one");
      } catch (error) {
        throw fail(name, message, error);
      }
    };
    t.throwsAsync = async (...values) => {
      const name = "throwsAsync";
      const input = adopt(values[0]);
      const message = values[2];
      let wanted;
      checkMessage(name, message);
      try {
        wanted = checkExpectations(values);
      } catch (error) {
        throw fail(name, message, error);
      }
      return track(
        start(name, input, message),
        () => {
          throw fail(name, message, "promise did not reject");
        },
        (error) => {
          try {
            checkError(error, wanted);
          } catch (reason) {
            throw fail(name, message, reason);
          }
          return error;
        },
      );
    };
    t.notThrowsAsync = async (value, message) => {
      const name = "notThrowsAsync";
      const input = adopt(value);
      checkMessage(name, message);
      return track(
        start(name, input, message).then(() => {}),
        () => true,
        (error) => {
          throw fail(name, message, error);
        },
      );
    };
    // AVA counts a skipped assertion as passed.
    for (const name of Object.keys(t))
      if (typeof t[name] === "function") t[name].skip = pass;

    t.plan = (n) => {
      if (typeof n !== "number") throw TypeError("Expected a number");
      plan = n;
    };
    t.plan.skip = () => {};
    t.teardown = (callback) => {
      if (finishing || typeof callback !== "function")
        throw fail(
          "teardown",
          undefined,
          finishing
            ? "cannot be used during teardown"
            : unsupported("anything but a function"),
        );
      teardowns.push(callback);
    };
    for (const name of ["log", "snapshot", "timeout", "try"]) {
      t[name] = () => {
        throw fail(name, undefined, unsupported("t." + name));
      };
      t[name].skip = t[name].clear = t[name];
    }

    try {
      const value = fn(t, ...args);
      if (value && typeof value.subscribe === "function")
        throw unsupported("Returning an observable");
      // Settle with AVA's timing, which decides about unawaited assertions.
      if (isPromise(value)) await Promise.resolve(value).catch(save);
    } catch (error) {
      save(error);
    }
    finishing = true;
    if (plan !== null && plan !== count)
      save(Error(`Planned for ${plan} assertions, but got ${count}`));
    if (pending) save(Error("Test finished, but an assertion was not awaited"));
    if (plan === null && !count)
      save(Error("Test finished without running any assertions"));
    for (const callback of teardowns.reverse()) {
      try {
        await callback();
      } catch (error) {
        save(error);
      }
    }
    if (failure) throw failure.error;
  }

  // Titles and order are per file. Without isolation the next file is loaded
  // only after this microtask.
  let file;
  function register(mode, serial, args) {
    if (!file) {
      file = { titles: new Set(), concurrent: false };
      Promise.resolve().then(() => {
        file = undefined;
      });
    }
    args = args.slice();
    const raw = typeof args[0] === "string" ? args.shift() : undefined;
    const implementation = args.shift();
    const fn = implementation?.exec ?? implementation;
    let title = implementation?.title?.(raw, ...args) ?? raw;
    if (mode === "todo" ? implementation : typeof fn !== "function")
      throw TypeError(
        mode === "todo"
          ? "todo tests are not allowed to have an implementation"
          : "Expected an implementation",
      );
    if (typeof title === "string") title = title.trim().replace(/\s+/g, " ");
    if (typeof title !== "string" || (!title && !(mode === "todo" && raw)))
      throw TypeError("Tests must have a title");
    if (file.titles.has(title)) throw Error("Duplicate test title: " + title);
    file.titles.add(title);
    if (mode) return api.test[mode](title);
    // AVA runs all serial tests first, but this runner keeps the source order.
    if (serial && file.concurrent)
      throw unsupported("test.serial() after a concurrent test");
    file.concurrent ||= !serial;
    api.test(title, () => runAva(title, fn, args));
  }
  function chain(serial) {
    const test = (...args) => register(undefined, serial, args);
    test.skip = (...args) => register("skip", serial, args);
    test.todo = (...args) => register("todo", serial, args);
    reject(test, serial ? "test.serial." : "test.", [
      "after",
      "afterEach",
      "before",
      "beforeEach",
      "failing",
      "only",
      "runIf",
      "skipIf",
    ]);
    return test;
  }
  const ava = chain(false);
  ava.serial = chain(true);
  ava.macro = (options) =>
    Object.freeze(
      typeof options === "function"
        ? { exec: options }
        : { exec: options.exec, title: options.title },
    );

  // There are no timers, resources or exits here that a sanitizer could catch.
  const inert = [
    "fn",
    "ignore",
    "name",
    "sanitizeExit",
    "sanitizeOps",
    "sanitizeResources",
  ];
  function denoTest(ignore, [first, second, third]) {
    let options = {},
      name,
      fn;
    if (typeof first === "string") {
      name = first;
      if (typeof second === "function") fn = second;
      else {
        options = second;
        fn = third;
      }
    } else if (typeof first === "function") {
      if (second !== undefined) throw TypeError("Unexpected second argument");
      fn = first;
    } else {
      options = first;
      fn = second ?? options?.fn;
    }
    if (options === null || typeof options !== "object")
      throw TypeError("Deno.test options must be an object");
    if (options.fn != null && options.fn !== fn)
      throw TypeError("Deno.test received two test functions");
    if (name !== undefined && options.name != null)
      throw TypeError("Deno.test received two names");
    if (typeof fn !== "function") throw TypeError("Missing test function");
    name ??= options.name ?? fn.name;
    if (typeof name !== "string" || !name)
      throw TypeError("Deno.test requires a non-empty name");
    for (const key in options) {
      const value = options[key];
      if (
        !inert.includes(key) &&
        !(["only", "repeats", "retry", "timeout"].includes(key) && !value) &&
        !(key === "permissions" && (value ?? "inherit") === "inherit")
      )
        throw unsupported("Deno.test option " + key);
    }
    if (ignore || options.ignore) api.test.skip(name);
    // The runtime rejects callbacks that take the test context.
    else api.test(name, fn);
  }
  const test = (...args) => denoTest(false, args);
  test.ignore = (...args) => denoTest(true, args);
  reject(test, "Deno.test.", [
    "afterAll",
    "afterEach",
    "beforeAll",
    "beforeEach",
    "each",
    "only",
    "sanitizer",
  ]);
  const Deno = new Proxy(
    { test },
    {
      get(target, key) {
        if (typeof key === "symbol" || key in target) return target[key];
        throw unsupported("Deno." + key);
      },
    },
  );
  return { ava, Deno };
}
