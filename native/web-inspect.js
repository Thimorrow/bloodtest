// util.inspect for web classes. Node defines a custom formatter on each of
// them. Here the classes load on their own, so the formatter finds them.
function createWebInspect(inspect, classes) {
  const plain = (name, value, options) => name + " " + inspect(value, options);
  const at = (depth) => (depth === null ? null : depth - 1);
  // Like Node, pass on the depth of the whole call and not what is left of it.
  const nested = (name, fields, marker = (options) => options.stylize(`[${name}]`, "special")) =>
    (value, depth, options) => {
      if (depth !== null && depth < 0) return marker(options);
      return plain(name, fields(value), { ...options, depth: at(options.depth) });
    };
  const fetchClass = (name, fields) => (value, _depth, options) => plain(name, fields(value), options);
  const pick = (...keys) => (value) => Object.fromEntries(keys.map((key) => [key, value[key]]));
  function pairs(list, name, depth, options) {
    if (depth !== null && depth < 0) return options.stylize("[Object]", "special");
    const inner = { ...options, depth: at(depth) };
    const items = list.map((entry) => entry.map((text) => inspect(text, inner)).join(" => "));
    if (!items.length) return name + " {}";
    const width = items.join(", ").replace(/\x1b\[\d\d?m/g, "").length;
    return width > options.breakLength
      ? `${name} {\n  ${items.join(",\n  ")} }` : `${name} { ${items.join(", ")} }`;
  }
  const stream = (name, fields) => nested(name, fields, () => undefined);
  const state = (value) => ({ locked: value.locked, state: value._state });
  const formatters = {
    URL(value, depth, options) {
      if (depth !== null && depth < 0) return value;
      const { constructor } = value;
      const fields = Object.assign(Object.create({ constructor }), pick("href", "origin", "protocol",
        "username", "password", "host", "hostname", "port", "pathname", "search", "searchParams", "hash")(value));
      return plain(constructor.name, fields, options);
    },
    URLSearchParams: (value, depth, options) => pairs([...value], value.constructor.name, depth, options),
    Headers: fetchClass("Headers", (value) => Object.fromEntries(value)),
    FormData: fetchClass("FormData", (value) => {
      const fields = { __proto__: null };
      for (const [key, item] of value)
        fields[key] = !(key in fields) ? item : Array.isArray(fields[key]) ? [...fields[key], item] : [fields[key], item];
      return { ...fields };
    }),
    Request: fetchClass("Request", (value) => ({
      method: value.method, url: value.url, headers: value.headers, destination: "",
      referrer: "about:client", referrerPolicy: "", mode: "cors", credentials: "same-origin",
      cache: "default", redirect: "follow", integrity: "", keepalive: false, isReloadNavigation: false,
      isHistoryNavigation: false, ...pick("signal")(value),
    })),
    Response: fetchClass("Response", pick("status", "statusText", "headers", "body", "bodyUsed", "ok",
      "redirected", "type", "url")),
    AbortController: nested("AbortController", pick("signal"), () => "AbortController {}"),
    AbortSignal: nested("AbortSignal", pick("aborted")),
    File: nested("File", pick("size", "type", "name", "lastModified")),
    Blob: nested("Blob", pick("size", "type")),
    Event: (value, depth, options) => nested(value.constructor.name,
      pick("type", "defaultPrevented", "cancelable", "timeStamp"), () => value.constructor.name)(value, depth, options),
    EventTarget: (value, depth) => value.constructor.name + (depth !== null && depth < 0 ? "" : " {}"),
    TextDecoder: (value, depth, options) => depth !== null && depth < 0 ? value
      : plain("TextDecoder", pick("encoding", "fatal", "ignoreBOM")(value)),
    TextEncoder: (value, depth, options) => depth !== null && depth < 0
      ? value : inspect({ encoding: value.encoding }, options),
    ReadableStream: stream("ReadableStream", (value) => ({
      ...state(value), supportsBYOB: "byobRequest" in value._readableStreamController,
    })),
    WritableStream: stream("WritableStream", state),
    TransformStream: stream("TransformStream", (value) => ({
      readable: value.readable, writable: value.writable, backpressure: value._backpressure,
    })),
  };
  // Subclasses with a custom formatter come before their base class.
  return (value) => {
    const loaded = classes();
    for (const name of Object.keys(formatters)) {
      const Class = loaded[name];
      if (typeof Class === "function" && Class.prototype.isPrototypeOf(value)) return formatters[name];
    }
  };
}
