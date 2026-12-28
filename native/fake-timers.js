// Loaded on first use. Virtual deadlines are relative to elapsed time, so
// moving the wall clock (even in a callback) never changes a timer's delay.
function createFakeTimers(vi, host, mocks) {
  const { RealDate } = host;
  let clock;

  function options(value, keys, method) {
    if (!value || typeof value !== "object" || Array.isArray(value))
      throw TypeError(method + " requires an options object");
    for (const key of Object.keys(value))
      if (!keys.includes(key))
        throw Error(method + " option " + key + " is unsupported");
  }

  function timestamp(value) {
    const time = +new RealDate(value);
    if (!Number.isFinite(time)) throw TypeError("Invalid system time");
    return time;
  }

  function wallTime(current) {
    return current.epoch + Math.floor(current.elapsed);
  }

  function mockDate(current) {
    function Date(...args) {
      if (!new.target) return new RealDate(wallTime(current)).toString();
      return Reflect.construct(
        RealDate,
        args.length ? args : [wallTime(current)],
        new.target,
      );
    }
    Date.prototype = RealDate.prototype;
    Date.parse = RealDate.parse;
    Date.UTC = RealDate.UTC;
    Date.now = () => wallTime(current);
    return Date;
  }

  function useRealTimers() {
    if (clock) {
      clock.queue?.clear();
      clock = undefined;
      mocks.restoreChanges("timer");
    }
    return vi;
  }

  function setSystemTime(time) {
    const now =
      time === undefined ? (clock?.queue ? 0 : host.now()) : timestamp(time);
    if (clock) clock.epoch = now - Math.floor(clock.elapsed);
    else {
      // Setting only the date must leave real timeouts and intervals alone.
      const current = { epoch: now, elapsed: 0 };
      mocks.stub("timer", globalThis, "Date", mockDate(current));
      clock = current;
    }
    return vi;
  }

  function useFakeTimers(config = {}) {
    options(config, ["now", "loopLimit", "toFake"], "vi.useFakeTimers");
    const { now = Date.now(), loopLimit = 10000, toFake } = config;
    if (typeof now !== "number" && !(now instanceof RealDate))
      throw TypeError("now must be a number or Date");
    if (!Number.isSafeInteger(loopLimit) || loopLimit <= 0)
      throw RangeError("loopLimit must be a positive integer");
    const current = {
      start: timestamp(now),
      elapsed: 0,
      queue: new Map(),
      loopLimit,
      ticking: false,
      advancing: false,
    };
    current.epoch = current.start;

    function schedule(repeat, callback, delay, args, immediate = false) {
      if (typeof callback !== "function")
        throw TypeError("Expected a timer callback");
      if (current !== clock) throw Error("Fake timers were uninstalled");
      let ms = Math.trunc(Number(delay));
      if (!Number.isFinite(ms) || ms < 0) ms = 0;
      if (ms > 2147483647) ms = 1;
      const id = host.nextId();
      // A zero-delay timeout created by a timer runs on the next tick.
      const at =
        Math.floor(current.elapsed) + (ms || (current.ticking ? 1 : 0));
      current.queue.set(id, {
        id,
        at,
        callback: host.capture(callback),
        args,
        interval: repeat ? ms : null,
        immediate,
      });
      return id;
    }
    const cancel = (id) => {
      current.queue.delete(Number(id));
    };
    const replacements = {
      Date: mockDate(current),
      setTimeout: (fn, delay, ...args) => schedule(false, fn, delay, args),
      setInterval: (fn, delay, ...args) => schedule(true, fn, delay, args),
      setImmediate: (fn, ...args) => schedule(false, fn, 0, args, true),
      clearImmediate: cancel,
      clearTimeout: cancel,
      clearInterval: cancel,
    };
    // Only a DOM environment has animation frames. They fire every 16 ms.
    if (typeof globalThis.requestAnimationFrame === "function") {
      replacements.requestAnimationFrame = (fn) => {
        if (typeof fn !== "function") throw TypeError("Expected a frame callback");
        const frame = 16 - (Math.floor(current.elapsed) % 16);
        return schedule(false, () => fn(current.elapsed), frame, []);
      };
      replacements.cancelAnimationFrame = cancel;
    }
    for (const key of Object.keys(replacements)) {
      if (key === "Date") continue;
      Object.defineProperty(replacements[key], "clock", {
        value: current,
        configurable: true,
      });
    }
    current.setTimeout = replacements.setTimeout;
    current.setImmediate = replacements.setImmediate;
    if (toFake !== undefined) {
      if (!Array.isArray(toFake)) throw TypeError("toFake must be an array");
      for (const key of toFake)
        if (typeof key !== "string" || !Object.hasOwn(replacements, key))
          throw Error("Unsupported fake timer: " + String(key));
    }

    useRealTimers();
    clock = current;
    try {
      // The stub stack also handles spies applied above or below a timer.
      for (const [key, fn] of Object.entries(replacements))
        if (!toFake?.length || toFake.includes(key))
          mocks.stub("timer", globalThis, key, fn);
    } catch (error) {
      useRealTimers();
      throw error;
    }
    return vi;
  }

  function active() {
    if (!clock?.queue) throw Error("Call vi.useFakeTimers() first");
    return clock;
  }

  // Sync and async advances share one ordering and cancellation policy.
  // Map iteration preserves registration order for equal deadlines.
  function* advance(ms, all) {
    const current = active();
    if (current.advancing)
      throw Error("A timer advance is already in progress");
    if (!all && (!Number.isFinite(ms) || ms < 0))
      throw RangeError("Expected a finite non-negative timer advance");
    const end = all ? Infinity : current.elapsed + ms;
    let count = 0;
    current.advancing = true;
    try {
      // Async advances drain jobs before choosing even the first timer.
      yield;
      while (current === clock) {
        let next;
        for (const timer of current.queue.values())
          if (timer.at <= end && (!next || timer.at < next.at)) next = timer;
        if (!next) {
          if (!all) current.elapsed = end;
          return;
        }
        if (++count > current.loopLimit)
          throw Error(
            "Aborting after running " +
              current.loopLimit +
              " timers, assuming an infinite loop!",
          );
        current.elapsed = Math.max(current.elapsed, next.at);
        current.queue.delete(next.id);
        if (next.interval !== null) {
          // A repeat joins the back of its deadline's queue. Reinsert it
          // before calling user code so it can cancel itself.
          next.at += next.interval;
          current.queue.set(next.id, next);
        }
        current.ticking = true;
        Reflect.apply(next.callback, null, next.args);
        // runAll takes one tick per callback. A bounded advance is one
        // continuous tick, including jobs queued by that callback.
        current.ticking = !all;
        yield;
      }
    } finally {
      current.advancing = current.ticking = false;
    }
  }

  function run(ms, all = false) {
    for (const _ of advance(ms, all)) {
    }
    return vi;
  }

  async function runAsync(ms, all = false) {
    // A callback's promise can depend on the very next timer. Yield to
    // the host between steps instead of waiting for that promise.
    for (const _ of advance(ms, all)) await host.turn();
    return vi;
  }

  // Jest advances to the last deadline that exists when the call starts.
  // In particular, a recursive timeout with a later deadline stays pending.
  function pending(last, async) {
    const current = active();
    let deadline;
    for (const { at } of current.queue.values())
      if (deadline === undefined || (last ? at > deadline : at < deadline))
        deadline = at;
    if (deadline === undefined) return async ? Promise.resolve(vi) : vi;
    return (async ? runAsync : run)(Math.max(0, deadline - current.elapsed));
  }

  function waitFor(callback, config = {}) {
    if (typeof callback !== "function") throw TypeError("Expected a callback");
    if (typeof config === "number") config = { timeout: config };
    options(config, ["timeout", "interval", "message"], "vi.waitFor");
    const { timeout = 1000, interval = 50, message } = config;
    if (
      !Number.isFinite(timeout) ||
      timeout < 0 ||
      !Number.isFinite(interval) ||
      interval < 0
    )
      throw RangeError("Invalid vi.waitFor timeout or interval");

    return new Promise((resolve, reject) => {
      let pending = false,
        done = false,
        lastError,
        poll,
        limit;
      function finish(settle, value) {
        done = true;
        host.clearTimeout(poll);
        host.clearTimeout(limit);
        settle(value);
      }
      function failed(error) {
        pending = false;
        lastError = error;
      }
      function check() {
        // Poll on real host timers even when the callback awaits fake time.
        try {
          if (clock?.queue) run(interval);
        } catch (error) {
          finish(reject, error);
          return;
        }
        if (pending) return;
        try {
          const value = callback();
          if (typeof value?.then === "function") {
            pending = true;
            Promise.resolve(value).then(
              (result) => finish(resolve, result),
              failed,
            );
          } else finish(resolve, value);
        } catch (error) {
          failed(error);
        }
      }
      check();
      if (done) return;
      limit = host.setTimeout(() => {
        const error = lastError ?? Error("Timed out in waitFor!");
        finish(reject, message ? Error(message + ": " + error) : error);
      }, timeout);
      poll = host.setInterval(check, interval);
    });
  }

  function runAllImmediates() {
    const current = active();
    if (current.advancing)
      throw Error("A timer advance is already in progress");
    let count = 0;
    current.advancing = true;
    try {
      while (current === clock) {
        let next;
        for (const timer of current.queue.values()) {
          if (timer.immediate) {
            next = timer;
            break;
          }
        }
        if (!next) return vi;
        if (++count > current.loopLimit)
          throw Error(
            "Aborting after running " +
              current.loopLimit +
              " timers, assuming an infinite loop!",
          );
        current.queue.delete(next.id);
        current.ticking = true;
        Reflect.apply(next.callback, null, next.args);
      }
    } finally {
      current.advancing = current.ticking = false;
    }
    return vi;
  }

  return {
    useFakeTimers,
    useRealTimers,
    isFakeTimers: () => !!clock?.queue,
    // Use this clock for framework-specific deadlines, even if Date or
    // the global timeout function was explicitly excluded from faking.
    elapsed: () => active().elapsed,
    schedule: (fn, delay, ...args) => active().setTimeout(fn, delay, ...args),
    scheduleImmediate: (fn, ...args) => active().setImmediate(fn, ...args),
    cancel: (id) => active().queue.delete(Number(id)),
    setSystemTime,
    getMockedSystemTime: () => (clock ? new RealDate(wallTime(clock)) : null),
    getTimerCount: () => active().queue.size,
    clearAllTimers() {
      if (clock?.queue) {
        clock.queue.clear();
        clock.epoch = clock.start;
        clock.elapsed = 0;
      }
      return vi;
    },
    advanceTimersByTime: (ms) => run(ms),
    advanceTimersByTimeAsync: (ms) => runAsync(ms),
    runAllTimers: () => run(0, true),
    runAllTimersAsync: () => runAsync(0, true),
    runAllImmediates,
    pending,
    waitFor,
  };
}
