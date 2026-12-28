// Loaded on the first expect.poll(). Every attempt builds a new assertion.
function createVitestPoll({ host, mocks, assertion, isMatcher, snapshotMethods }) {
  // Snapshots and toThrow need a single, stable value.
  const unpollable = new Set([...snapshotMethods, "matchSnapshot", "throws", "Throw", "throw", "toThrow", "toThrowError"]);
  async function pollValue(check, { fn, interval, timeout, message }) {
    const { setTimeout, clearTimeout } = host.realTimers();
    const controller = new AbortController();
    const late = {};
    let id, failure;
    const limit = new Promise((resolve) => {
      id = setTimeout(() => {
        controller.abort();
        resolve(late);
      }, timeout);
    });
    const race = (work) => Promise.race([Promise.resolve().then(work), limit]);
    try {
      for (;;) {
        try {
          const value = await race(() => fn({ signal: controller.signal }));
          if (value === late) {
            failure ??= Error("expect.poll() function didn't resolve in time.");
            break;
          }
          const result = await race(() => check(value));
          if (result !== late) return result;
          failure ??= Error("expect.poll() assertion didn't resolve in time.");
          break;
        } catch (error) {
          failure = error;
          // Wait on the host's clock and carry a virtual one along.
          if ((await race(() => new Promise((next) => setTimeout(next, interval)))) === late) break;
          if (mocks.vi.isFakeTimers()) mocks.vi.advanceTimersByTime(interval);
        }
      }
    } finally {
      clearTimeout(id);
    }
    if (failure instanceof Error) {
      failure.cause ??= Error("Matcher did not succeed in time.");
      if (message && !failure.message.startsWith(message + ": "))
        failure.message = message + ": " + failure.message;
    }
    throw failure;
  }
  return function poll(fn, options = {}) {
    const { interval = 50, timeout = 1000, message } = options;
    // Replay the words of the chain on every new value.
    function chain(words) {
      const at = (value) => words.reduce(
        (result, word) => result[word],
        assertion(new host.Match(value, false, host.track, message), { poll: true }),
      );
      return new Proxy({}, {
        get(_, key) {
          if (typeof key !== "string" || ["then", "catch", "inspect", "toJSON"].includes(key)) return;
          if (key === "resolves" || key === "rejects")
            throw SyntaxError("expect.poll() is not supported in combination with ." + key);
          if (unpollable.has(key))
            throw SyntaxError("expect.poll() is not supported in combination with ." + key +
              "(). Use vi.waitFor() if your assertion condition is unstable.");
          if (key === "not") return chain([...words, key]);
          if (!isMatcher(key) && typeof at(null)[key] !== "function") return chain([...words, key]);
          return (...args) => {
            const label = "expect.poll(assertion)." + [...words, key].join(".") + "()";
            let work;
            const start = () => (work ??= pollValue(
              (value) => at(value)[key](...args), { fn, interval, timeout, message },
            ));
            const observed = host.unawaited(label);
            const use = (method) => (...args) => {
              observed();
              return start()[method](...args);
            };
            return { then: use("then"), catch: use("catch"), finally: use("finally"), [Symbol.toStringTag]: "Promise" };
          };
        },
      });
    }
    return chain([]);
  };
}
