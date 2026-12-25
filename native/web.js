function createWeb() {
  // The index is the legacy error code.
  const errorNames =
    ",IndexSizeError,,HierarchyRequestError,WrongDocumentError,InvalidCharacterError,,NoModificationAllowedError,NotFoundError,NotSupportedError,InUseAttributeError,InvalidStateError,SyntaxError,InvalidModificationError,NamespaceError,InvalidAccessError,,TypeMismatchError,SecurityError,NetworkError,AbortError,URLMismatchError,,TimeoutError,InvalidNodeTypeError,DataCloneError".split(
      ",",
    );
  class DOMException extends Error {
    constructor(message = "", name = "Error") {
      super(message);
      Object.defineProperty(this, "name", {
        value: String(name),
        configurable: true,
      });
    }
    get code() {
      return this.name ? Math.max(0, errorNames.indexOf(this.name)) : 0;
    }
  }

  const secret = {};
  let abortSignal, followSignals;
  class AbortSignal {
    #aborted = false;
    #reason;
    #listeners = [];
    // shortcut: strong references, use WeakRef if one signal outlives many
    // requests.
    #dependents = new Set();
    #sources = new Set();
    #cleanups = [];
    #handler = null;
    constructor(key) {
      if (key !== secret) throw TypeError("Illegal constructor");
    }
    static {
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
    static timeout() {
      throw Error("AbortSignal.timeout is unsupported: there are no timers");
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
      for (const cleanup of this.#cleanups.splice(0)) cleanup();
      const event = { type: "abort", target: this, currentTarget: this };
      for (const listener of [...this.#listeners]) {
        const { type, callback, once } = listener;
        if (type !== "abort" || !this.#listeners.includes(listener)) continue;
        if (once) this.#remove(listener);
        try {
          if (typeof callback === "function") callback.call(this, event);
          else callback.handleEvent(event);
        } catch (error) {
          // Report it like an uncaught error without skipping the others.
          Promise.reject(error);
        }
      }
    }
    #remove(listener) {
      this.#listeners = this.#listeners.filter((l) => l !== listener);
    }
    #find(type, callback, options) {
      const capture = Boolean(
        typeof options === "object" ? options?.capture : options,
      );
      const found = this.#listeners.find(
        (l) =>
          l.type === String(type) &&
          l.callback === callback &&
          l.capture === capture,
      );
      return { capture, found };
    }
    addEventListener(type, callback, options) {
      if (callback == null) return;
      if (typeof callback !== "function" && typeof callback !== "object")
        throw TypeError("Expected an event listener");
      const { capture, found } = this.#find(type, callback, options);
      const signal = options?.signal;
      if (signal !== undefined && !(#aborted in Object(signal)))
        throw TypeError("Expected an AbortSignal");
      if (found || signal?.#aborted) return;
      const once = Boolean(options?.once);
      const listener = { type: String(type), callback, capture, once };
      this.#listeners.push(listener);
      signal?.#cleanups.push(() => this.#remove(listener));
    }
    removeEventListener(type, callback, options) {
      this.#remove(this.#find(type, callback, options).found);
    }
    get onabort() {
      return this.#handler?.value ?? null;
    }
    set onabort(value) {
      if (typeof value !== "function") {
        this.#remove(this.#handler);
        this.#handler = null;
      } else if (this.#handler) this.#handler.value = value;
      else {
        const handler = (this.#handler = {
          type: "abort",
          value,
          callback: (event) => handler.value.call(this, event),
        });
        this.#listeners.push(handler);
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
  // Form fields from an application/x-www-form-urlencoded request.
  class FormData {
    #values = new URLSearchParams();
    constructor(form) {
      if (form !== undefined) throw TypeError("HTML forms require a DOM");
    }
    append(name, value) {
      if (
        arguments.length !== 2 ||
        (typeof value === "object" && value !== null)
      )
        throw TypeError("Only text fields are supported");
      this.#values.append(name, value);
    }
    set(name, value) {
      if (
        arguments.length !== 2 ||
        (typeof value === "object" && value !== null)
      )
        throw TypeError("Only text fields are supported");
      this.#values.set(name, value);
    }
    get(key) {
      return this.#values.get(key);
    }
    getAll(key) {
      return this.#values.getAll(key);
    }
    has(key) {
      return this.#values.has(key);
    }
    delete(key) {
      this.#values.delete(key);
    }
    entries() {
      return this.#values.entries();
    }
    keys() {
      return this.#values.keys();
    }
    values() {
      return this.#values.values();
    }
    [Symbol.iterator]() {
      return this.entries();
    }
    forEach(fn, receiver) {
      this.#values.forEach((value, key) => fn.call(receiver, value, key, this));
    }
  }
  class Headers {
    #map = new Map();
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
      const values = this.#map.get(name);
      if (values) values.push(value);
      else this.#map.set(name, [value]);
    }
    set(...args) {
      const [name, value] = headerEntry(args);
      this.#map.set(name, [value]);
    }
    get(name) {
      return this.#map.get(headerName(name))?.join(", ") ?? null;
    }
    has(name) {
      return this.#map.has(headerName(name));
    }
    delete(name) {
      this.#map.delete(headerName(name));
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
            pull: async (controller) => {
              this.#used = true;
              const { done, value } = await source().read();
              if (done) controller.close();
              else controller.enqueue(value);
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
      throw Error("blob() is unsupported");
    }
    async formData() {
      const type = this.#headers
        .get("content-type")
        ?.split(";")[0]
        .trim()
        .toLowerCase();
      if (type !== "application/x-www-form-urlencoded")
        throw Error("Only URL-encoded form bodies are supported");
      const form = new FormData();
      const text = await this.text();
      for (const [key, value] of new URLSearchParams("?" + text))
        form.append(key, value);
      return form;
    }
  }

  function dictionary(init) {
    if (init == null) return {};
    if (!isObject(init)) throw TypeError("Expected an options object");
    return init;
  }
  // Without a URL parser, accept only http(s) URLs that it would not change,
  // except for adding the root path.
  function checkUrl(input) {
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
    referrer: ["about:client"],
    referrerPolicy: [""],
  };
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
      for (const key of [...Object.keys(choices), "integrity", "keepalive"])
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
  class Response extends Body {
    #status;
    #statusText;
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
      return this.#status < 300;
    }
    get type() {
      return "default";
    }
    get url() {
      return "";
    }
    get redirected() {
      return false;
    }
    clone() {
      const { status, statusText, headers } = this;
      return new Response(copyBody(this), { status, statusText, headers });
    }
  }

  const classes = {
    AbortController,
    AbortSignal,
    DOMException,
    FormData,
    Headers,
    Request,
    Response,
  };
  for (const [name, { prototype }] of Object.entries(classes))
    Object.defineProperty(prototype, Symbol.toStringTag, {
      value: name,
      configurable: true,
    });
  return classes;
}
