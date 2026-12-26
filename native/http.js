// Request metadata and validation are useful in code that constructs URLs,
// signs requests, or supplies its own transport. There are no host sockets.
function createHTTP(EventEmitter, http, http2) {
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
  class Agent extends EventEmitter {
    static defaultMaxSockets = Infinity;
    constructor(options = {}) {
      super();
      this.options = Object.assign(Object.create(null), options, { path: null });
      this.options.noDelay ??= true;
      this.defaultPort = options.defaultPort || 80;
      this.protocol = options.protocol || "http:";
      this.keepAlive = options.keepAlive || false;
      this.keepAliveMsecs = options.keepAliveMsecs || 1000;
      this.maxSockets = options.maxSockets || Agent.defaultMaxSockets;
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
  class HTTPSAgent extends Agent {
    constructor(options = {}) {
      super({ ...options, defaultPort: 443, protocol: "https:" });
      this.maxCachedSessions = options.maxCachedSessions ?? 100;
    }
    getName() { throw Error("Native HTTPS session keys are unsupported"); }
  }
  const defaults = { keepAlive: true, scheduling: "lifo", timeout: 5000 };
  const shared = { request: offline, get: offline, createServer: offline, Server: offline };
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
