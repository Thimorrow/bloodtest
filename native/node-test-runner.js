// node:test registers suites up front but creates subtests while their parent
// is running. Count the actual tests, including their parents, in the file
// report. A rejected child fails the parent without rejecting await t.test().
function createNodeRunner(host, assert, errors) {
  "use strict";
  const { unsupported, trap, invalid } = errors;
  const { setTimeout, clearTimeout } = globalThis;
  const { filter, log, diagnostic } = host;
  const active = [];
  const custom = new Map();
  const waiting = new WeakSet();
  const states = new WeakMap();
  let root, collecting, invoking, report, fileError;
  let waitingForPlan = 0;
  // An explicit context is always unambiguous. Native async continuation
  // jobs do not expose their originating Promise in JavaScriptCore, so do
  // not guess a global current context while sibling jobs overlap.
  function current() {
    if (invoking) return invoking;
    const frame = active[active.length - 1];
    if (active.length < 2) return frame;
    for (const other of active) {
      let ancestor = frame.target;
      while (ancestor && ancestor !== other.target) ancestor = ancestor.parent;
      if (!ancestor) return;
    }
    return frame;
  }
  const call = host.invoke ?? ((fn) => fn());
  let tracker, fileMock;
  function createTracker() {
    return (tracker ??= host.mocks(errors))();
  }

  function violate(error) {
    const target = current()?.target;
    if (target) target.violation ??= error;
    else fileError ??= error;
  }
  function count(n) {
    if (typeof n !== "number") throw invalid("count", "of type number", n);
    if (!Number.isInteger(n) || n < 0 || n > 0xffffffff)
      throw Object.assign(RangeError("count must be a non-negative integer"), {
        code: "ERR_OUT_OF_RANGE",
      });
    return n;
  }
  function duration(n, name) {
    if (typeof n !== "number") throw invalid(name, "a number", n);
    if (n < 0 || Number.isNaN(n))
      throw Object.assign(RangeError(name + " must be non-negative"), {
        code: "ERR_OUT_OF_RANGE",
      });
    return n;
  }
  function setPlan(row, n, options = {}) {
    count(n);
    if (row.plan) throw Error("cannot set plan more than once");
    if (!options || typeof options !== "object" || Array.isArray(options))
      throw invalid("options", "of type object", options);
    const { wait = false } = options;
    if (typeof wait !== "boolean") {
      if (typeof wait !== "number")
        throw Object.assign(
          TypeError(
            'The "options.wait" property must be one of type boolean or number. Received type ' +
              typeof wait,
          ),
          { code: "ERR_INVALID_ARG_TYPE" },
        );
      if (!(wait >= 0 && wait <= 2147483647))
        throw Object.assign(RangeError("options.wait is out of range"), {
          code: "ERR_OUT_OF_RANGE",
        });
    }
    row.plan = { expected: n, actual: 0, wait };
  }
  function increment(row) {
    const p = row.plan;
    if (p && ++p.actual >= p.expected) p.resolve?.();
  }
  async function checkPlan({ plan: p }) {
    if (p.wait && p.actual < p.expected) {
      let timer;
      host.begin(p.wait === true ? 0 : p.wait + 1000, true);
      waitingForPlan++;
      try {
        await new Promise((resolve) => {
          p.resolve = resolve;
          if (p.wait !== true) timer = setTimeout(resolve, p.wait);
        });
        if (p.thrown) throw p.thrown.error;
        if (p.actual < p.expected)
          throw Error(
            "plan timed out after " +
              p.wait +
              "ms with " +
              p.actual +
              " assertions when expecting " +
              p.expected,
          );
      } finally {
        waitingForPlan--;
        p.resolve = undefined;
        if (timer !== undefined) clearTimeout(timer);
      }
    }
    if (p.actual !== p.expected)
      throw Error(
        "plan expected " + p.expected + " assertions but received " + p.actual,
      );
  }

  function assertions(row) {
    const methods = Object.create(null);
    const add = (name, fn) => {
      methods[name] = (...args) => {
        increment(row);
        return Reflect.apply(fn, row.context, args);
      };
    };
    for (const [name, fn] of Object.entries(assert))
      if (!["strict", "Assert", "AssertionError", "CallTracker"].includes(name))
        add(name, fn);
    methods.snapshot = trap("assert.snapshot");
    methods.fileSnapshot = trap("assert.fileSnapshot");
    for (const [name, fn] of custom) add(name, fn);
    return methods;
  }
  class SuiteContext {
    constructor(row) {
      states.set(this, row);
    }
    get name() {
      return states.get(this).name;
    }
    get fullName() {
      return states.get(this).fullName;
    }
    get filePath() {
      const file = states.get(this).file;
      if (!file) throw unsupported("Test file path");
      return file;
    }
    get passed() {
      return states.get(this).passed;
    }
    get signal() {
      const row = states.get(this);
      if (!row.controller) {
        row.controller = new AbortController();
        if (row.closed) row.controller.abort();
      }
      return row.controller.signal;
    }
    get attempt() {
      return 0;
    }
    diagnostic(message) {
      log(String(message));
    }
    log(message, data) {
      if (data === undefined) log(String(message));
      else log(String(message), data);
    }
  }
  class TestContext extends SuiteContext {
    get error() {
      return states.get(this).error;
    }
    get tags() {
      return states.get(this).tags;
    }
    get workerId() {
      return 1;
    }
    get assert() {
      const row = states.get(this);
      return (row.assertions ??= assertions(row));
    }
    get mock() {
      const row = states.get(this);
      return (row.mock ??= createTracker());
    }
    plan(n, options) {
      setPlan(states.get(this), n, options);
    }
    skip() {
      states.get(this).skip = true;
    }
    todo() {
      states.get(this).todo = true;
    }
    runOnly(enabled) {
      if (typeof enabled !== "boolean")
        throw invalid("shouldRunOnlyTests", "a boolean", enabled);
      // The command is equivalent to node --test without --test-only.
      if (enabled)
        log(
          "'only' and 'runOnly' require the --test-only command-line option.",
        );
    }
    test(...args) {
      return register(states.get(this), false, {}, args);
    }
    before(fn, options) {
      addHook(states.get(this), "before", fn, options);
    }
    after(fn, options) {
      addHook(states.get(this), "after", fn, options);
    }
    beforeEach(fn, options) {
      addHook(states.get(this), "beforeEach", fn, options);
    }
    afterEach(fn, options) {
      addHook(states.get(this), "afterEach", fn, options);
    }
    async waitFor(condition, { interval = 50, timeout = 1000 } = {}) {
      if (typeof condition !== "function")
        throw invalid("condition", "a function", condition);
      duration(interval, "interval");
      duration(timeout, "timeout");
      let timer, poll, cause, expired;
      const limit = new Promise((_, reject) => {
        timer = setTimeout(() => {
          expired = Error("waitFor() timed out", { cause });
          reject(expired);
        }, timeout);
      });
      try {
        for (;;) {
          try {
            // A false return value still means the condition did not throw.
            return await Promise.race([condition(), limit]);
          } catch (error) {
            if (expired && error === expired) throw error;
            cause = error;
          }
          await Promise.race([
            new Promise((resolve) => {
              poll = setTimeout(resolve, interval);
            }),
            limit,
          ]);
        }
      } finally {
        clearTimeout(timer);
        clearTimeout(poll);
      }
    }
  }

  function item(parent, suite, name, fn, options) {
    const row = {
      parent,
      suite,
      fn,
      name,
      options,
      file: host.path(),
      fullName:
        parent && parent !== root ? parent.fullName + " > " + name : name,
      passed: false,
      error: null,
      failed: false,
      skip: options.skip !== undefined && options.skip !== false,
      todo:
        parent?.todo || (options.todo !== undefined && options.todo !== false),
      timeout: options.timeout ?? parent?.timeout,
      concurrency: options.concurrency ?? parent?.concurrency ?? false,
      tags: [...new Set([...(parent?.tags ?? []), ...(options.tags ?? [])])],
      hooks: { before: [], after: [], beforeEach: [], afterEach: [] },
      children: [],
      cursor: 0,
      failures: 0,
    };
    row.context =
      suite && parent ? new SuiteContext(row) : new TestContext(row);
    if (options.plan !== undefined) setPlan(row, options.plan);
    return row;
  }
  function reset() {
    try {
      try {
        root?.mock?.reset();
      } finally {
        fileMock?.reset();
      }
    } finally {
      root = item(null, true, "<root>", null, {});
      collecting = root;
      active.length = 0;
      invoking = report = fileError = undefined;
      custom.clear();
    }
  }
  reset();

  function callback(fn, scope) {
    if (typeof fn !== "function")
      throw unsupported(scope + " without a callback function");
    if (Object.prototype.toString.call(fn).endsWith("GeneratorFunction]"))
      throw unsupported(scope + " with a generator callback");
  }
  function validate(options, hook = false) {
    if (
      typeof options !== "object" ||
      options === null ||
      Array.isArray(options)
    )
      throw unsupported("Invalid options");
    for (const [key, value] of Object.entries(options)) {
      if (value === undefined) continue;
      if (key === "timeout") duration(value, key);
      else if (key === "signal" && value instanceof AbortSignal) continue;
      else if (
        !hook &&
        ["skip", "todo"].includes(key) &&
        ["boolean", "string"].includes(typeof value)
      )
        continue;
      else if (
        !hook &&
        ["only", "expectFailure"].includes(key) &&
        typeof value === "boolean"
      )
        continue;
      else if (
        !hook &&
        key === "concurrency" &&
        (typeof value === "boolean" ||
          (Number.isSafeInteger(value) && value >= 1))
      )
        continue;
      else if (!hook && key === "plan") count(value);
      else if (
        !hook &&
        key === "tags" &&
        Array.isArray(value) &&
        value.every((x) => typeof x === "string")
      )
        continue;
      else throw unsupported("Test option " + key);
    }
  }
  function addHook(scope, kind, fn, options = {}) {
    if (!scope || scope.closed)
      throw unsupported(kind + " after the test finished");
    callback(fn, kind);
    validate(options, true);
    const entry = { fn, options };
    if (kind === "before" && !scope.suite) {
      // t.before starts immediately. A child waits for all pending setup.
      const setup = () => invoke(scope, scope, entry);
      scope.setup = (scope.setup ? scope.setup.then(setup) : setup()).catch(
        (error) => {
          fail(scope, error, "before");
        },
      );
    } else scope.hooks[kind].push(entry);
  }
  function scope() {
    if (collecting && (host.collecting() || collecting !== root))
      return collecting;
    const frame = current();
    if (frame) return frame.owner;
    throw unsupported("Registration after collection");
  }
  function register(parent, suite, forced, args) {
    if (parent.closed || parent.ending)
      throw unsupported("Subtest after parent completion");
    if (current()?.hook && !collecting)
      throw unsupported("New tests inside a hook");
    let name = typeof args[0] === "string" ? args.shift() : "";
    const raw = typeof args[0] === "function" ? undefined : args.shift();
    validate(raw ?? {});
    const options = { ...raw, ...forced };
    const fn = args.shift();
    if (args.length) throw unsupported("Test with extra arguments");
    name ||= (typeof fn === "function" && fn.name) || "<anonymous>";
    const row = item(parent, suite, name, fn, options);
    if (!row.skip && !(row.todo && !fn)) callback(fn, "test");
    if (suite && !parent.suite)
      throw unsupported("Suite inside a running test");
    if (
      suite &&
      (options.expectFailure || options.plan !== undefined || options.signal)
    )
      throw unsupported("Suite with expectFailure, plan or signal");
    if (options.only)
      log("'only' and 'runOnly' require the --test-only command-line option.");
    parent.children.push(row);
    if (suite && !row.skip && fn) {
      // Async suites are collected one at a time after the module has run,
      // so registrations after await keep their original suite.
      if (Object.prototype.toString.call(fn) === "[object AsyncFunction]")
        row.deferred = true;
      else {
        const previous = collecting;
        collecting = row;
        try {
          const newContext = new SuiteContext(row);
          const value = fn.call(newContext, newContext);
          if (typeof value?.then === "function" && !waiting.has(value)) {
            Promise.resolve(value).catch(() => {});
            throw unsupported("Thenable returned by synchronous suite");
          }
        } catch (error) {
          row.buildError = { error };
        } finally {
          collecting = previous;
        }
      }
    }
    const result =
      parent.suite && parent !== root
        ? Promise.resolve()
        : new Promise((resolve) => {
            row.resolve = resolve;
          });
    waiting.add(result);
    if (!parent.suite) {
      increment(parent);
      drain(parent);
    }
    return result;
  }
  function registrar(suite, forced = {}) {
    return (...args) => register(scope(), suite, forced, args);
  }
  const test = registrar(false),
    describe = registrar(true);
  for (const [fn, suite] of [
    [test, false],
    [describe, true],
  ])
    for (const key of ["skip", "todo", "only", "expectFailure"])
      fn[key] = registrar(suite, { [key]: true });
  Object.assign(test, {
    it: test,
    test,
    describe,
    suite: describe,
    getTestContext() {
      const currentFrame = current();
      if (!currentFrame && active.length)
        throw unsupported("getTestContext across concurrent async callbacks");
      return (
        currentFrame?.owner.context ??
        (collecting !== root ? collecting?.context : undefined)
      );
    },
    assert: {
      register(name, fn) {
        if (typeof name !== "string") throw invalid("name", "a string", name);
        if (typeof fn !== "function") throw invalid("fn", "a function", fn);
        custom.set(name, fn);
      },
    },
  });
  for (const kind of ["before", "after", "beforeEach", "afterEach"])
    test[kind] = (fn, options) => addHook(scope(), kind, fn, options);
  Object.defineProperty(test, "mock", {
    enumerable: true,
    get: () => (fileMock ??= createTracker()),
  });
  for (const key of ["snapshot", "run"]) test[key] = trap("test." + key);

  // Route synchronous exceptions from real timer callbacks to the test or
  // hook that scheduled them. A late exception must still reach the host.
  function captureTimer(fn) {
    const frame = current();
    if (!frame) return fn;
    return function (...args) {
      const previous = invoking;
      invoking = frame;
      try {
        return Reflect.apply(fn, this, args);
      } catch (error) {
        const { target } = frame;
        if (target.closed) throw error;
        if (frame.reject) frame.reject(error);
        else if (target.plan?.resolve) {
          target.plan.thrown = { error };
          target.plan.resolve();
        } else throw error;
      } finally {
        invoking = previous;
      }
    };
  }

  // The host timer references are captured before user code can mock Date
  // or replace global timers. A callback and a promise cannot share a test.
  async function invoke(owner, target, entry) {
    const { fn, options } = entry;
    const frame = { owner, target, hook: entry !== target };
    const priorViolation = target.violation;
    const previous = invoking;
    let timer,
      cancel,
      value,
      done,
      completion,
      called = false;
    const { signal } = options;
    const timeout = entry === target ? target.timeout : options.timeout;
    const context =
      target.suite && target !== root
        ? new SuiteContext(target)
        : target.context;
    const races = [];
    if (signal?.aborted) throw signal.reason;
    if (signal)
      races.push(
        new Promise((_, reject) => {
          cancel = () => reject(signal.reason);
          signal.addEventListener("abort", cancel, { once: true });
        }),
      );
    if (Number.isFinite(timeout))
      races.push(
        new Promise((_, reject) => {
          timer = setTimeout(
            () => reject(Error("test timed out after " + timeout + "ms")),
            timeout,
          );
        }),
      );
    if (fn.length > 1) {
      completion = new Promise((resolve, reject) => {
        done = (error) => {
          if (called) {
            const duplicate = Error("callback invoked multiple times");
            if (target.closed) throw duplicate;
            target.violation ??= duplicate;
            return;
          }
          called = true;
          if (error) reject(error);
          else resolve();
        };
      });
      // A synchronous throw or a second completion channel wins here.
      completion.catch(() => {});
    }
    // Node has no default timeout, so the host limit applies. Otherwise leave
    // it a second behind the runner's own timer. Parents and siblings overlap.
    host.begin(Number.isFinite(timeout) ? timeout + 1000 : 0, active.length > 0);
    active.push(frame);
    try {
      invoking = frame;
      try {
        value = call(() =>
          done ? fn.call(context, context, done) : fn.call(context, context),
        );
      } finally {
        invoking = previous;
      }
      if (done && typeof value?.then === "function") {
        Promise.resolve(value).catch(() => {});
        throw Error("passed a callback but also returned a Promise");
      }
      if (done || (value != null && typeof value.then === "function"))
        races.push(
          new Promise((_, reject) => {
            frame.reject = reject;
          }),
        );
      if (races.length) await Promise.race([...races, completion ?? value]);
      if (target.violation && target.violation !== priorViolation)
        throw target.violation;
    } finally {
      frame.reject = undefined;
      active.splice(active.indexOf(frame), 1);
      if (timer !== undefined) clearTimeout(timer);
      if (cancel) signal.removeEventListener("abort", cancel);
    }
  }
  function fail(row, error, phase) {
    if (!row.failed) row.error = error;
    row.failed = true;
    row.passed = false;
    if ((!row.skip && !row.todo) || row.violation)
      diagnostic(row.fullName + (phase ? " (" + phase + ")" : ""), error);
  }
  async function hooks(owner, target, kind) {
    for (const entry of owner.hooks[kind]) {
      try {
        await invoke(owner, target, entry);
      } catch (error) {
        fail(target, error, kind);
        if (kind.startsWith("before")) break;
      }
    }
  }
  async function build(suite) {
    if (suite.deferred) {
      collecting = suite;
      try {
        const context = new SuiteContext(suite);
        await call(() => suite.fn.call(context, context));
      } catch (error) {
        suite.buildError = { error };
      } finally {
        collecting = root;
      }
    }
    for (const child of suite.children) if (child.suite) await build(child);
  }
  async function executeTest(row) {
    const chain = [];
    for (let ancestor = row.parent; ancestor; ancestor = ancestor.parent)
      chain.push(ancestor);
    for (let i = chain.length - 1; i >= 0 && !row.failed; i--)
      if (chain[i].hooks.beforeEach.length)
        await hooks(chain[i], row, "beforeEach");
    if (!row.failed) {
      let thrown = false,
        reason;
      try {
        if (row.fn) await invoke(row, row, row);
      } catch (error) {
        thrown = true;
        reason = error;
      }
      if (row.setup) await row.setup;
      if (row.pending) await row.pending;
      if (!thrown && row.plan) {
        try {
          await checkPlan(row);
        } catch (error) {
          thrown = true;
          reason = error;
        }
      }
      if (row.violation) fail(row, row.violation);
      else if (row.options.expectFailure) {
        if (!thrown) fail(row, Error("test was expected to fail but passed"));
        else row.error = reason;
      } else if (thrown) fail(row, reason);
      row.passed = !row.failed;
    }
    row.ending = true;
    for (const owner of chain)
      if (owner.hooks.afterEach.length) await hooks(owner, row, "afterEach");
    if (row.hooks.after.length) await hooks(row, row, "after");
    if (row.mock) {
      try {
        row.mock.reset();
      } catch (error) {
        fail(row, error, "mock.reset");
      }
    }
    if (row.failures && !row.failed)
      fail(
        row,
        Error(
          row.failures +
            (row.failures === 1 ? " subtest failed" : " subtests failed"),
        ),
      );
    if ((row.skip || row.todo) && !row.violation) {
      report.skipped++;
      row.outcome = "skipped";
    } else if (row.failed) {
      report.failed++;
      row.outcome = "failed";
    } else {
      report.passed++;
      row.outcome = "passed";
    }
  }
  function cancelled(row) {
    if (row.suite) {
      for (const child of row.children) cancelled(child);
    } else if (
      row.skip ||
      row.todo ||
      (filter && !row.fullName.includes(filter))
    ) {
      report.skipped++;
      row.outcome = "skipped";
    } else {
      report.failed++;
      row.outcome = "failed";
    }
    row.resolve?.();
  }
  async function executeSuite(row) {
    if (row.buildError) fail(row, row.buildError.error);
    else if (row.hooks.before.length) await hooks(row, row, "before");
    if (row.failed) for (const child of row.children) cancelled(child);
    else await drain(row);
    if (row === root) row.passed = !row.failed && !row.failures;
    if (row.hooks.after.length) await hooks(row, row, "after");
    if (row.failed && (!row.todo || row.violation)) root.suiteFailure = true;
    if (row.failures) row.failed = true;
  }
  async function execute(row) {
    try {
      if (
        row.skip ||
        (!row.suite && filter && !row.fullName.includes(filter))
      ) {
        if (!row.suite) {
          report.skipped++;
          row.outcome = "skipped";
        }
        return;
      }
      if (row.suite) await executeSuite(row);
      else await executeTest(row);
      if (row.failed && ((!row.skip && !row.todo) || row.violation))
        row.parent.failures++;
    } finally {
      row.closed = true;
      row.controller?.abort();
      row.resolve?.();
    }
  }
  // Registration can append children while earlier ones are still pending.
  // Fill free slots on registration and on completion. The parent's Promise
  // covers every child, including children started without awaiting t.test.
  function drain(parent) {
    if (parent.pending) {
      if (parent.pump) parent.pump();
      return parent.pending;
    }
    const limit =
      parent.concurrency === true ? Infinity : parent.concurrency || 1;
    let running = 0,
      finish,
      reject;
    const pending = (parent.pending = new Promise((ok, fail) => {
      finish = ok;
      reject = fail;
    }));
    function pump() {
      while (running < limit && parent.cursor < parent.children.length) {
        const child = parent.children[parent.cursor++];
        if (parent.failed) {
          cancelled(child);
          continue;
        }
        running++;
        execute(child).then(() => {
          running--;
          pump();
        }, reject);
      }
      if (!running) {
        parent.pending = parent.pump = undefined;
        finish();
      }
    }
    function start() {
      parent.pump = pump;
      pump();
    }
    if (parent.setup) parent.setup.then(start, reject);
    else start();
    return pending;
  }
  return {
    test,
    reset,
    violate,
    captureTimer,
    get waitingForPlan() {
      return waitingForPlan !== 0;
    },
    get registered() {
      return root.children.length > 0 || !!fileError;
    },
    async run(result, recordCase) {
      report = result;
      // Preserve the empty-selection error for other frameworks and filters.
      const onlyNode =
        !filter && !report.skipped && !report.passed && !report.failed;
      // In shared mode reset() ran while the previous file was current.
      root.file = host.path();
      await build(root);
      collecting = undefined;
      await executeSuite(root);
      if (recordCase) {
        const titlesOf = (row) => {
          const names = [];
          for (let at = row; at && at !== root; at = at.parent)
            names.push(at.name);
          return names.reverse();
        };
        const emit = (node) => {
          for (const child of node.children) {
            if (child.outcome) recordCase(titlesOf(child), child.outcome);
            if (child.children.length) emit(child);
          }
        };
        emit(root);
      }
      if (fileError) {
        diagnostic("node:test", fileError);
        report.failed++;
      }
      // Suite-only errors have no leaf to count but must fail the process.
      if (root.suiteFailure && !report.failed) report.failed++;
      if (onlyNode && report.skipped && !report.passed && !report.failed)
        report.node_pending = true;
      root.closed = true;
      root.controller?.abort();
    },
  };
}
