// File and HTTP(S) URLs with ASCII hostnames or dotted IPv4. Converting a
// file URL into a POSIX path is a separate, local-only operation.
// Supports edits to pathname and searchParams.
function createURL() {
  const text = (value) => `${value}`.replace(/[\ud800-\udfff]/gu, "\ufffd");
  const escape = (c) =>
    "%" + c.charCodeAt(0).toString(16).toUpperCase().padStart(2, "0");
  const encode = (s, chars) =>
    s.replace(chars, (c) => (c < "\x80" ? escape(c) : encodeURIComponent(c)));
  const form = (s) =>
    encodeURIComponent(s)
      .replace(/[!'()~]/g, escape)
      .replace(/%20/g, "+");
  const decode = (s) =>
    s.replace(/\+/g, " ").replace(/(?:%[\da-f]{2})+/gi, (run) => {
      try {
        return decodeURIComponent(run);
      } catch {
        // Form decoding replaces malformed UTF-8 rather than throwing.
        const bytes = new Uint8Array(run.length / 3);
        for (let i = 0; i < bytes.length; i++)
          bytes[i] = parseInt(run.slice(i * 3 + 1, i * 3 + 3), 16);
        return new TextDecoder("utf-8", { ignoreBOM: true }).decode(bytes);
      }
    });
  const changed = new WeakMap();

  function keyOf(args) {
    if (!args.length) throw TypeError("Expected a query name");
    return text(args[0]);
  }

  class URLSearchParams {
    #pairs = [];
    constructor(init = "") {
      if (init == null) return;
      if (typeof init !== "object") {
        for (const field of text(init).replace(/^\?/, "").split("&")) {
          if (!field) continue;
          const i = field.indexOf("=");
          this.#pairs.push(
            i < 0
              ? [decode(field), ""]
              : [decode(field.slice(0, i)), decode(field.slice(i + 1))],
          );
        }
      } else if (init[Symbol.iterator] != null) {
        for (const pair of init) {
          if (typeof pair !== "object")
            throw TypeError("Expected a query pair");
          const items = [...pair];
          if (items.length !== 2) throw TypeError("Expected a query pair");
          this.#pairs.push(items.map(text));
        }
      } else {
        for (const key of Object.keys(init))
          this.#pairs.push([text(key), text(init[key])]);
      }
    }
    get [Symbol.toStringTag]() {
      return "URLSearchParams";
    }
    get size() {
      return this.#pairs.length;
    }
    *entries() {
      for (let i = 0; i < this.#pairs.length; i++) yield [...this.#pairs[i]];
    }
    *keys() {
      for (const [k] of this) yield k;
    }
    *values() {
      for (const [, v] of this) yield v;
    }
    [Symbol.iterator]() {
      return this.entries();
    }
    forEach(fn, receiver) {
      if (typeof fn !== "function") throw TypeError("Expected a callback");
      for (const [k, v] of this) fn.call(receiver, v, k, this);
    }
    get(name) {
      const key = keyOf(arguments);
      return this.#pairs.find(([k]) => k === key)?.[1] ?? null;
    }
    getAll(name) {
      const key = keyOf(arguments);
      return this.#pairs.filter(([k]) => k === key).map(([, v]) => v);
    }
    has(name, value) {
      const key = keyOf(arguments),
        val = value === undefined ? undefined : text(value);
      return this.#pairs.some(
        ([k, v]) => k === key && (val === undefined || v === val),
      );
    }
    append(name, value) {
      if (arguments.length < 2) throw TypeError("Expected name and value");
      this.#pairs.push([text(name), text(value)]);
      changed.get(this)?.();
    }
    set(name, value) {
      if (arguments.length < 2) throw TypeError("Expected name and value");
      const key = text(name),
        val = text(value);
      const first = this.#pairs.find(([k]) => k === key);
      if (!first) return this.append(key, val);
      first[1] = val;
      this.#pairs = this.#pairs.filter(
        (pair) => pair === first || pair[0] !== key,
      );
      changed.get(this)?.();
    }
    delete(name, value) {
      const key = keyOf(arguments),
        val = value === undefined ? undefined : text(value);
      this.#pairs = this.#pairs.filter(
        ([k, v]) => k !== key || (val !== undefined && v !== val),
      );
      changed.get(this)?.();
    }
    sort() {
      this.#pairs.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
      changed.get(this)?.();
    }
    toString() {
      return this.#pairs.map(([k, v]) => form(k) + "=" + form(v)).join("&");
    }
  }

  function authority(protocol, host) {
    if (protocol === "file:") {
      if (!host || host.toLowerCase() === "localhost") return ["", ""];
      if (host.includes(":")) throw TypeError("A file URL cannot have a port");
    }
    const match = /^([a-z0-9_-]+(?:\.[a-z0-9_-]+)*)(?::(\d*))?$/.exec(
      host.toLowerCase(),
    );
    if (!match || /(?:^|\.)xn--/.test(match[1]))
      throw TypeError("Invalid or unsupported URL host");
    const [, name, port] = match;
    // Refuse legacy numeric forms instead of mistaking them for DNS names.
    if (/(?:^|\.)(?:\d+|0x[\da-f]*)$/.test(name)) {
      const octets = name.split(".");
      if (
        octets.length !== 4 ||
        octets.some((n) => !/^(?:0|[1-9]\d?\d?)$/.test(n) || +n > 255)
      )
        throw TypeError("Invalid or unsupported IPv4 address");
    }
    if (+port > 65535) throw TypeError("Invalid URL port");
    return [
      name,
      !port || +port === (protocol === "https:" ? 443 : 80)
        ? ""
        : String(+port),
    ];
  }

  const drive = (part) => /^[a-z][:|]$/i.test(part);
  function normalize(path, filePath = false, fileURL = false) {
    const parts = [];
    let trailing = path.endsWith("/");
    for (const part of path.slice(1).split("/")) {
      const dot = filePath ? part : part.replace(/%2e/gi, ".");
      if (dot === "..") {
        // A Windows drive is a root only as the first file-URL segment.
        if (!(fileURL && parts.length === 1 && drive(parts[0]))) parts.pop();
      } else if (dot !== "." && (!filePath || part)) {
        parts.push(
          fileURL && !parts.length && drive(part) ? part[0] + ":" : part,
        );
      }
      if (!filePath) trailing = dot === "." || dot === "..";
    }
    if (trailing && parts.length) parts.push("");
    return "/" + parts.join("/");
  }

  function parse(args) {
    if (!args.length) throw TypeError("Expected a URL");
    // String conversion can run user code. Only parse failures become null.
    const input = text(args[0]);
    const base = args[1] === undefined ? undefined : text(args[1]);
    try {
      return new URL(input, base);
    } catch (error) {
      if (error instanceof TypeError) return null;
      throw error;
    }
  }

  class URL {
    static canParse(input, base = undefined) {
      return parse(arguments) !== null;
    }
    static parse(input, base = undefined) {
      return parse(arguments);
    }
    #path;
    #query;
    #fragment;
    #params;
    constructor(input, base) {
      const raw = text(input)
        .replace(/^[\0- ]+|[\0- ]+$/g, "")
        .replace(/[\t\n\r]/g, "");
      const parent = base === undefined ? null : new URL(base);
      const [, scheme, rest, query, hash] =
        /^(?:([a-z][a-z0-9+.-]*:))?([^?#]*)(\?[^#]*)?(#.*)?$/is.exec(raw);
      const protocol = scheme?.toLowerCase() ?? parent?.protocol;
      if (!["http:", "https:", "file:"].includes(protocol))
        throw TypeError("Invalid or unsupported URL");
      const file = protocol === "file:";
      // With the same special scheme, a single slash still resolves against
      // the base. Only HTTP(S) ignores extra slashes before the authority.
      let path = rest.replace(/\\/g, "/");
      const relative = parent?.protocol === protocol && !path.startsWith("//");
      let host;
      if (!relative && (!file || path.startsWith("//"))) {
        const location = file ? path.slice(2) : path.replace(/^\/+/, "");
        const end = location.indexOf("/");
        host = end < 0 ? location : location.slice(0, end);
        path = end < 0 ? "" : location.slice(end);
      } else if (!relative) {
        if (!path.startsWith("/")) path = "/" + path;
      }
      const driveHost = file && host !== undefined && drive(host);
      this.protocol = protocol;
      [this.hostname, this.port] = authority(
        protocol,
        driveHost ? "" : relative ? parent.host : (host ?? ""),
      );
      this.host = this.hostname + (this.port && ":" + this.port);
      this.origin = protocol === "file:" ? "null" : protocol + "//" + this.host;
      this.username = this.password = "";
      let resolved = driveHost ? "/" + host + path : path || "/";
      if (relative && file && /^[a-z][:|](?:\/|$)/i.test(path)) {
        resolved = "/" + path;
      } else if (relative && !path.startsWith("/")) {
        const dir = parent.pathname.slice(
          0,
          parent.pathname.lastIndexOf("/") + 1,
        );
        resolved = path ? dir + path : parent.pathname;
      } else if (
        relative &&
        file &&
        /^\/[a-z]:(?:\/|$)/i.test(parent.pathname) &&
        !/^\/[a-z][:|](?:\/|$)/i.test(path)
      ) {
        resolved = parent.pathname.slice(0, 3) + path;
      }
      this.#path = normalize(
        encode(resolved, /[\0- "<>^`{}\x7f-\u{10ffff}]/gu),
        false,
        file,
      );
      this.#query =
        query === undefined && relative && !path
          ? parent.#query
          : encode(query ?? "", /[\0- "'<>\x7f-\u{10ffff}]/gu);
      this.#fragment = encode(hash ?? "", /[\0- "<>`\x7f-\u{10ffff}]/gu);
      Object.freeze(this);
    }
    get [Symbol.toStringTag]() {
      return "URL";
    }
    get pathname() {
      return this.#path;
    }
    set pathname(value) {
      const path = text(value)
        .replace(/[\t\n\r]/g, "")
        .replace(/\\/g, "/");
      this.#path = normalize(
        encode(
          path.startsWith("/") ? path : "/" + path,
          /[\0- "#<>?^`{}\x7f-\u{10ffff}]/gu,
        ),
        false,
        this.protocol === "file:",
      );
    }
    get search() {
      return this.#query === "?" ? "" : this.#query;
    }
    get hash() {
      return this.#fragment === "#" ? "" : this.#fragment;
    }
    get href() {
      return (
        this.protocol +
        "//" +
        this.host +
        this.pathname +
        this.#query +
        this.#fragment
      );
    }
    get searchParams() {
      if (!this.#params) {
        this.#params = new URLSearchParams(this.#query);
        changed.set(this.#params, () => {
          const query = this.#params.toString();
          this.#query = query && "?" + query;
        });
      }
      return this.#params;
    }
    toString() {
      return this.href;
    }
    toJSON() {
      return this.href;
    }
  }

  function fileURLToPath(input, options) {
    const url = typeof input === "string" ? new URL(input) : input;
    if (
      options !== undefined ||
      !(url instanceof URL) ||
      url.protocol !== "file:" ||
      /%2f/i.test(url.pathname)
    )
      throw TypeError("Expected a local file URL without encoded slashes");
    if (url.hostname)
      throw Object.assign(TypeError("Expected a local file URL"), {
        code: "ERR_INVALID_FILE_URL_HOST",
      });
    return decodeURIComponent(url.pathname);
  }
  function pathToFileURL(path, options) {
    if (
      options !== undefined ||
      typeof path !== "string" ||
      !path.startsWith("/")
    )
      throw TypeError("Expected an absolute POSIX path");
    const encoded = encode(
      normalize(text(path), true),
      /[\0- "#%<>?\[\\\]^`{|}~\x7f-\u{10ffff}]/gu,
    );
    return new URL("file://" + encoded);
  }
  return { URL, URLSearchParams, fileURLToPath, pathToFileURL };
}
