// navigator.locks as in Node 24, for the one thread of a test file.
function createLocks(codes) {
  const queues = new Map();
  const notSupported = (message) => new DOMException(message, "NotSupportedError");
  const info = ({ name, mode }) => ({ name, mode, clientId: `node-${process.pid}-0` });
  class Lock {
    #name; #mode;
    constructor(name, mode) { this.#name = name; this.#mode = mode; }
    get name() { return this.#name; }
    get mode() { return this.#mode; }
  }
  const free = ({ held }, mode) =>
    held.size === 0 || (mode === "shared" && [...held].every((other) => other.mode === "shared"));

  function hold(queue, entry) {
    const { name, mode, callback, resolve, reject } = entry;
    queue.held.add(entry);
    entry.settle();
    // The promise job runs in the async context of the request.
    const done = (settle) => (value) => {
      if (queue.held.delete(entry)) advance(name, queue);
      settle(value);
    };
    entry.start(() => callback(new Lock(name, mode))).then(done(resolve), done(reject));
  }
  function advance(name, queue) {
    while (queue.pending.length && free(queue, queue.pending[0].mode)) hold(queue, queue.pending.shift());
    if (!queue.held.size && !queue.pending.length) queues.delete(name);
  }

  class LockManager {
    async request(name, options, callback) {
      if (callback === undefined) [callback, options] = [options, undefined];
      name = `${name}`;
      if (typeof callback !== "function") throw new codes.ERR_INVALID_ARG_TYPE("callback", "function", callback);
      const { mode = "exclusive", ifAvailable = false, steal = false, signal } = options ?? {};
      if (mode !== "exclusive" && mode !== "shared")
        throw Object.assign(TypeError(`mode '${mode}' is not a valid enum value of type LockMode.`),
          { code: "ERR_INVALID_ARG_VALUE" });
      if (name.startsWith("-")) throw notSupported("Lock name may not start with hyphen");
      if (ifAvailable && steal) throw notSupported("ifAvailable and steal are mutually exclusive");
      if (steal && mode === "shared") throw notSupported('mode: "shared" and steal are mutually exclusive');
      if (signal && (steal || ifAvailable)) throw notSupported("signal cannot be used with steal or ifAvailable");
      signal?.throwIfAborted();
      let queue = queues.get(name);
      if (ifAvailable && queue && (queue.pending.length || !free(queue, mode))) return await callback(null);
      if (!queue) queues.set(name, queue = { held: new Set(), pending: [] });
      // Created here, so the callback keeps the caller's async context.
      let open;
      const granted = new Promise((resolve) => { open = resolve; });
      const run = granted.then((job) => job());
      return await new Promise((resolve, reject) => {
        const abort = () => {
          queue.pending.splice(queue.pending.indexOf(entry), 1);
          advance(name, queue);
          reject(signal.reason);
        };
        const entry = {
          name, mode, callback, resolve, reject,
          start(job) { open(job); return run; },
          settle: () => signal?.removeEventListener("abort", abort),
        };
        if (steal) {
          for (const other of queue.held) other.reject(new DOMException("The operation was aborted", "AbortError"));
          queue.held.clear();
          hold(queue, entry);
          return;
        }
        signal?.addEventListener("abort", abort, { once: true });
        queue.pending.push(entry);
        advance(name, queue);
      });
    }
    async query() {
      const all = [...queues.values()];
      return { held: all.flatMap(({ held }) => [...held].map(info)), pending: all.flatMap(({ pending }) => pending.map(info)) };
    }
    get [Symbol.toStringTag]() { return "LockManager"; }
  }
  return new LockManager();
}
