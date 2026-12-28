// One event queue per execution. The C host calls back once per timer so
// JavaScriptCore drains all intervening promise jobs before the next timer.
const RealDate = Date;
const clock = RealDate.now;
let timerId = 0;
let realNextTick, realImmediate, realInterval;
function installTimers(state) {
  let timers, queue, cutoff;
  // Vitest tears down the file environment after its final hooks. Drain
  // nextTick, immediates and the first timer turn for late errors, without
  // keeping the finished file alive for background intervals or timeouts.
  state.finishTimers = () => { cutoff = clock() + 1; };
  // jest-environment-jsdom closes window on teardown, cancelling pending DOM timers.
  state.disposeTimers = () => { timers?.clear(); };
  // The Deno sanitizer compares pending host timers at scope boundaries.
  state.timerIds = () => timers?.keys() ?? [];
  // The host drains promise jobs between ticks. Flush work scheduled by a
  // timer before returning to the host, including recursively queued calls.
  realNextTick = (fn, ...args) => {
    if (typeof fn !== "function") throw TypeError("Expected a callback");
    queue ??= [];
    queue.push({ fn: asyncHooks ? asyncHooks.capture(fn) : fn, args });
    state.tick = tick;
  };
  function drain() {
    while (queue?.length) {
      const batch = queue;
      queue = [];
      for (let i = 0; i < batch.length; i++) {
        const { fn, args } = batch[i];
        try {
          fn(...args);
        } catch (error) {
          // Preserve the rest of this batch ahead of any nested ticks.
          queue = batch.slice(i + 1).concat(queue);
          throw error;
        }
      }
    }
  }
  function tick() {
    try {
      return step();
    } catch (error) {
      if (!state.onTimerError) throw error;
      state.onTimerError(error);
      return 0;
    }
  }
  function step() {
    if (queue?.length) {
      drain();
      return 0;
    }
    if (!timers?.size) return -1;
    let next, referenced = false;
    for (const timer of timers.values()) {
      if (!timer.unref && (!timer.abort || state.report === undefined)) referenced = true;
      if (!next || timer.at < next.at) next = timer;
    }
    // A Vitest worker stays alive on its own, so a running test can wait for
    // an unreferenced timer. Such timers only stop counting after the last one.
    const running = state.workerAlive && cutoff === undefined;
    if (!referenced && !running && !state.keepTimers?.()) return -1;
    if (cutoff !== undefined && next.at > cutoff) return -1;
    const now = clock();
    if (now < next.at) return next.at - now;
    if (next.interval && cutoff === undefined) next.at = now + next.interval;
    else timers.delete(next.id);
    const { callback, args } = next;
    callback(...args);
    drain();
    return 0;
  }
  function schedule(repeat, callback, delay, args) {
    if (typeof callback !== "function")
      throw TypeError("Expected a timer callback");
    const ms = Math.trunc(+delay);
    return enqueue(repeat, callback, ms > 0 && ms <= 2147483647 ? ms : 1, args);
  }
  function enqueue(repeat, callback, wait, args) {
    const id = ++timerId;
    timers ??= new Map();
    timers.set(id, {
      id,
      callback: asyncHooks ? asyncHooks.capture(callback) : callback,
      args,
      at: clock() + wait,
      interval: repeat ? wait : 0,
    });
    state.tick = tick;
    return id;
  }
  // Host work completes on the real queue, even with fake test timers.
  realImmediate = (fn, ...args) => enqueue(false, fn, 0, args);
  // Never keeps the file alive. Returns a function that stops it.
  realInterval = (fn, ms) => {
    const id = enqueue(true, fn, ms, []);
    timers.get(id).unref = true;
    return () => { timers.delete(id); };
  };
  globalThis.setTimeout = (fn, delay, ...args) =>
    schedule(false, fn, delay, args);
  globalThis.setInterval = (fn, delay, ...args) =>
    schedule(true, fn, delay, args);
  globalThis.clearTimeout = globalThis.clearInterval = (id) => {
    timers?.delete(Number(id));
  };
  // Timeout signals use the real host queue, even with fake test timers.
  // An unobserved signal must not keep an otherwise finished file alive.
  state.abortTimer = (fn, delay) => {
    // AbortSignal already validated an unsigned 32-bit delay. The normal
    // setTimeout scheduler clamps values above INT32_MAX to one millisecond.
    const id = enqueue(false, fn, delay, []);
    timers.get(id).abort = true;
  };
  // The library's own timers, such as socket timeouts. They ignore fake test
  // timers and never keep a finished file alive.
  state.hostTimer = (fn, delay, repeat = false) => {
    const id = enqueue(repeat, fn, delay, []);
    timers.get(id).unref = true;
    return id;
  };
  state.clearHostTimer = (id) => { timers?.delete(id); };
  globalThis.setImmediate = (fn, ...args) => {
    if (typeof fn !== "function") throw TypeError("Expected a timer callback");
    return enqueue(false, fn, 0, args);
  };
  globalThis.clearImmediate = clearTimeout;
  // Only Node modules need object handles and ref/unref.
  const original = {
    setTimeout, setInterval, clearTimeout, clearInterval,
    setImmediate: globalThis.setImmediate, clearImmediate: globalThis.clearImmediate,
  };
  state.nodeTimers = (capture) => createNodeTimers({
    original, schedule, capture, cancel: original.clearTimeout,
    immediate: original.setImmediate,
    reference(id, on) {
      const timer = timers?.get(id);
      if (timer) timer.unref = !on;
    },
  });
  // Keep the host scheduler available even while the globals are replaced.
  return {
    RealDate,
    now: clock,
    capture: (fn) => asyncHooks ? asyncHooks.capture(fn) : fn,
    nextId: () => ++timerId,
    setTimeout,
    setInterval,
    clearTimeout,
    // A real host turn drains even deeply chained promise jobs, without
    // sleeping for a millisecond per virtual timer.
    turn: () => new Promise((resolve) => enqueue(false, resolve, 0, [])),
  };
}
