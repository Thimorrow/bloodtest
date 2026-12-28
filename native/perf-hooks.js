function createPerfHooks(hostTime) {
  const timeOrigin = hostTime(true);
  // Only explicitly reported resources enter this per-realm timeline. A
  // timing entry records a caller's measurements and never performs I/O.
  const entries = [];
  let capacity = 250;
  const internal = Symbol("performance entry");
  const records = new WeakMap();

  class PerformanceEntry {
    constructor(token, data) {
      if (token !== internal)
        throw Object.assign(TypeError("Illegal constructor"), {
          code: "ERR_ILLEGAL_CONSTRUCTOR",
        });
      records.set(this, data);
    }
    get [Symbol.toStringTag]() {
      return "PerformanceEntry";
    }
    get name() {
      return records.get(this).name;
    }
    get entryType() {
      return records.get(this).type ?? "resource";
    }
    get startTime() {
      return records.get(this).timing.startTime;
    }
    get duration() {
      const { timing } = records.get(this);
      return timing.duration ?? timing.endTime - timing.startTime;
    }
    toJSON() {
      return {
        name: this.name,
        entryType: this.entryType,
        startTime: this.startTime,
        duration: this.duration,
      };
    }
  }

  const fields = {
    initiatorType: (r) => r.initiator,
    nextHopProtocol: (r) =>
      r.timing.finalConnectionTimingInfo?.ALPNNegotiatedProtocol,
    workerStart: (r) => r.timing.finalServiceWorkerStartTime,
    redirectStart: (r) => r.timing.redirectStartTime,
    redirectEnd: (r) => r.timing.redirectEndTime,
    fetchStart: (r) => r.timing.postRedirectStartTime,
    domainLookupStart: (r) =>
      r.timing.finalConnectionTimingInfo?.domainLookupStartTime,
    domainLookupEnd: (r) =>
      r.timing.finalConnectionTimingInfo?.domainLookupEndTime,
    connectStart: (r) =>
      r.timing.finalConnectionTimingInfo?.connectionStartTime,
    connectEnd: (r) => r.timing.finalConnectionTimingInfo?.connectionEndTime,
    secureConnectionStart: (r) =>
      r.timing.finalConnectionTimingInfo?.secureConnectionStartTime,
    requestStart: (r) => r.timing.finalNetworkRequestStartTime,
    finalResponseHeadersStart: (r) => r.timing.finalNetworkResponseStartTime,
    firstInterimResponseStart: (r) =>
      r.timing.firstInterimNetworkResponseStartTime || 0,
    responseStart: (r) =>
      r.timing.firstInterimNetworkResponseStartTime ||
      r.timing.finalNetworkResponseStartTime,
    responseEnd: (r) => r.timing.endTime,
    transferSize: (r) =>
      r.cache === "local" ? 0 : r.timing.encodedBodySize + 300,
    encodedBodySize: (r) => r.timing.encodedBodySize,
    decodedBodySize: (r) => r.timing.decodedBodySize,
    deliveryType: (r) => r.delivery,
    responseStatus: (r) => r.status,
    renderBlockingStatus: () => "non-blocking",
    contentType: (r) => r.body?.contentType ?? "",
    contentEncoding: (r) => r.body?.contentEncoding ?? "",
  };

  class PerformanceResourceTiming extends PerformanceEntry {
    get [Symbol.toStringTag]() {
      return "PerformanceResourceTiming";
    }
    toJSON() {
      const result = super.toJSON();
      for (const key of Object.keys(fields)) result[key] = this[key];
      return result;
    }
  }
  for (const key of ["name", "entryType", "startTime", "duration"])
    Object.defineProperty(PerformanceEntry.prototype, key, {
      enumerable: true,
    });
  for (const [key, read] of Object.entries(fields))
    Object.defineProperty(PerformanceResourceTiming.prototype, key, {
      configurable: true,
      enumerable: true,
      get() {
        return read(records.get(this));
      },
    });

  function markResourceTiming(
    timing,
    name,
    initiator,
    global,
    cache,
    body,
    status,
    delivery = "",
  ) {
    if (cache !== "" && cache !== "local")
      throw Object.assign(Error("cache must be an empty string or 'local'"), {
        code: "ERR_INTERNAL_ASSERTION",
      });
    if (
      !timing ||
      typeof timing !== "object" ||
      typeof name !== "string" ||
      typeof initiator !== "string"
    )
      throw Object.assign(
        TypeError("Expected resource timing data, URL and initiator"),
        {
          code: "ERR_INVALID_ARG_TYPE",
        },
      );
    const data = { timing, name, initiator, cache, body, status, delivery };
    const entry = new PerformanceResourceTiming(internal, data);
    if (entries.length < capacity) entries.push(entry);
    return entry;
  }

  function missing(name) {
    throw Object.assign(TypeError('The "' + name + '" argument must be specified'), {
      code: "ERR_MISSING_ARGS",
    });
  }
  const ordered = (values) => values.sort((a, b) => a.startTime - b.startTime);
  // node-perf.js builds marks and measures on the same entry class.
  const shared = {
    createEntry: (name, type, startTime, duration) => [internal, { name, type, timing: { startTime, duration } }],
    resources: () => entries,
  };
  return Object.defineProperties({
    PerformanceEntry,
    PerformanceResourceTiming,
    performance: {
      get timeOrigin() {
        return timeOrigin;
      },
      now() {
        return hostTime(false);
      },
      markResourceTiming,
      getEntries() {
        return ordered(entries.slice());
      },
      getEntriesByType(type) {
        if (!arguments.length) missing("type");
        return String(type) === "resource" ? ordered(entries.slice()) : [];
      },
      getEntriesByName(name, type) {
        if (!arguments.length) missing("name");
        if (type !== undefined && String(type) !== "resource") return [];
        const key = String(name);
        return ordered(entries.filter((e) => e.name === key));
      },
      clearResourceTimings(name) {
        if (name === undefined) entries.length = 0;
        else {
          let saved = 0;
          for (const entry of entries)
            if (entry.name !== name) entries[saved++] = entry;
          entries.length = saved;
        }
      },
      setResourceTimingBufferSize(size) {
        capacity = Number(size) >>> 0;
      },
    },
  }, Object.fromEntries(Object.entries(shared).map(([key, value]) => [key, { value }])));
}
