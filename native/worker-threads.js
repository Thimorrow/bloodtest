// In-realm structured messaging only. No host worker, child process, file
// execution or network capability is created by importing this library.
function createWorkerThreads(web, getClone, defer, capture) {
  const { EventTarget, Event, MessageEvent } = web;
  const noClone = new WeakSet(),
    noTransfer = new WeakSet();
  const environment = new Map();
  const payloads = new WeakMap();

  function invalid(message, code = "ERR_INVALID_ARG_TYPE") {
    throw Object.assign(TypeError(message), { code });
  }
  function mark(set, value) {
    if (Object(value) === value) set.add(value);
  }
  function markAsUncloneable(value) {
    mark(noClone, value);
  }
  function markAsUntransferable(value) {
    mark(noTransfer, value);
  }
  function isMarkedAsUntransferable(value) {
    return noTransfer.has(value);
  }
  function getEnvironmentData(key) {
    return environment.get(key);
  }
  function setEnvironmentData(key, value) {
    if (value === undefined) environment.delete(key);
    else environment.set(key, value);
  }

  const internal = Symbol("paired port");
  let connect, receiveMessageOnPort;
  class MessagePort extends EventTarget {
    #peer;
    #queue = [];
    #head = 0;
    #pending = false;
    #closed = false;
    #started = false;
    #referenced = false;
    #listeners = [];
    #handlers = new Map();
    #deliver;

    constructor(token) {
      if (token !== internal)
        invalid("Constructor cannot be called", "ERR_CONSTRUCT_CALL_INVALID");
      super();
      // The port's context belongs to the receiver, not to the sender.
      this.#deliver = capture(() => this.#flush());
    }
    static {
      connect = (a, b) => {
        a.#peer = b;
        b.#peer = a;
      };
      receiveMessageOnPort = function receiveMessageOnPort(port) {
        if (Object(port) !== port || !(#queue in port))
          invalid('The "port" argument must be a MessagePort instance');
        return port.#take();
      };
    }
    get [Symbol.toStringTag]() {
      return "MessagePort";
    }

    #take() {
      if (this.#head === this.#queue.length) return undefined;
      const message = this.#queue[this.#head];
      this.#queue[this.#head++] = undefined;
      if (this.#head === this.#queue.length) {
        this.#head = 0;
        this.#queue.length = 0;
      }
      return { message };
    }
    #schedule() {
      if (this.#pending || this.#closed) return;
      if (this.#peer && (!this.#started || !this.#queue.length)) return;
      this.#pending = true;
      defer(this.#deliver);
    }
    #flush() {
      this.#pending = false;
      if (this.#closed) return;
      const packet = this.#started && this.#take();
      if (packet) {
        const event = new MessageEvent("message", { data: packet.message });
        // MessageEvent defaults undefined to null. The EventEmitter API
        // still needs to receive the original undefined payload.
        payloads.set(event, packet.message);
        this.dispatchEvent(event);
      }
      if (!this.#peer && (!this.#started || !this.#queue.length)) this.close();
      else this.#schedule();
    }
    postMessage(value, options) {
      if (!arguments.length)
        invalid(
          "Not enough arguments to MessagePort.postMessage",
          "ERR_MISSING_ARGS",
        );
      if (options != null && Object(options) !== options)
        invalid("Optional transferList argument must be an iterable");
      const transfer =
        options?.[Symbol.iterator] != null ? options : options?.transfer;
      // Clone before enqueueing. Validation failures leave the receiver's
      // queue and every transferable buffer untouched.
      const copy = getClone()(value, { transfer });
      if (!this.#peer) return;
      this.#peer.#queue.push(copy);
      this.#peer.#schedule();
      return true;
    }
    start() {
      if (this.#closed) return;
      this.#started = true;
      this.#schedule();
    }
    ref() {
      if (!this.#closed) this.#referenced = true;
    }
    unref() {
      this.#referenced = false;
    }
    hasRef() {
      return this.#referenced;
    }
    close(callback) {
      if (callback !== undefined) this.once("close", callback);
      if (this.#closed) return;
      this.#closed = true;
      this.#referenced = false;
      this.#queue.length = this.#head = 0;
      const peer = this.#peer;
      this.#peer = undefined;
      defer(() => this.dispatchEvent(new Event("close")));
      if (peer) {
        peer.#peer = undefined;
        peer.#schedule();
      }
    }

    #remove(record) {
      const index = this.#listeners.indexOf(record);
      if (index < 0) return;
      this.#listeners.splice(index, 1);
      const { type, wrapped, capture, signal, abort } = record;
      super.removeEventListener(type, wrapped, capture);
      if (signal) signal.removeEventListener("abort", abort);
      if (type === "message" && !this.listenerCount(type)) {
        this.#started = false;
        this.unref();
      }
    }
    #add(type, fn, options, dom) {
      if (
        typeof fn !== "function" &&
        !(dom && fn !== null && typeof fn === "object")
      )
        invalid("Expected an event listener");
      const capture =
        typeof options === "boolean" ? options : !!options?.capture;
      const signal = options?.signal;
      if (
        signal?.aborted ||
        this.#listeners.some(
          (entry) =>
            entry.type === type && entry.fn === fn && entry.capture === capture,
        )
      )
        return;
      const once = !!options?.once;
      const record = { type, fn, capture, signal };
      record.wrapped = (event) => {
        if (once) this.#remove(record);
        if (dom) {
          if (typeof fn === "function") return fn.call(this, event);
          return fn.handleEvent(event);
        }
        if (type === "close") return fn.call(this);
        return fn.call(
          this,
          payloads.has(event) ? payloads.get(event) : event.data,
        );
      };
      super.addEventListener(type, record.wrapped, {
        capture,
        passive: options?.passive,
        signal,
      });
      if (signal) {
        record.abort = () => this.#remove(record);
        signal.addEventListener("abort", record.abort, { once: true });
      }
      this.#listeners.push(record);
      if (type === "message") {
        this.ref();
        this.start();
      }
    }
    addEventListener(type, fn, options) {
      if (fn != null) this.#add(String(type), fn, options, true);
    }
    removeEventListener(type, fn, options) {
      const capture =
        typeof options === "boolean" ? options : !!options?.capture;
      const key = String(type);
      const record = this.#listeners.find(
        (e) => e.type === key && e.fn === fn && e.capture === capture,
      );
      if (record) this.#remove(record);
    }
    on(type, fn) {
      this.#add(String(type), fn, {}, false);
      return this;
    }
    addListener(type, fn) {
      return this.on(type, fn);
    }
    once(type, fn) {
      this.#add(String(type), fn, { once: true }, false);
      return this;
    }
    off(type, fn) {
      this.removeEventListener(type, fn);
      return this;
    }
    removeListener(type, fn) {
      return this.off(type, fn);
    }
    removeAllListeners(type) {
      for (const record of [...this.#listeners])
        if (type === undefined || record.type === type) this.#remove(record);
      if (type === undefined) this.#handlers.clear();
      else this.#handlers.delete(type);
      return this;
    }
    listenerCount(type) {
      return this.#listeners.filter((e) => e.type === type).length;
    }
    #setHandler(type, fn) {
      const previous = this.#handlers.get(type);
      if (previous) this.removeEventListener(type, previous);
      this.#handlers.delete(type);
      if (typeof fn === "function") {
        this.#handlers.set(type, fn);
        this.addEventListener(type, fn);
      }
    }
    get onmessage() {
      return this.#handlers.get("message") ?? null;
    }
    set onmessage(fn) {
      this.#setHandler("message", fn);
    }
    get onmessageerror() {
      return this.#handlers.get("messageerror") ?? null;
    }
    set onmessageerror(fn) {
      this.#setHandler("messageerror", fn);
    }
  }

  class MessageChannel {
    constructor() {
      this.port1 = new MessagePort(internal);
      this.port2 = new MessagePort(internal);
      connect(this.port1, this.port2);
    }
  }
  class Worker {
    constructor() {
      throw Object.assign(
        Error("Worker threads are offline in the native runtime"),
        {
          code: "ERR_FEATURE_UNAVAILABLE_ON_PLATFORM",
        },
      );
    }
  }

  return {
    noClone,
    noTransfer,
    api: {
      isInternalThread: false,
      isMainThread: true,
      threadId: 0,
      threadName: "",
      parentPort: null,
      workerData: null,
      resourceLimits: {},
      Worker,
      MessageChannel,
      MessagePort,
      receiveMessageOnPort,
      markAsUncloneable,
      markAsUntransferable,
      isMarkedAsUntransferable,
      getEnvironmentData,
      setEnvironmentData,
    },
  };
}
