// AVA owns its file queue. A passing test and a failing postcondition
// are two separate results. Neither may be folded into the other.
function createAva(api, equal, host) {
  class Unsupported extends Error {}
  // User code catches a sentinel, while attempts expose the original
  // assertion and reporters get the values that made it fail.
  class TestFailure extends Error {
    constructor() {
      super("The test has failed");
      this.name = "TestFailure";
    }
  }
  class AssertionError extends Error {
    constructor(message, assertion, detail, cause) {
      super(message, { cause });
      this.name = "AssertionError";
      this.assertion = assertion;
      this.detail = detail;
    }
    toString() {
      return this.name + ": " + this.detail;
    }
  }
  const unsupported = (name) =>
    new Unsupported(name + " is not supported by the native runner");
  const { setTimeout, clearTimeout } = globalThis;
  // AVA limits the time without progress to ten seconds. Concurrent tests
  // share the host limit, so none may shorten what another still needs.
  let running = 0;
  const progress = () => host.begin(10000, running > 0);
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
  function chunks(bytes) {
    const result = [];
    for (let i = 0; i < bytes.length; i += 4096)
      result.push(String.fromCharCode(...bytes.subarray(i, i + 4096)));
    return result;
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
    else if (tag === "Promise") {
      // The seen map reuses this token for the same object on both sides.
      node.identity = Symbol();
      return node;
    } else if (x instanceof Map)
      node.items = Array.from(x, ([k, v]) => [plain(k, seen), plain(v, seen)]);
    else if (x instanceof Set)
      node.items = Array.from(x, (v) => plain(v, seen));
    else if (x instanceof ArrayBuffer || ArrayBuffer.isView(x)) {
      const bytes =
        x instanceof ArrayBuffer
          ? new Uint8Array(x)
          : new Uint8Array(x.buffer, x.byteOffset, x.byteLength);
      node.items = chunks(bytes);
      length = x.length ?? 0;
    } else if (/^(Arguments|ArrayBuffer|DataView|Map|Set|global)$/.test(tag))
      throw unsupported("Deep comparison of " + tag + " values");
    else {
      if (tag === "Date") node.value = x.getTime();
      else if (tag === "RegExp") node.value = String(x);
      else if (tag === "Error") {
        node.name = x.name;
        node.message = plain(x.message, seen);
      } else {
        const value = typeof x.valueOf === "function" ? x.valueOf() : x;
        if (value === null || !/^(object|function)$/.test(typeof value)) {
          node.value = value;
          node.items = [];
        } else if (x[Symbol.iterator] !== undefined)
          throw unsupported("Deep comparison of custom iterables");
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
  const pattern = (text, regex, negated = false) => {
    if (typeof text !== "string" || !(regex instanceof RegExp))
      throw TypeError("requires a string and a regular expression");
    regex.lastIndex = 0;
    if (regex.test(text) === negated)
      throw Error(
        "expected " +
          JSON.stringify(text) +
          (negated ? " not" : "") +
          " to match " +
          regex,
      );
  };
  const assertions = {
    is: [
      2,
      (a, b) => {
        if (!Object.is(a, b)) differs(a, b);
      },
    ],
    not: [2, (a, b) => expect(a).not.toBe(b)],
    true: [1, (x) => expect(x).toBe(true)],
    false: [1, (x) => expect(x).toBe(false)],
    truthy: [1, (x) => expect(x).toBeTruthy()],
    falsy: [1, (x) => expect(x).toBeFalsy()],
    assert: [1, (x) => expect(x).toBeTruthy()],
    regex: [2, (text, regex) => pattern(text, regex)],
    notRegex: [2, (text, regex) => pattern(text, regex, true)],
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
    if (!(Object.hasOwn(wanted, "any") && wanted.any) && !isError(error))
      throw Error("threw a value that is not an error");
    if (Object.hasOwn(wanted, "is") && error !== wanted.is)
      throw Error("threw a different error: " + error);
    if (wanted.instanceOf && !(error instanceof wanted.instanceOf))
      throw Error("expected an instance of " + wanted.instanceOf.name);
    for (const key of ["name", "code"])
      if (wanted[key] !== undefined && error[key] !== wanted[key])
        throw Error("unexpected " + key + ": " + error[key]);
    const { message } = wanted;
    if (typeof message === "string") differs(error.message, message);
    else if (message instanceof RegExp) {
      message.lastIndex = 0;
      if (!message.test(error.message))
        throw Error("expected message to match " + message + ": " + error);
    } else if (
      message &&
      Reflect.apply(message, wanted, [error.message]) === false
    )
      throw Error("message was rejected: " + error);
  }

  // Setup and postconditions share a cell. Each test and each attempt takes
  // a shallow copy on first read, unless the callback has replaced it first.
  function copy(parent) {
    let bound = false;
    let value;
    return {
      get value() {
        if (!bound) {
          const source = parent.value;
          this.value =
            source !== null && typeof source === "object"
              ? { ...source }
              : source;
        }
        return value;
      },
      set value(next) {
        bound = true;
        value = next;
      },
    };
  }

  function parse(args) {
    const raw = typeof args[0] === "string" ? args.shift() : undefined;
    const implementation = args.shift();
    const fn = implementation?.exec ?? implementation;
    let title = implementation?.title?.(raw, ...args) ?? raw;
    if (title !== undefined && typeof title !== "string")
      throw TypeError("Titles must be strings");
    if (title) title = title.trim().replace(/\s+/g, " ");
    return { title, fn, args, raw };
  }

  // A setup teardown closes over the original t (possibly destructured),
  // but runs as a new hook with its own title, deadline and assertion plan.
  function bindSetup(binding) {
    const t = {
      get title() {
        return binding.active.title;
      },
      get passed() {
        return binding.active.passed;
      },
      get context() {
        return binding.active.context;
      },
      set context(value) {
        binding.active.context = value;
      },
    };
    for (const name of Object.keys(binding.active)) {
      if (name === "context") continue;
      const fn = binding.active[name];
      if (typeof fn !== "function") continue;
      t[name] = (...args) => binding.active[name](...args);
      for (const key of ["skip", "clear"])
        if (fn[key])
          t[name][key] = (...args) => binding.active[name][key](...args);
    }
    return t;
  }

  async function execute(task, ref, { suffix = "", setup, passed } = {}) {
    const { fn, args, hook } = task;
    const title = task.title + suffix;
    const snapshotTitle = task.snapshotTitle ?? title;
    let snapshotIndex = task.snapshotIndex ?? 0;
    const teardowns = [];
    const logs = [];
    let failure, unsupportedFailure, binding;
    let count = 0,
      pending = 0,
      attempts = 0,
      unresolved = 0;
    let plan, timer, period, deadline, timeoutMessage, onTimeout;
    let finishing = false;
    const save = (error) => {
      failure ??= { error };
      if (error instanceof Unsupported) unsupportedFailure ??= error;
    };
    const thrown = (error, message) => {
      if (failure) return;
      if (error instanceof Unsupported) save(error);
      else {
        let detail = "Unprintable thrown value";
        try {
          detail = String(error);
        } catch {}
        save(new AssertionError(message, undefined, detail, error));
      }
    };

    function clear() {
      if (timer !== undefined) clearTimeout(timer);
      timer = deadline = undefined;
    }
    function expire() {
      save(Error(timeoutMessage));
      onTimeout?.();
    }
    function refresh() {
      if (deadline === undefined) return;
      if (host.now() > deadline) expire();
      clearTimeout(timer);
      startTimer();
    }
    // Leave the host limit a second behind, so AVA can report its own timeout.
    function startTimer() {
      host.begin(period + 1000, true);
      deadline = host.now() + period;
      timer = setTimeout(expire, Math.min(period, 2147483647));
    }
    function record() {
      if (finishing) save(Error("Assertion after the test finished"));
      if (unresolved) save(Error("Assertion while an attempt is pending"));
      count++;
      refresh();
    }
    const pass = () => {
      record();
      return true;
    };
    const fail = (name, message, reason, pendingFailure = false) => {
      const text = typeof message === "string" ? message + ": " : "";
      const assertion = `t.${name}()`;
      const error = new AssertionError(
        message ?? (name === "fail" ? "Test failed via \`t.fail()\`" : ""),
        assertion,
        `${assertion}: ${text}${reason?.message ?? reason}`,
        reason,
      );
      if (typeof error.stack === "string")
        error.stack = error.stack
          .split("\n")
          .filter((line) => !line.endsWith("@"))
          .join("\n");
      if (!pendingFailure) record();
      if (reason instanceof Unsupported) unsupportedFailure ??= reason;
      save(error);
      return new TestFailure();
    };
    const checkMessage = (name, message) => {
      if (message !== undefined && typeof message !== "string")
        throw fail(name, undefined, "the assertion message must be a string");
    };
    const t = {
      get title() {
        return title;
      },
      get passed() {
        return hook ? passed : !failure;
      },
      get context() {
        return ref.value;
      },
      set context(value) {
        ref.value = value;
      },
    };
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
      record();
      pending++;
      const result = promise.then(ok, bad);
      const done = () => {
        pending--;
        refresh();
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
          throw fail(name, message, "promise did not reject", true);
        },
        (error) => {
          try {
            checkError(error, wanted);
          } catch (reason) {
            throw fail(name, message, reason, true);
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
          throw fail(name, message, error, true);
        },
      );
    };
    // AVA counts a skipped assertion as passed.
    for (const name of Object.keys(t))
      if (name !== "context" && typeof t[name] === "function")
        t[name].skip = () => {
          record();
        };

    t.plan = (n) => {
      if (typeof n !== "number") throw TypeError("Expected a number");
      plan = n;
    };
    t.plan.skip = () => {};
    t.log = (...values) => {
      if (values.length)
        logs.push(
          values
            .map((v) => (typeof v === "string" ? v : host.show(v)))
            .join(" "),
        );
    };
    t.timeout = (ms, message) => {
      checkMessage("timeout", message);
      if (finishing) return;
      clear();
      period = Number(ms);
      timeoutMessage = message ?? "Test timeout exceeded";
      startTimer();
    };
    t.timeout.clear = clear;
    t.snapshot = (value, options, label) => {
      if (hook) throw fail("snapshot", undefined, "can only be used in tests");
      if (typeof options === "object") {
        const format = options?.formatAsCodeBlock;
        if (
          !options ||
          typeof value !== "string" ||
          ![null, Object.prototype].includes(Object.getPrototypeOf(options)) ||
          Reflect.ownKeys(options).length !== 1 ||
          !Object.hasOwn(options, "formatAsCodeBlock") ||
          !(
            format === true ||
            (typeof format === "string" && format && !/[\n\r`]/.test(format))
          )
        )
          throw fail(
            "snapshot",
            undefined,
            "invalid formatAsCodeBlock options",
          );
      } else label = options;
      checkMessage("snapshot", label);
      if (label === "")
        throw fail("snapshot", undefined, "empty snapshot label");
      let recorded;
      try {
        if (!readSnapshot) {
          const path = host.path();
          const name = path.slice(path.lastIndexOf("/") + 1);
          readSnapshot = host.snapshots(
            snapshotDirectory() + "/" + name + ".snap",
            chunks,
          );
        }
        recorded = readSnapshot(snapshotTitle, snapshotIndex++);
      } catch (error) {
        const reason =
          error?.code === "ENOENT"
            ? unsupported("Recording new AVA snapshots")
            : new Unsupported(error?.message ?? "Invalid AVA snapshot");
        throw fail("snapshot", label, reason);
      }
      try {
        if (!equal(plain(value, new Map()), recorded, "strict"))
          throw Error("Did not match snapshot " + snapshotIndex);
      } catch (error) {
        throw fail("snapshot", label, error);
      }
      return pass();
    };
    t.snapshot.skip = () => {
      snapshotIndex++;
      record();
    };
    t.teardown = (callback) => {
      if (finishing || (hook && !setup)) {
        save(
          Error(
            finishing || hook === "teardown"
              ? "t.teardown() cannot be used during teardown"
              : "t.teardown() is only allowed in tests and setup functions",
          ),
        );
        return;
      }
      if (typeof callback !== "function") {
        const disposable = callback;
        const dispose =
          (Symbol.asyncDispose && disposable?.[Symbol.asyncDispose]) ??
          (Symbol.dispose && disposable?.[Symbol.dispose]);
        if (typeof dispose !== "function")
          throw TypeError("Expected a function or disposable object");
        callback = () => Reflect.apply(dispose, disposable, []);
      }
      if (setup) {
        setup.push({
          title: task.title + " teardown",
          hook: "teardown",
          always: true,
          serial: true,
          args: [],
          fn(next) {
            binding.active = next;
            return callback();
          },
        });
      } else teardowns.push(callback);
    };
    t.try = async (...values) => {
      if (hook) {
        const error = Error("t.try() can only be used in tests");
        save(error);
        throw error;
      }
      const attempt = parse(values);
      if (typeof attempt.fn !== "function")
        throw TypeError("Expected an implementation");
      attempt.title =
        title + " ─ " + (attempt.title || "attempt " + (attempts + 1));
      unique(attempt.title);
      attempts++;
      unresolved++;
      attempt.snapshotTitle = snapshotTitle;
      attempt.snapshotIndex = snapshotIndex;
      const result = await execute(attempt, copy(ref));
      if (result.unsupportedFailure) save(result.unsupportedFailure);
      let decision;
      const finish = (commit, retainLogs) => {
        if (decision === commit) return;
        if (decision !== undefined || finishing) {
          const error = Error(
            finishing
              ? "Attempt completed after the test finished"
              : "Cannot change a committed or discarded attempt",
          );
          save(error);
          throw error;
        }
        decision = commit;
        unresolved--;
        if (retainLogs) logs.push(...result.logs);
        if (commit) {
          count++;
          if (snapshotIndex !== attempt.snapshotIndex)
            save(Error("Cannot commit concurrent snapshot assertions"));
          else snapshotIndex = result.snapshotIndex;
          if (!result.passed) save(result.error);
        }
        refresh();
        if (failure) throw new TestFailure();
      };
      return {
        title: result.title,
        passed: result.passed,
        errors: result.passed ? [] : [result.error],
        logs: result.logs.slice(),
        commit({ retainLogs = true } = {}) {
          finish(true, retainLogs);
        },
        discard({ retainLogs = false } = {}) {
          finish(false, retainLogs);
        },
      };
    };

    const finish = () => {
      if (finishing) return;
      finishing = true;
      if (deadline !== undefined && host.now() > deadline)
        save(Error(timeoutMessage));
      clear();
      if (plan !== undefined && plan !== count)
        save(Error(`Planned for ${plan} assertions, but got ${count}`));
      if (unresolved)
        save(
          Error(
            "Test finished, but not all attempts were committed or discarded",
          ),
        );
      if (pending)
        save(Error("Test finished, but an assertion was not awaited"));
      if (!hook && plan === undefined && !count)
        save(Error("Test finished without running any assertions"));
    };
    progress();
    running++;
    try {
      if (setup) binding = { active: t };
      const context = setup ? bindSetup(binding) : t;
      let value = host.invoke(() =>
        Reflect.apply(fn, null, [context, ...args]),
      );
      if (
        value !== null &&
        typeof value === "object" &&
        typeof value.subscribe === "function"
      ) {
        const observable = value;
        value = new Promise((ok, error) =>
          host.invoke(() =>
            observable.subscribe({ complete: () => ok(), error }),
          ),
        );
      }
      if (isPromise(value)) {
        // Finish on the same promise turn as AVA. An extra await here could
        // incorrectly pass a test that forgot to await a pending assertion.
        await new Promise((resolve) => {
          onTimeout = () => {
            finish();
            resolve();
          };
          Promise.resolve(value)
            .catch((error) =>
              thrown(error, "Rejected promise returned by test"),
            )
            .then(onTimeout);
        });
      }
    } catch (error) {
      thrown(error, "Error thrown in test");
    }
    finish();
    for (const callback of teardowns.reverse()) {
      try {
        await host.invoke(() => callback());
      } catch (error) {
        save(error);
      }
    }
    running--;
    progress();
    // A missing feature must never satisfy a known failure.
    if (task.failing && !unsupportedFailure)
      failure = failure
        ? undefined
        : { error: Error("Test was expected to fail, but succeeded") };
    return {
      title,
      logs,
      snapshotIndex,
      passed: !failure,
      error: failure?.error,
      unsupportedFailure,
    };
  }

  function packageSerial() {
    // Stop at the nearest package boundary, even if it has no AVA options.
    let path = host.path();
    for (let i = path.lastIndexOf("/"); i >= 0; i = path.lastIndexOf("/")) {
      path = path.slice(0, i);
      try {
        return JSON.parse(host.readFile(path + "/package.json"))?.ava?.serial === true;
      } catch (error) {
        if (error.code !== "ENOENT") return false;
      }
    }
    return false;
  }

  let titles, hooks, tests, completion, readSnapshot, serial;

  function reset() {
    serial = packageSerial();
    readSnapshot = undefined;
    titles = new Set();
    hooks = {
      before: [],
      beforeEach: [],
      afterEach: [],
      after: [],
      afterEachAlways: [],
      afterAlways: [],
    };
    tests = [];
    completion = [];
  }
  reset();

  function unique(title) {
    if (titles.has(title)) throw Error("Duplicate test title: " + title);
    titles.add(title);
  }
  function register(flags, values) {
    if (!host.collecting())
      throw Error(
        "AVA tests and hooks must be declared synchronously during collection",
      );
    const task = { ...parse(values), ...flags };
    const { hook, always, skip, todo, raw, fn } = task;
    if (todo) {
      if (fn)
        throw TypeError("todo tests are not allowed to have an implementation");
      if (!raw) throw TypeError("Tests must have a title");
    } else if (typeof fn !== "function")
      throw TypeError("Expected an implementation");
    if (hook) {
      if (skip) return;
      const after = hook.startsWith("after");
      task.title ??=
        hook +
        (always ? ".always" : "") +
        (after ? " postcondition" : " function");
      hooks[hook + (always ? "Always" : "")].push(task);
    } else {
      if (!todo && !task.title) throw TypeError("Tests must have a title");
      unique(task.title);
      if (serial) task.serial = true;
      tests.push(task);
    }
  }

  function registrar(flags) {
    return (...args) => register(flags, args);
  }
  function hookChain(flags) {
    const fn = registrar(flags);
    fn.skip = registrar({ ...flags, skip: true });
    if (!flags.always && flags.hook.startsWith("after"))
      fn.always = hookChain({ ...flags, always: true });
    return fn;
  }
  function chain(flags = {}, disabled = false) {
    const select = (options) =>
      registrar(disabled ? { ...options, skip: true, only: false } : options);
    const test = select(flags);
    test.skip = registrar({ ...flags, skip: true });
    test.only = select({ ...flags, only: true });
    test.skipIf = (value) => chain(flags, disabled || !!value);
    test.runIf = (value) => chain(flags, disabled || !value);
    if (!flags.failing) {
      test.failing = chain({ ...flags, failing: true }, disabled);
      test.todo = registrar({ ...flags, todo: true });
      for (const hook of ["before", "beforeEach", "afterEach", "after"])
        test[hook] = hookChain({ ...flags, hook });
      if (!flags.serial) test.serial = chain({ serial: true }, disabled);
    }
    return test;
  }
  const test = chain();
  test.macro = (options) =>
    Object.freeze(
      typeof options === "function"
        ? { exec: options }
        : { exec: options.exec, title: options.title },
    );
  function snapshotDirectory() {
    const file = host.path();
    const dir = file.slice(0, file.lastIndexOf("/")) || "/";
    const root = process.cwd();
    const parts = dir.startsWith(root + "/")
      ? dir.slice(root.length + 1).split("/")
      : [];
    const suffix = parts.includes("__tests__")
      ? "/__snapshots__"
      : parts.includes("tests") || parts.includes("test")
        ? "/snapshots"
        : "";
    return dir + suffix;
  }
  test.meta = Object.freeze({
    get file() {
      return host.fileURL(host.path());
    },
    get snapshotDirectory() {
      return host.fileURL(snapshotDirectory());
    },
    debugMode: false,
  });
  test.registerCompletionHandler = (handler) => {
    completion.push(handler);
  };

  async function run(report, filter, diagnostic, recordCase) {
    const only = !filter && tests.some((task) => task.only);
    const outcomes = recordCase ? new Map() : undefined;
    const selected = [];
    for (const task of tests) {
      if (only && !task.only) continue;
      if (task.skip || task.todo || (filter && !task.title.includes(filter))) {
        report.skipped++;
        outcomes?.set(task, "skipped");
      } else selected.push(task);
    }
    async function perform(task, ref, options) {
      const result = await execute(task, ref, options);
      for (const line of result.logs) report.logs.push(line);
      if (!result.passed) {
        report.failed++;
        if (!task.hook) outcomes?.set(task, "failed");
        // A hook belongs to the test it runs for, or to the whole file.
        diagnostic(result.title, result.error, task.hook ? (options?.owner ?? []) : [result.title]);
      } else if (!task.hook) {
        report.passed++;
        outcomes?.set(task, "passed");
      }
      return result.passed;
    }

    // Hooks in each uninterrupted run of ordinary declarations overlap.
    // A serial hook is a barrier. Always-hooks and setup teardowns survive
    // earlier failures and receive a fresh plan.
    async function phase(tasks, ref, options) {
      let ok = true;
      for (let i = 0; i < tasks.length; ) {
        const first = tasks[i++];
        if (!ok && !first.always) break;
        if (first.serial) {
          if (!(await perform(first, ref, options))) ok = false;
        } else {
          const group = [perform(first, ref, options)];
          while (i < tasks.length && !tasks[i].serial)
            group.push(perform(tasks[i++], ref, options));
          if (!(await Promise.all(group)).every(Boolean)) ok = false;
        }
      }
      return ok;
    }

    const root = { value: {} };
    async function runTest(task) {
      const ref = copy(root);
      const suffix = " for " + task.title;
      const owner = [task.title];
      const setup = [];
      let ok = await phase(hooks.beforeEach, ref, { setup, suffix, owner });
      const passed = ok && (await perform(task, ref));
      if (passed) ok = await phase(hooks.afterEach, ref, { suffix, owner, passed });
      const always = await phase(hooks.afterEachAlways, ref, {
        suffix,
        owner,
        passed,
      });
      const cleaned = await phase(setup.reverse(), ref, { suffix, owner });
      return passed && ok && always && cleaned;
    }
    if (selected.length) {
      const setup = [];
      if (await phase(hooks.before, root, { setup })) {
        for (const task of selected) if (task.serial) await runTest(task);
        const results = await Promise.all(
          selected.filter((task) => !task.serial).map(runTest),
        );
        if (results.every(Boolean)) await phase(hooks.after, root);
      }
      await phase(hooks.afterAlways, root);
      await phase(setup.reverse(), root);
    }
    for (const handler of completion) {
      progress();
      await host.invoke(() => handler());
    }
    if (recordCase) {
      for (const task of tests) {
        const status = outcomes.get(task);
        if (status) recordCase([task.title], status);
      }
    }
  }
  return {
    test,
    run,
    reset,
    get hasTests() {
      return tests.length > 0;
    },
  };
}
