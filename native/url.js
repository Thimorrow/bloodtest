// This factory runs only when a test first requests a URL API. Parsing a
// file URL is separate from permission to convert it to a local POSIX path.
function createURLModule(loadIDNA, cwd, getBuffer) {
  let unicode;
  const idna = () => (unicode ??= loadIDNA());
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

  function missing(name) {
    throw Object.assign(TypeError("The " + name + " must be specified"), {
      code: "ERR_MISSING_ARGS",
    });
  }
  function keyOf(args) {
    if (!args.length) missing('"name" argument');
    return text(args[0]);
  }
  function tupleError() {
    throw Object.assign(TypeError("Expected an iterable [name, value] tuple"), {
      code: "ERR_INVALID_TUPLE",
    });
  }

  // Node's iterators read the live list on every next(), even if an earlier
  // next() saw the end. Replacing url.search does not replace the iterator.
  let resetParams, pairsOf;
  class QueryIterator {
    #params;
    #kind;
    #index = 0;
    constructor(params, kind) {
      pairsOf(params);
      this.#params = params;
      this.#kind = kind;
    }
    next() {
      const pair = pairsOf(this.#params)[this.#index];
      if (!pair) return { value: undefined, done: true };
      this.#index++;
      return {
        value: this.#kind === 2 ? [...pair] : pair[this.#kind],
        done: false,
      };
    }
  }
  const iterator = QueryIterator.prototype;
  Object.setPrototypeOf(
    iterator,
    Object.getPrototypeOf(Object.getPrototypeOf([].values())),
  );
  delete iterator.constructor;
  Object.defineProperty(iterator, "next", { enumerable: true });
  Object.defineProperty(iterator, Symbol.toStringTag, {
    value: "URLSearchParams Iterator",
    configurable: true,
  });

  class URLSearchParams {
    #pairs = [];
    static {
      pairsOf = (params) => params.#pairs;
      resetParams = (params, query) => {
        params.#pairs = new URLSearchParams(query).#pairs;
      };
    }
    constructor(init = "") {
      if (
        init === null ||
        (typeof init !== "object" && typeof init !== "function")
      ) {
        for (const field of text(init).replace(/^\?/, "").split("&")) {
          if (!field) continue;
          const i = field.indexOf("=");
          this.#pairs.push(
            i < 0
              ? [decode(field), ""]
              : [decode(field.slice(0, i)), decode(field.slice(i + 1))],
          );
        }
      } else {
        const iterate = init[Symbol.iterator];
        if (iterate != null) {
          // Fetch the iterator method once, including for user-defined getters.
          const iterable = {
            [Symbol.iterator]: () => Reflect.apply(iterate, init, []),
          };
          for (const pair of iterable) {
            if (
              Object(pair) !== pair ||
              typeof pair[Symbol.iterator] !== "function"
            )
              tupleError();
            const items = [...pair];
            if (items.length !== 2) tupleError();
            this.#pairs.push(items.map(text));
          }
        } else {
          // Distinct UTF-16 keys can become the same scalar string. Keep
          // their first position but the last value, as Web IDL records do.
          const normalized = new Map();
          for (const key of Reflect.ownKeys(init))
            if (Object.prototype.propertyIsEnumerable.call(init, key))
              normalized.set(text(key), text(init[key]));
          this.#pairs = [...normalized];
        }
      }
    }
    get [Symbol.toStringTag]() {
      return "URLSearchParams";
    }
    get size() {
      return this.#pairs.length;
    }
    entries() {
      return new QueryIterator(this, 2);
    }
    keys() {
      return new QueryIterator(this, 0);
    }
    values() {
      return new QueryIterator(this, 1);
    }
    forEach(fn, receiver = undefined) {
      if (typeof fn !== "function")
        throw invalidType("callback", "of type function");
      for (let i = 0; i < this.#pairs.length; i++) {
        const [key, value] = this.#pairs[i];
        Reflect.apply(fn, receiver, [value, key, this]);
      }
    }
    get(name) {
      const key = keyOf(arguments);
      return this.#pairs.find(([k]) => k === key)?.[1] ?? null;
    }
    getAll(name) {
      const key = keyOf(arguments);
      return this.#pairs.filter(([k]) => k === key).map(([, v]) => v);
    }
    has(name, value = undefined) {
      const key = keyOf(arguments),
        val = value === undefined ? undefined : text(value);
      return this.#pairs.some(
        ([k, v]) => k === key && (val === undefined || v === val),
      );
    }
    append(name, value) {
      if (arguments.length < 2) missing('"name" and "value" arguments');
      this.#pairs.push([text(name), text(value)]);
      changed.get(this)?.();
    }
    set(name, value) {
      if (arguments.length < 2) missing('"name" and "value" arguments');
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
    delete(name, value = undefined) {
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

  // A parse error is distinct from an exception in a caller's toString.
  // Setters ignore invalid components, whereas href must reject them.
  const invalid = Symbol("invalid URL");
  function reject() {
    throw invalid;
  }
  const clean = (s) => s.replace(/[\t\n\r]/g, "");
  const defaultPort = {
    "ftp:": "21",
    "http:": "80",
    "https:": "443",
    "ws:": "80",
    "wss:": "443",
    "file:": "",
  };
  const special = (protocol) => Object.hasOwn(defaultPort, protocol);
  const credentials = (s) =>
    encode(s, /[\0- "#\/:;<=>?@\[\\\]^\x60{|}\x7f-\u{10ffff}]/gu);
  const query = (s, protocol) =>
    encode(
      s,
      special(protocol)
        ? /[\0- "#'<>\x7f-\u{10ffff}]/gu
        : /[\0- "#<>\x7f-\u{10ffff}]/gu,
    );
  const fragment = (s) => encode(s, /[\0- "<>\x60\x7f-\u{10ffff}]/gu);

  // The last number fills all remaining IPv4 octets. Earlier numbers
  // occupy exactly one octet, including in the octal and hex forms.
  function ipv4(domain) {
    const name = domain.endsWith(".") ? domain.slice(0, -1) : domain;
    const last = name.slice(name.lastIndexOf(".") + 1);
    if (!/^(?:\d+|0x[\da-f]*)$/.test(last)) return domain;
    const parts = name.split(".", 5);
    if (parts.length > 4) reject();
    let value = 0;
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i];
      if (!/^(?:0x[\da-f]*|0[0-7]*|[1-9]\d*)$/.test(part)) reject();
      const n = part.startsWith("0x")
        ? parseInt(part.slice(2) || "0", 16)
        : parseInt(part, part[0] === "0" ? 8 : 10);
      const shift = 8 * (3 - i);
      if (i === parts.length - 1) {
        if (n >= 2 ** (shift + 8)) reject();
        value += n;
      } else {
        if (n > 255) reject();
        value += n * 2 ** shift;
      }
    }
    return [24, 16, 8, 0].map((n) => (value >>> n) & 255).join(".");
  }

  function ipv6(host) {
    if (!host.endsWith("]") || host.length > 47) reject();
    let raw = host.slice(1, -1);
    if (raw.includes(".")) {
      const at = raw.lastIndexOf(":");
      const bytes = raw.slice(at + 1).split(".");
      if (
        at < 0 ||
        bytes.length !== 4 ||
        bytes.some((b) => !/^(?:0|[1-9]\d?\d?)$/.test(b) || +b > 255)
      )
        reject();
      const word = (i) => (bytes[i] * 256 + Number(bytes[i + 1])).toString(16);
      raw = raw.slice(0, at + 1) + word(0) + ":" + word(2);
    }
    const halves = raw.split("::");
    if (halves.length > 2) reject();
    const words = (s) =>
      s
        ? s.split(":").map((w) => {
            if (!/^[\da-f]{1,4}$/i.test(w)) reject();
            return parseInt(w, 16).toString(16);
          })
        : [];
    const left = words(halves[0]),
      right = words(halves[1]);
    const gap = 8 - left.length - right.length;
    if (halves.length === 2 ? gap < 1 : gap !== 0) reject();
    const pieces = [...left, ...Array(gap).fill("0"), ...right];
    // Compress only the first longest run, and never a single zero.
    let start = -1,
      length = 1;
    for (let i = 0; i < 8;) {
      const at = i;
      while (i < 8 && pieces[i] === "0") i++;
      if (i - at > length) {
        start = at;
        length = i - at;
      }
      i++;
    }
    if (start < 0) return "[" + pieces.join(":") + "]";
    return (
      "[" +
      pieces.slice(0, start).join(":") +
      "::" +
      pieces.slice(start + length).join(":") +
      "]"
    );
  }

  function hostname(raw, protocol) {
    if (raw.startsWith("[")) return ipv6(raw);
    if (!special(protocol)) {
      if (/[\0\t\n\r #\/:<>?@\[\\\]^|]/.test(raw)) reject();
      return encode(raw, /[\0-\x1f\x7f-\u{10ffff}]/gu);
    }
    if (!raw && protocol === "file:") return "";
    if (raw.includes("%")) {
      try {
        raw = decodeURIComponent(raw);
      } catch (error) {
        if (error instanceof URIError) reject();
        throw error;
      }
    }
    // The URL Standard takes the non-strict ASCII path even if a literal
    // xn-- label would fail Unicode validation. Ordinary URLs load no tables.
    const domain = /[^\x00-\x7f]/.test(raw)
      ? idna().toASCII(raw)
      : raw.toLowerCase();
    if (!domain || /[\0- #%\/:<>?@\[\\\]^|\x7f]/.test(domain)) reject();
    if (protocol === "file:" && domain === "localhost") return "";
    return ipv4(domain);
  }

  function addressParts(value) {
    const colon = value.indexOf(
      ":",
      value.startsWith("[") ? value.indexOf("]") + 1 : 0,
    );
    if (colon < 0) return [value, undefined];
    if (colon === 0) reject();
    return [value.slice(0, colon), value.slice(colon + 1)];
  }

  function portNumber(s, protocol) {
    if (+s > 65535) reject();
    const value = String(+s);
    return value === defaultPort[protocol] ? "" : value;
  }

  function authority(url, raw) {
    const at = raw.lastIndexOf("@");
    if (at >= 0) {
      if (url.protocol === "file:" || at === raw.length - 1) reject();
      const info = raw.slice(0, at);
      const colon = info.indexOf(":");
      url.username = credentials(colon < 0 ? info : info.slice(0, colon));
      if (colon >= 0) url.password = credentials(info.slice(colon + 1));
      raw = raw.slice(at + 1);
    }
    const [host, port] = addressParts(raw);
    url.hostname = hostname(host, url.protocol);
    if (port !== undefined) {
      if (url.protocol === "file:" || /\D/.test(port)) reject();
      if (port) url.port = portNumber(port, url.protocol);
    }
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

  function pathName(path, protocol) {
    if (special(protocol)) path = path.replace(/\\/g, "/");
    if (path[0] !== "/") path = "/" + path;
    return normalize(
      encode(path, /[\0- "#<>?^\x60{}\x7f-\u{10ffff}]/gu),
      false,
      protocol === "file:",
    );
  }

  function parseURL(input, parent) {
    let first = 0,
      last = input.length;
    while (first < last && input.charCodeAt(first) <= 32) first++;
    while (last > first && input.charCodeAt(last - 1) <= 32) last--;
    const raw = clean(input.slice(first, last));
    const [, scheme, rest, search, hash] =
      /^(?:([a-z][a-z0-9+.-]*:))?([^?#]*)(\?[^#]*)?(#.*)?$/is.exec(raw);
    const protocol = scheme?.toLowerCase() ?? parent?.protocol;
    if (!protocol || (!scheme && parent.opaque && raw[0] !== "#")) reject();
    const file = protocol === "file:";
    const standard = special(protocol);
    const url = {
      protocol,
      username: "",
      password: "",
      hostname: file ? "" : null,
      port: "",
      path: "",
      opaque: false,
      query: query(search ?? "", protocol),
      fragment: fragment(hash ?? ""),
    };
    if (scheme && !standard && !rest.startsWith("/")) {
      url.opaque = true;
      url.path = encode(rest, /[\0-\x1f\x7f-\u{10ffff}]/gu).replace(
        / $/,
        "%20",
      );
      return url;
    }

    // With the same special scheme, a single slash resolves against the base.
    // File and non-special URLs keep extra slashes as part of the path.
    const relative = !scheme || (standard && parent?.protocol === protocol);
    let path = standard ? rest.replace(/\\/g, "/") : rest;
    if (path.startsWith("//") || (standard && !file && !relative)) {
      const location =
        standard && !file ? path.replace(/^\/+/, "") : path.slice(2);
      const end = location.indexOf("/");
      const host = end < 0 ? location : location.slice(0, end);
      path = end < 0 ? "" : location.slice(end);
      if (file && drive(host)) path = "/" + host + path;
      else authority(url, host);
    } else if (relative) {
      url.username = parent.username;
      url.password = parent.password;
      url.hostname = parent.hostname;
      url.port = parent.port;
      if (!path) {
        url.path = parent.path;
        url.opaque = parent.opaque;
        if (search === undefined) url.query = parent.query;
        return url;
      }
      if (file && /^[a-z][:|](?:\/|$)/i.test(path)) {
        path = "/" + path;
      } else if (!path.startsWith("/")) {
        path = parent.path.slice(0, parent.path.lastIndexOf("/") + 1) + path;
      } else if (
        file &&
        /^\/[a-z]:(?:\/|$)/i.test(parent.path) &&
        !/^\/[a-z][:|](?:\/|$)/i.test(path)
      ) {
        path = parent.path.slice(0, 3) + path;
      }
    }
    if (standard || path) url.path = pathName(path, protocol);
    return url;
  }

  function parse(args, nullable = false) {
    if (!args.length)
      throw Object.assign(TypeError('The "url" argument must be specified'), {
        code: "ERR_MISSING_ARGS",
      });
    const input = text(args[0]);
    const base = args[1] === undefined ? undefined : text(args[1]);
    try {
      return parseURL(input, base === undefined ? null : parseURL(base, null));
    } catch (error) {
      if (error !== invalid) throw error;
      if (nullable) return null;
      const failure = Object.assign(TypeError("Invalid URL"), {
        code: "ERR_INVALID_URL",
        input,
      });
      if (base !== undefined) failure.base = base;
      throw failure;
    }
  }

  const hostText = (url) =>
    (url.hostname ?? "") + (url.port ? ":" + url.port : "");
  function serialize(url) {
    let prefix = url.protocol;
    if (url.hostname !== null) {
      prefix += "//";
      if (url.username || url.password)
        prefix += url.username + (url.password ? ":" + url.password : "") + "@";
      prefix += hostText(url);
    } else if (url.path.startsWith("//")) prefix += "/.";
    return prefix + url.path + url.query + url.fragment;
  }

  function origin(url) {
    if (url.protocol === "blob:") {
      const inner = parse([url.path], true);
      if (!inner || !["http:", "https:"].includes(inner.protocol))
        return "null";
      url = inner;
    }
    return special(url.protocol) && url.protocol !== "file:"
      ? url.protocol + "//" + hostText(url)
      : "null";
  }

  function setPort(url, input) {
    const digits = /^\d+/.exec(input)?.[0];
    if (digits && +digits <= 65535) url.port = portNumber(digits, url.protocol);
  }

  function setHost(url, input, nameOnly) {
    if (url.opaque) return;
    const end = input.search(special(url.protocol) ? /[\/\\?#]/ : /[\/?#]/);
    try {
      const [host, port] = addressParts(end < 0 ? input : input.slice(0, end));
      if (port !== undefined && (nameOnly || url.protocol === "file:")) return;
      if (!host && (url.username || url.password || url.port)) return;
      url.hostname = hostname(host, url.protocol);
      // A valid hostname takes effect even if its port is ignored.
      if (port) setPort(url, port);
    } catch (error) {
      if (error !== invalid) throw error;
    }
  }

  const initialized = Symbol("parsed URL");
  let readURL;
  class URL {
    #url;
    static {
      readURL = (input) => input.#url;
    }
    #params;
    constructor(input, base = undefined) {
      this.#url = input === initialized ? base : parse(arguments);
    }
    static canParse(input, base = undefined) {
      return parse(arguments, true) !== null;
    }
    static parse(input, base = undefined) {
      const url = parse(arguments, true);
      return url && new URL(initialized, url);
    }
    get [Symbol.toStringTag]() {
      return "URL";
    }
    toString() {
      return serialize(this.#url);
    }
    get href() {
      return serialize(this.#url);
    }
    set href(input) {
      this.#url = parse([input]);
      this.#refresh();
    }
    get origin() {
      return origin(this.#url);
    }
    get protocol() {
      return this.#url.protocol;
    }
    set protocol(input) {
      const match = /^([a-z][a-z0-9+.-]*)(?::|$)/i.exec(clean(text(input)));
      if (!match) return;
      const protocol = match[1].toLowerCase() + ":";
      const url = this.#url;
      if (special(url.protocol) !== special(protocol)) return;
      if (protocol === "file:" && (url.username || url.password || url.port))
        return;
      if (url.protocol === "file:" && !url.hostname) return;
      url.protocol = protocol;
      if (url.port === defaultPort[protocol]) url.port = "";
    }
    get username() {
      return this.#url.username;
    }
    set username(value) {
      const input = text(value);
      if (this.#url.hostname && this.#url.protocol !== "file:")
        this.#url.username = credentials(input);
    }
    get password() {
      return this.#url.password;
    }
    set password(value) {
      const input = text(value);
      if (this.#url.hostname && this.#url.protocol !== "file:")
        this.#url.password = credentials(input);
    }
    get host() {
      return hostText(this.#url);
    }
    set host(value) {
      const input = clean(text(value));
      setHost(this.#url, input, false);
    }
    get hostname() {
      return this.#url.hostname ?? "";
    }
    set hostname(value) {
      const input = clean(text(value));
      setHost(this.#url, input, true);
    }
    get port() {
      return this.#url.port;
    }
    set port(value) {
      const input = text(value);
      if (!this.#url.hostname || this.#url.protocol === "file:") return;
      if (!input) this.#url.port = "";
      else setPort(this.#url, clean(input));
    }
    get pathname() {
      return this.#url.path;
    }
    set pathname(value) {
      const input = clean(text(value));
      const url = this.#url;
      if (!url.opaque)
        url.path =
          !input && url.hostname !== null && !special(url.protocol)
            ? ""
            : pathName(input, url.protocol);
    }
    get search() {
      return this.#url.query === "?" ? "" : this.#url.query;
    }
    set search(value) {
      const input = text(value);
      this.#url.query = input
        ? "?" + query(clean(input.replace(/^\?/, "")), this.#url.protocol)
        : "";
      this.#refresh();
    }
    #refresh() {
      if (this.#params) resetParams(this.#params, this.#url.query);
    }
    get searchParams() {
      if (!this.#params) {
        this.#params = new URLSearchParams(this.#url.query);
        changed.set(this.#params, () => {
          const value = this.#params.toString();
          this.#url.query = value && "?" + value;
        });
      }
      return this.#params;
    }
    get hash() {
      return this.#url.fragment === "#" ? "" : this.#url.fragment;
    }
    set hash(value) {
      const input = text(value);
      this.#url.fragment = input
        ? "#" + fragment(clean(input.replace(/^#/, "")))
        : "";
    }
    toJSON() {
      return serialize(this.#url);
    }
  }

  for (const proto of [URL.prototype, URLSearchParams.prototype])
    for (const key of Object.getOwnPropertyNames(proto))
      if (key !== "constructor")
        Object.defineProperty(proto, key, { enumerable: true });
  Object.defineProperty(URLSearchParams.prototype, Symbol.iterator, {
    value: URLSearchParams.prototype.entries,
    writable: true,
    configurable: true,
  });

  function domain(args, unicode) {
    if (!args.length)
      throw Object.assign(
        TypeError('The "domain" argument must be specified'),
        {
          code: "ERR_MISSING_ARGS",
        },
      );
    const input = clean(text(args[0])).split(/[\/\\?#]/, 1)[0];
    try {
      const host = hostname(input, "http:");
      return unicode ? unicodeHost(host) : host;
    } catch (error) {
      if (error === invalid) return "";
      throw error;
    }
  }
  function domainToASCII(value) {
    return domain(arguments, false);
  }
  function domainToUnicode(value) {
    return domain(arguments, true);
  }
  function unicodeHost(host) {
    return host.includes("xn--") ? idna().toUnicode(host) : host;
  }

  function invalidType(name, type) {
    return Object.assign(
      TypeError('The "' + name + '" argument must be ' + type),
      {
        code: "ERR_INVALID_ARG_TYPE",
      },
    );
  }

  // This adapter accepts WHATWG URLs. Keep empty '?' and '#' delimiters by
  // formatting the record itself rather than reconstructing it from getters.
  function format(input, options) {
    if (!(input instanceof URL)) throw invalidType("url", "an instance of URL");
    if (options != null && typeof options !== "object")
      throw invalidType("options", "of type object");
    const record = { ...readURL(input) };
    if (!(options?.auth ?? true)) record.username = record.password = "";
    if (!(options?.fragment ?? true)) record.fragment = "";
    if (!(options?.search ?? true)) record.query = "";
    if (options?.unicode && record.hostname)
      record.hostname = unicodeHost(record.hostname);
    return serialize(record);
  }

  // Legacy url.parse for HTTP request targets. Keep the raw path (including
  // dot segments) and accept relative targets and the OPTIONS asterisk.
  function parseRequest(input, parseQueryString, slashesDenoteHost) {
    if (typeof input !== "string") throw invalidType("url", "of type string");
    if (parseQueryString || slashesDenoteHost)
      throw TypeError("Unsupported url.parse options");
    const href = input.trim();
    const [, authority, rawPath, search = null, hash = null] =
      /^(https?:\/\/[^/?#]*)?([^?#]*)(\?[^#]*)?(#[\s\S]*)?$/i.exec(href);
    const url = authority ? new URL(authority) : null;
    const pathname = rawPath || (url ? "/" : null);
    return {
      protocol: url?.protocol ?? null,
      slashes: url ? true : null,
      auth: url?.username || url?.password
        ? decodeURIComponent(url.username + (url.password ? ":" + url.password : "")) : null,
      host: url?.host ?? null,
      port: url?.port || null,
      hostname: url?.hostname.replace(/^\[|\]$/g, "") ?? null,
      hash, search, query: search === null ? null : search.slice(1),
      pathname, path: (pathname || "") + (search || "") || null, href,
    };
  }

  function urlToHttpOptions(url) {
    if (!url || typeof url !== "object" || Array.isArray(url))
      throw invalidType("url", "of type object");
    const {
      protocol,
      hostname,
      hash,
      search,
      pathname,
      href,
      port,
      username,
      password,
    } = url;
    const result = {
      __proto__: null,
      ...url,
      protocol,
      hostname:
        typeof hostname === "string" && hostname.startsWith("[")
          ? hostname.slice(1, -1)
          : hostname,
      hash,
      search,
      pathname,
      path: (pathname || "") + (search || ""),
      href,
    };
    if (port !== "") result.port = Number(port);
    if (username || password)
      result.auth =
        decodeURIComponent(username) + ":" + decodeURIComponent(password);
    return result;
  }

  function posixOnly(options) {
    if (options?.windows)
      throw TypeError("Only POSIX file URL paths are supported");
  }

  function localPath(input, options) {
    posixOnly(options);
    if (typeof input !== "string" && !(input instanceof URL))
      throw invalidType("path", "of type string or an instance of URL");
    // Read the internal record, including the host, even if a subclass or
    // an own property shadows a URL getter.
    const url = typeof input === "string" ? parse([input]) : readURL(input);
    if (url.protocol !== "file:")
      throw Object.assign(TypeError("The URL must be of scheme file"), {
        code: "ERR_INVALID_URL_SCHEME",
      });
    if (url.hostname)
      throw Object.assign(TypeError("Expected a local file URL"), {
        code: "ERR_INVALID_FILE_URL_HOST",
      });
    return url.path;
  }

  function fileURLToPath(input, options) {
    const path = localPath(input, options);
    if (/%2f/i.test(path))
      throw Object.assign(
        TypeError("File URL path must not include encoded / characters"),
        {
          code: "ERR_INVALID_FILE_URL_PATH",
        },
      );
    return decodeURIComponent(path);
  }

  function fileURLToPathBuffer(input, options) {
    // A serialized file path is ASCII. The byte API decodes each valid
    // triplet once and keeps incomplete escapes and non-UTF-8 bytes intact.
    const path = localPath(input, options);
    const bytes = path.replace(/%([\da-f]{2})/gi, (_, pair) =>
      String.fromCharCode(parseInt(pair, 16)),
    );
    return getBuffer().from(bytes, "latin1");
  }

  function pathToFileURL(path, options) {
    if (typeof path !== "string") throw invalidType("path", "of type string");
    posixOnly(options);
    if (!path.startsWith("/")) path = cwd() + "/" + (path || ".");
    // Node escapes NUL and whitespace before parsing. The URL parser then
    // trims other trailing C0 controls and escapes interior ones.
    const encoded = encode(
      normalize(text(path), true),
      /[\0\t\n\r "#%<>?\[\\\]^`{|}~\x7f-\u{10ffff}]/gu,
    );
    return new URL("file://" + encoded);
  }
  return {
    URL,
    URLSearchParams,
    fileURLToPath,
    fileURLToPathBuffer,
    pathToFileURL,
    domainToASCII,
    domainToUnicode,
    format,
    parse: parseRequest,
    urlToHttpOptions,
  };
}
