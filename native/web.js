function createWeb(getBlobs, getForms, abortTimer) {
  // The index is the legacy error code.
  const errorNames =
    ",IndexSizeError,,HierarchyRequestError,WrongDocumentError,InvalidCharacterError,,NoModificationAllowedError,NotFoundError,NotSupportedError,InUseAttributeError,InvalidStateError,SyntaxError,InvalidModificationError,NamespaceError,InvalidAccessError,,TypeMismatchError,SecurityError,NetworkError,AbortError,URLMismatchError,QuotaExceededError,TimeoutError,InvalidNodeTypeError,DataCloneError".split(
      ",",
    );
  // Web IDL attributes are branded prototype accessors. The legacy
  // constants are enumerable on both the constructor and the prototype.
  class DOMException extends Error {
    #name;
    #message;
    constructor(message = "", name = "Error") {
      super();
      this.#message = `${message}`;
      this.#name = `${name}`;
    }
    get name() { return this.#name; }
    get message() { return this.#message; }
    get code() { return Math.max(0, errorNames.indexOf(this.#name)); }
  }
  for (const key of ["name", "message", "code"])
    Object.defineProperty(DOMException.prototype, key, { enumerable: true });
  const legacy = [
    "INDEX_SIZE", "DOMSTRING_SIZE", "HIERARCHY_REQUEST", "WRONG_DOCUMENT",
    "INVALID_CHARACTER", "NO_DATA_ALLOWED", "NO_MODIFICATION_ALLOWED",
    "NOT_FOUND", "NOT_SUPPORTED", "INUSE_ATTRIBUTE", "INVALID_STATE", "SYNTAX",
    "INVALID_MODIFICATION", "NAMESPACE", "INVALID_ACCESS", "VALIDATION",
    "TYPE_MISMATCH", "SECURITY", "NETWORK", "ABORT", "URL_MISMATCH",
    "QUOTA_EXCEEDED", "TIMEOUT", "INVALID_NODE_TYPE", "DATA_CLONE",
  ];
  for (const [i, key] of legacy.entries())
    for (const target of [DOMException, DOMException.prototype])
      Object.defineProperty(target, key + "_ERR", { value: i + 1, enumerable: true });

  // Node has EventTarget without a DOM tree. The jsdom environment replaces
  // these constructors with the document's own realm before running setup.
  const eventState = new WeakMap();
  const phases = { NONE: 0, CAPTURING_PHASE: 1, AT_TARGET: 2, BUBBLING_PHASE: 3 };
  function eventStateOf(event) {
    const state = eventState.get(event);
    if (!state) throw TypeError("Expected an Event");
    return state;
  }
  class Event {
    constructor(type, options = {}) {
      if (!arguments.length) throw TypeError("An event type is required");
      const init = dictionary(options);
      eventState.set(this, {
        type: String(type),
        bubbles: Boolean(init.bubbles),
        cancelable: Boolean(init.cancelable),
        composed: Boolean(init.composed),
        timeStamp: globalThis.performance?.now?.() ?? Date.now(),
        target: null,
        current: null,
        trusted: false,
        canceled: false,
        stopped: false,
        immediate: false,
        passive: false,
      });
    }
    get type() { return eventStateOf(this).type; }
    get bubbles() { return eventStateOf(this).bubbles; }
    get cancelable() { return eventStateOf(this).cancelable; }
    get composed() { return eventStateOf(this).composed; }
    get timeStamp() { return eventStateOf(this).timeStamp; }
    get isTrusted() { return eventStateOf(this).trusted; }
    get target() { return eventStateOf(this).target; }
    get currentTarget() { return eventStateOf(this).current; }
    get srcElement() { return eventStateOf(this).target; }
    get eventPhase() { return eventStateOf(this).current ? phases.AT_TARGET : phases.NONE; }
    get defaultPrevented() { return eventStateOf(this).canceled; }
    get returnValue() { return !eventStateOf(this).canceled; }
    set returnValue(value) { if (!value) this.preventDefault(); }
    get cancelBubble() { return eventStateOf(this).stopped; }
    set cancelBubble(value) { if (value) this.stopPropagation(); }
    composedPath() {
      const current = eventStateOf(this).current;
      return current ? [current] : [];
    }
    preventDefault() {
      const state = eventStateOf(this);
      if (state.cancelable && !state.passive) state.canceled = true;
    }
    stopPropagation() { eventStateOf(this).stopped = true; }
    stopImmediatePropagation() {
      const state = eventStateOf(this);
      state.immediate = state.stopped = true;
    }
    initEvent(type, bubbles = false, cancelable = false) {
      const state = eventStateOf(this);
      if (state.current) return;
      state.type = String(type);
      state.bubbles = Boolean(bubbles);
      state.cancelable = Boolean(cancelable);
      state.target = null;
      state.trusted = state.stopped = state.immediate = state.canceled = false;
    }
  }
  for (const [key, value] of Object.entries(phases))
    Object.defineProperty(Event, key, { value, enumerable: true });

  class CustomEvent extends Event {
    #detail;
    constructor(type, options = {}) {
      super(...arguments);
      this.#detail = options?.detail ?? null;
    }
    get detail() { return this.#detail; }
  }
  class MessageEvent extends Event {
    #data;
    #origin;
    #lastEventId;
    #ports = Object.freeze([]);
    constructor(type, options = {}) {
      super(...arguments);
      this.#init(dictionary(options));
    }
    #init({ data = null, origin = "", lastEventId = "", source = null, ports = [] }) {
      // Transferring a live MessagePort requires a host channel.
      if (source !== null || [...ports].length)
        throw TypeError("MessagePort transfers are unsupported");
      this.#data = data;
      this.#origin = String(origin);
      this.#lastEventId = String(lastEventId);
    }
    get data() { return this.#data; }
    get origin() { return this.#origin; }
    get lastEventId() { return this.#lastEventId; }
    get source() { return null; }
    get ports() { return this.#ports; }
    initMessageEvent(type, bubbles, cancelable, data, origin, lastEventId, source, ports) {
      if (eventStateOf(this).current) return;
      this.#init({ data, origin, lastEventId, source, ports });
      this.initEvent(type, bubbles, cancelable);
    }
  }
  class CloseEvent extends Event {
    #wasClean;
    #code;
    #reason;
    constructor(type, options = {}) {
      super(...arguments);
      this.#wasClean = Boolean(options?.wasClean);
      this.#code = Number(options?.code) & 65535;
      this.#reason = options?.reason === undefined ? "" : String(options.reason);
    }
    get wasClean() { return this.#wasClean; }
    get code() { return this.#code; }
    get reason() { return this.#reason; }
  }

  let abortCleanups, dispatch, eventTargetListeners;
  function captureFlag(options) {
    return Boolean(typeof options === "object" ? options?.capture : options);
  }
  class EventTarget {
    #listeners = new Map();
    #find(type, callback, capture) {
      const entries = this.#listeners.get(type);
      if (entries) for (const entry of entries)
        if (entry.callback === callback && entry.capture === capture) return entry;
    }
    #remove(type, listener) {
      if (!listener) return;
      const entries = this.#listeners.get(type);
      if (!entries?.delete(listener)) return;
      if (!entries.size) this.#listeners.delete(type);
    }
    addEventListener(type, callback, options = {}) {
      if (callback == null) return;
      if (typeof callback !== "function" && typeof callback !== "object")
        throw TypeError("Expected an event listener");
      type = String(type);
      const capture = captureFlag(options);
      const once = Boolean(options?.once);
      const passive = Boolean(options?.passive);
      const signal = options?.signal;
      const cleanups = signal === undefined ? null : abortCleanups(signal);
      if (cleanups === false || this.#find(type, callback, capture)) return;
      const listener = { callback, capture, once, passive };
      if (cleanups) {
        // Node removes by the original (type, callback, capture) tuple.
        // An AbortSignal can outlive both target and callback.
        const target = new WeakRef(this);
        const handler = new WeakRef(callback);
        cleanups.add(() => {
          const owner = target.deref(), fn = handler.deref();
          if (owner && fn) owner.#remove(type, owner.#find(type, fn, capture));
        });
      }
      if (!this.#listeners.has(type)) this.#listeners.set(type, new Set());
      this.#listeners.get(type).add(listener);
    }
    removeEventListener(type, callback, options = {}) {
      type = String(type);
      this.#remove(type, this.#find(type, callback, captureFlag(options)));
    }
    dispatchEvent(event) {
      return dispatch(this, event, false);
    }
    static {
      eventTargetListeners = (target, type) => {
        if (!target || typeof target !== "object" || !(#listeners in target))
          return [];
        const entries = target.#listeners.get(String(type));
        return entries ? [...entries].map((e) => e.callback) : [];
      };
      dispatch = (target, event, trusted) => {
        const state = eventStateOf(event);
        if (state.current)
          throw Object.assign(Error("The event is already being dispatched"), {
            code: "ERR_EVENT_RECURSION",
          });
        const entries = target.#listeners.get(state.type);
        state.target = state.current = target;
        state.trusted = trusted;
        try {
          // A listener can remove another listener or dispatch a new event.
          // Remove once-listeners before invocation to cover reentrancy.
          if (entries) for (const entry of [...entries]) {
            if (state.immediate) break;
            if (!entries.has(entry)) continue;
            if (entry.once) target.#remove(state.type, entry);
            state.passive = entry.passive;
            const callback = entry.callback;
            try {
              if (typeof callback === "function") callback.call(target, event);
              else callback.handleEvent(event);
            } catch (error) {
              // Keep dispatching, but an uncaught listener error fails the run.
              Promise.reject(error);
            }
          }
        } finally {
          state.current = null;
          state.passive = state.immediate = state.stopped = false;
        }
        return !state.canceled;
      };
    }
  }
  for (const ctor of [Event, EventTarget, CustomEvent, MessageEvent, CloseEvent])
    for (const key of Object.getOwnPropertyNames(ctor.prototype))
      if (key !== "constructor")
        Object.defineProperty(ctor.prototype, key, { enumerable: true });


  const secret = {};
  let abortSignal, followSignals;
  class AbortSignal extends EventTarget {
    #aborted = false;
    #reason;
    // shortcut: strong references, use WeakRef if one signal outlives many
    // requests.
    #dependents = new Set();
    #sources = new Set();
    #cleanups = new Set();
    #handler = null;
    constructor(key) {
      super();
      if (key !== secret) throw TypeError("Illegal constructor");
    }
    static {
      abortCleanups = (signal) => {
        if (!(#aborted in Object(signal))) throw TypeError("Expected an AbortSignal");
        return signal.#aborted ? false : signal.#cleanups;
      };
      abortSignal = (signal, reason) => {
        if (signal.#aborted) return;
        if (reason === undefined)
          reason = new DOMException("This operation was aborted", "AbortError");
        // Every signal is aborted before the first listener runs.
        const all = [signal, ...signal.#dependents].filter((s) => !s.#aborted);
        for (const s of all) {
          s.#aborted = true;
          s.#reason = reason;
        }
        for (const s of all) s.#fire();
      };
      followSignals = (signals) => {
        const result = new AbortSignal(secret);
        for (const s of signals)
          if (!s || typeof s !== "object" || !(#aborted in s))
            throw TypeError("Expected an AbortSignal");
        const aborted = signals.find((s) => s.#aborted);
        if (aborted) {
          result.#aborted = true;
          result.#reason = aborted.#reason;
          return result;
        }
        for (const s of signals)
          for (const source of s.#sources.size ? s.#sources : [s]) {
            source.#dependents.add(result);
            result.#sources.add(source);
          }
        return result;
      };
    }
    static abort(reason) {
      const signal = new AbortSignal(secret);
      abortSignal(signal, reason);
      return signal;
    }
    static any(signals) {
      return followSignals([...signals]);
    }
    static timeout(delay) {
      if (!abortTimer) throw Error("AbortSignal.timeout is unsupported: there are no timers");
      if (typeof delay !== "number") throw TypeError("Expected a numeric delay");
      if (!Number.isInteger(delay) || delay < 0 || delay > 0xffffffff)
        throw RangeError("Invalid AbortSignal timeout");
      const signal = new AbortSignal(secret);
      abortTimer(() => abortSignal(signal, new DOMException(
        "The operation was aborted due to timeout", "TimeoutError",
      )), delay);
      return signal;
    }
    get aborted() {
      return this.#aborted;
    }
    get reason() {
      return this.#reason;
    }
    throwIfAborted() {
      if (this.#aborted) throw this.#reason;
    }
    #fire() {
      for (const cleanup of this.#cleanups) cleanup();
      this.#cleanups.clear();
      dispatch(this, new Event("abort"), true);
    }
    get onabort() {
      return this.#handler?.value ?? null;
    }
    set onabort(value) {
      if (typeof value !== "function") {
        if (this.#handler) this.removeEventListener("abort", this.#handler.callback);
        this.#handler = null;
      } else if (this.#handler) this.#handler.value = value;
      else {
        const handler = (this.#handler = {
          value,
          callback: (event) => handler.value.call(this, event),
        });
        this.addEventListener("abort", handler.callback);
      }
    }
  }
  class AbortController {
    #signal = new AbortSignal(secret);
    get signal() {
      return this.#signal;
    }
    abort(reason) {
      abortSignal(this.#signal, reason);
    }
  }

  function byteString(value) {
    value = `${value}`;
    if (/[^\0-\xff]/.test(value))
      throw TypeError("Header text must not exceed U+00FF");
    return value;
  }
  function headerName(name) {
    name = byteString(name);
    if (!/^[\w!#$%&'*+.^`|~-]+$/.test(name))
      throw TypeError("Invalid header name");
    return name.toLowerCase();
  }
  function headerEntry(args) {
    if (args.length < 2) throw TypeError("Expected a header name and value");
    const value = byteString(args[1]).replace(/^[\t\n\r ]+|[\t\n\r ]+$/g, "");
    const name = headerName(args[0]);
    if (/[\0\n\r]/.test(value)) throw TypeError("Invalid header value");
    return [name, value];
  }
  function isObject(x) {
    return (typeof x === "object" && x !== null) || typeof x === "function";
  }
  let freezeHeaders, sentHeaders;
  class Headers {
    #map = new Map();
    // The headers of a received response are read-only.
    #frozen = false;
    // The spelling in which a request sends each name.
    #names = new Map();
    static {
      freezeHeaders = (headers) => { headers.#frozen = true; };
      sentHeaders = (headers) => [...headers.#map.keys()].map((name) =>
        [headers.#names.get(name) ?? name, headers.get(name)]);
    }
    #change() {
      if (this.#frozen) throw TypeError("immutable");
    }
    constructor(init) {
      if (init === undefined) return;
      if (!isObject(init)) throw TypeError("Invalid headers");
      if (init[Symbol.iterator] == null) {
        for (const key of Reflect.ownKeys(init))
          if (Object.prototype.propertyIsEnumerable.call(init, key))
            this.append(key, init[key]);
      } else
        for (const pair of init) {
          if (!isObject(pair)) throw TypeError("Invalid header pair");
          const entry = [...pair];
          if (entry.length !== 2) throw TypeError("Invalid header pair");
          this.append(...entry);
        }
    }
    append(...args) {
      const [name, value] = headerEntry(args);
      this.#change();
      const values = this.#map.get(name);
      if (values) values.push(value);
      else {
        this.#map.set(name, [value]);
        this.#names.set(name, `${args[0]}`);
      }
    }
    set(...args) {
      const [name, value] = headerEntry(args);
      this.#change();
      this.#map.set(name, [value]);
      this.#names.set(name, `${args[0]}`);
    }
    get(name) {
      return this.#map.get(headerName(name))?.join(", ") ?? null;
    }
    has(name) {
      return this.#map.has(headerName(name));
    }
    delete(name) {
      name = headerName(name);
      this.#change();
      this.#map.delete(name);
    }
    getSetCookie() {
      return [...(this.#map.get("set-cookie") ?? [])];
    }
    #sorted() {
      return [...this.#map.keys()]
        .sort()
        .flatMap((name) =>
          name === "set-cookie"
            ? this.#map.get(name).map((value) => [name, value])
            : [[name, this.get(name)]],
        );
    }
    // Changes made during an iteration are visible to it.
    *entries() {
      for (let i = 0, list; i < (list = this.#sorted()).length; i++)
        yield list[i];
    }
    *keys() {
      for (const [name] of this.entries()) yield name;
    }
    *values() {
      for (const [, value] of this.entries()) yield value;
    }
    forEach(callback, self) {
      if (typeof callback !== "function")
        throw TypeError("Expected a callback");
      for (const [name, value] of this.entries())
        callback.call(self, value, name, this);
    }
  }
  Object.defineProperty(Headers.prototype, Symbol.iterator, {
    value: Headers.prototype.entries,
    configurable: true,
    writable: true,
  });

  const encoder = new TextEncoder();
  const decoder = new TextDecoder("utf-8", { ignoreBOM: true });
  const encode = (text) => encoder.encode(text);
  const decode = (bytes) => decoder.decode(bytes);

  // Returns the content and its default type.
  function extract(body) {
    if (body == null) return [null];
    if (body instanceof ArrayBuffer) return [new Uint8Array(body.slice(0))];
    if (ArrayBuffer.isView(body))
      return [
        new Uint8Array(body.buffer, body.byteOffset, body.byteLength).slice(),
      ];
    const tag = Object.prototype.toString.call(body).slice(8, -1);
    if (tag === "Blob" || tag === "File") {
      const data = getBlobs().bytesOf(body);
      if (data) return [data, body.type];
    }
    if (tag === "FormData" && body instanceof getForms().FormData)
      return getForms().encode(body);
    if (tag === "ReadableStream" && body instanceof ReadableStream) {
      if (body.locked) throw TypeError("Stream is locked");
      return [body];
    }
    if (["Blob", "File", "FormData", "ReadableStream"].includes(tag))
      throw Error(`${tag} bodies are unsupported`);
    return [
      `${body}`.toWellFormed(),
      tag === "URLSearchParams"
        ? "application/x-www-form-urlencoded;charset=UTF-8"
        : "text/plain;charset=UTF-8",
    ];
  }
  let hasBody, takeBody, copyBody;
  // Body streams of received responses. They carry bytes only.
  const received = new WeakSet();
  class Body {
    // Null, well-formed text, bytes, or a stream consumed on demand.
    #data;
    #streaming;
    #used = false;
    #stream;
    #headers;
    constructor(data, type, headers) {
      this.#data = data;
      this.#streaming =
        data !== null &&
        typeof data === "object" &&
        !(data instanceof Uint8Array);
      this.#headers = headers;
      if (type && !headers.has("content-type"))
        headers.set("content-type", type);
    }
    static {
      hasBody = (body) => body.#data !== null;
      takeBody = (body) => body.#take();
      // Bytes have no default type, so the copied headers stay unchanged.
      copyBody = (body) => {
        body.#check();
        if (body.#streaming) {
          const [a, b] = body.#data.tee();
          if (received.has(body.#data)) received.add(a).add(b);
          body.#data = a;
          return b;
        }
        return body.#data === null ? null : body.#bytes(body.#data);
      };
    }
    #check() {
      if (this.#used || this.#stream?.locked)
        throw TypeError("Body has already been used or is locked");
    }
    #take() {
      this.#check();
      if (this.#data !== null) {
        this.#used = true;
        this.#stream?.getReader();
      }
      return this.#data;
    }
    #bytes(data) {
      return typeof data === "string"
        ? encode(data)
        : new Uint8Array(data ?? 0);
    }
    get headers() {
      return this.#headers;
    }
    get bodyUsed() {
      return this.#used;
    }
    get body() {
      if (this.#data === null) return null;
      if (this.#streaming && !this.#stream) {
        // Pull only when the consumer asks. Cancellation and source errors
        // must reach the other end, even after a partial read.
        let reader;
        const source = () => (reader ??= this.#data.getReader());
        this.#stream = new ReadableStream(
          {
            type: received.has(this.#data) ? "bytes" : undefined,
            pull: async (controller) => {
              this.#used = true;
              const { done, value } = await source().read();
              if (done) {
                controller.close();
                controller.byobRequest?.respond(0);
              } else controller.enqueue(value);
            },
            cancel: (reason) => {
              this.#used = true;
              return source().cancel(reason);
            },
          },
          { highWaterMark: 0 },
        );
        if (this.#used) this.#stream.getReader();
      }
      if (!this.#stream) {
        if (typeof ReadableStream === "undefined")
          throw Error("body requires ReadableStream");
        // Nothing is queued ahead, so a pull means that someone reads.
        this.#stream = new ReadableStream({
          type: "bytes",
          pull: (controller) => {
            this.#used = true;
            const bytes = this.#bytes(this.#data);
            if (bytes.length) controller.enqueue(bytes);
            controller.close();
            controller.byobRequest?.respond(0);
          },
          cancel: () => {
            this.#used = true;
          },
        });
        if (this.#used) this.#stream.getReader();
      }
      return this.#stream;
    }
    async text() {
      const data = this.#streaming ? await this.bytes() : (this.#take() ?? "");
      const text = typeof data === "string" ? data : decode(data);
      return text.startsWith("\ufeff") ? text.slice(1) : text;
    }
    async json() {
      return JSON.parse(await this.text());
    }
    async bytes() {
      const data = this.#take();
      if (!this.#streaming) return this.#bytes(data);
      const reader = data.getReader();
      const chunks = [];
      let length = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (!(value instanceof Uint8Array))
          throw TypeError("Expected a byte chunk");
        chunks.push(value);
        length += value.byteLength;
      }
      const out = new Uint8Array(length);
      let offset = 0;
      for (const chunk of chunks) {
        out.set(chunk, offset);
        offset += chunk.byteLength;
      }
      return out;
    }
    async arrayBuffer() {
      return (await this.bytes()).buffer;
    }
    async blob() {
      const bytes = await this.bytes();
      const header = this.#headers.get("content-type") ?? "";
      const type = /^[\w!#$%&'*+.^`|~-]+\/[\w!#$%&'*+.^`|~-]+\s*(?:;|$)/.test(header)
        ? header.replace(/;\s+/g, ";") : "";
      const { Blob } = getBlobs();
      return new Blob([bytes], { type });
    }
    async formData() {
      const bytes = await this.bytes();
      const header = this.#headers.get("content-type") ?? "";
      const type = header.split(";")[0].trim().toLowerCase();
      if (type === "multipart/form-data") return getForms().multipart(bytes, header);
      if (type !== "application/x-www-form-urlencoded")
        throw TypeError("Expected a form content type");
      const { FormData } = getForms();
      const form = new FormData();
      for (const [key, value] of new URLSearchParams("?" + decode(bytes)))
        form.append(key, value);
      return form;
    }
  }

  function dictionary(init) {
    if (init == null) return {};
    if (!isObject(init)) throw TypeError("Expected an options object");
    return init;
  }
  function checkUrl(input) {
    if (typeof URL !== "undefined") {
      const parsed = new URL(input);
      if (parsed.username || parsed.password)
        throw TypeError("Request URL cannot contain credentials");
      return parsed.href;
    }
    // Bare hosts without a URL parser accept only normalized http(s) URLs,
    // except for adding the root path.
    const url = `${input}`;
    const [, origin, host, port, path, rest] =
      /^(https?:\/\/([a-z0-9-]+(?:\.[a-z0-9-]+)*)(?::(\d+))?)(\/[\w.~!$&'()*+,;=:@%/[\]-]*)?((?:\?[\w.~!$&()*+,;=:@%/?[\]-]*)?(?:#[\w.~!$&'()*+,;=:@%/?[\]-]*)?)$/.exec(
        url,
      ) ?? [];
    const numeric = /(?:^|\.)(?:\d+|0x[\da-f]*)$/.test(host);
    if (
      !origin ||
      /(?:^|\.)xn--/.test(host) ||
      (numeric &&
        !/^(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.|$)){4}$/.test(host)) ||
      (port !== undefined &&
        (String(Number(port)) !== port ||
          port > 65535 ||
          port === (url.startsWith("https") ? "443" : "80"))) ||
      /\/(?:\.|%2e){1,2}(?:\/|$)/i.test(path)
    )
      throw TypeError(
        "Request needs an absolute, normalized http(s) URL: " + url,
      );
    return origin + (path ?? "/") + rest;
  }
  // The first value is the default.
  const choices = {
    mode: ["cors", "same-origin"],
    credentials: ["same-origin", "omit", "include"],
    cache: [
      "default",
      "no-store",
      "reload",
      "no-cache",
      "force-cache",
      "only-if-cached",
    ],
    redirect: ["follow", "error", "manual"],
    duplex: ["half"],
    referrerPolicy: [
      "",
      "no-referrer",
      "no-referrer-when-downgrade",
      "same-origin",
      "origin",
      "strict-origin",
      "origin-when-cross-origin",
      "strict-origin-when-cross-origin",
      "unsafe-url",
    ],
  };
  function parseReferrer(value) {
    const text = `${value}`;
    if (text === "" || text === "no-referrer") return "";
    if (text === "about:client") return "about:client";
    return checkUrl(text);
  }
  class Request extends Body {
    #url;
    #method;
    #signal;
    #options = {};
    constructor(input, init) {
      init = dictionary(init);
      const from = isObject(input) && #url in input ? input : undefined;
      const url = from ? from.#url : checkUrl(input);
      let method = from?.#method ?? "GET";
      if (init.method !== undefined) {
        method = `${init.method}`;
        const upper = method.toUpperCase();
        if (
          !/^[\w!#$%&'*+.^`|~-]+$/.test(method) ||
          ["CONNECT", "TRACE", "TRACK"].includes(upper)
        )
          throw TypeError("Invalid or forbidden method " + method);
        if (["DELETE", "GET", "HEAD", "OPTIONS", "POST", "PUT"].includes(upper))
          method = upper;
      }
      const options = {
        integrity: `${init.integrity === undefined ? (from?.integrity ?? "") : init.integrity}`,
        keepalive: Boolean(
          init.keepalive === undefined ? from?.keepalive : init.keepalive,
        ),
        referrer:
          init.referrer === undefined
            ? (from?.referrer ?? "about:client")
            : parseReferrer(init.referrer),
      };
      for (const [key, values] of Object.entries(choices)) {
        options[key] =
          init[key] === undefined
            ? (from?.#options[key] ?? values[0])
            : `${init[key]}`;
        if (!values.includes(options[key]))
          throw TypeError(`Invalid or unsupported ${key}: ${options[key]}`);
      }
      if (options.cache === "only-if-cached" && options.mode !== "same-origin")
        throw TypeError("only-if-cached requires the same-origin mode");
      const signal = init.signal === undefined ? from?.#signal : init.signal;
      const following = followSignals(signal == null ? [] : [signal]);
      const headers = new Headers(
        init.headers === undefined ? from?.headers : init.headers,
      );
      let [data, type] = extract(init.body);
      if (
        data &&
        typeof data === "object" &&
        !(data instanceof Uint8Array) &&
        (init.duplex !== "half" || options.keepalive)
      )
        throw TypeError("Stream body requires duplex half without keepalive");
      const inherit = data === null && from && hasBody(from);
      if ((data !== null || inherit) && ["GET", "HEAD"].includes(method))
        throw TypeError(`A ${method} request cannot have a body`);
      if (inherit) data = takeBody(from);
      super(data, type, headers);
      this.#url = url;
      this.#method = method;
      this.#options = options;
      this.#signal = following;
    }
    static {
      for (const key of [...Object.keys(choices), "integrity", "keepalive", "referrer"])
        Object.defineProperty(Request.prototype, key, {
          configurable: true,
          enumerable: true,
          get() {
            return this.#options[key];
          },
        });
    }
    get url() {
      return this.#url;
    }
    get method() {
      return this.#method;
    }
    get signal() {
      return this.#signal;
    }
    clone() {
      return new Request(this, { body: copyBody(this), duplex: "half" });
    }
  }
  let createResponse;
  class Response extends Body {
    #status;
    #statusText;
    // Set for a response from a server: its URL and whether it was redirected.
    #origin;
    static {
      createResponse = (body, { status, statusText, headers, ...origin }) => {
        if (body) received.add(body);
        const response = new Response(body, { status, statusText, headers });
        response.#origin = origin;
        freezeHeaders(response.headers);
        return response;
      };
    }
    constructor(body, init) {
      init = dictionary(init);
      const status = init.status === undefined ? 200 : init.status & 65535;
      if (status < 200 || status > 599)
        throw RangeError("Response status must be between 200 and 599");
      const statusText =
        init.statusText === undefined ? "" : `${init.statusText}`;
      if (!/^[\t\x20-\x7e\x80-\xff]*$/.test(statusText))
        throw TypeError("Invalid statusText");
      const headers = new Headers(init.headers);
      const [data, type] = extract(body);
      if (data !== null && [204, 205, 304].includes(status))
        throw TypeError(`A response with status ${status} cannot have a body`);
      super(data, type, headers);
      this.#status = status;
      this.#statusText = statusText;
    }
    static error() {
      const response = new Response(null);
      response.#status = 0;
      response.#origin = { type: "error" };
      freezeHeaders(response.headers);
      return response;
    }
    static redirect(url, status = 302) {
      let target;
      try { target = new URL(url).href; }
      catch (cause) { throw TypeError("Failed to parse URL from " + url, { cause }); }
      if (![301, 302, 303, 307, 308].includes(status)) throw RangeError("Invalid status code " + status);
      return new Response(null, { status, headers: { location: target } });
    }
    static json(value, init) {
      const text = JSON.stringify(value);
      if (text === undefined) throw TypeError("Value is not JSON");
      init = dictionary(init);
      const headers = new Headers(init.headers);
      if (!headers.has("content-type"))
        headers.set("content-type", "application/json");
      const { status, statusText } = init;
      return new Response(text, { status, statusText, headers });
    }
    get status() {
      return this.#status;
    }
    get statusText() {
      return this.#statusText;
    }
    get ok() {
      return this.#status >= 200 && this.#status < 300;
    }
    get type() {
      return this.#origin ? this.#origin.type ?? "basic" : "default";
    }
    get url() {
      return this.#origin?.url ?? "";
    }
    get redirected() {
      return this.#origin?.redirected ?? false;
    }
    clone() {
      if (this.type === "error") return Response.error();
      const { status, statusText, headers } = this;
      const init = { status, statusText, headers };
      const body = copyBody(this);
      return this.#origin ? createResponse(body, { ...init, ...this.#origin }) : new Response(body, init);
    }
  }

  const classes = {
    Event,
    EventTarget,
    CustomEvent,
    MessageEvent,
    CloseEvent,
    AbortController,
    AbortSignal,
    DOMException,
    Headers,
    Request,
    Response,
  };
  for (const [name, { prototype }] of Object.entries(classes))
    Object.defineProperty(prototype, Symbol.toStringTag, {
      value: name,
      configurable: true,
    });
  return { ...classes, eventTargetListeners, takeBody, createResponse, sentHeaders };
}
