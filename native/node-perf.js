// User timing, observers and histograms for node:perf_hooks. perf-hooks.js
// owns the clock and the resource entries that fetch implementations report.
function completePerfHooks(perf, internals, { now, every, getClone, providers }) {
  const { codes, validateObject, validateNumber, validateFunction, validateString,
    validateInteger, validateBoolean, unsupported } = internals;
  const { performance, PerformanceEntry, createEntry, resources } = perf;
  const illegal = () => { throw new codes.ERR_ILLEGAL_CONSTRUCTOR(); };
  const internal = Symbol("internal");
  const details = new WeakMap();
  const timeline = { mark: [], measure: [] };
  const marks = new Map();
  const milestones = ["nodeStart", "v8Start", "environment", "loopStart", "loopExit", "bootstrapComplete"];
  const nodeTiming = {
    name: "node", entryType: "node", startTime: 0,
    get duration() { return now(); },
    nodeStart: 0, v8Start: 0, environment: 0, bootstrapComplete: 0, loopStart: -1, loopExit: -1,
    idleTime: 0,
  };
  const clone = (value) => value == null ? null : getClone()(value);
  const byStart = (a, b) => a.startTime - b.startTime;
  function tag(Class, name, keys) {
    Object.defineProperty(Class.prototype, Symbol.toStringTag, { value: name, configurable: true });
    for (const key of keys) Object.defineProperty(Class.prototype, key, { enumerable: true });
  }
  const full = (entry) => ({
    name: entry.name, entryType: entry.entryType, startTime: entry.startTime,
    duration: entry.duration, detail: entry.detail,
  });

  class PerformanceMark extends PerformanceEntry {
    constructor(name, options) {
      if (!arguments.length) throw new codes.ERR_MISSING_ARGS("name");
      name = `${name}`;
      if (milestones.includes(name)) throw new codes.ERR_INVALID_ARG_VALUE("name", name);
      if (options != null) validateObject(options, "options");
      const startTime = options?.startTime ?? now();
      validateNumber(startTime, "startTime");
      if (startTime < 0) throw new codes.ERR_PERFORMANCE_INVALID_TIMESTAMP(startTime);
      marks.set(name, startTime);
      const detail = clone(options?.detail);
      super(...createEntry(name, "mark", startTime, 0));
      details.set(this, detail);
    }
    get detail() { return details.get(this); }
    toJSON() { return full(this); }
  }
  class PerformanceMeasure extends PerformanceEntry {
    constructor(token, name, startTime, duration, detail) {
      if (token !== internal) illegal();
      super(...createEntry(name, "measure", startTime, duration));
      details.set(this, detail);
    }
    get detail() { return details.get(this); }
    toJSON() { return full(this); }
  }
  tag(PerformanceMark, "PerformanceMark", ["detail"]);
  tag(PerformanceMeasure, "PerformanceMeasure", ["detail"]);

  const supported = Object.freeze(["function", "mark", "measure", "resource"]);
  const observers = new Set(), pending = new Set();
  function dispatch() {
    const ready = [...pending];
    pending.clear();
    for (const observer of ready) flush(observer);
  }
  function enqueue(entry) {
    for (const observer of observers) receive(observer, entry);
  }
  function wake(observer) {
    if (!pending.size) setImmediate(dispatch);
    pending.add(observer);
  }
  let flush, receive;
  class PerformanceObserverEntryList {
    #entries;
    constructor(token, entries) {
      if (token !== internal) illegal();
      this.#entries = entries.sort(byStart);
    }
    getEntries() { return this.#entries.slice(); }
    getEntriesByType(type) {
      if (!arguments.length) throw new codes.ERR_MISSING_ARGS("type");
      return this.#entries.filter((entry) => entry.entryType === `${type}`);
    }
    getEntriesByName(name, type) {
      if (!arguments.length) throw new codes.ERR_MISSING_ARGS("name");
      return this.#entries.filter((entry) =>
        entry.name === `${name}` && (type == null || entry.entryType === type));
    }
  }
  tag(PerformanceObserverEntryList, "PerformanceObserverEntryList",
    ["getEntries", "getEntriesByType", "getEntriesByName"]);
  class PerformanceObserver {
    #records = [];
    #types = new Set();
    #mode;
    #callback;
    static {
      flush = (observer) => observer.#callback(
        new PerformanceObserverEntryList(internal, observer.takeRecords()), observer);
      receive = (observer, entry) => {
        if (!observer.#types.has(entry.entryType)) return;
        observer.#records.push(entry);
        wake(observer);
      };
    }
    constructor(callback) {
      validateFunction(callback, "callback");
      this.#callback = callback;
    }
    static get supportedEntryTypes() { return supported; }
    observe(options = {}) {
      validateObject(options, "options");
      const { entryTypes, type, buffered } = options;
      if (entryTypes === undefined && type === undefined)
        throw new codes.ERR_MISSING_ARGS("options.entryTypes", "options.type");
      if (entryTypes != null && type != null)
        throw new codes.ERR_INVALID_ARG_VALUE("options.entryTypes", entryTypes,
          "options.entryTypes can not set with options.type together");
      const mode = entryTypes === undefined ? "single" : "multiple";
      if (this.#mode && this.#mode !== mode)
        throw new DOMException("PerformanceObserver can not change to " +
          (mode === "single" ? "single observation" : "multiple observations"), "InvalidModificationError");
      this.#mode = mode;
      if (mode === "multiple") {
        if (!Array.isArray(entryTypes))
          throw new codes.ERR_INVALID_ARG_TYPE("options.entryTypes", "string[]", entryTypes);
        this.#types = new Set(entryTypes.filter((name) => supported.includes(name)));
      } else {
        if (!supported.includes(type)) return;
        this.#types.add(type);
        if (buffered) {
          this.#records.push(...select(undefined, type));
          wake(this);
        }
      }
      if (this.#types.size) observers.add(this);
      else this.disconnect();
    }
    disconnect() {
      observers.delete(this);
      pending.delete(this);
      this.#records = [];
      this.#types.clear();
      this.#mode = undefined;
    }
    takeRecords() {
      const records = this.#records;
      this.#records = [];
      return records;
    }
  }
  tag(PerformanceObserver, "PerformanceObserver", ["observe", "disconnect", "takeRecords"]);

  function select(name, type) {
    const lists = { mark: timeline.mark, measure: timeline.measure, resource: resources() };
    if (type !== undefined && !Object.hasOwn(lists, type)) return [];
    const found = type === undefined ? Object.values(lists).flat() : lists[type].slice();
    return (name === undefined ? found : found.filter((entry) => entry.name === name)).sort(byStart);
  }
  function timeOf(mark) {
    if (mark === undefined) return;
    if (typeof mark === "number") {
      if (mark < 0) throw new codes.ERR_PERFORMANCE_INVALID_TIMESTAMP(mark);
      return mark;
    }
    const name = `${mark}`;
    if (milestones.includes(name)) return nodeTiming[name];
    if (!marks.has(name))
      throw new DOMException(`The "${name}" performance mark has not been set`, "SyntaxError");
    return marks.get(name);
  }
  function range(options, endMark) {
    const invalid = (text) => { throw new codes.ERR_PERFORMANCE_MEASURE_INVALID_OPTIONS(text); };
    const { start, end, duration } = typeof options === "object" ? options : {};
    const given = start !== undefined || end !== undefined;
    if (given && endMark !== undefined) invalid("endMark must not be specified");
    if (start !== undefined && end !== undefined && duration !== undefined)
      invalid("Must not have options.start, options.end, and options.duration specified");
    let to;
    if (endMark !== undefined) to = timeOf(endMark);
    else if (end !== undefined) to = timeOf(end);
    else if (start !== undefined && duration !== undefined) to = timeOf(start) + timeOf(duration);
    else to = now();
    let from = 0;
    if (typeof options === "string") from = timeOf(options);
    else if (start !== undefined) from = timeOf(start);
    else if (given && duration !== undefined) from = to - timeOf(duration);
    return [from, to - from];
  }
  function clear(type) {
    return function (name) {
      if (name !== undefined) name = `${name}`;
      if (type === "mark") {
        if (milestones.includes(name)) throw new codes.ERR_INVALID_ARG_VALUE("name", name);
        if (name === undefined) marks.clear();
        else marks.delete(name);
      }
      timeline[type] = name === undefined ? [] : timeline[type].filter((entry) => entry.name !== name);
    };
  }

  function eventLoopUtilization() {
    return { idle: 0, active: 0, utilization: 0 };
  }
  function timerify(fn, options = {}) {
    validateFunction(fn, "fn");
    validateObject(options, "options");
    const { histogram } = options;
    if (histogram !== undefined && typeof histogram?.record !== "function")
      throw new codes.ERR_INVALID_ARG_TYPE("options.histogram", "RecordableHistogram", histogram);
    function complete(start, args) {
      const duration = now() - start;
      histogram?.record(Math.max(1, Math.ceil(duration * 1e6)));
      const entry = Reflect.construct(PerformanceEntry, createEntry(fn.name, "function", start, duration));
      details.set(entry, args);
      Object.defineProperty(entry, "detail", { value: args, enumerable: true, configurable: true });
      Object.assign(entry, args);
      enqueue(entry);
    }
    function timerified(...args) {
      const start = now();
      if (new.target) {
        const object = Reflect.construct(fn, args, fn);
        complete(start, args);
        return object;
      }
      const result = Reflect.apply(fn, this, args);
      if (typeof result?.finally === "function") return result.finally(() => complete(start, args));
      complete(start, args);
      return result;
    }
    return Object.defineProperties(timerified, {
      length: { value: fn.length, enumerable: true, configurable: false },
      name: { value: "timerified " + fn.name, enumerable: true, configurable: false },
    });
  }

  // An HDR histogram: a value keeps the given number of significant decimal
  // digits, so percentiles report the top of a bucket, exactly as in Node.
  const integers = (value, name) => {
    if (typeof value !== "bigint") validateInteger(value, name, 1);
    return Number(value);
  };
  class Histogram {
    #counts = new Map();
    #lowest; #highest; #half; #unit;
    #total = 0; #exceeds = 0;
    #min = Infinity; #max = 0;
    constructor(token, lowest, highest, figures) {
      if (token !== internal) illegal();
      this.#lowest = lowest;
      this.#highest = highest;
      this.#half = 2 ** (Math.ceil(Math.log2(2 * 10 ** figures)) - 1);
      this.#unit = Math.floor(Math.log2(lowest));
    }
    #size(value) {
      const bucket = Math.max(0, Math.floor(Math.log2(Math.max(value, 1))) - this.#unit -
        Math.log2(this.#half));
      return 2 ** (this.#unit + bucket);
    }
    #low(value) {
      const size = this.#size(value);
      return Math.floor(value / size) * size;
    }
    #high(value) { return this.#low(value) + this.#size(value) - 1; }
    #middle(value) { return this.#low(value) + Math.floor(this.#size(value) / 2); }
    #sorted() { return [...this.#counts].sort(([a], [b]) => a - b); }
    #add(value, count) {
      const key = this.#low(value);
      this.#counts.set(key, (this.#counts.get(key) ?? 0) + count);
      this.#total += count;
      this.#min = Math.min(this.#min, value);
      this.#max = Math.max(this.#max, value);
    }
    get count() { return this.#total; }
    get countBigInt() { return BigInt(this.#total); }
    get exceeds() { return this.#exceeds; }
    get exceedsBigInt() { return BigInt(this.#exceeds); }
    get min() { return this.#total ? this.#low(this.#min) : 9223372036854776000; }
    get minBigInt() { return this.#total ? BigInt(this.min) : 9223372036854775807n; }
    get max() { return this.#total ? this.#high(this.#max) : 0; }
    get maxBigInt() { return BigInt(this.max); }
    get mean() {
      let sum = 0;
      for (const [value, count] of this.#counts) sum += this.#middle(value) * count;
      return sum / this.#total;
    }
    get stddev() {
      const { mean } = this;
      let sum = 0;
      for (const [value, count] of this.#counts) sum += (this.#middle(value) - mean) ** 2 * count;
      return Math.sqrt(sum / this.#total);
    }
    percentile(percentile) {
      validateNumber(percentile, "percentile");
      if (Number.isNaN(percentile) || percentile <= 0 || percentile > 100)
        throw new codes.ERR_OUT_OF_RANGE("percentile", "> 0 && <= 100", percentile);
      return this.#at(percentile);
    }
    percentileBigInt(percentile) { return BigInt(this.percentile(percentile)); }
    #at(percentile) {
      const wanted = Math.max(1, Math.floor(percentile / 100 * this.#total + 0.5));
      let seen = 0;
      for (const [value, count] of this.#sorted())
        if ((seen += count) >= wanted) return this.#high(value);
      return 0;
    }
    get percentiles() {
      const result = new Map();
      if (!this.#total) return result.set(100, 0);
      // Five steps per halving of the distance to 100 percent, as in HDR.
      const rows = this.#sorted();
      let seen = 0, level = 0;
      for (const [value, count] of rows) {
        seen += count;
        const reached = 100 * seen / this.#total;
        while (level <= reached && level < 100) {
          result.set(level, this.#high(value));
          const halvings = Math.floor(Math.log2(100 / (100 - level))) + 1;
          level += 100 / (2 ** halvings);
          if (level >= 100 || (seen === this.#total && level > reached)) break;
        }
        if (seen === this.#total) break;
      }
      return result.set(100, this.max);
    }
    get percentilesBigInt() {
      return new Map([...this.percentiles].map(([key, value]) => [key, BigInt(value)]));
    }
    reset() {
      this.#counts.clear();
      this.#total = this.#exceeds = this.#max = 0;
      this.#min = Infinity;
    }
    toJSON() {
      const { count, min, max, mean, exceeds, stddev } = this;
      return { count, min, max, mean, exceeds, stddev, percentiles: Object.fromEntries(this.percentiles) };
    }
    static record(target, value) {
      if (value > target.#highest) target.#exceeds++;
      else target.#add(value, 1);
    }
    static merge(target, other) {
      for (const [value, count] of other.#counts) target.#add(value, count);
      target.#min = Math.min(target.#min, other.#min);
      target.#max = Math.max(target.#max, other.#max);
      target.#exceeds += other.#exceeds;
    }
  }
  class RecordableHistogram extends Histogram {
    #last;
    record(value) {
      Histogram.record(this, integers(value, "val"));
    }
    recordDelta() {
      const time = Math.round(now() * 1e6);
      if (this.#last !== undefined) Histogram.record(this, Math.max(1, time - this.#last));
      this.#last = time;
    }
    add(other) {
      if (!(other instanceof RecordableHistogram))
        throw new codes.ERR_INVALID_ARG_TYPE("other", "RecordableHistogram", other);
      Histogram.merge(this, other);
    }
  }
  function createHistogram(options = {}) {
    validateObject(options, "options");
    const { lowest = 1, highest = Number.MAX_SAFE_INTEGER, figures = 3 } = options;
    if (typeof lowest !== "bigint") validateInteger(lowest, "options.lowest", 1);
    if (typeof highest !== "bigint") validateInteger(highest, "options.highest", 2 * Number(lowest));
    else if (highest < 2n * BigInt(lowest)) throw new codes.ERR_INVALID_ARG_VALUE("options.highest", highest);
    validateInteger(figures, "options.figures", 1, 5);
    return new RecordableHistogram(internal, Number(lowest), Number(highest), figures);
  }

  // Node samples the distance between two turns of a repeating timer, so each
  // value includes the resolution. This uses the event loop of the test file.
  class ELDHistogram extends Histogram {
    #resolution; #stop;
    constructor(token, resolution) {
      super(token, 1, 3.6e12, 3);
      this.#resolution = resolution;
    }
    enable() {
      if (this.#stop) return false;
      let previous;
      this.#stop = every(() => {
        const time = Math.round(now() * 1e6);
        if (previous !== undefined && time > previous) Histogram.record(this, time - previous);
        previous = time;
      }, this.#resolution);
      return true;
    }
    disable() {
      if (!this.#stop) return false;
      this.#stop();
      this.#stop = undefined;
      return true;
    }
    [Symbol.dispose]() { this.disable(); }
  }
  function monitorEventLoopDelay(options = {}) {
    validateObject(options, "options");
    const { samplePerIteration = false, resolution = 10 } = options;
    validateBoolean(samplePerIteration, "options.samplePerIteration");
    validateInteger(resolution, "options.resolution", 1);
    return new ELDHistogram(internal, resolution);
  }

  const members = {
    mark(name, options = {}) {
      if (!arguments.length) throw new codes.ERR_MISSING_ARGS("name");
      const entry = new PerformanceMark(name, options);
      enqueue(entry);
      timeline.mark.push(entry);
      return entry;
    },
    measure(name, options = {}, endMark) {
      if (!arguments.length) throw new codes.ERR_MISSING_ARGS("name");
      validateString(name, "name");
      const [start, duration] = range(options ?? 0, endMark);
      const entry = new PerformanceMeasure(internal, name, start, duration, clone(options?.detail));
      enqueue(entry);
      timeline.measure.push(entry);
      return entry;
    },
    clearMarks: clear("mark"),
    clearMeasures: clear("measure"),
    getEntries: () => select(),
    getEntriesByName(name, type) {
      if (!arguments.length) throw new codes.ERR_MISSING_ARGS("name");
      return select(`${name}`, type === undefined ? type : `${type}`);
    },
    getEntriesByType(type) {
      if (!arguments.length) throw new codes.ERR_MISSING_ARGS("type");
      return select(undefined, `${type}`);
    },
    toJSON: () => ({
      nodeTiming, timeOrigin: performance.timeOrigin, eventLoopUtilization: eventLoopUtilization(),
    }),
    eventLoopUtilization, timerify, nodeTiming,
  };
  Object.assign(performance, members);
  const { markResourceTiming } = performance;
  performance.markResourceTiming = (...args) => {
    const entry = markResourceTiming(...args);
    enqueue(entry);
    return entry;
  };
  // The runtime creates performance before the class is ever needed.
  class Performance extends EventTarget {
    constructor() { illegal(); }
    static [Symbol.hasInstance](value) { return value === performance; }
  }
  Object.defineProperty(performance, Symbol.toStringTag, { value: "Performance", configurable: true });

  return Object.assign(perf, {
    Performance, PerformanceMark, PerformanceMeasure, PerformanceObserver,
    PerformanceObserverEntryList, eventLoopUtilization, timerify, createHistogram,
    monitorEventLoopDelay,
    createSlidingWindowHistogram: unsupported("perf_hooks.createSlidingWindowHistogram"),
    importHistogram: unsupported("perf_hooks.importHistogram"),
    constants: Object.freeze({ ...providers }),
  });
}
