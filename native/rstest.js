// Rstest collects suites lazily and runs hooks per attempt, not per reported
// test. Keep that lifecycle local to this adapter. Module loading, timers,
// promise assertions and file isolation are owned by the native VM.
class RstestUnsupported extends Error {
  constructor(name) {
    super(name + " is unsupported by native Rstest");
  }
}

function rstestGuard(target, label) {
  return new Proxy(target, {
    get(object, key, receiver) {
      if (
        typeof key === "string" &&
        !(key in object) &&
        !["then", "next", "toJSON", "__esModule"].includes(key)
      )
        throw new RstestUnsupported(label + "." + key);
      return Reflect.get(object, key, receiver);
    },
  });
}

function rstestCallback(fn) {
  if (
    typeof fn !== "function" ||
    Object.prototype.toString.call(fn).endsWith("GeneratorFunction]")
  )
    throw TypeError("Expected an Rstest callback");
}

function createRstest(host) {
  const { hostTime, invoke, path } = host;
  const { setTimeout, clearTimeout, AbortController } = globalThis;
  const skip = Symbol("Rstest skip");
  const defaults = {
    testTimeout: 5000,
    hookTimeout: 10000,
    retry: 0,
    repeats: 0,
    hooks: "stack",
    clearMocks: false,
    resetMocks: false,
    restoreMocks: false,
    unstubGlobals: false,
    unstubEnvs: false,
    allowOnly: true,
    maxConcurrency: 5,
    expect: { poll: { timeout: 1000, interval: 50 } },
  };
  let root, current, active, config, deadline;
  const attempts = (value) => (Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0);
  function timeout(value) {
    if (!Number.isFinite(value) || value < 0) throw RangeError("Invalid Rstest timeout");
    return value;
  }
  function resetConfig() {
    config = { ...defaults };
    if (host.settings) setConfig(host.settings.rules);
  }
  function setConfig(changes) {
    for (const [key, value] of Object.entries(changes)) {
      if (!Object.hasOwn(defaults, key)) throw new RstestUnsupported("rs.setConfig " + key);
      if (key === "expect") {
        if (Object.keys(value).some((name) => name !== "poll"))
          throw new RstestUnsupported("Rstest expect option");
        config.expect = { poll: { ...config.expect.poll, ...value.poll } };
      } else {
        if (key === "hooks" && !["stack", "list"].includes(value))
          throw new RstestUnsupported("Hook order " + value);
        if (key.endsWith("Timeout")) timeout(value);
        config[key] = value;
      }
    }
  }
  function getCurrentTimeout() {
    if (deadline === undefined) return;
    const remaining = Math.max(0, Math.floor(deadline - hostTime()));
    return Math.max(1, remaining - Math.min(100, Math.floor(remaining / 2)));
  }
  const mocks = rstestMocks(host.vi, {
    setConfig,
    resetConfig,
    getCurrentTimeout,
    getConfig: () => ({ ...config, expect: { poll: { ...config.expect.poll } } }),
  });
  const { rs } = mocks;
  const assertions = rstestExpect(
    host,
    rs,
    () => active,
    () => config,
  );
  function resetMocks() {
    if (config.restoreMocks) rs.restoreAllMocks();
    if (config.resetMocks) rs.resetAllMocks();
    else if (config.clearMocks) rs.clearAllMocks();
    if (config.unstubGlobals) rs.unstubAllGlobals();
    if (config.unstubEnvs) rs.unstubAllEnvs();
  }

  function suite() {
    return { items: [], beforeEach: [], afterEach: [], beforeAll: [], afterAll: [] };
  }
  function reset() {
    active = undefined;
    resetConfig();
    root = current = { ...suite(), names: [], id: "0", options: {}, flags: {} };
  }
  reset();
  if (host.settings) Object.assign(process.env, host.settings.env);
  if (host.settings?.definitions)
    Object.defineProperty(globalThis, "__rstest_defines__", {
      value: Object.fromEntries(host.settings.definitions.map(({ Value }, i) => ["v" + i, Value])),
    });
  process.env.RSTEST = "true";
  const pattern = host.settings?.pattern;
  const nameFilter = pattern && new RegExp(pattern.Source, pattern.Flags);
  function collecting() {
    if (!current) throw Error("Cannot register Rstest tests or hooks after collection");
  }
  function add(item) {
    collecting();
    if (item.isSuite) Object.assign(item, suite());
    item.names = [...current.names, item.title];
    item.name = item.names.join(" > ");
    item.id = current.id + "_" + current.items.length;
    item.options = {
      ...current.options,
      ...item.options,
      meta: { ...current.options.meta, ...item.options.meta },
    };
    if (item.options.timeout !== undefined) timeout(item.options.timeout);
    current.items.push(item);
  }
  function extend(fixtures, args) {
    collecting();
    return rstestExtend(fixtures, args, current === root);
  }
  function hook(key) {
    return (fn, limit = config.hookTimeout) => {
      collecting();
      rstestCallback(fn);
      current[key].push({ fn, limit: timeout(limit) });
    };
  }
  function on(key, owner) {
    return (fn, limit = config.hookTimeout) => {
      if (!active || (owner && owner !== active))
        throw Error(key + "() can only be called inside a test");
      rstestCallback(fn);
      active[key].push({ fn, limit: timeout(limit) });
    };
  }
  function call(item, context) {
    const { fn, row } = item;
    if (!fn) return;
    if (!row) return item.isSuite ? fn() : fn(context);
    return row.context ? fn(...row.args, context) : fn(...row.args);
  }
  async function collect(parent) {
    for (const item of parent.items) {
      item.skip = parent.skip || ["skip", "todo"].includes(item.flags.mode);
      if (item.isSuite) {
        current = item;
        await call(item);
        await collect(item);
        current = parent;
        if (!item.items.length && !item.skip)
          throw Error("No test found in suite: " + item.name);
      }
      if (!item.skip && (item.flags.mode === "only" || item.focused)) parent.focused = true;
    }
  }
  function select(parent, focused, filter) {
    let count = 0;
    for (const item of parent.items) {
      const only = item.flags.mode === "only";
      if (!config.allowOnly && only && !item.skip)
        throw Error("Unexpected .only modifier in " + item.name);
      item.skip ||= parent.skip || (focused && !only && !item.focused);
      if (item.isSuite) count += select(item, only ? item.focused : focused, filter);
      else {
        item.skip ||= filter && !item.name.includes(filter);
        if (nameFilter) {
          nameFilter.lastIndex = 0;
          item.skip ||= !nameFilter.test(pattern.Source.includes(">") ? item.name : item.names.join(" "));
        }
        if (!item.skip) count++;
      }
    }
    return (parent.runnable = count);
  }

  // Use real host time even when the test installs fake timers. Race inside
  // invoke so assertion bookkeeping finishes before the next attempt begins.
  function timed(fn, limit, label, owner) {
    if (!limit) return invoke(fn);
    const end = hostTime() + limit;
    deadline = end;
    const error = () => Error(label + " timed out in " + limit + "ms");
    return invoke(() => {
      const value = fn();
      if (typeof value?.then !== "function") {
        if (hostTime() >= end) {
          const reason = error();
          owner?.controller.abort(reason);
          throw reason;
        }
        return value;
      }
      let timer;
      const expired = new Promise((_, reject) => {
        timer = setTimeout(
          () => {
            const reason = error();
            reject(reason);
            owner?.controller.abort(reason);
          },
          Math.max(1, end - hostTime()),
        );
      });
      return Promise.race([value, expired]).finally(() => clearTimeout(timer));
    });
  }
  const unwind = (list) => (config.hooks === "stack" ? list.slice().reverse() : list);

  function newAttempt(item, retryCount) {
    const test = {
      controller: new AbortController(),
      soft: [],
      onTestFailed: [],
      onTestFinished: [],
      state: {
        assertionCalls: 0,
        expectedAssertionsNumber: null,
        isExpectingAssertions: false,
        currentTestName: item.name,
        testPath: path(),
      },
    };
    const context = (test.context = function () {
      throw Error("done() callback is deprecated, use a promise instead");
    });
    context.task = {
      id: item.id,
      name: item.title,
      filepath: path(),
      projectRoot: host.settings?.root ?? process.cwd(),
      retryCount,
      get meta() {
        return item.options.meta;
      },
      set meta(value) {
        item.options.meta = { ...value };
      },
    };
    Object.defineProperties(context, {
      expect: { configurable: true, get: () => (test.expect ??= assertions.local(test)) },
      signal: { configurable: true, value: test.controller.signal },
      skip: {
        configurable: true,
        value: () => {
          throw skip;
        },
      },
      onTestFailed: { configurable: true, value: on("onTestFailed", test) },
      onTestFinished: { configurable: true, value: on("onTestFinished", test) },
    });
    return test;
  }
  function checkPlan(test) {
    const { assertionCalls, expectedAssertionsNumber, isExpectingAssertions } = test.state;
    if (expectedAssertionsNumber !== null && expectedAssertionsNumber !== assertionCalls)
      throw Error(
        "Expected " + expectedAssertionsNumber + " assertions, got " + assertionCalls,
      );
    if (isExpectingAssertions && !assertionCalls)
      throw Error("Expected at least one assertion");
  }
  async function attempt(item, hooks, file, retryCount) {
    resetMocks();
    const test = (active = newAttempt(item, retryCount));
    const { context } = test;
    const limit = item.options.timeout ?? config.testTimeout;
    const result = {
      status: "passed",
      name: item.title,
      parentNames: item.names.slice(0, -1),
      testPath: path(),
      meta: item.options.meta,
      errors: [],
    };
    const fixtures = rstestFixtures(item.fixtures, context, file);
    const cleanups = [];
    function failed(error, phase) {
      result.status = "failed";
      result.errors.push({ phase, error, message: error?.message });
    }
    const drainSoft = (phase) => {
      for (const error of test.soft.splice(0)) failed(error, phase);
    };
    let hookStarted;
    async function runHook({ fn, limit }, key) {
      hookStarted = false;
      return timed(
        async () => {
          if (await fixtures.hook(fn)) {
            hookStarted = true;
            return fn(context);
          }
        },
        limit,
        key + " hook",
        test,
      );
    }
    try {
      if (item.fixtures)
        await timed(() => fixtures.prepare(item), limit, "fixture setup", test);
      for (const hook of hooks.before) {
        const fn = await runHook(hook, "beforeEach");
        if (typeof fn === "function") cleanups.push({ fn, limit: hook.limit });
      }
    } catch (error) {
      if (error === skip) result.status = "skipped";
      else failed(error, "beforeEach");
    }
    if (result.status === "passed") {
      let caught = false;
      try {
        const work = timed(() => call(item, context), limit, "test", test);
        if (work) await work;
        checkPlan(test);
      } catch (error) {
        caught = true;
        if (error === skip) result.status = "skipped";
        else if (
          !item.flags.fails ||
          error instanceof RstestUnsupported ||
          error instanceof host.UnsupportedComparison
        ) {
          drainSoft();
          failed(error);
        }
      }
      if (item.flags.fails && result.status === "passed") {
        if (!caught && !test.soft.length) failed(Error("Expected test to fail"));
        test.soft.length = 0;
      }
    }
    drainSoft();
    context.task.result = result;
    for (const hook of hooks.after.concat(unwind(cleanups))) {
      try {
        await runHook(hook, "afterEach");
      } catch (error) {
        failed(error, "afterEach");
        // A missing fixture blocks only this hook. A throwing callback
        // stops the remaining afterEach hooks, as in Rstest.
        if (hookStarted) break;
      }
    }
    for (const cleanup of fixtures.cleanups.reverse()) {
      try {
        await timed(cleanup, limit, "fixture cleanup", test);
      } catch (error) {
        failed(error, "fixture cleanup");
      }
    }
    for (const key of ["onTestFinished", "onTestFailed"]) {
      drainSoft(key);
      if (key === "onTestFailed" && result.status !== "failed") continue;
      const handlers = test[key].slice();
      if (key === "onTestFailed") handlers.reverse();
      for (const { fn, limit } of handlers) {
        try {
          await timed(() => fn(context), limit, key, test);
        } catch (error) {
          failed(error, key);
        }
      }
    }
    drainSoft();
    active = undefined;
    deadline = undefined;
    return result;
  }

  async function run(report, filter, diagnostic, recordCase) {
    await collect(root);
    current = undefined;
    select(root, root.focused, filter);
    const file = { values: new Map(), cleanups: [] };
    const before = report.errors.length;
    async function runCase(item, hooks) {
      const repeats = attempts(item.options.repeats ?? config.repeats);
      const retries = attempts(item.options.retry ?? config.retry);
      let result;
      for (let repeat = 0; repeat <= repeats; repeat++) {
        const errors = [];
        for (let retry = 0; retry <= retries; retry++) {
          result = await attempt(item, hooks, file, retry);
          if (result.status !== "failed") break;
          errors.push(...result.errors);
        }
        if (result.status === "failed") {
          for (const { phase, error } of errors)
            diagnostic(phase ? item.name + " (" + phase + ")" : item.name, error, item.names);
          break;
        }
      }
      report[result.status]++;
      recordCase?.(item.names, result.status);
    }
    async function visit(group, parent, blocked = false) {
      const context = { filepath: path(), meta: group.options.meta ?? {} };
      const hooks = {
        before: parent.before.concat(group.beforeEach),
        after: unwind(group.afterEach).concat(parent.after),
      };
      const cleanups = [];
      const runHooks = !blocked && group.runnable > 0;
      if (runHooks) {
        for (const { fn, limit } of group.beforeAll) {
          try {
            const cleanup = await timed(() => fn(context), limit, "beforeAll hook");
            if (typeof cleanup === "function") cleanups.push({ fn: cleanup, limit });
          } catch (error) {
            diagnostic(group.names.concat("beforeAll").join(" > "), error, group.names);
            blocked = true;
            break;
          }
        }
      }
      for (const item of group.items) {
        if (item.isSuite) await visit(item, hooks, blocked);
        else if (blocked || item.skip) {
          report.skipped++;
          recordCase?.(item.names, "skipped");
        } else await runCase(item, hooks);
      }
      if (runHooks) {
        for (const { fn, limit } of unwind(group.afterAll).concat(unwind(cleanups))) {
          try {
            await timed(() => fn(context), limit, "afterAll hook");
          } catch (error) {
            diagnostic(group.names.concat("afterAll").join(" > "), error, group.names);
            break;
          }
        }
      }
    }
    try {
      await visit(root, { before: [], after: [] });
    } finally {
      for (const cleanup of file.cleanups.reverse()) {
        try {
          await timed(cleanup, config.hookTimeout, "file fixture cleanup");
        } catch (error) {
          diagnostic("file fixture cleanup", error);
        }
      }
    }
    if (report.errors.length > before && !report.failed) report.failed++;
  }
  const test = rstestRegister(false, add, extend);
  const api = rstestGuard(
    {
      test,
      it: test,
      describe: rstestRegister(true, add, extend),
      beforeEach: hook("beforeEach"),
      afterEach: hook("afterEach"),
      beforeAll: hook("beforeAll"),
      afterAll: hook("afterAll"),
      onTestFailed: on("onTestFailed"),
      onTestFinished: on("onTestFinished"),
      rs,
      rstest: rs,
      expect: assertions.expect,
      assert: assertions.assert,
    },
    "@rstest/core",
  );
  return {
    api,
    run,
    modules: (host) => rstestModules(rs, host),
    get registered() {
      return (
        root.items.length ||
        root.beforeEach.length ||
        root.afterEach.length ||
        root.beforeAll.length ||
        root.afterAll.length
      );
    },
    reset() {
      reset();
      mocks.cleanup();
    },
  };
}
