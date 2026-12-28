// node:net for one configured VM execution. A connection is a pair of streams
// with a bounded buffer in each direction, never an OS socket. There is no host
// resolver or network fallback. The events follow lib/net.js.
function createLoopback(net, { Duplex }, EventEmitter, Buffer, host) {
  const { internals, capture, turn, now, timer, clear, nextTick, systemError, offline } = host;
  const { codes, validateFunction, validatePort, validateNumber, validateAbortSignal } = internals;
  const listeners = new Set();
  // What the kernel would buffer for a reader that does not keep up. A write
  // completes at once below this limit, as on a real socket.
  const windowSize = 1024 * 1024, readSize = 65536;
  const kTimer = Symbol("timer"), kActive = Symbol("active"), kRun = Symbol("run"), kConnectOptions = Symbol("connect-options");
  const END = Symbol("end");
  let nextPort = 49152;

  const loopbackV4 = (address) => net.isIPv4(address) && address.startsWith("127.");
  const mapped = (address) => /^::ffff:(\d+\.\d+\.\d+\.\d+)$/i.exec(address)?.[1];
  const familyOf = (address) => "IPv" + net.isIP(address);
  const isLoopback = (address) => loopbackV4(mapped(address) ?? address) || address === "::1";
  function isLocalHost(name) {
    name = name.replace(/^\[(.*)\]$/, "$1").toLowerCase();
    return name === "localhost" || name === "0.0.0.0" || name === "::" || isLoopback(name);
  }
  function overlaps(a, b) {
    return a === b || a === "::" || b === "::" ||
      (a === "0.0.0.0" && net.isIPv4(b)) || (b === "0.0.0.0" && net.isIPv4(a));
  }
  const taken = (address, port) => [...listeners].some(({ binding }) =>
    binding.port === port && overlaps(binding.address, address));
  function freePort(address) {
    for (let i = 0; i < 16384; i++) {
      const port = nextPort;
      nextPort = nextPort === 65535 ? 49152 : nextPort + 1;
      if (!taken(address, port)) return port;
    }
  }
  function find(address, port) {
    address = mapped(address) ?? address;
    const at = [...listeners].filter(({ binding }) => binding.port === port);
    return at.find(({ binding }) => binding.address === address) ??
      at.find(({ binding }) => overlaps(binding.address, address));
  }

  // Socket.prototype.connect also takes the pair that this returns. Libraries
  // replace that method to intercept every connection.
  const normalized = new WeakSet();
  function normalize(args) {
    if (normalized.has(args[0])) return args[0];
    const pair = splitArguments(args);
    normalized.add(pair);
    return pair;
  }
  function splitArguments(args) {
    if (!args.length) return [{}, null];
    const [first] = args;
    let options = {};
    if (typeof first === "object" && first !== null) options = first;
    else if (typeof first === "string" && !(+first >= 0)) options.path = first;
    else {
      options.port = first;
      if (args.length > 1 && typeof args[1] === "string") options.host = args[1];
    }
    const callback = args.at(-1);
    return [options, typeof callback === "function" ? callback : null];
  }

  // One end of a connection, in place of the TCP handle that libuv provides.
  // Libraries that intercept sockets replace its methods or swap it, so the
  // names and the calling order are those of Node.
  class Handle {
    constructor() {
      this.inbox = [];
      this.size = this.bytesRead = this.bytesWritten = 0;
      this.reading = this.delivering = this.closed = this.referenced = false;
      this.peer = this.blocked = this.local = this.remote = null;
      this.onread = () => {};
      this.asyncReset();
    }
    // I/O runs in the async context that opened the connection, not in the
    // one that happened to write to the other end.
    asyncReset() { this.run = capture((fn) => fn()); }
    later(fn) { turn(() => this.run(fn)); }
    ref() { this.referenced = true; }
    unref() { this.referenced = false; }
    hasRef() { return this.referenced; }
    readStart() {
      this.reading = true;
      this.schedule();
      return 0;
    }
    readStop() {
      this.reading = false;
      return 0;
    }
    schedule() {
      if (this.delivering || !this.reading || this.closed || !this.inbox.length) return;
      this.delivering = true;
      this.later(() => {
        this.delivering = false;
        if (!this.reading || this.closed || !this.inbox.length) return;
        this.onread(this.take());
        this.schedule();
      });
    }
    // One read per turn of the event loop, so that promise jobs run in between.
    take() {
      const { inbox, peer } = this;
      if (!(inbox[0] instanceof Uint8Array)) return inbox.shift();
      let count = 0, size = 0;
      while (count < inbox.length && inbox[count] instanceof Uint8Array && size < readSize) size += inbox[count++].length;
      const parts = inbox.splice(0, count);
      let chunk = parts.length === 1 ? parts[0] : Buffer.concat(parts, size);
      if (size > readSize) {
        inbox.unshift(chunk.subarray(readSize));
        chunk = chunk.subarray(0, readSize);
      }
      this.size -= chunk.length;
      this.bytesRead += chunk.length;
      if (this.size < windowSize) peer?.unblock();
      return chunk;
    }
    unblock(error) {
      const done = this.blocked;
      this.blocked = null;
      if (done) this.later(() => done(error));
    }
    receive(item) {
      if (this.closed) return;
      this.inbox.push(item);
      if (item instanceof Uint8Array) this.size += item.length;
      this.schedule();
    }
    write(chunk, callback) {
      const { peer } = this;
      if (!peer || peer.closed) return callback(systemError("EPIPE", "write"));
      // The caller may reuse its buffer as soon as the write completes.
      const bytes = Buffer.from(chunk);
      this.bytesWritten += bytes.length;
      if (bytes.length) peer.receive(bytes);
      if (peer.size < windowSize) callback();
      else this.blocked = callback;
    }
    shutdown() {
      if (!this.ended) this.peer?.receive(END);
      this.ended = true;
      return 1; // Completed at once.
    }
    close(callback) {
      if (this.closed) return;
      // Unread input turns the close into a reset, after what was sent.
      if (this.inbox.some((item) => item !== END)) this.peer?.receive(systemError("ECONNRESET", "read"));
      else this.shutdown();
      this.closed = true;
      this.inbox.length = 0;
      this.blocked = null;
      this.peer?.unblock(systemError("EPIPE", "write"));
      if (callback) this.later(callback);
    }
    reset(callback) {
      this.peer?.receive(systemError("ECONNRESET", "read"));
      this.ended = true;
      this.close(callback);
    }
    getsockname(out) { return this.local ? (Object.assign(out, this.local), 0) : -1; }
    getpeername(out) { return this.remote ? (Object.assign(out, this.remote), 0) : -1; }
    // Completes with 0 or the error. A refusal names the address, like the
    // kernel. Anything beyond the loopback interface has no route and never
    // reaches the host.
    connect(request, address, port) {
      this.later(() => {
        if (this.closed) return;
        const target = address === "0.0.0.0" ? "127.0.0.1" : address === "::" ? "::1" : address;
        const server = isLoopback(target) ? find(target, port) : undefined;
        if (server) this.join(server, target, port);
        const status = server ? 0 : isLoopback(target) ? systemError("ECONNREFUSED", "connect", address, port) : offline();
        // Accepting and connecting are separate events.
        this.later(() => request.oncomplete(status, this, request, true, true));
      });
      return 0;
    }
    connect6(request, address, port) { return this.connect(request, address, port); }
    join(server, address, port) {
      const peer = this.peer = new Handle();
      peer.peer = this;
      peer.run = server[kRun];
      const dual = server.binding.address === "::" && net.isIPv4(address);
      const plain = mapped(address) ?? address;
      this.local = { address: plain, family: familyOf(plain), port: freePort(plain) };
      this.remote = { address, family: familyOf(address), port };
      // A dual-stack listener reports IPv4 clients as mapped addresses.
      const seen = (end) => dual ? { address: "::ffff:" + end.address, family: "IPv6", port: end.port } : end;
      peer.local = seen(this.remote);
      peer.remote = seen(this.local);
      server[kRun](() => accept(server, peer));
    }
  }

  function Socket(options) {
    if (!(this instanceof Socket)) return new Socket(options);
    if (typeof options === "number" || options?.fd !== undefined)
      throw internals.unsupportedError("net.Socket for a file descriptor");
    this.connecting = false;
    this._hadError = false;
    this._parent = null;
    this._host = null;
    this._handle = null;
    this._sockname = this._peername = null;
    this._pendingData = null;
    this._pendingEncoding = "";
    this._bytes = [0, 0];
    this[kTimer] = null;
    this.server = this._server = null;
    Duplex.call(this, {
      signal: options?.signal, highWaterMark: options?.highWaterMark,
      readableHighWaterMark: options?.readableHighWaterMark, writableHighWaterMark: options?.writableHighWaterMark,
      allowHalfOpen: Boolean(options?.allowHalfOpen), emitClose: false, autoDestroy: true, decodeStrings: true,
    });
    if (options?.handle) attach(this, options.handle);
    // Like Node, refuse to write once the other side has hung up.
    this.on("end", onReadableEnd);
  }
  Object.setPrototypeOf(Socket.prototype, Duplex.prototype);
  Object.setPrototypeOf(Socket, Duplex);
  function attach(socket, handle) {
    socket._handle = handle;
    handle.onread = (item) => {
      if (socket.destroyed) return;
      if (item === END) {
        socket.push(null);
        // Nobody has to read an empty socket for it to notice the end.
        socket.read(0);
      } else if (item instanceof Error) socket.destroy(item);
      else {
        socket._unrefTimer();
        if (!socket.push(item)) handle.readStop();
      }
    };
  }
  // A pooled connection continues in the context of its next request.
  const resetContext = (socket) => socket._handle?.asyncReset?.();

  function onReadableEnd() {
    if (!this.allowHalfOpen) this.write = writeAfterEnd;
  }
  function writeAfterEnd(chunk, encoding, callback) {
    if (!this.writableEnded) return Duplex.prototype.write.call(this, chunk, encoding, callback);
    if (typeof encoding === "function") callback = encoding;
    const error = Object.assign(Error("This socket has been ended by the other party"), { code: "EPIPE" });
    if (typeof callback === "function") nextTick(callback, error);
    this.destroy(error);
    return false;
  }
  const closedError = () => Object.assign(Error("Socket is closed"), { code: "ERR_SOCKET_CLOSED" });

  Socket.prototype._read = function () {
    if (this.connecting || !this._handle) this.once("connect", () => this._read());
    else if (!this._handle.reading) this._handle.readStart();
  };
  Socket.prototype._writeGeneric = function (writev, data, encoding, callback) {
    if (this.connecting) {
      const closed = () => callback(Object.assign(
        Error("Socket closed before the connection was established"),
        { code: "ERR_SOCKET_CLOSED_BEFORE_CONNECTION" }));
      this._pendingData = data;
      this._pendingEncoding = encoding;
      this.once("connect", () => {
        this.off("close", closed);
        this._writeGeneric(writev, data, encoding, callback);
      });
      this.once("close", closed);
      return;
    }
    this._pendingData = null;
    this._pendingEncoding = "";
    if (!this._handle) return callback(closedError());
    this._unrefTimer();
    const bytes = !writev ? data : data.length === 1 ? data[0].chunk : Buffer.concat(data.map(({ chunk }) => chunk));
    this._handle.write(typeof bytes === "string" ? Buffer.from(bytes, encoding) : bytes, callback);
  };
  Socket.prototype._write = function (chunk, encoding, callback) {
    this._writeGeneric(false, chunk, encoding, callback);
  };
  Socket.prototype._writev = function (chunks, callback) {
    this._writeGeneric(true, chunks, "", callback);
  };
  Socket.prototype._final = function (callback) {
    if (this.connecting) return void this.once("connect", () => this._final(callback));
    this._handle?.shutdown();
    callback();
  };
  Socket.prototype._destroy = function (error, callback) {
    this.connecting = false;
    clear(this[kTimer]);
    this[kTimer] = null;
    const handle = this._handle;
    const close = () => this.emit("close", Boolean(error));
    if (handle) {
      this._bytes = [handle.bytesRead, handle.bytesWritten];
      if (this.resetAndClosing) handle.reset(close);
      else handle.close(close);
      this.resetAndClosing = false;
      handle.onread = () => {};
      this._handle = this._sockname = null;
      callback(error);
    } else {
      callback(error);
      nextTick(close);
    }
    if (this._server) {
      this._server._connections--;
      this._server._emitCloseIfDrained();
      this._server = null;
    }
  };
  Socket.prototype.end = function (chunk, encoding, callback) {
    Duplex.prototype.end.call(this, chunk, encoding, callback);
    return this;
  };
  Socket.prototype.destroySoon = function () {
    if (this.writable) this.end();
    if (this.writableFinished) this.destroy();
    else this.once("finish", this.destroy);
  };
  Socket.prototype.resetAndDestroy = function () {
    if (this.connecting) this.once("connect", () => this._reset());
    else if (this._handle) this._reset();
    else this.destroy(closedError());
    return this;
  };
  Socket.prototype._reset = function () {
    this.resetAndClosing = true;
    return this.destroy();
  };

  // A socket timeout is a host timer. Fake test timers do not control it.
  Socket.prototype.setTimeout = function (ms, callback) {
    if (this.destroyed) return this;
    validateNumber(ms, "msecs", 0);
    if (!Number.isFinite(ms)) throw new codes.ERR_OUT_OF_RANGE("msecs", "a non-negative finite number", ms);
    this.timeout = ms = Math.min(ms, 2147483647);
    clear(this[kTimer]);
    this[kTimer] = null;
    if (callback !== undefined) validateFunction(callback, "callback");
    if (ms === 0) {
      if (callback) this.removeListener("timeout", callback);
      return this;
    }
    this._unrefTimer();
    arm(this, ms);
    if (callback) this.once("timeout", callback);
    return this;
  };
  function arm(socket, wait) {
    const run = socket._handle?.run ?? capture((fn) => fn());
    socket[kTimer] = timer(() => run(() => {
      const rest = socket.timeout - (now() - socket[kActive]);
      if (rest > 0) return arm(socket, rest);
      socket[kTimer] = null;
      socket._onTimeout();
    }), wait);
  }
  Socket.prototype._unrefTimer = function () {
    this[kActive] = now();
    if (this.timeout && !this[kTimer] && !this.destroyed) arm(this, this.timeout);
  };
  Socket.prototype._onTimeout = function () { this.emit("timeout"); };
  for (const name of ["setNoDelay", "setKeepAlive", "setTypeOfService"])
    Socket.prototype[name] = { [name]() { return this; } }[name];
  for (const name of ["ref", "unref"])
    Socket.prototype[name] = { [name]() { this._handle?.[name]?.(); return this; } }[name];
  Socket.prototype.getTypeOfService = () => 0;
  function nameOf(socket, key, method) {
    if (!socket._handle || socket.connecting) return socket[key] ?? {};
    const found = {};
    return socket._handle[method]?.(found) === 0 ? (socket[key] = found) : {};
  }
  Socket.prototype._getsockname = function () { return nameOf(this, "_sockname", "getsockname"); };
  Socket.prototype._getpeername = function () { return nameOf(this, "_peername", "getpeername"); };
  Socket.prototype.address = function () { return { ...this._getsockname() }; };
  function getter(target, name, get) {
    Object.defineProperty(target, name, { configurable: true, enumerable: false, get });
  }
  for (const [prefix, method] of [["local", "_getsockname"], ["remote", "_getpeername"]])
    for (const key of ["Address", "Port", "Family"])
      getter(Socket.prototype, prefix + key, function () {
        return this.destroyed ? undefined : this[method]()[key.toLowerCase()];
      });
  getter(Socket.prototype, "_connecting", function () { return this.connecting; });
  getter(Socket.prototype, "pending", function () { return !this._handle || this.connecting; });
  getter(Socket.prototype, "bufferSize", function () { return this.writableLength; });
  getter(Socket.prototype, "bytesRead", function () { return this._handle?.bytesRead ?? this._bytes[0]; });
  getter(Socket.prototype, "_bytesDispatched", function () { return this._handle?.bytesWritten ?? this._bytes[1]; });
  getter(Socket.prototype, "bytesWritten", function () { return this._bytesDispatched + (this.writableLength ?? 0); });
  getter(Socket.prototype, "readyState", function () {
    if (this.connecting) return "opening";
    if (this.readable && this.writable) return "open";
    return this.readable ? "readOnly" : this.writable ? "writeOnly" : "closed";
  });

  // The addresses of a host, or the refusal to look it up.
  function resolve(socket, options, done) {
    const name = options.host || "localhost";
    if (options.lookup !== undefined) validateFunction(options.lookup, "options.lookup");
    if (net.isIP(name)) return nextTick(done, null, [name]);
    if (!options.lookup) {
      // The names of the loopback interface need no resolver.
      const local = options.family === 6 ? ["::1"] : options.family === 4 ? ["127.0.0.1"] : ["127.0.0.1", "::1"];
      return nextTick(done, null, name.toLowerCase() === "localhost" ? local : [name]);
    }
    let called = false;
    const answer = (error, address, family) => {
      if (called) return;
      called = true;
      const found = Array.isArray(address) ? address : [{ address, family }];
      socket.emit("lookup", error, found[0]?.address, found[0]?.family, name);
      if (!error && (!found.length || found.some((item) => !net.isIP(item.address) || net.isIP(item.address) !== item.family)))
        error = Object.assign(TypeError("Expected a numeric lookup result and family"), { code: "ERR_INVALID_IP_ADDRESS" });
      nextTick(done, error, found.map((item) => item.address));
    };
    try {
      options.lookup(name, { family: options.family ?? 0, hints: options.hints ?? 0, all: false }, answer);
    } catch (error) {
      if (called) throw error;
      answer(error);
    }
  }
  Socket.prototype.connect = function (...args) {
    const [options, callback] = normalize(args);
    if (options.path || options.socket) throw Error("Native network is offline. Only VM loopback ports are supported");
    if (options.port === undefined) throw new codes.ERR_MISSING_ARGS("options", "port", "path");
    validatePort(options.port);
    const port = options.port | 0;
    if (callback) this.once("connect", callback);
    if (this.destroyed) reopen(this);
    if (!this._handle) attach(this, new Handle());
    this.connecting = true;
    this._host = options.host || "localhost";
    if (options.timeout) this.setTimeout(options.timeout);
    resolve(this, options, (error, addresses) => {
      if (!this.connecting) return;
      if (error) return this.destroy(error);
      const failures = [];
      const attempt = () => {
        const address = addresses[failures.length], family = net.isIP(address);
        this.emit("connectionAttempt", address, port, family);
        if (!this.connecting) return;
        const { _handle: handle } = this;
        handle[family === 6 ? "connect6" : "connect"]({ address, port, oncomplete: (status) => {
          if (this.destroyed || this._handle !== handle) return;
          if (status === 0) return connected(this);
          this.emit("connectionAttemptFailed", address, port, family, status);
          if (status.code !== "ECONNREFUSED") return this.destroy(status);
          if (failures.push(status) < addresses.length) return attempt();
          this.destroy(failures.length === 1 ? status
            : Object.assign(new AggregateError(failures), { code: status.code }));
        } }, address, port);
      };
      attempt();
    });
    return this;
  };
  function connected(socket) {
    socket.connecting = false;
    socket._unrefTimer();
    socket.emit("connect");
    socket.emit("ready");
    if (!socket.destroyed && !socket.isPaused()) socket.read(0);
  }
  // connect() also reopens a socket that was closed before.
  function reopen(socket) {
    const fresh = new Socket({ allowHalfOpen: socket.allowHalfOpen });
    socket._readableState = fresh._readableState;
    socket._writableState = fresh._writableState;
    delete socket.write;
  }

  // There is no TLS. A handshake with a listener always fails before any data
  // is sent. Only a library that intercepts the connection can complete it.
  class TLSHandle extends Handle {
    start() {
      const reset = !this.peer || this.peer.closed;
      this.onerror(Object.assign(Error(reset ? "Peer closed before TLS handshake" : "Native TLS is offline"),
        { code: reset ? "ECONNRESET" : "EPROTONOSUPPORT" }));
    }
    getALPNNegotiatedProtocol() { return false; }
    getServername() { return this.servername ?? false; }
    getSession() {}
    isSessionReused() { return false; }
    getCipher() { return {}; }
    getEphemeralKeyInfo() { return {}; }
    getProtocol() { return "TLSv1.3"; }
    verifyError() { return Error("Native TLS is offline"); }
  }
  function TLSSocket(transport, options = {}) {
    if (!(this instanceof TLSSocket)) return new TLSSocket(transport, options);
    Socket.call(this, options);
    this.encrypted = true;
    this.authorized = false;
    this.authorizationError = null;
    this.alpnProtocol = null;
    this.servername = null;
    this.secureConnecting = true;
    this._secureEstablished = false;
    this[kConnectOptions] = options;
    const handle = this._wrapHandle(transport ?? null, undefined, false);
    attach(this, handle);
    handle.servername = options.servername;
    handle.onerror = (error) => this.destroy(error);
    handle.onhandshakedone = () => {
      this.alpnProtocol = this._handle.getALPNNegotiatedProtocol();
      this.servername = this._handle.getServername();
      this._secureEstablished = true;
      this.emit("secure");
    };
    handle.onnewsession = (id, session) => this.emit("session", session);
    this.on("secure", () => {
      const error = this._handle?.verifyError();
      if (error && options.rejectUnauthorized !== false) return this.destroy(error);
      this.authorized = !error;
      this.secureConnecting = false;
      this.emit("secureConnect");
    });
  }
  Object.setPrototypeOf(TLSSocket.prototype, Socket.prototype);
  Object.setPrototypeOf(TLSSocket, Socket);
  TLSSocket.prototype._wrapHandle = function (transport) {
    const handle = new TLSHandle();
    handle.peer = transport?._handle?.peer ?? null;
    return handle;
  };
  TLSSocket.prototype._start = function () {
    if (this.connecting) this.once("connect", this._start);
    else this._handle?.start();
  };
  // Data waits for the handshake, so it never leaves in the clear.
  TLSSocket.prototype._writeGeneric = function (writev, data, encoding, callback) {
    if (this._secureEstablished) return Socket.prototype._writeGeneric.call(this, writev, data, encoding, callback);
    this.once("secure", () => this._writeGeneric(writev, data, encoding, callback));
  };
  for (const name of ["getCipher", "getSession", "getEphemeralKeyInfo", "isSessionReused", "getProtocol"])
    TLSSocket.prototype[name] = { [name]() { return this._handle?.[name]() ?? null; } }[name];
  TLSSocket.prototype.getPeerCertificate = () => ({});
  TLSSocket.prototype.setServername = function (name) { if (this._handle) this._handle.servername = name; };
  TLSSocket.prototype.setSession = function () {};
  function tlsConnect(...args) {
    let [options, callback] = normalize(args);
    const extra = args.slice(1).find((value) => value !== null && typeof value === "object");
    options = { host: "localhost", ...options, ...extra };
    const socket = new TLSSocket(options.socket, options);
    if (callback) socket.once("secureConnect", callback);
    if (options.socket) socket._start();
    else socket.connect(options, socket._start);
    return socket;
  }

  function accept(server, handle) {
    if (server.maxConnections != null && server._connections >= server.maxConnections) {
      const { local, remote } = handle;
      handle.close();
      server.emit("drop", {
        localAddress: local.address, localPort: local.port, localFamily: local.family,
        remoteAddress: remote.address, remotePort: remote.port, remoteFamily: remote.family,
      });
      return;
    }
    const socket = new Socket({ handle, allowHalfOpen: server.allowHalfOpen, highWaterMark: server.highWaterMark });
    server._connections++;
    socket.server = socket._server = server;
    if (server.pauseOnConnect) socket.pause();
    server.emit("connection", socket);
    if (!server.pauseOnConnect && !socket.destroyed) socket.read(0);
  }

  function Server(options, listener) {
    if (!(this instanceof Server)) return new Server(options, listener);
    EventEmitter.call(this);
    if (typeof options === "function") {
      listener = options;
      options = {};
    } else if (options == null) options = {};
    else if (typeof options !== "object") throw new codes.ERR_INVALID_ARG_TYPE("options", "Object", options);
    if (typeof listener === "function") this.on("connection", listener);
    this._connections = 0;
    this._handle = null;
    this._listeningId = 1;
    this.allowHalfOpen = options.allowHalfOpen || false;
    this.pauseOnConnect = Boolean(options.pauseOnConnect);
    this.noDelay = Boolean(options.noDelay);
    this.keepAlive = Boolean(options.keepAlive);
    this.keepAliveInitialDelay = ~~(options.keepAliveInitialDelay / 1000);
    this.highWaterMark = options.highWaterMark;
  }
  Object.setPrototypeOf(Server.prototype, EventEmitter.prototype);
  Object.setPrototypeOf(Server, EventEmitter);
  Object.defineProperty(Server.prototype, "listening", {
    configurable: true, enumerable: true, get() { return Boolean(this._handle); },
  });
  getter(Server.prototype, "binding", function () { return this._handle; });
  Server.prototype.address = function () {
    const at = this._handle;
    return at && { address: at.address, family: familyOf(at.address), port: at.port };
  };
  Server.prototype.listen = function (...args) {
    let [options, callback] = normalize(args);
    if (this._handle) throw new codes.ERR_SERVER_ALREADY_LISTEN();
    if (callback) this.once("listening", callback);
    if (!args.length || typeof args[0] === "function" || options.port === null ||
        (options.port === undefined && "port" in options)) options = { ...options, port: 0 };
    if (typeof options.port !== "number" && typeof options.port !== "string") {
      if (options.path || options.fd !== undefined || options._handle)
        throw Error("Native network is offline. Only VM loopback ports are supported");
      throw new codes.ERR_INVALID_ARG_VALUE("options", options,
        ..."port" in options || "path" in options ? [] : ['must have the property "port" or "path"']);
    }
    validatePort(options.port, "options.port");
    if (options.signal !== undefined) {
      validateAbortSignal(options.signal, "options.signal");
      if (options.signal.aborted) nextTick(() => this.close());
      else {
        const abort = () => this.close();
        options.signal.addEventListener("abort", abort, { once: true });
        this.once("close", () => options.signal.removeEventListener("abort", abort));
      }
    }
    const name = options.host ? String(options.host) : "::";
    const address = name.toLowerCase() === "localhost" ? "127.0.0.1" : name.replace(/^\[(.*)\]$/, "$1");
    const attempt = ++this._listeningId;
    const run = capture((fn) => fn());
    const bind = () => {
      if (attempt !== this._listeningId) return;
      const reject = (code) => nextTick(() =>
        this.emit("error", systemError(code, "listen", address, options.port | 0)));
      // The loopback has no other interfaces, so nothing else can be bound.
      if (!isLocalHost(address)) return reject(net.isIP(address) ? "EADDRNOTAVAIL" : "ENOTFOUND");
      const port = options.port | 0 || freePort(address);
      if (!port || taken(address, port)) return reject("EADDRINUSE");
      const binding = this._handle = { address, port };
      listeners.add(this);
      this[kRun] = run;
      nextTick(() => { if (this._handle === binding) this.emit("listening"); });
    };
    // Node looks a given host up first, so the address is not known at once.
    if (options.host) nextTick(bind);
    else bind();
    return this;
  };
  Server.prototype.close = function (callback) {
    if (typeof callback === "function")
      this.once("close", this._handle ? callback : () => callback(new codes.ERR_SERVER_NOT_RUNNING()));
    this._listeningId++;
    listeners.delete(this);
    this._handle = null;
    this._emitCloseIfDrained();
    return this;
  };
  Server.prototype._emitCloseIfDrained = function () {
    if (this._handle || this._connections) return;
    nextTick(() => this.emit("close"));
  };
  Server.prototype.getConnections = function (callback) {
    nextTick(callback, null, this._connections);
    return this;
  };
  Server.prototype.ref = Server.prototype.unref = function () { return this; };
  if (Symbol.asyncDispose) Server.prototype[Symbol.asyncDispose] = function () {
    return new Promise((done, fail) => {
      if (this._handle) this.close((error) => error ? fail(error) : done());
      else done();
    });
  };

  const createConnection = (...args) => {
    const pair = normalize(args);
    return new Socket(pair[0]).connect(pair);
  };
  const { connect: plainConnect } = Socket.prototype;
  return {
    isLocalHost, resetContext,
    // Whether the other end has sent something, or closed, since the last read.
    isStale: ({ _handle: handle }) => handle?.inbox?.length > 0 || Boolean(handle?.peer?.closed),
    // Whether a library has taken over the connections of this file.
    isIntercepted: () => Socket.prototype.connect !== plainConnect,
    net: {
      ...net, Socket, Stream: Socket, Server, _normalizeArgs: normalize,
      createServer: (options, listener) => new Server(options, listener),
      connect: createConnection, createConnection,
    },
    tls: { connect: tlsConnect, TLSSocket },
  };
}
