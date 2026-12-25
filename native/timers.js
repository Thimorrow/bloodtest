// One event queue per execution. The C host calls back once per timer so
// JavaScriptCore drains all intervening promise jobs before the next timer.
const clock = Date.now;
let timerId = 0;
function installTimers(state) {
  let timers;
  function tick() {
    let next;
    for (const timer of timers.values())
      if (!next || timer.at < next.at) next = timer;
    if (!next) return -1;
    const now = clock();
    if (now < next.at) return next.at - now;
    if (next.interval) next.at = now + next.interval;
    else timers.delete(next.id);
    const { callback, args } = next;
    callback(...args);
    return 0;
  }
  function schedule(repeat, callback, delay, args) {
    if (typeof callback !== "function")
      throw TypeError("Expected a timer callback");
    const ms = Math.trunc(+delay);
    const wait = ms > 0 && ms <= 2147483647 ? ms : 1;
    const id = ++timerId;
    timers ??= new Map();
    timers.set(id, {
      id,
      callback,
      args,
      at: clock() + wait,
      interval: repeat ? wait : 0,
    });
    state.tick = tick;
    return id;
  }
  globalThis.setTimeout = (fn, delay, ...args) =>
    schedule(false, fn, delay, args);
  globalThis.setInterval = (fn, delay, ...args) =>
    schedule(true, fn, delay, args);
  globalThis.clearTimeout = globalThis.clearInterval = (id) => {
    timers?.delete(Number(id));
  };
}
