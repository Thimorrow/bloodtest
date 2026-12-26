// Channels are private to one test file. Subscriber failures are reported
// on the runtime's next tick, after the remaining listeners have run.
function createDiagnostics(nextTick, getEvents) {
  const registry = new Map();

  function invalid(name, expected, value) {
    throw getEvents().invalidType(name, expected, value);
  }

  function report(error) {
    nextTick(() => {
      throw error;
    });
  }

  class Channel {
    #listeners = [];
    #stores = new Map();
    constructor(name) {
      this.name = name;
      registry.set(name, this);
    }
    get hasSubscribers() {
      return !!(this.#listeners.length || this.#stores.size);
    }
    subscribe(fn) {
      if (typeof fn !== "function")
        invalid("subscription", "of type function", fn);
      // Copy on changes so subscribing or removing a listener during publish
      // affects the next message and leaves this delivery intact.
      this.#listeners = [...this.#listeners, fn];
    }
    unsubscribe(fn) {
      const index = this.#listeners.indexOf(fn);
      if (index < 0) return false;
      const listeners = this.#listeners.slice();
      listeners.splice(index, 1);
      this.#listeners = listeners;
      return true;
    }
    publish(message) {
      for (const listener of this.#listeners) {
        try {
          listener(message, this.name);
        } catch (error) {
          report(error);
        }
      }
    }
    bindStore(store, transform) {
      this.#stores.set(store, transform);
    }
    unbindStore(store) {
      return this.#stores.delete(store);
    }
    runStores(context, fn, thisArg, ...args) {
      let invoke = () => {
        this.publish(context);
        return Reflect.apply(fn, thisArg, args);
      };
      // The last binding surrounds previous ones. Its value is visible
      // both to their transforms and to the subscribers.
      for (const [store, transform] of this.#stores) {
        const inner = invoke;
        invoke = () => {
          let value;
          try {
            value = transform ? transform(context) : context;
          } catch (error) {
            report(error);
            return inner();
          }
          return store.run(value, inner);
        };
      }
      return invoke();
    }
  }

  function channel(name) {
    const current = registry.get(name);
    if (current) return current;
    if (typeof name !== "string" && typeof name !== "symbol")
      invalid("channel", "one of type string or symbol", name);
    return new Channel(name);
  }
  function hasSubscribers(name) {
    return registry.get(name)?.hasSubscribers ?? false;
  }
  function subscribe(name, fn) {
    channel(name).subscribe(fn);
  }
  function unsubscribe(name, fn) {
    return registry.get(name)?.unsubscribe(fn) ?? false;
  }

  const phases = ["start", "end", "asyncStart", "asyncEnd", "error"];
  class TracingChannel {
    constructor(source) {
      if (typeof source !== "string" && (!source || typeof source !== "object"))
        invalid(
          "nameOrChannels",
          "of type string or an instance of TracingChannel or Object",
          source,
        );
      for (const key of phases) {
        const value =
          typeof source === "string"
            ? channel("tracing:" + source + ":" + key)
            : source[key];
        if (!(value instanceof Channel))
          invalid("nameOrChannels." + key, "an instance of Channel", value);
        Object.defineProperty(this, key, { value });
      }
    }
    get hasSubscribers() {
      return phases.some((key) => this[key].hasSubscribers);
    }
    subscribe(handlers) {
      for (const key of phases) {
        const fn = handlers[key];
        if (fn) this[key].subscribe(fn);
      }
    }
    unsubscribe(handlers) {
      let all = true;
      for (const key of phases) {
        const fn = handlers[key];
        if (fn && !this[key].unsubscribe(fn)) all = false;
      }
      return all;
    }
    #dispatch(context, invoke) {
      return this.start.runStores(context, () => {
        try {
          return invoke();
        } catch (error) {
          context.error = error;
          this.error.publish(context);
          throw error;
        } finally {
          this.end.publish(context);
        }
      });
    }
    traceSync(fn, context = {}, thisArg, ...args) {
      if (!this.hasSubscribers) return Reflect.apply(fn, thisArg, args);
      return this.#dispatch(context, () => {
        context.result = Reflect.apply(fn, thisArg, args);
        return context.result;
      });
    }
    tracePromise(fn, context = {}, thisArg, ...args) {
      if (!this.hasSubscribers) return Reflect.apply(fn, thisArg, args);
      // The synchronous end precedes settlement, including for non-Promises.
      return this.#dispatch(context, () =>
        Promise.resolve(Reflect.apply(fn, thisArg, args)).then(
          (value) => {
            context.result = value;
            this.asyncStart.publish(context);
            this.asyncEnd.publish(context);
            return value;
          },
          (error) => {
            context.error = error;
            this.error.publish(context);
            this.asyncStart.publish(context);
            this.asyncEnd.publish(context);
            throw error;
          },
        ),
      );
    }
    traceCallback(fn, position = -1, context = {}, thisArg, ...args) {
      if (!this.hasSubscribers) return Reflect.apply(fn, thisArg, args);
      let index = Math.trunc(+position) || 0;
      if (index < 0) index += args.length;
      const callback = args[index];
      if (typeof callback !== "function")
        invalid("callback", "of type function", callback);
      const tracer = this;
      args[index] = function (...values) {
        if (values[0]) {
          context.error = values[0];
          tracer.error.publish(context);
        } else context.result = values[1];
        tracer.asyncStart.runStores(context, () => {
          try {
            Reflect.apply(callback, this, values);
          } finally {
            tracer.asyncEnd.publish(context);
          }
        });
      };
      return this.#dispatch(context, () => Reflect.apply(fn, thisArg, args));
    }
  }

  function tracingChannel(nameOrChannels) {
    return new TracingChannel(nameOrChannels);
  }
  return {
    channel,
    hasSubscribers,
    subscribe,
    tracingChannel,
    unsubscribe,
    Channel,
  };
}
