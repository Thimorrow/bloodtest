// EventEmitter and the helpers it shares with node:stream. Listeners run
// synchronously. The runtime supplies nextTick for deferred work.
function createEvents(warn, nextTick, eventTargetListeners) {
  const resolved = Promise.resolve();
  const then = Promise.prototype.then;
  function microtask(fn) {
    then.call(resolved, () => {
      fn();
    });
  }

  function inspect(value, depth = 0) {
    if (typeof value === "string")
      return (
        "'" + value.replace(/[\\']/g, "\\$&").replaceAll("\n", "\\n") + "'"
      );
    if (typeof value === "bigint") return value + "n";
    if (Object.is(value, -0)) return "-0";
    if (typeof value === "function")
      return `[Function${value.name ? ": " + value.name : " (anonymous)"}]`;
    if (value === null || typeof value !== "object") return String(value);
    if (value instanceof Error) return String(value);
    const array = Array.isArray(value);
    if (depth > 2) return array ? "[Array]" : "[Object]";
    const items = Object.keys(value).map((key) => {
      const text = inspect(value[key], depth + 1);
      if (array) return text;
      return (
        (/^[A-Za-z_$][\w$]*$/.test(key) ? key : inspect(key)) + ": " + text
      );
    });
    const name = value.constructor?.name;
    const prefix = array || !name || name === "Object" ? "" : name + " ";
    if (!items.length) return prefix + (array ? "[]" : "{}");
    const body = items.join(", ");
    return prefix + (array ? `[ ${body} ]` : `{ ${body} }`);
  }
  function received(value) {
    if (value == null) return "Received " + value;
    if (typeof value === "function") return "Received function " + value.name;
    if (typeof value === "object")
      return value.constructor?.name
        ? "Received an instance of " + value.constructor.name
        : "Received " + inspect(value);
    let text = inspect(value);
    if (text.length > 28) text = text.slice(0, 25) + "...";
    return `Received type ${typeof value} (${text})`;
  }
  function failure(Base, code, message) {
    const error = new Base(message);
    error.code = code;
    Object.defineProperty(error, "toString", {
      value() {
        return `${this.name} [${code}]: ${this.message}`;
      },
      configurable: true,
      writable: true,
    });
    return error;
  }
  function invalidType(name, expected, value) {
    const kind = name.includes(".") ? "property" : "argument";
    return failure(
      TypeError,
      "ERR_INVALID_ARG_TYPE",
      `The "${name}" ${kind} must be ${expected}. ${received(value)}`,
    );
  }
  function unsupported(name) {
    return failure(
      Error,
      "ERR_FEATURE_UNAVAILABLE_ON_PLATFORM",
      name + " is unsupported by the native runtime",
    );
  }
  class AbortError extends Error {
    constructor(message = "The operation was aborted", options) {
      super(message, options);
      this.code = "ABORT_ERR";
      this.name = "AbortError";
    }
  }
  function checkFunction(value, name) {
    if (typeof value !== "function")
      throw invalidType(name, "of type function", value);
  }
  function checkObject(value, name) {
    if (value === null || typeof value !== "object" || Array.isArray(value))
      throw invalidType(name, "of type object", value);
  }
  function checkSignal(value, name) {
    if (
      value !== undefined &&
      (value === null || typeof value !== "object" || !("aborted" in value))
    )
      throw invalidType(name, "an instance of AbortSignal", value);
  }
  function checkLimit(value, name, min = 0) {
    if (typeof value !== "number")
      throw invalidType(name, "of type number", value);
    if (!(value >= min))
      throw failure(
        RangeError,
        "ERR_OUT_OF_RANGE",
        `The value of "${name}" is out of range. It must be >= ${min}. Received ${inspect(value)}`,
      );
  }

  const kCapture = Symbol("kCapture");
  const kRejection = Symbol.for("nodejs.rejection");
  const kErrorMonitor = Symbol("events.errorMonitor");
  let defaultMaxListeners = 10;

  // A plain function so that EventEmitter.call(this) works in old classes.
  function EventEmitter(options) {
    EventEmitter.init.call(this, options);
  }
  function hidden(target, key, value) {
    Object.defineProperty(target, key, {
      value,
      configurable: true,
      writable: true,
    });
  }
  EventEmitter.init = function (options) {
    // Ignore a table inherited from a prototype that is itself an emitter.
    if (
      this._events === undefined ||
      this._events === Object.getPrototypeOf(this)._events
    ) {
      this._events = Object.create(null);
      this._eventsCount = 0;
    }
    this._maxListeners = this._maxListeners || undefined;
    const capture = options?.captureRejections;
    if (capture) {
      if (typeof capture !== "boolean")
        throw invalidType(
          "options.captureRejections",
          "of type boolean",
          capture,
        );
      hidden(this, kCapture, true);
    } else hidden(this, kCapture, EventEmitter.prototype[kCapture]);
  };
  const proto = EventEmitter.prototype;
  proto._events = undefined;
  proto._eventsCount = 0;
  proto._maxListeners = undefined;
  hidden(proto, kCapture, false);

  proto.setMaxListeners = function setMaxListeners(n) {
    checkLimit(n, "setMaxListeners");
    this._maxListeners = n;
    return this;
  };
  function maxListeners(emitter) {
    return emitter._maxListeners ?? defaultMaxListeners;
  }
  proto.getMaxListeners = function getMaxListeners() {
    return maxListeners(this);
  };

  function rejected(emitter, error, type, args) {
    if (typeof emitter[kRejection] === "function")
      return emitter[kRejection](error, type, ...args);
    // An async error listener that rejects must not call itself forever.
    const previous = emitter[kCapture];
    try {
      emitter[kCapture] = false;
      emitter.emit("error", error);
    } finally {
      emitter[kCapture] = previous;
    }
  }
  function capture(emitter, promise, type, args) {
    try {
      const { then } = promise;
      if (typeof then === "function")
        then.call(promise, undefined, (error) => {
          nextTick(rejected, emitter, error, type, args);
        });
    } catch (error) {
      emitter.emit("error", error);
    }
  }
  proto.emit = function emit(type, ...args) {
    const events = this._events;
    if (type === "error") {
      if (events?.[kErrorMonitor] !== undefined)
        this.emit(kErrorMonitor, ...args);
      if (events?.error === undefined) {
        const error = args[0];
        if (error instanceof Error) throw error;
        let text;
        try {
          text = inspect(error);
        } catch {
          text = String(error);
        }
        const wrapped = failure(
          Error,
          "ERR_UNHANDLED_ERROR",
          `Unhandled error. (${text})`,
        );
        wrapped.context = error;
        throw wrapped;
      }
    }
    const handler = events?.[type];
    if (handler === undefined) return false;
    // Listeners added or removed during an emit take effect on the next one.
    const list = typeof handler === "function" ? [handler] : handler.slice();
    for (const listener of list) {
      const result = listener.apply(this, args);
      if (result != null && this[kCapture]) capture(this, result, type, args);
    }
    return true;
  };

  function warnLeak(emitter, type, list, max) {
    list.warned = true;
    const name = emitter.constructor?.name ?? "EventEmitter";
    const message =
      `Possible EventEmitter memory leak detected. ${list.length} ${String(type)} listeners ` +
      `added to [${name}]. MaxListeners is ${max}. Use emitter.setMaxListeners() to increase limit`;
    const warning = Object.assign(Error(message), {
      name: "MaxListenersExceededWarning",
      emitter,
      type,
      count: list.length,
    });
    const { process } = globalThis;
    if (typeof process?.emitWarning === "function")
      process.emitWarning(warning);
    else warn(warning.name + ": " + message);
  }
  function add(emitter, type, listener, prepend) {
    checkFunction(listener, "listener");
    let events = emitter._events;
    if (events === undefined) {
      events = emitter._events = Object.create(null);
      emitter._eventsCount = 0;
    } else if (events.newListener !== undefined) {
      emitter.emit("newListener", type, listener.listener ?? listener);
      // The handler can replace the whole table.
      events = emitter._events;
    }
    const existing = events[type];
    if (existing === undefined) {
      events[type] = listener;
      emitter._eventsCount++;
      return emitter;
    }
    let list = existing;
    if (typeof existing === "function")
      list = events[type] = prepend
        ? [listener, existing]
        : [existing, listener];
    else if (prepend) list.unshift(listener);
    else list.push(listener);
    const max = maxListeners(emitter);
    if (max > 0 && list.length > max && !list.warned)
      warnLeak(emitter, type, list, max);
    return emitter;
  }
  proto.addListener = function addListener(type, listener) {
    return add(this, type, listener, false);
  };
  proto.on = proto.addListener;
  proto.prependListener = function prependListener(type, listener) {
    return add(this, type, listener, true);
  };
  function wrapOnce(emitter, type, listener) {
    checkFunction(listener, "listener");
    let fired = false;
    function wrapper(...args) {
      if (fired) return;
      emitter.removeListener(type, wrapper);
      fired = true;
      return listener.apply(emitter, args);
    }
    wrapper.listener = listener;
    return wrapper;
  }
  proto.once = function once(type, listener) {
    this.on(type, wrapOnce(this, type, listener));
    return this;
  };
  proto.prependOnceListener = function prependOnceListener(type, listener) {
    this.prependListener(type, wrapOnce(this, type, listener));
    return this;
  };

  function forget(emitter, type) {
    if (--emitter._eventsCount === 0) emitter._events = Object.create(null);
    else delete emitter._events[type];
  }
  proto.removeListener = function removeListener(type, listener) {
    checkFunction(listener, "listener");
    const events = this._events;
    const list = events?.[type];
    if (list === undefined) return this;
    if (typeof list === "function") {
      if (list !== listener && list.listener !== listener) return this;
      forget(this, type);
    } else {
      const i = list.findLastIndex(
        (item) => item === listener || item.listener === listener,
      );
      if (i < 0) return this;
      list.splice(i, 1);
      if (list.length === 1) events[type] = list[0];
    }
    if (events.removeListener !== undefined)
      this.emit("removeListener", type, listener.listener ?? listener);
    return this;
  };
  proto.off = proto.removeListener;
  proto.removeAllListeners = function removeAllListeners(type) {
    const events = this._events;
    if (events === undefined) return this;
    if (events.removeListener === undefined) {
      if (!arguments.length) {
        this._events = Object.create(null);
        this._eventsCount = 0;
      } else if (events[type] !== undefined) forget(this, type);
      return this;
    }
    if (!arguments.length) {
      for (const key of Reflect.ownKeys(events))
        if (key !== "removeListener") this.removeAllListeners(key);
      this.removeAllListeners("removeListener");
      this._events = Object.create(null);
      this._eventsCount = 0;
      return this;
    }
    const list = events[type];
    if (typeof list === "function") this.removeListener(type, list);
    else if (list)
      for (const listener of list.slice().reverse())
        this.removeListener(type, listener);
    return this;
  };

  function rawList(emitter, type) {
    const list = emitter._events?.[type];
    if (list === undefined) return [];
    return typeof list === "function" ? [list] : list.slice();
  }
  proto.listeners = function listeners(type) {
    return rawList(this, type).map((item) => item.listener ?? item);
  };
  proto.rawListeners = function rawListeners(type) {
    return rawList(this, type);
  };
  proto.listenerCount = function listenerCount(type, listener) {
    const list = this._events?.[type];
    if (list === undefined) return 0;
    if (listener != null)
      return rawList(this, type).filter(
        (item) => item === listener || item.listener === listener,
      ).length;
    return typeof list === "function" ? 1 : list.length;
  };
  proto.eventNames = function eventNames() {
    return this._eventsCount > 0 ? Reflect.ownKeys(this._events) : [];
  };

  function isTarget(value) {
    return typeof value?.addEventListener === "function";
  }
  function listen(emitter, type, listener, once) {
    if (typeof emitter?.on === "function") {
      if (once) emitter.once(type, listener);
      else emitter.on(type, listener);
      return () => emitter.removeListener(type, listener);
    }
    if (!isTarget(emitter))
      throw invalidType("emitter", "an instance of EventEmitter", emitter);
    emitter.addEventListener(type, listener, { once });
    return () => emitter.removeEventListener(type, listener);
  }
  function onAbort(signal, listener) {
    signal.addEventListener("abort", listener, { once: true });
    return () => signal.removeEventListener("abort", listener);
  }
  function aborted(signal) {
    return new AbortError(undefined, { cause: signal?.reason });
  }

  async function once(emitter, type, options = {}) {
    checkObject(options, "options");
    const { signal } = options;
    checkSignal(signal, "options.signal");
    if (signal?.aborted) throw aborted(signal);
    return new Promise((resolve, reject) => {
      const cleanups = [];
      const settle = (fn) => (value) => {
        for (const cleanup of cleanups) cleanup();
        fn(value);
      };
      const done = settle(resolve);
      cleanups.push(listen(emitter, type, (...args) => done(args), true));
      if (type !== "error" && typeof emitter.once === "function")
        cleanups.push(listen(emitter, "error", settle(reject), true));
      if (signal)
        cleanups.push(onAbort(signal, () => settle(reject)(aborted(signal))));
    });
  }

  function on(emitter, type, options = {}) {
    checkObject(options, "options");
    const { signal, close } = options;
    checkSignal(signal, "options.signal");
    if (signal?.aborted) throw aborted(signal);
    const high =
      options.highWaterMark ?? options.highWatermark ?? Number.MAX_SAFE_INTEGER;
    const low = options.lowWaterMark ?? options.lowWatermark ?? 1;
    checkLimit(high, "options.highWaterMark", 1);
    checkLimit(low, "options.lowWaterMark", 1);
    const values = [];
    const waiting = [];
    const cleanups = [];
    let error,
      failed = false,
      finished = false,
      paused = false;
    const end = () => ({ value: undefined, done: true });
    function stop() {
      for (const cleanup of cleanups.splice(0)) cleanup();
      finished = true;
      for (const { resolve } of waiting.splice(0)) resolve(end());
      return Promise.resolve(end());
    }
    function fail(reason) {
      if (waiting.length) waiting.shift().reject(reason);
      else {
        failed = true;
        error = reason;
      }
      stop();
    }
    function receive(...args) {
      if (waiting.length)
        return waiting.shift().resolve({ value: args, done: false });
      values.push(args);
      if (
        !paused &&
        values.length > high &&
        typeof emitter.pause === "function"
      ) {
        paused = true;
        emitter.pause();
      }
    }
    cleanups.push(listen(emitter, type, receive, false));
    if (type !== "error" && typeof emitter.on === "function")
      cleanups.push(listen(emitter, "error", fail, false));
    for (const name of close ?? [])
      cleanups.push(listen(emitter, name, stop, false));
    if (signal) cleanups.push(onAbort(signal, () => fail(aborted(signal))));
    const iterator = {
      next() {
        // Deliver buffered events before an error or the end.
        if (values.length) {
          const value = values.shift();
          if (paused && values.length < low) {
            paused = false;
            emitter.resume();
          }
          return Promise.resolve({ value, done: false });
        }
        if (failed) {
          failed = false;
          return Promise.reject(error);
        }
        if (finished) return stop();
        return new Promise((resolve, reject) => {
          waiting.push({ resolve, reject });
        });
      },
      return: stop,
      throw(reason) {
        if (!(reason instanceof Error))
          throw invalidType(
            "EventEmitter.AsyncIterator",
            "an instance of Error",
            reason,
          );
        fail(reason);
        return Promise.resolve(end());
      },
      [Symbol.asyncIterator]() {
        return this;
      },
    };
    if (Symbol.asyncDispose) iterator[Symbol.asyncDispose] = stop;
    return iterator;
  }

  function checkEmitter(emitter) {
    if (typeof emitter?.on !== "function")
      throw invalidType("emitter", "an instance of EventEmitter", emitter);
  }
  const targetLimits = new WeakMap();
  function checkLimitEmitter(emitter, method) {
    if (typeof emitter?.on !== "function" || typeof emitter[method] !== "function")
      throw invalidType("emitter", "an instance of EventEmitter or EventTarget", emitter);
  }
  Object.assign(EventEmitter, {
    addAbortListener(signal, listener) {
      if (signal === undefined)
        throw invalidType("signal", "an instance of AbortSignal", signal);
      checkSignal(signal, "signal");
      checkFunction(listener, "listener");
      let remove;
      if (signal.aborted) microtask(listener);
      else remove = onAbort(signal, listener);
      const dispose = () => remove?.();
      return Symbol.dispose ? { [Symbol.dispose]: dispose } : { dispose };
    },
    once,
    on,
    getEventListeners(emitter, type) {
      if (emitter instanceof EventTarget)
        return eventTargetListeners ? eventTargetListeners(emitter, type) : [];
      checkEmitter(emitter);
      return emitter.listeners(type);
    },
    getMaxListeners(emitter) {
      if (emitter instanceof EventTarget)
        return targetLimits.get(emitter) ?? defaultMaxListeners;
      checkLimitEmitter(emitter, "getMaxListeners");
      return emitter.getMaxListeners();
    },
    listenerCount(emitter, type) {
      if (emitter instanceof EventTarget)
        return eventTargetListeners ? eventTargetListeners(emitter, type).length : 0;
      checkEmitter(emitter);
      return emitter.listenerCount(type);
    },
    setMaxListeners(n = defaultMaxListeners, ...emitters) {
      checkLimit(n, "setMaxListeners");
      if (!emitters.length) defaultMaxListeners = n;
      for (const emitter of emitters) {
        if (emitter instanceof EventTarget) {
          targetLimits.set(emitter, n);
          continue;
        }
        checkLimitEmitter(emitter, "setMaxListeners");
        emitter.setMaxListeners(n);
      }
    },
    EventEmitter,
    usingDomains: false,
    captureRejectionSymbol: kRejection,
    errorMonitor: kErrorMonitor,
    EventEmitterAsyncResource: class EventEmitterAsyncResource {
      constructor() {
        throw unsupported("EventEmitterAsyncResource");
      }
    },
  });
  Object.defineProperties(EventEmitter, {
    captureRejections: {
      enumerable: true,
      get: () => proto[kCapture],
      set(value) {
        if (typeof value !== "boolean")
          throw invalidType(
            "EventEmitter.captureRejections",
            "of type boolean",
            value,
          );
        proto[kCapture] = value;
      },
    },
    defaultMaxListeners: {
      enumerable: true,
      get: () => defaultMaxListeners,
      set(value) {
        checkLimit(value, "defaultMaxListeners");
        defaultMaxListeners = value;
      },
    },
  });

  // Deliver process warnings through the VM's reporter and event queue.
  // An Error supplied by a caller retains its identity and custom fields.
  function emitWarning(target, warning, type, code) {
    let detail;
    if (type !== null && typeof type === "object" && !Array.isArray(type)) {
      ({ type, code, detail } = type);
    } else if (typeof type === "function") {
      type = code = undefined;
    } else if (typeof code === "function") code = undefined;
    if (type !== undefined && typeof type !== "string")
      throw invalidType("type", "of type string", type);
    if (code !== undefined && typeof code !== "string")
      throw invalidType("code", "of type string", code);
    if (typeof warning === "string") {
      warning = Object.assign(Error(warning), { name: type || "Warning" });
      if (code !== undefined) warning.code = code;
      if (typeof detail === "string") warning.detail = detail;
    } else if (!(warning instanceof Error))
      throw invalidType("warning", "of type string or an instance of Error", warning);
    if (warning.name === "DeprecationWarning") {
      if (target.noDeprecation) return;
      if (target.throwDeprecation) {
        nextTick(() => { throw warning; });
        return;
      }
    }
    // A fully synchronous test can finish without a timer turn. Record
    // output now and dispatch the event asynchronously like Node does.
    const prefix = warning.code ? "[" + warning.code + "] " : "";
    const extra = warning.detail ? "\n" + warning.detail : "";
    warn(prefix + String(warning) + extra);
    nextTick(() => target.emit("warning", warning));
  }

  return {
    EventEmitter,
    emitWarning,
    AbortError,
    kRejection,
    nextTick,
    microtask,
    inspect,
    failure,
    invalidType,
    unsupported,
    checkFunction,
    checkLimit,
    checkObject,
    checkSignal,
    onAbort,
    aborted,
  };
}
