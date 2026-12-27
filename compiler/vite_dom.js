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

  // webidl-conversions reads SharedArrayBuffer.prototype while jsdom loads.
  // Some JSC builds support real shared Wasm memory without exposing the
  // constructor globally. Keep it local to the project's jsdom bundle.
  function sharedBuffers() {
    if (typeof globalThis.SharedArrayBuffer === "function")
      return globalThis.SharedArrayBuffer;
    try {
      const { buffer } = new WebAssembly.Memory({ initial: 0, maximum: 1, shared: true });
      if (Object.prototype.toString.call(buffer) === "[object SharedArrayBuffer]")
        return buffer.constructor;
    } catch {
      // Older JSC builds may reject shared Wasm memories altogether.
    }
    return undefined;
  }

  const module = { exports: {} };
  offline.resolve = host.resolve;
  load(module, module.exports, offline, sharedBuffers());
  const { JSDOM, VirtualConsole } = module.exports;
  const virtualConsole = new VirtualConsole();
  // jsdom reports event handler exceptions outside dispatchEvent(). Sending
  // them to console.error alone would turn a failed assertion into a pass.
  virtualConsole.on("jsdomError", (error) => {
    // Invalid or newer CSS is a parser diagnostic. jsdom drops that
    // stylesheet and continues. Keep the warning, never throw CSS text.
    if (error.type === "css parsing" || error.type === "css-parsing") {
      console.warn(error.message);
      return;
    }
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
  // jsdom omits object URLs. Share the VM registry with node:buffer.
  if (win.URL && !win.URL.createObjectURL) {
    win.URL.createObjectURL = globalThis.URL.createObjectURL;
    win.URL.revokeObjectURL = globalThis.URL.revokeObjectURL;
  }
  const replace = new Set([
    "URL", "URLSearchParams", "AbortController", "AbortSignal", "DOMException",
    "Blob", "File", "FormData", "Event", "EventTarget", "CustomEvent",
    "MessageEvent", "CloseEvent",
    "addEventListener", "removeEventListener", "dispatchEvent",
  ]);
  const aliases = new Set(["window", "self", "top", "parent"]);
  // EventTarget methods are inherited from Window's prototype.
  for (const key of new Set([...Object.getOwnPropertyNames(win), ...replace])) {
    if (
      !(key in win) || aliases.has(key) || key.startsWith("_") ||
      (key in globalThis && !replace.has(key))
    ) continue;
    // Accessors such as localStorage may throw for opaque document origins.
    // Read them only when requested. Window methods need their real receiver.
    const property = Object.getOwnPropertyDescriptor(win, key);
    if (typeof property?.value === "function" && /^[a-z]/.test(key)) {
      Object.defineProperty(globalThis, key, {
        configurable: true, writable: true, value: property.value.bind(win),
      });
      continue;
    }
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
