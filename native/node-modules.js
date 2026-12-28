// The parts of Node's public modules that the runtime does not need itself.
// complete() adds them to a module when a project first loads it. create()
// builds the modules that exist only here. Functions without an offline
// equivalent are listed below. They load, and throw when they are called.
function createNodeModules(host) {
  const { internals, metadata, load, lazy } = host;
  const { codes, unsupported, validateString, validateNumber, validateInteger, validateObject,
    validateOneOf, validateBoolean, validatePort, validateUint32 } = internals;

  const queries = ["resolve", "resolve4", "resolve6", "resolveAny", "resolveCaa", "resolveCname",
    "resolveMx", "resolveNaptr", "resolveNs", "resolvePtr", "resolveSoa", "resolveSrv",
    "resolveTlsa", "resolveTxt", "reverse"];
  const unsupportedNames = {
    async_hooks: ["createHook"],
    cluster: ["Worker", "disconnect", "fork", "setupMaster", "setupPrimary"],
    dgram: ["Socket", "createSocket"],
    dns: [...queries, "lookupService"],
    "dns/promises": [...queries, "lookupService"],
    domain: ["Domain", "create", "createDomain"],
    http: ["OutgoingMessage", "WebSocket", "setGlobalProxyFromEnv"],
    http2: ["Http2ServerRequest", "Http2ServerResponse", "performServerHandshake"],
    inspector: ["Session", "open", "waitForDebugger"],
    "inspector/promises": ["Session", "open", "waitForDebugger"],
    module: ["register", "registerHooks", "runMain", "stripTypeScriptTypes"],
    net: ["BoundSocket", "Socket", "Stream"],
    repl: ["REPLServer", "start"],
    tls: ["getCertificateCompressionAlgorithms"],
    trace_events: ["createTracing"],
    url: ["URLPattern"],
    wasi: ["WASI"],
    worker_threads: ["moveMessagePortToContext", "postMessageToThread"],
    sea: ["getAsset", "getAssetAsBlob", "getAssetKeys", "getRawAsset"],
    sqlite: ["DatabaseSync", "Session", "StatementSync", "backup"],
    "test/reporters": ["dot", "junit", "lcov", "spec", "tap"],
  };

  function dnsState() {
    let servers = [], order = "verbatim";
    return {
      getServers: () => servers.slice(),
      setServers(list) {
        internals.validateArray(list, "servers");
        servers = list.map((server, i) => {
          validateString(server, `servers[${i}]`);
          const [, host] = /^\[(.*?)\](?::\d+)?$/.exec(server) ?? /^([^:]*)(?::\d+)?$/.exec(server) ?? [, server];
          if (!load("node:net").isIP(host))
            throw Object.assign(TypeError("Invalid IP address: " + server), { code: "ERR_INVALID_IP_ADDRESS" });
          return server.replace(/^\[(.*)\]:53$|^([^:]*):53$/, "$1$2");
        });
      },
      getDefaultResultOrder: () => order,
      setDefaultResultOrder(value) {
        validateOneOf(value, "dnsOrder", ["verbatim", "ipv4first", "ipv6first"]);
        order = value;
      },
    };
  }
  let dns;
  function resolver(prefix) {
    class Resolver {
      #state = dnsState();
      constructor() {
        this.getServers = this.#state.getServers;
        this.setServers = this.#state.setServers;
      }
      cancel() {}
      setLocalAddress() {}
    }
    for (const name of queries)
      Object.defineProperty(Resolver.prototype, name, {
        value: unsupported(`${prefix}.Resolver.${name}`), writable: true, configurable: true,
      });
    return Resolver;
  }
  const dnsMembers = (prefix) => ({
    ...(dns ??= dnsState()), ...metadata.dns, Resolver: resolver(prefix),
  });

  function socketAddress() {
    const { isIP } = load("node:net");
    class SocketAddress {
      #address; #port; #family; #flowlabel;
      static isSocketAddress(value) { return Object(value) === value && #address in value; }
      constructor(options = {}) {
        validateObject(options, "options");
        let { family = "ipv4" } = options;
        const { port = 0, flowlabel = 0 } = options;
        if (typeof family?.toLowerCase === "function") family = family.toLowerCase();
        const { address = family === "ipv4" ? "127.0.0.1" : "::" } = options;
        if (family !== "ipv4" && family !== "ipv6")
          throw new codes.ERR_INVALID_ARG_VALUE("options.family", options.family);
        validateString(address, "options.address");
        validatePort(port, "options.port");
        validateUint32(flowlabel, "options.flowlabel");
        if ("ipv" + isIP(address) !== family)
          throw Object.assign(Error("Invalid address"), { code: "ERR_INVALID_ADDRESS" });
        this.#address = host.canonicalAddress(address);
        this.#port = port | 0;
        this.#family = family;
        this.#flowlabel = flowlabel;
      }
      static parse(input) {
        validateString(input, "input");
        const url = URL.parse("http://" + input);
        if (!url) return;
        const six = /^\[(.*)\]$/.exec(url.hostname);
        try {
          return new SocketAddress({
            address: six ? six[1] : url.hostname, port: url.port | 0, family: six ? "ipv6" : "ipv4",
          });
        } catch { /* Not an address. */ }
      }
      get address() { return this.#address; }
      get port() { return this.#port; }
      get family() { return this.#family; }
      get flowlabel() { return this.#flowlabel; }
      toJSON() {
        const { address, port, family, flowlabel } = this;
        return { address, port, family, flowlabel };
      }
    }
    return SocketAddress;
  }

  // The settings frame: a 16-bit identifier and a 32-bit value per entry.
  function http2Settings() {
    const fields = [["headerTableSize", 1, 4294967295], ["enablePush", 2], ["maxConcurrentStreams", 3, 4294967295],
      ["initialWindowSize", 4, 2147483647], ["maxFrameSize", 5, 16777215, 16384],
      ["maxHeaderListSize", 6, 4294967295], ["enableConnectProtocol", 8]];
    const invalid = (Base, name, value) => Object.assign(
      Base(`Invalid value for setting "${name}": ${value}`), { code: "ERR_HTTP2_INVALID_SETTING_VALUE" });
    return {
      getDefaultSettings: () => ({ __proto__: null, ...metadata.http2Settings }),
      getPackedSettings(settings) {
        if (settings !== undefined) validateObject(settings, "settings", { array: true });
        const { Buffer } = load("node:buffer");
        const parts = [];
        const values = { maxHeaderListSize: settings?.maxHeaderSize, ...settings };
        for (const [name, id, max, min = 0] of fields) {
          const value = values[name];
          if (value === undefined) continue;
          if (max === undefined ? typeof value !== "boolean" : typeof value !== "number" || !(value >= min && value <= max))
            throw invalid(max === undefined ? TypeError : RangeError, name, value);
          const entry = Buffer.alloc(6);
          entry.writeUInt16BE(id, 0);
          entry.writeUInt32BE(Number(value), 2);
          parts.push(entry);
        }
        return Buffer.concat(parts);
      },
      getUnpackedSettings(buffer) {
        if (!ArrayBuffer.isView(buffer) || buffer.BYTES_PER_ELEMENT === undefined)
          throw new codes.ERR_INVALID_ARG_TYPE("buf", ["Buffer", "TypedArray"], buffer);
        if (buffer.length % 6)
          throw Object.assign(RangeError("Packed settings length must be a multiple of six"),
            { code: "ERR_HTTP2_INVALID_PACKED_SETTINGS_LENGTH" });
        const view = new DataView(buffer.buffer, buffer.byteOffset, buffer.byteLength);
        const settings = {};
        for (let i = 0; i < view.byteLength; i += 6) {
          const field = fields.find(([, id]) => id === view.getUint16(i));
          const value = view.getUint32(i + 2);
          if (!field) (settings.customSettings ??= {})[view.getUint16(i)] = value;
          else settings[field[0]] = field[2] === undefined ? !!value : value;
          if (field?.[0] === "maxHeaderListSize") settings.maxHeaderSize = value;
        }
        return settings;
      },
      sensitiveHeaders: Symbol("sensitiveHeaders"),
    };
  }

  class SourceMap {
    #payload;
    #lineLengths;
    #mappings = [];
    constructor(payload, { lineLengths } = {}) {
      validateObject(payload, "payload");
      this.#payload = structuredClone(payload);
      this.#lineLengths = lineLengths?.slice();
      if (payload.sections)
        for (const { offset, map } of payload.sections) this.#decode(map, offset.line, offset.column);
      else this.#decode(payload, 0, 0);
      this.#mappings.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    }
    get payload() { return structuredClone(this.#payload); }
    get lineLengths() { return this.#lineLengths?.slice(); }
    #decode(map, firstLine, firstColumn) {
      const digits = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
      let source = 0, line = 0, column = 0, name = 0;
      map.mappings.split(";").forEach((segments, row) => {
        let generated = row ? 0 : firstColumn;
        for (const segment of segments.split(",")) {
          if (!segment) continue;
          const fields = [];
          let value = 0, shift = 1;
          for (const char of segment) {
            const digit = digits.indexOf(char);
            value += (digit & 31) * shift;
            shift *= 32;
            if (digit & 32) continue;
            fields.push(value % 2 ? -Math.floor(value / 2) : value / 2);
            value = 0;
            shift = 1;
          }
          generated += fields[0];
          if (fields.length === 1) {
            this.#mappings.push([firstLine + row, generated]);
            continue;
          }
          source += fields[1];
          line += fields[2];
          column += fields[3];
          if (fields.length > 4) name += fields[4];
          this.#mappings.push([firstLine + row, generated, map.sources[source], line, column,
            fields.length > 4 ? map.names?.[name] : undefined]);
        }
      });
    }
    findEntry(line, column) {
      let found;
      for (const entry of this.#mappings) {
        if (entry[0] > line || (entry[0] === line && entry[1] > column)) break;
        found = entry;
      }
      if (!found) return {};
      const [generatedLine, generatedColumn, originalSource, originalLine, originalColumn, name] = found;
      return { generatedLine, generatedColumn, originalSource, originalLine, originalColumn, name };
    }
    findOrigin(line, column) {
      const range = this.findEntry(line - 1, column - 1);
      if (range.originalSource === undefined || range.originalLine === undefined ||
          range.originalColumn === undefined || range.generatedLine === undefined ||
          range.generatedColumn === undefined)
        return {};
      return {
        name: range.name, fileName: range.originalSource,
        lineNumber: range.originalLine + line - range.generatedLine,
        columnNumber: range.originalColumn + column - range.generatedColumn,
      };
    }
  }
  function moduleMembers() {
    const path = load("node:path");
    const status = { FAILED: 0, ENABLED: 1, ALREADY_ENABLED: 2, DISABLED: 3 };
    const wrapper = ["(function (exports, require, module, __filename, __dirname) { ", "\n});"];
    const exists = (name) => load("node:fs").statSync(name, { throwIfNoEntry: false });
    function ancestors(directory) {
      const result = [];
      for (;; directory = path.dirname(directory)) {
        result.push(directory);
        if (directory === "/") return result;
      }
    }
    const nodeModulePaths = (from) => ancestors(path.resolve(from))
      .filter((directory) => path.basename(directory) !== "node_modules")
      .map((directory) => path.join(directory, "node_modules"));
    return {
      constants: Object.freeze({ __proto__: null, compileCacheStatus: Object.freeze({ __proto__: null, ...status }) }),
      SourceMap, findSourceMap: () => undefined,
      getSourceMapsSupport: () => Object.freeze({ __proto__: null, enabled: false, nodeModules: false, generatedCode: false }),
      setSourceMapsSupport(enabled) { validateBoolean(enabled, "enabled"); },
      syncBuiltinESMExports() {},
      // Bloodtest caches compiled scripts on its own.
      enableCompileCache: () => ({ status: status.DISABLED }),
      flushCompileCache() {},
      getCompileCacheDir: () => undefined,
      wrapper, wrap: (code) => wrapper[0] + code + wrapper[1],
      globalPaths: [],
      _nodeModulePaths: nodeModulePaths,
      findPackageJSON(specifier, base = "data:") {
        if (!arguments.length) throw new codes.ERR_MISSING_ARGS("specifier");
        const file = (value) => /^file:/.test(value) ? load("node:url").fileURLToPath(value) : value;
        specifier = file(`${specifier}`);
        base = file(`${base}`);
        if (/^\.{0,2}(?:\/|$)/.test(specifier)) {
          const target = path.resolve(path.dirname(base), specifier);
          const info = exists(target);
          if (!info)
            throw Object.assign(Error(`Cannot find module '${target}' imported from ${base}`),
              { code: "ERR_MODULE_NOT_FOUND" });
          return ancestors(info.isDirectory() ? target : path.dirname(target))
            .map((directory) => path.join(directory, "package.json")).find((name) => exists(name)?.isFile());
        }
        const [name] = /^(?:@[^/]+\/)?[^/]+/.exec(specifier);
        return nodeModulePaths(path.dirname(base))
          .map((directory) => path.join(directory, name, "package.json")).find((name) => exists(name)?.isFile());
      },
    };
  }

  // WHATWG pairs around the existing codecs. Compression buffers its input,
  // like the zlib streams in this runtime do.
  function webStreams() {
    const bytesOf = (chunk) => {
      if (chunk instanceof ArrayBuffer) return new Uint8Array(chunk);
      if (ArrayBuffer.isView(chunk)) return new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength);
      throw new codes.ERR_INVALID_ARG_TYPE("chunk", ["ArrayBuffer", "Buffer", "TypedArray", "DataView"], chunk);
    };
    function pair(name, start, extra = []) {
      const Class = {
        [name]: class {
          #pair; #state;
          constructor(...args) {
            const { transformer, ...state } = start(...args);
            this.#state = state;
            this.#pair = new (load("node:stream/web").TransformStream)(transformer);
          }
          get readable() { return this.#pair.readable; }
          get writable() { return this.#pair.writable; }
          static { for (const key of extra) Object.defineProperty(this.prototype, key, {
            configurable: true, enumerable: true, get() { return this.#state[key]; },
          }); }
        },
      }[name];
      // Node tags the compression pairs, but not the text pairs.
      if (!extra.length)
        Object.defineProperty(Class.prototype, Symbol.toStringTag, { value: name, configurable: true });
      for (const key of ["readable", "writable"])
        Object.defineProperty(Class.prototype, key, { enumerable: true });
      return Class;
    }
    const codec = (kind, operations) => pair(kind, (format) => {
      if (!Object.hasOwn(operations, `${format}`))
        throw Object.assign(TypeError(`Failed to construct '${kind}': 1st argument '${format}' is not a valid enum value of type CompressionFormat.`), { code: "ERR_INVALID_ARG_VALUE" });
      const chunks = [];
      return { transformer: {
        transform(chunk) { chunks.push(bytesOf(chunk).slice()); },
        flush(controller) {
          const { Buffer } = load("node:buffer");
          const result = load("node:zlib")[operations[format]](Buffer.concat(chunks));
          if (result.length) controller.enqueue(new Uint8Array(result));
        },
      } };
    });
    return {
      TextEncoderStream: pair("TextEncoderStream", () => {
        const encoder = new TextEncoder();
        let pending = "";
        return { encoding: "utf-8", transformer: {
          transform(chunk, controller) {
            chunk = pending + String(chunk);
            pending = /[\ud800-\udbff]$/.test(chunk) ? chunk.at(-1) : "";
            if (pending) chunk = chunk.slice(0, -1);
            if (chunk) controller.enqueue(encoder.encode(chunk));
          },
          flush(controller) {
            if (pending) controller.enqueue(new Uint8Array([0xef, 0xbf, 0xbd]));
          },
        } };
      }, ["encoding"]),
      TextDecoderStream: pair("TextDecoderStream", (encoding = "utf-8", options = {}) => {
        const decoder = new TextDecoder(encoding, options);
        return { encoding: decoder.encoding, fatal: decoder.fatal, ignoreBOM: decoder.ignoreBOM, transformer: {
          transform(chunk, controller) {
            const text = decoder.decode(bytesOf(chunk), { stream: true });
            if (text) controller.enqueue(text);
          },
          flush(controller) {
            const text = decoder.decode();
            if (text) controller.enqueue(text);
          },
        } };
      }, ["encoding", "fatal", "ignoreBOM"]),
      CompressionStream: codec("CompressionStream",
        { deflate: "deflateSync", "deflate-raw": "deflateRawSync", gzip: "gzipSync", brotli: "brotliCompressSync" }),
      DecompressionStream: codec("DecompressionStream",
        { deflate: "inflateSync", "deflate-raw": "inflateRawSync", gzip: "gunzipSync", brotli: "brotliDecompressSync" }),
    };
  }

  const channels = new Map();
  let Channel;
  function broadcastChannel() {
    return Channel ??= class BroadcastChannel extends EventTarget {
      #name; #closed = false; #handlers = {};
      constructor(name) {
        if (!arguments.length) throw new codes.ERR_MISSING_ARGS("name");
        super();
        this.#name = `${name}`;
        if (!channels.has(this.#name)) channels.set(this.#name, new Set());
        channels.get(this.#name).add(this);
      }
      get name() { return this.#name; }
      postMessage(message) {
        if (!arguments.length) throw new codes.ERR_MISSING_ARGS("message");
        if (this.#closed) throw new DOMException("BroadcastChannel is closed.", "InvalidStateError");
        const data = structuredClone(message);
        for (const channel of channels.get(this.#name))
          if (channel !== this) {
            const copy = structuredClone(data);
            host.defer(() => {
              if (!channel.#closed) channel.dispatchEvent(new MessageEvent("message", { data: copy }));
            });
          }
      }
      close() {
        this.#closed = true;
        channels.get(this.#name).delete(this);
      }
      ref() { return this; }
      unref() { return this; }
      #handler(type, fn) {
        if (this.#handlers[type]) this.removeEventListener(type, this.#handlers[type]);
        this.#handlers[type] = typeof fn === "function" ? fn : null;
        if (this.#handlers[type]) this.addEventListener(type, fn);
      }
      get onmessage() { return this.#handlers.message ?? null; }
      set onmessage(fn) { this.#handler("message", fn); }
      get onmessageerror() { return this.#handlers.messageerror ?? null; }
      set onmessageerror(fn) { this.#handler("messageerror", fn); }
      get [Symbol.toStringTag]() { return "BroadcastChannel"; }
    };
  }

  function osMembers(os) {
    const machine = () => host.info("machine");
    const priority = () => host.info("process")[8];
    const members = {
      hostname: () => machine()[0],
      version: () => machine()[1],
      totalmem: () => machine()[2],
      freemem: () => machine()[3],
      uptime: () => machine()[4],
      loadavg: () => machine().slice(5, 8),
      cpus() {
        const data = host.info("cpus"), result = [];
        for (let i = 0; i < data.length; i += 7) {
          const [model, speed, user, nice, sys, idle, irq] = data.slice(i, i + 7);
          result.push({ model, speed, times: { user, nice, sys, idle, irq } });
        }
        return result;
      },
      networkInterfaces() {
        const data = host.info("network"), result = {};
        for (let i = 0; i < data.length; i += 6) {
          const [name, address, netmask, mac, internal, scopeid] = data.slice(i, i + 6);
          const six = address.includes(":");
          const bits = six ? host.addressBits(netmask) : host.addressBits(netmask).slice(-8);
          const prefix = parseInt([...bits].map((digit) => parseInt(digit, 16).toString(2).padStart(4, "0"))
            .join("").replace(/0*$/, "").length);
          (result[name] ??= []).push({
            address, netmask, family: six ? "IPv6" : "IPv4", mac, internal,
            cidr: address + "/" + prefix, ...(six && { scopeid }),
          });
        }
        return result;
      },
      getPriority(pid = 0) {
        internals.validateInt32(pid, "pid");
        if (pid === 0 || pid === process.pid) return priority();
        throw internals.unsupportedError("os.getPriority() for another process");
      },
      setPriority: unsupported("os.setPriority"),
      userInfo(options) {
        const [username, shell] = host.info("user");
        const wrap = options?.encoding === "buffer" ? (text) => load("node:buffer").Buffer.from(text) : (text) => text;
        return {
          uid: process.getuid(), gid: process.getgid(), username: wrap(username),
          // The test's own home. The account's directory can hold secrets.
          homedir: wrap(os.homedir?.() ?? process.env.HOME ?? "/nonexistent"), shell: wrap(shell),
        };
      },
    };
    return Object.defineProperty(members, "constants", {
      enumerable: true, value: Object.freeze({
        __proto__: null, ...metadata.os, signals: Object.freeze({ __proto__: null, ...metadata.os.signals }),
      }),
    });
  }
  function bufferMembers({ Buffer, kMaxLength }) {
    const { atob, btoa } = globalThis;
    const maxString = 0x7fffffff; // JavaScriptCore's limit, not V8's.
    function view(input) {
      if (input instanceof ArrayBuffer) return new Uint8Array(input);
      if (ArrayBuffer.isView(input)) return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
      throw new codes.ERR_INVALID_ARG_TYPE("input", ["ArrayBuffer", "Buffer", "TypedArray"], input);
    }
    function SlowBuffer(size) {
      validateNumber(size, "size", 0, kMaxLength);
      return Buffer.allocUnsafeSlow(size);
    }
    Object.setPrototypeOf(SlowBuffer.prototype, Uint8Array.prototype);
    Object.setPrototypeOf(SlowBuffer, Uint8Array);
    const canonical = (name) => {
      const key = String(name).toLowerCase();
      return { "utf-8": "utf8", ucs2: "utf16le", "ucs-2": "utf16le", "utf-16le": "utf16le",
        binary: "latin1", utf8: "utf8", utf16le: "utf16le", latin1: "latin1", ascii: "ascii" }[key];
    };
    return {
      atob, btoa, SlowBuffer, kStringMaxLength: maxString, INSPECT_MAX_BYTES: 50,
      constants: Object.freeze({ MAX_LENGTH: kMaxLength, MAX_STRING_LENGTH: maxString }),
      isAscii: (input) => view(input).every((byte) => byte < 128),
      isUtf8(input) {
        try {
          new TextDecoder("utf-8", { fatal: true }).decode(view(input));
          return true;
        } catch (error) {
          if (error.code === "ERR_INVALID_ARG_TYPE") throw error;
          return false;
        }
      },
      transcode(source, from, to) {
        if (!(source instanceof Uint8Array))
          throw new codes.ERR_INVALID_ARG_TYPE("source", ["Buffer", "Uint8Array"], source);
        if (!source.length) return Buffer.alloc(0);
        const [input, output] = [canonical(from), canonical(to)];
        if (!input || !output)
          throw Object.assign(Error("Unable to transcode Buffer [U_ILLEGAL_ARGUMENT_ERROR]"),
            { code: "U_ILLEGAL_ARGUMENT_ERROR", errno: 1 });
        const text = Buffer.from(source).toString(input === "ascii" ? "latin1" : input);
        if (output === "utf8" || output === "utf16le") return Buffer.from(text, output);
        const limit = output === "ascii" ? 0x7f : 0xff;
        // ICU substitutes one character per code point it cannot represent.
        return Buffer.from(Array.from(text, (char) => char.codePointAt(0) > limit ? "?" : char).join(""), "latin1");
      },
    };
  }
  let crcTable;
  function crc32(data, value = 0) {
    if (typeof data === "string") data = load("node:buffer").Buffer.from(data);
    else if (!ArrayBuffer.isView(data))
      throw new codes.ERR_INVALID_ARG_TYPE("data", ["Buffer", "TypedArray", "DataView", "string"], data);
    validateUint32(value, "value");
    crcTable ??= Uint32Array.from({ length: 256 }, (_, n) => {
      for (let i = 0; i < 8; i++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
      return n;
    });
    let crc = ~value;
    for (const byte of new Uint8Array(data.buffer, data.byteOffset, data.byteLength))
      crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8);
    return ~crc >>> 0;
  }
  function selection(state = { auto: true, timeout: 250 }) {
    return {
      getDefaultAutoSelectFamily: () => state.auto,
      setDefaultAutoSelectFamily(value) {
        validateBoolean(value, "value");
        state.auto = value;
      },
      getDefaultAutoSelectFamilyAttemptTimeout: () => state.timeout,
      setDefaultAutoSelectFamilyAttemptTimeout(value) {
        validateInteger(value, "value", 1, 2147483647);
        state.timeout = Math.max(10, value);
      },
    };
  }

  const additions = {
    async_hooks: () => ({
      asyncWrapProviders: Object.freeze({ __proto__: null, ...metadata.asyncProviders }),
    }),
    buffer: bufferMembers,
    dns() {
      load("node:dns/promises"); // Also reachable as dns.promises.
      return dnsMembers("dns");
    },
    "dns/promises": () => dnsMembers("dns.promises"),
    http: () => ({
      setMaxIdleHTTPParsers(max) { validateInteger(max, "max", 1); },
      CloseEvent, MessageEvent,
    }),
    http2: http2Settings,
    module: moduleMembers,
    net: () => ({ SocketAddress: socketAddress(), ...selection() }),
    os: osMembers,
    path(path) {
      let matcher;
      const glob = () => (matcher ??= host.globMatcher());
      const check = (windows) => (name, pattern) => {
        validateString(name, "path");
        validateString(pattern, "pattern");
        return glob()(name, pattern, windows);
      };
      path.matchesGlob = check(false);
      path._makeLong = path.toNamespacedPath;
      lazy(path, "win32", () => {
        const win32 = host.win32(check(true));
        win32.win32 = win32;
        win32.posix = path;
        win32._makeLong = win32.toNamespacedPath;
        return win32;
      });
    },
    stream(stream) {
      const { Buffer } = load("node:buffer");
      return {
        _isArrayBufferView: ArrayBuffer.isView,
        _isUint8Array: (value) => value instanceof Uint8Array,
        _uint8ArrayToBuffer: (chunk) => Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength),
      };
    },
    "stream/web": webStreams,
    tls: () => ({ rootCertificates: Object.freeze([]) }),
    url: (url) => host.legacyURL(url),
    util: (util) => host.util(util),
    worker_threads: () => ({
      BroadcastChannel: broadcastChannel(), SHARE_ENV: Symbol.for("nodejs.worker_threads.SHARE_ENV"),
    }),
    zlib(zlib) {
      for (const [key, value] of Object.entries(metadata.zlib.names))
        if (!(key in zlib)) Object.defineProperty(zlib, key, { value });
      return {
        crc32, codes: Object.freeze({ ...metadata.zlib.codes }),
        constants: Object.freeze({ __proto__: null, ...metadata.zlib.constants }),
      };
    },
  };
  additions["path/posix"] = additions.path;

  const emitter = () => load("node:events");
  const inspector = () => ({
    console: globalThis.console, close() {}, url: () => undefined,
    Network: stubs("inspector.Network", ["requestWillBeSent", "responseReceived", "loadingFinished", "loadingFailed",
      "dataSent", "dataReceived", "webSocketCreated", "webSocketHandshakeResponseReceived", "webSocketClosed"]),
    NetworkResources: stubs("inspector.NetworkResources", ["put"]),
    DOMStorage: stubs("inspector.DOMStorage", ["domStorageItemAdded", "domStorageItemRemoved",
      "domStorageItemUpdated", "domStorageItemsCleared", "registerStorage"]),
  });
  const stubs = (prefix, names) =>
    Object.fromEntries(names.map((name) => [name, unsupported(prefix + "." + name)]));
  const factories = {
    cluster() {
      const EventEmitter = emitter();
      return Object.assign(new EventEmitter(), {
        isWorker: false, isMaster: true, isPrimary: true, settings: {}, workers: {},
        SCHED_NONE: 1, SCHED_RR: 2, schedulingPolicy: 2,
      });
    },
    dgram: () => ({}),
    domain: () => ({ _stack: [], active: null }),
    inspector, "inspector/promises": inspector,
    "path/win32": () => load("node:path").win32,
    readline: () => host.readline(internals),
    "readline/promises": () => load("node:readline").promises,
    repl() {
      class Recoverable extends SyntaxError {
        constructor(error) {
          super();
          this.err = error;
        }
      }
      return {
        Recoverable, REPL_MODE_SLOPPY: Symbol("repl-sloppy"), REPL_MODE_STRICT: Symbol("repl-strict"),
        writer: load("node:util").inspect, builtinModules: load("node:module").builtinModules
          .filter((name) => !name.startsWith("_")),
        isValidSyntax(code) {
          try { Function(code); return true; } catch { /* Try an expression. */ }
          try { Function(`(${code}\n)`); return true; } catch { return false; }
        },
      };
    },
    "stream/consumers"() {
      const { Buffer, Blob } = load("node:buffer");
      async function blob(stream) {
        const chunks = [];
        for await (const chunk of stream) chunks.push(chunk);
        return new Blob(chunks);
      }
      const arrayBuffer = async (stream) => (await blob(stream)).arrayBuffer();
      async function text(stream) {
        const decoder = new TextDecoder();
        let result = "";
        for await (const chunk of stream)
          result += typeof chunk === "string" ? chunk : decoder.decode(chunk, { stream: true });
        return result + decoder.decode();
      }
      return {
        arrayBuffer: async function (stream) { return arrayBuffer(stream); }, blob, text,
        async buffer(stream) { return Buffer.from(await arrayBuffer(stream)); },
        async bytes(stream) { return new Uint8Array(await arrayBuffer(stream)); },
        async json(stream) { return JSON.parse(await text(stream)); },
      };
    },
    sys: () => load("node:util"),
    trace_events: () => ({ getEnabledCategories: () => undefined }),
    v8: () => host.v8(internals),
    wasi: () => ({}),
    sea: () => ({ isSea: () => false }),
    sqlite: () => ({ constants: Object.freeze({ __proto__: null, ...metadata.sqlite }) }),
    "test/reporters": () => ({}),
  };
  function addUnsupported(name, value) {
    for (const key of unsupportedNames[name] ?? [])
      if (!(key in value)) value[key] = unsupported(name.replace("/", ".") + "." + key);
    return value;
  }
  // Hot reruns keep some module objects of the previous run.
  const completed = new WeakSet();
  return {
    create(name) {
      name = name.slice(5);
      return Object.hasOwn(factories, name)
        ? addUnsupported(name, factories[name]()) : undefined;
    },
    complete(name, value) {
      name = name.slice(5);
      if (Object.hasOwn(additions, name) && !completed.has(value)) {
        completed.add(value);
        const members = additions[name](value);
        for (const key of members ? Reflect.ownKeys(members) : [])
          if (!Object.hasOwn(value, key) || key === "constants" || key === "parse" || key === "format")
            Object.defineProperty(value, key, Object.getOwnPropertyDescriptor(members, key));
        addUnsupported(name, value);
      }
      return value;
    },
  };
}
