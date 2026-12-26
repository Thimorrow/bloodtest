// Adapt the project's jsdom package to a fresh JavaScriptCore test context.
// Keep the host restrictions local to jsdom. Application imports still use
// the ordinary module loader, including its diagnostics for unsupported APIs.
function installDOM(host, load, options) {
  function unsupported(name) {
    return function unavailable() {
      throw Error("The native jsdom environment does not support " + name);
    };
  }
  function offline(name) {
    switch (name.replace(/^node:/, "")) {
      case "vm":
        return {
          isContext: () => false,
          createContext: unsupported("script contexts"),
          runInContext: unsupported("script contexts"),
        };
      case "http":
      case "https":
        return {
          STATUS_CODES: new Proxy({}, { get: unsupported("HTTP") }),
          Agent: unsupported("HTTP"),
          request: unsupported("HTTP"),
        };
      case "child_process":
        return { spawnSync: unsupported("subprocesses") };
      case "ws":
      case "form-data":
      case "bloodtest:http-request":
        return unsupported(name);
      case "http-proxy-agent":
        return { HttpProxyAgent: unsupported(name) };
      case "https-proxy-agent":
        return { HttpsProxyAgent: unsupported(name) };
      default:
        return host(name);
    }
  }

  const module = { exports: {} };
  load(module, module.exports, offline);
  const { JSDOM, VirtualConsole } = module.exports;
  const virtualConsole = new VirtualConsole();
  // jsdom reports event handler exceptions outside dispatchEvent(). Sending
  // them to console.error alone would turn a failed assertion into a pass.
  virtualConsole.on("jsdomError", (error) => {
    throw error.detail ?? error.cause ?? error;
  });
  const { html = "<!DOCTYPE html>", ...settings } = options;
  const dom = new JSDOM(html, {
    url: "http://localhost:3000/",
    pretendToBeVisual: true,
    ...settings,
    virtualConsole,
  });
  const win = dom.window;
  const replace = new Set([
    "URL", "URLSearchParams", "AbortController", "AbortSignal", "DOMException",
    "Blob", "File", "FormData", "Event", "EventTarget", "CustomEvent",
    "MessageEvent", "CloseEvent",
  ]);
  const aliases = new Set(["window", "self", "top", "parent"]);
  for (const key of Object.getOwnPropertyNames(win)) {
    if (
      aliases.has(key) || key.startsWith("_") ||
      (key in globalThis && !replace.has(key))
    ) continue;
    // Accessors such as localStorage may throw for opaque document origins.
    // Read them only when requested. Window methods need their real receiver.
    let bound;
    Object.defineProperty(globalThis, key, {
      configurable: true,
      get() {
        const value = win[key];
        if (typeof value !== "function" || !/^[a-z]/.test(key)) return value;
        return (bound ??= value.bind(win));
      },
      set(value) {
        Object.defineProperty(globalThis, key, { value, writable: true, configurable: true });
      },
    });
  }
  for (const key of aliases) globalThis[key] = globalThis;
  globalThis.jsdom = dom;
  Object.defineProperty(globalThis, "__bloodtest_jsdom__", { value: module.exports });
  Object.defineProperty(win.document, "defaultView", {
    configurable: true, enumerable: true, get: () => globalThis,
  });
}
