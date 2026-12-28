// One listener table per configured VM execution. Endpoints are streams in
// this table, never OS ports. There is no host resolver or network fallback.
function createLoopback(net, { Duplex, Readable, Writable }, EventEmitter, nextTick, Buffer) {
  const listeners = new Map();
  let nextPort = 49152;
  const failure = (code, message) => Object.assign(Error(message), { code });
  function local(host) {
    if (host === "localhost" || host === "127.0.0.1") return "127.0.0.1";
    if (host === "::1" || host === "[::1]") return "::1";
    throw failure("ENETUNREACH", "Native network is offline outside the VM loopback");
  }
  function portNumber(value) {
    if (typeof value === "string" && /^[0-9]+$/.test(value)) value = Number(value);
    if (!Number.isInteger(value) || value < 0 || value > 65535)
      throw RangeError("Invalid loopback port");
    return value;
  }
  function endpoint(host, port) {
    return host + "/" + port;
  }
  function resolve(options, done) {
    const host = options.hostname ?? options.host ?? "localhost";
    if (!options.lookup || net.isIP(host)) {
      nextTick(() => done(null, host));
      return;
    }
    let called = false;
    function answer(error, address, family) {
      if (called) return;
      called = true;
      if (!error && (!family || net.isIP(address) !== family))
        error = failure("ERR_INVALID_IP_ADDRESS", "Expected a numeric lookup result and family");
      nextTick(() => done(error, address));
    }
    try {
      options.lookup(host, { family: options.family ?? 0, all: false }, answer);
    } catch (error) {
      if (called) throw error;
      answer(error);
    }
  }
  class Server extends EventEmitter {
    constructor(listener, type = "connection") {
      super();
      this.type = type;
      this.active = new Set();
      this.binding = null;
      this.closing = false;
      if (listener !== undefined) this.on(type, listener);
    }
    get listening() { return this.binding !== null; }
    address() { return this.binding && { ...this.binding }; }
    listen(port, host, callback) {
      if (this.listening || this.closing)
        throw failure("ERR_SERVER_ALREADY_LISTEN", "Server already listening");
      if (typeof port === "object" && port !== null) {
        callback = host;
        host = port.host;
        port = port.port;
      }
      if (callback !== undefined && typeof callback !== "function")
        throw TypeError("Expected listening callback");
      const address = local(host);
      port = portNumber(port);
      if (!port) {
        for (let i = 0; i < 16384; i++) {
          const candidate = nextPort;
          nextPort = nextPort === 65535 ? 49152 : nextPort + 1;
          if (!listeners.has(endpoint(address, candidate))) {
            port = candidate;
            break;
          }
        }
      }
      const key = endpoint(address, port);
      if (!port || listeners.has(key)) {
        nextTick(() => this.emit("error", failure("EADDRINUSE", "Address in use")));
        return this;
      }
      const binding = { port, address, family: "IPv" + net.isIP(address) };
      this.binding = binding;
      listeners.set(key, this);
      nextTick(() => {
        if (this.binding !== binding) return;
        this.emit("listening");
        callback?.call(this);
      });
      return this;
    }
    track(connection) {
      this.active.add(connection);
      connection.once("close", () => {
        this.active.delete(connection);
        this.finishClose();
      });
    }
    close(callback) {
      if (!this.listening) {
        if (callback) nextTick(() => callback(
          failure("ERR_SERVER_NOT_RUNNING", "Server is not running"),
        ));
        return this;
      }
      if (callback) this.once("close", callback);
      const { address, port } = this.binding;
      listeners.delete(endpoint(address, port));
      this.binding = null;
      this.closing = true;
      this.finishClose();
      return this;
    }
    finishClose() {
      if (!this.closing || this.active.size) return;
      nextTick(() => {
        this.closing = false;
        this.emit("close");
      });
    }
  }
  function find(address, port) {
    const server = listeners.get(endpoint(local(address), port));
    if (!server) throw failure("ECONNREFUSED", "No VM loopback listener on port " + port);
    return server;
  }
  class Socket extends Duplex {
    constructor(open) {
      super({
        allowHalfOpen: false,
        construct: open,
        read() {},
        write(chunk, _, done) {
          if (!this.peer || this.peer.destroyed) return done(failure("EPIPE", "Peer is closed"));
          this.peer.push(Buffer.from(chunk));
          done();
        },
        final(done) {
          if (this.peer && !this.peer.destroyed) this.peer.push(null);
          done();
        },
        destroy(error, done) {
          if (this.peer && !this.peer.destroyed) this.peer.push(null);
          done(error);
        },
      });
      this.connecting = !!open;
    }
    connect() { throw Error("Native network is offline. Use net.connect() for the VM loopback"); }
    setNoDelay() { return this; }
    setKeepAlive() { return this; }
  }
  function connect(tls, options, host, callback) {
    if (typeof options === "number") {
      if (typeof host === "function") [host, callback] = [undefined, host];
      options = { port: options, host };
    } else {
      callback = host;
    }
    if (!options || options.path || options.socket)
      throw Error("Native network is offline. Only VM loopback ports are supported");
    if (callback !== undefined && typeof callback !== "function")
      throw TypeError("Expected connection callback");
    const port = portNumber(options.port);
    const client = new Socket(function open(done) {
      resolve(options, (error, address) => {
        client.connecting = false;
        if (error || client.destroyed) return done(error);
        let server;
        try { server = find(address, port); }
        catch (reason) { return done(reason); }
        if (server.type !== "connection")
          return done(failure("EPROTONOSUPPORT", "Expected a TCP listener"));
        const peer = new Socket();
        client.peer = peer;
        peer.peer = client;
        client.remoteAddress = peer.localAddress = server.binding.address;
        client.remotePort = peer.localPort = port;
        peer.remoteAddress = client.localAddress = server.binding.address;
        server.track(peer);
        server.emit("connection", peer);
        // TCP acceptance precedes TLS. A plaintext listener can reject the
        // connection, but cannot complete a TLS handshake or receive secrets.
        if (tls) {
          const reset = peer.destroyed;
          peer.destroy();
          return done(failure(reset ? "ECONNRESET" : "EPROTONOSUPPORT",
            reset ? "Peer closed before TLS handshake" : "Native TLS is offline"));
        }
        client.emit("connect");
        done();
      });
    });
    if (callback) client.once(tls ? "secureConnect" : "connect", callback);
    return client;
  }
  // Pair the Node streams directly. HTTP and TCP listeners share ports,
  // but no HTTP bytes are parsed or sent to the host.
  function http(api) {
    class HTTPServer extends Server {
      constructor(listener) { super(listener, "request"); }
      closeAllConnections() {
        for (const request of this.active)
          request.destroy(failure("ECONNRESET", "Server closed the connection"));
      }
    }
    class IncomingMessage extends Readable {
      constructor() {
        super({ read() {} });
        this.complete = false;
      }
      finishBody() {
        this.complete = true;
        this.push(null);
      }
    }
    function headers(values) {
      const result = Object.create(null);
      for (const [name, value] of Object.entries(values ?? {})) {
        api.validateHeaderName(name);
        api.validateHeaderValue(name, value);
        result[name.toLowerCase()] = Array.isArray(value) ? value.map(String) : String(value);
      }
      return result;
    }
    // The names are already lowercase. Repeated values get one pair each.
    const rawHeaders = (fields) => Object.entries(fields).flatMap(
      ([name, value]) => [value].flat().flatMap((item) => [name, item]));
    class ServerResponse extends Writable {
      constructor(client) {
        super();
        this.client = client;
        this.statusCode = 200;
        this.headersSent = false;
        this.headers = Object.create(null);
        this.response = new IncomingMessage();
      }
      setHeader(name, value) {
        if (this.headersSent) throw failure("ERR_HTTP_HEADERS_SENT", "Headers already sent");
        Object.assign(this.headers, headers({ [name]: value }));
        return this;
      }
      getHeader(name) { return this.headers[name.toLowerCase()]; }
      writeHead(status, message, values) {
        if (this.headersSent) throw failure("ERR_HTTP_HEADERS_SENT", "Headers already sent");
        if (!Number.isInteger(status) || status < 100 || status > 999)
          throw RangeError("Invalid status code");
        if (typeof message !== "string") [values, message] = [message, undefined];
        Object.assign(this.headers, headers(values));
        this.statusCode = status;
        this.hasBody = this.client.method !== "HEAD" && status >= 200 &&
          status !== 204 && status !== 304;
        this.statusMessage = message ?? api.STATUS_CODES[status] ?? "unknown";
        this.headersSent = true;
        return this;
      }
      sendHeaders() {
        if (this.response.statusCode !== undefined) return;
        if (!this.headersSent) this.writeHead(this.statusCode, this.statusMessage);
        Object.assign(this.response, {
          statusCode: this.statusCode, statusMessage: this.statusMessage,
          headers: this.headers, rawHeaders: rawHeaders(this.headers), socket: this.client.socket,
        });
        nextTick(() => {
          if (!this.client.emit("response", this.response)) this.response.resume();
        });
      }
      _write(chunk, _, done) {
        this.sendHeaders();
        if (this.hasBody) this.response.push(Buffer.from(chunk));
        done();
      }
      _final(done) {
        this.sendHeaders();
        this.response.finishBody();
        nextTick(() => this.client.destroy());
        done();
      }
      _destroy(error, done) {
        if (!this.response.complete && !this.client.destroyed)
          this.client.destroy(error ?? failure("ECONNRESET", "Server closed the connection"));
        done(error);
      }
    }
    class ClientRequest extends Writable {
      constructor(options, callback) {
        if (options.socketPath || options.createConnection ||
            (options.protocol && options.protocol !== "http:"))
          throw Error("Native HTTP is offline outside the VM loopback");
        const method = (options.method ?? "GET").toUpperCase();
        api.validateHeaderName(method, "HTTP method");
        const fields = headers(options.headers);
        const port = portNumber(options.port ?? 80);
        if (callback !== undefined && typeof callback !== "function")
          throw TypeError("Expected HTTP response callback");
        super({ autoDestroy: false, signal: options.signal });
        this.method = method;
        this.path = options.path ?? "/";
        this.headers = fields;
        this.options = options;
        this.port = port;
        if (callback) this.once("response", callback);
      }
      _construct(done) {
        resolve(this.options, (error, address) => {
          // Requests outlive the end of their writable side until the response
          // has arrived. Explicitly close failed opens as well.
          const fail = (reason) => {
            this.destroy(reason);
            done();
          };
          if (this.destroyed) return done();
          if (error) return fail(error);
          let server;
          try { server = find(address, this.port); }
          catch (reason) { return fail(reason); }
          if (server.type !== "request")
            return fail(failure("EPROTONOSUPPORT", "Expected an HTTP listener"));
          this.server = server;
          server.track(this);
          this.socket = new EventEmitter();
          this.socket.connecting = false;
          this.socket.setKeepAlive = () => this.socket;
          this.socket.setTimeout = (ms, fn) => this.setTimeout(ms, fn);
          this.emit("socket", this.socket);
          done();
        });
      }
      setTimeout(ms, callback) {
        clearTimeout(this.timer);
        if (callback) this.once("timeout", callback);
        if (ms > 0) this.timer = setTimeout(() => this.emit("timeout"), ms);
        return this;
      }
      flushHeaders() {
        if (this.incoming || this.destroyed) return;
        if (!this.server) {
          this.once("socket", () => this.flushHeaders());
          return;
        }
        this.incoming = Object.assign(new IncomingMessage(), {
          method: this.method, url: this.path, headers: this.headers,
          rawHeaders: rawHeaders(this.headers), socket: this.socket,
        });
        this.reply = new ServerResponse(this);
        // Never run application listeners inside Writable._final. Its
        // error handling would turn a thrown assertion into a client error.
        nextTick(() => {
          if (!this.destroyed) this.server.emit("request", this.incoming, this.reply);
        });
      }
      _write(chunk, _, done) {
        this.flushHeaders();
        this.incoming.push(Buffer.from(chunk));
        done();
      }
      _final(done) {
        this.flushHeaders();
        this.incoming.finishBody();
        done();
      }
      _destroy(error, done) {
        clearTimeout(this.timer);
        if (this.incoming && !this.incoming.complete) {
          this.incoming.aborted = true;
          this.incoming.emit("aborted");
          this.incoming.destroy();
        }
        if (this.reply && !this.reply.response.complete) {
          this.reply.destroy();
          this.reply.response.destroy();
        }
        done(error);
      }
    }
    function request(input, options, callback) {
      if (typeof options === "function") [options, callback] = [undefined, options];
      if (typeof input === "string" || input instanceof URL) {
        const { protocol, hostname, port, pathname, search } = new URL(input);
        input = { protocol, hostname, port: port || 80, path: pathname + search };
      }
      return new ClientRequest({ ...input, ...options }, callback);
    }
    return {
      Server: HTTPServer, createServer: (fn) => new HTTPServer(fn),
      ClientRequest, IncomingMessage, ServerResponse, request,
      get(...args) { return request(...args).end(); },
    };
  }
  const dial = (...args) => connect(false, ...args);
  return {
    http,
    net: { ...net, Socket, Stream: Socket, Server, createServer: (fn) => new Server(fn), connect: dial, createConnection: dial },
    tlsConnect: (...args) => connect(true, ...args),
  };
}
