// Mocha shares the native collector and assertion tracker. It has distinct
// execution rules: run direct tests before child suites, stop at the owner of
// a failing hook and filter exclusives after the entire file has registered.
function createMocha({
  current,
  describe: group,
  file,
  invoke,
  diagnostic,
  filter,
  now,
  begin,
  state,
  schedule,
  cancel,
}) {
  const pending = Symbol("pending");
  const groups = new WeakMap();
  let registered = false;

  function validate(fn, args) {
    if (typeof fn !== "function" || fn.length > args)
      throw TypeError(
        args
          ? "Mocha requires a function with at most one done argument"
          : "Mocha requires a synchronous suite callback without arguments",
      );
    if (Object.prototype.toString.call(fn).endsWith("GeneratorFunction]"))
      throw TypeError("Generator callbacks are unsupported");
  }

  function duration(value) {
    if (typeof value === "number" && Number.isFinite(value)) return value;
    if (typeof value === "string") {
      const match =
        /^(-?(?:\d+)?\.?\d+)\s*(ms|msecs?|milliseconds?|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|w|weeks?|y|yrs?|years?)?$/i.exec(
          value,
        );
      if (match) {
        const unit = (match[2] || "ms").toLowerCase();
        const scale = /^(ms|millisecond)/.test(unit)
          ? 1
          : {
              s: 1000,
              m: 60000,
              h: 3600000,
              d: 86400000,
              w: 604800000,
              y: 31557600000,
            }[unit[0]];
        return Number(match[1]) * scale;
      }
    }
    throw TypeError("Expected a time in milliseconds or a duration string");
  }

  class Entry {
    constructor(title, parent) {
      if (typeof title !== "string") throw TypeError("Mocha requires a title");
      this.title = title;
      this.parent = parent;
      this.file = parent ? file() : undefined;
      this._timeout = parent ? parent.timeout() : 2000;
      this._slow = parent ? parent.slow() : 75;
      this._retries = parent ? parent.retries() : -1;
      this.pending = false;
    }
    titlePath() {
      const path = this.parent ? this.parent.titlePath() : [];
      if (this.type || this.title) path.push(this.title);
      return path;
    }
    fullTitle() {
      return this.titlePath().join(" ");
    }
    isPending() {
      return this.pending || !!this.parent?.isPending();
    }
    timeout(value) {
      if (!arguments.length) return this._timeout;
      const ms = duration(value);
      this._timeout = ms <= 0 || ms >= 2147483647 ? 0 : ms;
      this._reset?.();
      return this;
    }
    slow(value) {
      if (!arguments.length) return this._slow;
      this._slow = duration(value);
      return this;
    }
    retries(count) {
      if (!arguments.length) return this._retries;
      if (!Number.isSafeInteger(count) || count < -1)
        throw TypeError("Expected an integer number of retries");
      this._retries = count;
      return this;
    }
  }

  class Context {
    runnable() {
      return this._runnable;
    }
    skip() {
      this.test.skip();
    }
    timeout(...args) {
      if (!args.length) return this.test.timeout();
      this.test.timeout(...args);
      return this;
    }
    slow(...args) {
      if (!args.length) return this.test.slow();
      this.test.slow(...args);
      return this;
    }
    retries(...args) {
      if (!args.length) return this.test.retries();
      this.test.retries(...args);
      return this;
    }
  }

  class Suite extends Entry {
    constructor(title, parent) {
      super(title, parent);
      this.root = !parent;
      this.ctx = parent ? Object.create(parent.ctx) : new Context();
      this.suites = [];
      this.tests = [];
    }
    timeout(value) {
      if (!arguments.length) return super.timeout();
      super.timeout(value);
      // A chain after describe() overrides nested tests already collected.
      for (const test of this.tests) test.timeout(this._timeout);
      for (const suite of this.suites) suite.timeout(this._timeout);
      return this;
    }
    total() {
      return this.suites.reduce(
        (n, child) => n + child.total(),
        this.tests.length,
      );
    }
  }

  class Runnable extends Entry {
    constructor(title, parent, fn, type) {
      super(title, parent);
      this.type = type;
      this.fn = fn;
      this.body = fn ? String(fn) : "";
      this.async = fn?.length || 0;
      this.sync = !this.async;
      this.ctx = parent.ctx;
      this.pending = !fn;
      this._currentRetry = 0;
    }
    skip() {
      this.pending = true;
      throw pending;
    }
    isFailed() {
      return this.state === "failed" && !this.isPending();
    }
    isPassed() {
      return this.state === "passed" && !this.isPending();
    }
    currentRetry() {
      return this._currentRetry;
    }
    retriedTest() {
      return this._retriedTest;
    }
    error(err) {
      if (arguments.length) this._error = err;
      else {
        const value = this._error;
        this._error = null;
        return value;
      }
    }
  }

  function suiteFor(node) {
    let suite = groups.get(node);
    if (!suite) {
      suite = new Suite("", null);
      groups.set(node, suite);
    }
    return suite;
  }

  function collect() {
    const node = current();
    registered = true;
    return suiteFor(node);
  }

  function defineSuite(title, fn, skip, only) {
    const parent = collect();
    if (!skip || fn !== undefined) validate(fn, 0);
    const suite = new Suite(title, parent);
    suite.pending = skip;
    suite.only = only;
    parent.suites.push(suite);
    group(title, () => {
      groups.set(current(), suite);
      return fn?.call(suite);
    });
    return suite;
  }

  function defineTest(title, fn, only) {
    const parent = collect();
    if (parent.isPending()) fn = undefined;
    if (fn != null) validate(fn, 1);
    const item = new Runnable(title, parent, fn, "test");
    item.only = only;
    parent.tests.push(item);
    current().items.push({ mochaTest: item });
    return item;
  }

  const phases = {
    beforeAll: "before all",
    beforeEach: "before each",
    afterEach: "after each",
    afterAll: "after all",
  };
  function makeHook(suite, phase, title, fn) {
    const label = '"' + phases[phase] + '" hook' + (title ? ": " + title : "");
    const hook = new Runnable(label, suite, fn, "hook");
    hook.originalTitle = label;
    return hook;
  }
  function defineHook(phase) {
    return (title, fn) => {
      const suite = collect();
      if (suite.isPending()) return suite;
      if (typeof title === "function") {
        fn = title;
        title = fn.name;
      }
      validate(fn, 1);
      const hook = makeHook(suite, phase, title, fn);
      current()[phase].push(hook);
      return hook;
    };
  }
  const describe = (title, fn) => defineSuite(title, fn, false, false);
  describe.skip = (title, fn) => defineSuite(title, fn, true, false);
  describe.only = (title, fn) => defineSuite(title, fn, false, true);
  const it = (title, fn) => defineTest(title, fn, false);
  it.skip = (title) => defineTest(title, undefined, false);
  it.only = (title, fn) => defineTest(title, fn, true);
  const before = defineHook("beforeAll"),
    after = defineHook("afterAll");
  const beforeEach = defineHook("beforeEach"),
    afterEach = defineHook("afterEach");
  const api = {
    describe,
    context: describe,
    xdescribe: describe.skip,
    xcontext: describe.skip,
    it,
    specify: it,
    xit: it.skip,
    xspecify: it.skip,
    before,
    after,
    beforeEach,
    afterEach,
    suite: describe,
    test: it,
    suiteSetup: before,
    suiteTeardown: after,
    setup: beforeEach,
    teardown: afterEach,
  };

  // Imports and the unqualified globals can be mixed in one file. Preserve
  // the actual registration order of each kind, including unqualified it().
  function gather(node, parent, prefix) {
    const suite = suiteFor(node);
    if (parent && suite.root) {
      suite.root = false;
      suite.title = node.name.slice(prefix.length, -3);
      suite.parent = parent;
      suite.file = file();
      Object.setPrototypeOf(suite.ctx, parent.ctx);
    }
    suite.pending ||= node.skip;
    suite.suites = [];
    suite.tests = [];
    for (const item of node.items) {
      if (item.items) suite.suites.push(gather(item, suite, node.name));
      else
        suite.tests.push(
          item.mochaTest ??
            new Runnable(
              item.name.slice(node.name.length),
              suite,
              item.fn,
              "test",
            ),
        );
    }
    for (const phase of Object.keys(phases)) {
      suite[phase] = node[phase].map((hook) =>
        hook instanceof Runnable
          ? hook
          : makeHook(suite, phase, hook.name, hook),
      );
    }
    suite.focus =
      suite.tests.some((t) => t.only) ||
      suite.suites.some((s) => s.only || s.focus);
    return suite;
  }
  function select(suite, report, recorded) {
    // A direct it.only takes precedence over nested describe.only. Tests
    // removed by .only are outside the run, not pending tests.
    if (suite.focus) {
      suite.tests = suite.tests.filter((t) => t.only);
      suite.suites = suite.tests.length
        ? []
        : suite.suites.filter((s) => s.only || s.focus);
    }
    if (filter) {
      suite.tests = suite.tests.filter((t) => {
        if (
          t.fullTitle().includes(filter) ||
          t.titlePath().join(" > ").includes(filter)
        )
          return true;
        report.skipped++;
        recorded?.set(t, "skipped");
        return false;
      });
    }
    let count = suite.tests.length;
    for (const child of suite.suites) count += select(child, report, recorded);
    return (suite.count = count);
  }

  function collectLeaves(suite, out) {
    for (const test of suite.tests) out.push(test);
    for (const child of suite.suites) collectLeaves(child, out);
  }

  async function run(root, report, recordCase) {
    registered = false;
    const suite = gather(root);
    const recorded = recordCase ? new Map() : undefined;
    const entries = recordCase ? new Map() : undefined;
    const allTests = recordCase ? [] : undefined;
    if (allTests) collectLeaves(suite, allTests);
    const count = select(suite, report, recorded);
    if (!count && !report.skipped) throw Error("No tests registered");
    function markSuiteSkipped(s) {
      if (!recorded) return;
      for (const t of s.tests) recorded.set(t.retriedTest() || t, "skipped");
      for (const child of s.suites) markSuiteSkipped(child);
    }
    function fail(item, error, phase, test) {
      item.state = "failed";
      item.err = error;
      report.failed++;
      if (!phase && item.type === "test") {
        const origin = item.retriedTest() || item;
        recorded?.set(origin, "failed");
        const entry = entries?.get(origin);
        if (entry) entry.status = "failed";
      }
      const all = phase === "beforeAll" || phase === "afterAll";
      const titles = (all ? item.parent : test || item).titlePath();
      const name = [titles.join(" > "), phase && "(" + phase + ")"];
      diagnostic(name.filter(Boolean).join(" "), error, titles);
    }

    // Only the active runnable owns a timer and a host exception handler.
    // Wait inside invoke() so assertion tracking also ends after a timeout.
    async function perform(item) {
      const ctx = item.ctx;
      ctx.test = ctx._runnable = item;
      // Leave the host limit a second behind, so Mocha reports its own timeout.
      const extend = () => begin(item.timeout() + 1000);
      item._reset = extend;
      const start = extend();
      let timer,
        expired = false;
      function timeout() {
        return Error(
          "Timeout of " +
            item.timeout() +
            "ms exceeded. Promise did not settle or done() was not called in time",
        );
      }
      function wait(work) {
        return new Promise((resolve, reject) => {
          let settled = false;
          function finish(fn, value) {
            settled = true;
            fn(value);
          }
          state.onTimerError = (error) => {
            if (settled) fail(item, error);
            else finish(reject, error);
          };
          item._reset = () => {
            cancel(timer);
            extend();
            if (item.timeout())
              timer = schedule(() => {
                expired = true;
                finish(reject, timeout());
              }, item.timeout());
          };
          item._reset();
          work(
            (value) => finish(resolve, value),
            (error) => finish(reject, error),
          );
        });
      }
      function call() {
        const fn = item.fn;
        if (!fn.length) {
          const value = fn.call(ctx);
          if (typeof value?.then === "function")
            return wait((resolve, reject) => value.then(resolve, reject));
          return;
        }
        let called = false,
          delivered = false,
          returned = false,
          reason,
          duplicate = false;
        return wait((resolve, reject) => {
          function complete() {
            delivered = true;
            if (reason instanceof Error) reject(reason);
            else if (reason)
              reject(Error("done() called with non-Error: " + String(reason)));
            else resolve();
          }
          function done(error) {
            if (expired) return;
            if (called) {
              if (duplicate) return;
              duplicate = true;
              const err = Error("done() called multiple times");
              if (error instanceof Error) err.cause = error;
              if (delivered) fail(item, err);
              else reject(err);
              return;
            }
            called = true;
            reason = error;
            if (returned) complete();
          }
          const result = fn.call(ctx, done);
          returned = true;
          if (typeof result?.then === "function") {
            Promise.resolve(result).catch(() => {});
            reject(
              Error("Mocha callback cannot use done() and return a promise"),
            );
          } else if (called) {
            // Observe a synchronous throw or duplicate before completing
            // the callback. A later duplicate is its own Mocha failure.
            Promise.resolve().then(complete);
          }
        });
      }
      try {
        const work = invoke(call);
        if (work) await work;
        if (item.timeout() && now() - start > item.timeout()) throw timeout();
      } finally {
        item.duration = now() - start;
        cancel(timer);
        delete item._reset;
        delete state.onTimerError;
      }
    }

    async function hooks(owner, phase, test) {
      for (const hook of owner[phase]) {
        const ctx = hook.ctx;
        hook.pending = false;
        hook.title =
          hook.originalTitle +
          (test
            ? ' for "' + test.title + '"'
            : ' in "' + (owner.title || "{root}") + '"');
        ctx.currentTest = test;
        try {
          await perform(hook);
          const failure = hook.error();
          if (failure) fail(test || hook, failure);
        } catch (e) {
          if (e === pending) {
            if (phase === "beforeAll" || phase === "beforeEach") return pending;
            if (phase === "afterEach") continue;
            e = Error("`this.skip` forbidden");
          }
          fail(hook, e, phase, test);
          return owner;
        } finally {
          delete ctx.currentTest;
          hook.title = hook.originalTitle;
        }
      }
    }

    async function runTest(owner, index, chain) {
      let test = owner.tests[index];
      const origin = test.retriedTest() || test;
      if (test.isPending()) {
        test.state = "pending";
        report.skipped++;
        recorded?.set(origin, "skipped");
        return;
      }
      for (;;) {
        let stop,
          retry = false;
        let level = 0;
        for (; level < chain.length; level++) {
          const blocked = await hooks(chain[level], "beforeEach", test);
          if (!blocked) continue;
          if (blocked === pending) test.pending = true;
          else stop = blocked;
          break;
        }
        if (!stop && !test.pending) {
          try {
            await perform(test);
            if (!test.pending) {
              test.state = "passed";
              report.passed++;
              recorded?.set(origin, "passed");
            }
          } catch (e) {
            if (e === pending) test.pending = true;
            else if (test.currentRetry() < test.retries()) retry = true;
            else fail(test, e);
          }
        }
        if (test.pending) {
          test.state = "pending";
          report.skipped++;
          recorded?.set(origin, "skipped");
        }
        // Unwind only suites whose setup started, even after a hook failed.
        for (let i = Math.min(level, chain.length - 1); i >= 0; i--) {
          const failed = await hooks(chain[i], "afterEach", test);
          if (failed) stop = failed;
        }
        if (!retry || stop) return stop;
        const next = new Runnable(test.title, owner, test.fn, "test");
        next.timeout(test.timeout()).slow(test.slow()).retries(test.retries());
        next._currentRetry = test.currentRetry() + 1;
        next._retriedTest = test.retriedTest() || test;
        owner.tests[index] = test = next;
      }
    }

    async function visit(s, ancestors) {
      if (!s.count) return;
      if (s.isPending()) {
        report.skipped += s.count;
        markSuiteSkipped(s);
        return;
      }
      try {
        const blocked = await hooks(s, "beforeAll", s.tests[0]);
        if (blocked) {
          if (blocked === pending) {
            report.skipped += s.count;
            markSuiteSkipped(s);
          }
          return;
        }
        const chain = ancestors.concat(s);
        for (let i = 0; i < s.tests.length; i++) {
          const stop = await runTest(s, i, chain);
          if (stop) return stop === s ? undefined : stop;
        }
        for (const child of s.suites) {
          const stop = await visit(child, chain);
          if (stop) return stop === s ? undefined : stop;
        }
      } finally {
        await hooks(s, "afterAll", s.tests[s.tests.length - 1]);
      }
    }
    await visit(suite, []);
    if (recordCase) {
      for (const test of allTests) {
        const status = recorded.get(test);
        if (status) entries.set(test, recordCase(test.titlePath(), status));
      }
    }
    if (
      !filter &&
      !suite.focus &&
      count &&
      !report.failed &&
      !report.passed &&
      report.skipped === count
    )
      report.mocha_pending = true;
  }
  return {
    api,
    run,
    get registered() {
      return registered;
    },
    reset() {
      registered = false;
    },
  };
}
