// Request metadata and validation are useful in code that constructs URLs,
// signs requests, or supplies its own transport. There are no host sockets.
// A configured Vitest run passes the module that talks to its own listeners.
function createHTTP(EventEmitter, http, http2, network) {
  function offline() {
    throw Error("Native HTTP is offline. Network operations are unsupported");
  }
  function fail(code, message) {
    throw Object.assign(TypeError(message), { code });
  }
  const token = /^[!#$%&'*+.^_\x60|~0-9A-Za-z-]+$/;
  function validateHeaderName(name, label = "Header name") {
    if (typeof name !== "string" || !token.test(name))
      fail("ERR_INVALID_HTTP_TOKEN", label + ' must be a valid HTTP token ["' + name + '"]');
  }
  function validateHeaderValue(name, value) {
    if (value === undefined)
      fail("ERR_HTTP_INVALID_HEADER_VALUE", 'Invalid value "undefined" for header "' + name + '"');
    if (/[^\t\x20-\x7e\x80-\xff]/.test(value))
      fail("ERR_INVALID_CHAR", 'Invalid character in header content ["' + name + '"]');
  }
  class OfflineAgent extends EventEmitter {
    static defaultMaxSockets = Infinity;
    constructor(options = {}) {
      super();
      this.options = Object.assign(Object.create(null), options, { path: null });
      this.options.noDelay ??= true;
      this.defaultPort = options.defaultPort || 80;
      this.protocol = options.protocol || "http:";
      this.keepAlive = options.keepAlive || false;
      this.keepAliveMsecs = options.keepAliveMsecs || 1000;
      this.maxSockets = options.maxSockets || OfflineAgent.defaultMaxSockets;
      this.maxFreeSockets = options.maxFreeSockets || 256;
      this.maxTotalSockets = options.maxTotalSockets ?? Infinity;
      this.scheduling = options.scheduling || "lifo";
      if (!["fifo", "lifo"].includes(this.scheduling))
        fail("ERR_INVALID_ARG_VALUE", "Invalid scheduling");
      this.totalSocketCount = 0;
      this.requests = Object.create(null);
      this.sockets = Object.create(null);
      this.freeSockets = Object.create(null);
    }
    getName(options = {}) {
      let key = (options.host || "localhost") + ":" + (options.port || "") +
        ":" + (options.localAddress || "");
      if (options.family === 4 || options.family === 6) key += ":" + options.family;
      if (options.socketPath) key += ":" + options.socketPath;
      return key;
    }
    createConnection() { offline(); }
    addRequest() { offline(); }
    destroy() {
      for (const pool of [this.sockets, this.freeSockets])
        for (const list of Object.values(pool))
          for (const socket of list) socket.destroy();
    }
  }
  const Agent = network?.http.Agent ?? OfflineAgent;
  class HTTPSAgent extends Agent {
    constructor(options = {}) {
      super({ ...options, defaultPort: 443, protocol: "https:" });
      this.maxCachedSessions = options.maxCachedSessions ?? 100;
    }
    getName(options) {
      if (!network) throw Error("Native HTTPS session keys are unsupported");
      return super.getName(options);
    }
    createConnection(...args) { return network ? network.tls.connect(...args) : offline(); }
  }
  const defaults = { keepAlive: true, scheduling: "lifo", timeout: 5000 };
  const shared = { request: offline, get: offline, createServer: offline, Server: offline };
  if (network) {
    // There is no TLS. A local address still reports what is missing there, and
    // a library that intercepts connections can answer for any other.
    const secure = { Agent: HTTPSAgent, globalAgent: new HTTPSAgent(defaults), createServer: offline, Server: offline };
    secure.request = (input, options, callback) => {
      if (typeof input === "string") input = new URL(input);
      const { hostname, host } = { hostname: input.hostname, host: input.host, ...options };
      const chosen = typeof options === "object" && options ? options : typeof input === "object" ? input : {};
      const custom = chosen.createConnection ??
        (chosen.agent && chosen.agent.createConnection !== HTTPSAgent.prototype.createConnection);
      if (!custom && !network.isIntercepted() && !network.isLocalHost(String(hostname ?? host ?? "localhost"))) offline();
      if (typeof options === "function") [options, callback] = [{}, options];
      return new network.ClientRequest(input, { ...options, _defaultAgent: secure.globalAgent }, callback);
    };
    secure.get = (...args) => {
      const request = secure.request(...args);
      request.end();
      return request;
    };
    return {
      http: network.http, https: secure,
      http2: { constants: http2, connect: offline, createServer: offline, createSecureServer: offline },
    };
  }
  return {
    http: {
      ...shared, ...http, Agent, globalAgent: new Agent(defaults),
      validateHeaderName, validateHeaderValue,
      ClientRequest: offline, IncomingMessage: offline, ServerResponse: offline,
    },
    https: { ...shared, Agent: HTTPSAgent, globalAgent: new HTTPSAgent(defaults) },
    http2: {
      constants: http2, connect: offline, createServer: offline, createSecureServer: offline,
    },
  };
}
