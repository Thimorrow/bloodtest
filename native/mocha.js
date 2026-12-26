// Register Mocha's BDD and TDD interfaces on the native suite tree. Capture
// the original functions before the caller installs any globals.
function createMocha(api, getPath) {
  const { describe: group, test: add } = api;
  let suite = { ctx: {}, fullTitle: () => "" };

  function checkTitle(title) {
    if (typeof title !== "string") throw TypeError("Mocha requires a title");
    return title;
  }

  function named(title) {
    const prefix = suite.fullTitle();
    return {
      title: checkTitle(title),
      file: getPath(),
      parent: suite,
      fullTitle: () => (prefix ? prefix + " " : "") + title,
    };
  }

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

  function describeWith(register) {
    return (title, fn) => {
      validate(fn, 0);
      const parent = suite;
      const child = named(title);
      child.ctx = Object.create(parent.ctx);
      register(title, () => {
        suite = child;
        try {
          // Let the runtime reject asynchronous suite definitions.
          return fn.call(child);
        } finally {
          suite = parent;
        }
      });
    };
  }

  // Wait for done on the VM's promise queue. If it never arrives, the host
  // reports an unsettled promise. Calling the body outside the executor keeps
  // an exception thrown after a synchronous done() from being swallowed.
  async function withDone(fn, ctx) {
    let signal, error;
    let called = false;
    let finished = false;
    const completion = new Promise((resolve) => {
      signal = resolve;
    });
    function done(reason) {
      if (called) {
        error = Error("done() called multiple times");
        if (finished) throw error;
        return;
      }
      called = true;
      error = reason;
      signal();
    }
    const result = fn.call(ctx, done);
    if (typeof result?.then === "function") {
      // Observe a rejected async function without losing the useful diagnostic.
      if (result instanceof Promise) result.catch(() => {});
      throw Error("Mocha callback cannot use done() and return a promise");
    }
    await completion;
    finished = true;
    if (error instanceof Error) throw error;
    if (error) throw Error("done() called with non-Error: " + String(error));
  }

  function runnable(fn, item) {
    validate(fn, 1);
    const { ctx } = suite;
    return async () => {
      ctx.test = item;
      // Mocha ignores hook return values, including functions that the
      // native runner would otherwise execute as cleanup callbacks.
      if (fn.length) await withDone(fn, ctx);
      else await fn.call(ctx);
    };
  }

  function it(title, fn) {
    if (fn === undefined) return it.skip(title);
    add(title, runnable(fn, named(title)));
  }
  it.skip = (title) => add.skip(checkTitle(title));
  const describe = describeWith(group);
  describe.skip = describeWith(group.skip);
  describe.only = it.only = () => {
    throw Error("Mocha .only is unsupported by the native runner");
  };

  function hook(register, name) {
    return (title, fn) => {
      if (typeof title === "function") {
        fn = title;
        title = name;
      }
      register(runnable(fn, named(title)));
    };
  }
  const before = hook(api.beforeAll, "before"),
    after = hook(api.afterAll, "after"),
    beforeEach = hook(api.beforeEach, "beforeEach"),
    afterEach = hook(api.afterEach, "afterEach");
  return {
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
}
