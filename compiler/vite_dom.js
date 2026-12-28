// Adapt the project's jsdom or happy-dom package to a fresh JavaScriptCore test
// context. Keep the host restrictions local to the package. Application imports
// still use the ordinary module loader, including its diagnostics for
// unsupported APIs.
function installDOM(host, load, options, environment) {
  "use strict";
  const happy = environment === "happy-dom";
  function unsupported(name) {
    return function unavailable() {
      throw Error("The native " + environment + " environment does not support " + name);
    };
  }
  // happy-dom prepares the realm of an iframe with a vm.Script.
  function scripts() {
    const vm = host("vm");
    return {
      ...vm,
      Script: class Script {
        #code;
        constructor(code) { this.#code = code; }
        runInContext(context) {
          // A window refers to itself as globalThis. In Node a script still
          // sees its real global there, with the intrinsics of the realm.
          const { globalThis: self } = context;
          if (self === context) delete context.globalThis;
          try {
            return vm.runInContext(this.#code, context);
          } finally {
            if (self === context) context.globalThis = self;
          }
        }
      },
    };
  }
  function offline(name) {
    switch (name.replace(/^node:/, "")) {
      case "vm":
        return happy ? scripts() : host("vm");
      case "http":
      case "https":
        // happy-dom has its own fetch. It can reach a server in the same test.
        if (happy) return host(name);
        return {
          STATUS_CODES: new Proxy({}, { get: unsupported("HTTP") }),
          Agent: unsupported("HTTP"),
          request: unsupported("HTTP"),
        };
      case "child_process":
        return {
          spawnSync: unsupported("subprocesses"),
          execFileSync: unsupported("synchronous requests"),
        };
      case "os": {
        // jsdom counts the entries for navigator.hardwareConcurrency.
        const os = host("os");
        return { ...os, cpus: () => Array(os.availableParallelism()).fill({}) };
      }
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
  function createJSDOM() {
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
      if (error.type === "not implemented" || error.type === "not-implemented") {
        console.error(error);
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
    globalThis.jsdom = dom;
    const win = dom.window;
    // Without runScripts, jsdom aliases iframe.contentWindow JS intrinsics to the
    // outer global. Contextify each iframe window into its own JSC realm lazily
    // on access so cross-realm constructors belong to the iframe while iframe
    // Function still resolves the child window's document and globals. Leave
    // jsdom's existing eval intact because contextified JSC realms seal their
    // global and would reject top-level var/function declarations.
    const iframeProto = win.HTMLIFrameElement?.prototype;
    const iframeDesc = iframeProto && Object.getOwnPropertyDescriptor(iframeProto, "contentWindow");
    if (iframeDesc?.get) {
      const iframeRealms = new WeakSet();
      const vmMod = host("vm");
      const intrinsics = [
        "Array", "ArrayBuffer", "BigInt", "BigInt64Array", "BigUint64Array",
        "Boolean", "DataView", "Date", "Error", "EvalError", "Float32Array",
        "Float64Array", "Function", "Int8Array", "Int16Array", "Int32Array",
        "Map", "Number", "Object", "Promise", "RangeError", "ReferenceError",
        "RegExp", "Set", "String", "SyntaxError", "TypeError", "URIError",
        "Uint8Array", "Uint8ClampedArray", "Uint16Array", "Uint32Array",
        "WeakMap", "WeakSet",
      ];
      const readIntrinsics = "({" + intrinsics.map((k) => k + ":" + k).join(",") + "})";
      Object.defineProperty(iframeProto, "contentWindow", {
        configurable: true,
        enumerable: iframeDesc.enumerable,
        get() {
          const child = iframeDesc.get.call(this);
          if (child && !iframeRealms.has(child)) {
            iframeRealms.add(child);
            const saved = [];
            for (const key of intrinsics) {
              const desc = Object.getOwnPropertyDescriptor(child, key);
              if (desc?.configurable) {
                saved.push([key, desc]);
                delete child[key];
              }
            }
            let own;
            try {
              vmMod.createContext(child, Symbol.for("bloodtest.vm.frame"));
              own = vmMod.runInContext(readIntrinsics, child);
            } finally {
              for (const [key, desc] of saved) {
                Object.defineProperty(
                  child,
                  key,
                  own && key in own ? { ...desc, value: own[key] } : desc,
                );
              }
            }
            if (own) {
              for (const key of intrinsics) {
                if (!(key in child) && key in own) {
                  Object.defineProperty(child, key, {
                    value: own[key],
                    writable: true,
                    configurable: true,
                  });
                }
              }
            }
          }
          return child;
        },
      });
    }
    // jsdom omits object URLs. Share the VM registry with node:buffer.
    if (win.URL && !win.URL.createObjectURL) {
      win.URL.createObjectURL = globalThis.URL.createObjectURL;
      win.URL.revokeObjectURL = globalThis.URL.revokeObjectURL;
    }
    return win;
  }
  function createHappyDOM() {
    const { Window, GlobalWindow } = module.exports;
    const win = new (GlobalWindow || Window)({
      ...options,
      console: globalThis.console,
      url: options.url || "http://localhost:3000",
      // Errors in listeners and timers belong to the test that caused them.
      settings: { ...options.settings, disableErrorCapturing: true },
    });
    return win;
  }

  const win = happy ? createHappyDOM() : createJSDOM();
  const document = win.document;
  // Vitest replaces these names even if the host has them, and defines them
  // even if the window does not. Typed arrays are missing here because both
  // packages use those of the host, and so does the test runtime.
  const windowKeys = `
    DOMException EventTarget NamedNodeMap Node Attr Element DocumentFragment
    DOMImplementation Document XMLDocument CharacterData Text CDATASection
    ProcessingInstruction Comment DocumentType NodeList RadioNodeList
    HTMLCollection HTMLOptionsCollection DOMStringMap DOMTokenList
    StyleSheetList HTMLElement HTMLHeadElement HTMLTitleElement
    HTMLBaseElement HTMLLinkElement HTMLMetaElement HTMLStyleElement
    HTMLBodyElement HTMLHeadingElement HTMLParagraphElement HTMLHRElement
    HTMLPreElement HTMLUListElement HTMLOListElement HTMLLIElement
    HTMLMenuElement HTMLDListElement HTMLDivElement HTMLAnchorElement
    HTMLAreaElement HTMLBRElement HTMLButtonElement HTMLCanvasElement
    HTMLDataElement HTMLDataListElement HTMLDetailsElement HTMLDialogElement
    HTMLDirectoryElement HTMLFieldSetElement HTMLFontElement HTMLFormElement
    HTMLHtmlElement HTMLImageElement HTMLInputElement HTMLLabelElement
    HTMLLegendElement HTMLMapElement HTMLMarqueeElement HTMLMediaElement
    HTMLMeterElement HTMLModElement HTMLOptGroupElement HTMLOptionElement
    HTMLOutputElement HTMLPictureElement HTMLProgressElement
    HTMLQuoteElement HTMLScriptElement HTMLSelectElement HTMLSlotElement
    HTMLSourceElement HTMLSpanElement HTMLTableCaptionElement
    HTMLTableCellElement HTMLTableColElement HTMLTableElement
    HTMLTimeElement HTMLTableRowElement HTMLTableSectionElement
    HTMLTemplateElement HTMLTextAreaElement HTMLUnknownElement
    HTMLFrameElement HTMLFrameSetElement HTMLIFrameElement HTMLEmbedElement
    HTMLObjectElement HTMLParamElement HTMLVideoElement HTMLAudioElement
    HTMLTrackElement HTMLFormControlsCollection SVGElement
    SVGGraphicsElement SVGSVGElement SVGTitleElement SVGAnimatedString
    SVGNumber SVGStringList Event CloseEvent CustomEvent MessageEvent
    ErrorEvent HashChangeEvent PopStateEvent StorageEvent ProgressEvent
    PageTransitionEvent SubmitEvent UIEvent FocusEvent InputEvent MouseEvent
    KeyboardEvent TouchEvent CompositionEvent WheelEvent BarProp External
    Location History Screen Crypto Performance Navigator PluginArray
    MimeTypeArray Plugin MimeType FileReader FormData Blob File FileList
    ValidityState DOMParser XMLSerializer XMLHttpRequestEventTarget
    XMLHttpRequestUpload XMLHttpRequest WebSocket NodeFilter NodeIterator
    TreeWalker AbstractRange Range StaticRange Selection Storage
    CustomElementRegistry ShadowRoot MutationObserver MutationRecord
    DOMRectReadOnly DOMRect Image Audio Option CSS addEventListener alert
    blur cancelAnimationFrame close confirm createPopup dispatchEvent
    document focus frames getComputedStyle history innerHeight innerWidth
    length localStorage location matchMedia moveBy moveTo name navigator
    open outerHeight outerWidth pageXOffset pageYOffset postMessage print
    prompt removeEventListener requestAnimationFrame resizeBy resizeTo
    screen screenLeft screenTop screenX screenY scroll scrollBy scrollLeft
    scrollTo scrollTop scrollX scrollY sessionStorage stop Window
  `.trim().split(/\s+/);
  const replace = new Set([
    ...windowKeys,
    "URL", "URLSearchParams", "AbortController", "AbortSignal",
    ...(happy ? ["Request", "Response", "Headers", "MessagePort", "fetch"] : []),
  ]);
  // Classes of the DOM package, as opposed to those it shares with the host.
  const classes = new Set();
  const aliases = new Set(["window", "self", "top", "parent"]);
  // EventTarget methods are inherited from Window's prototype.
  for (const key of new Set([...Object.getOwnPropertyNames(win), ...replace])) {
    if (aliases.has(key) || key.startsWith("_")) continue;
    // Accessors such as localStorage may throw for opaque document origins.
    // Read them only when requested. Window methods need their real receiver.
    const own = Object.getOwnPropertyDescriptor(win, key)?.value;
    if (key in globalThis) {
      if (!replace.has(key) || (own !== undefined && own === globalThis[key])) continue;
    }
    if (typeof own === "function" && /^[A-Z]/.test(key)) classes.add(own);
    let bound, override, overridden = false;
    Object.defineProperty(globalThis, key, {
      configurable: true,
      get() {
        if (overridden) return override;
        const value = win[key];
        if (typeof value !== "function" || !/^[a-z]/.test(key)) return value;
        return (bound ??= value.bind(win));
      },
      // The window can depend on the new value. In happy-dom, innerWidth
      // decides the result of matchMedia.
      set(value) {
        overridden = true;
        override = value;
        win[key] = value;
      },
    });
  }
  for (const key of aliases) globalThis[key] = globalThis;
  Object.defineProperty(globalThis, "__bloodtest_dom__", {
    value: {
      exports: module.exports,
      owns(value) {
        for (let o = value; o; o = Object.getPrototypeOf(o))
          if (classes.has(Object.getOwnPropertyDescriptor(o, "constructor")?.value)) return true;
        return false;
      },
      // Vitest aborts timers, requests and other tasks of happy-dom after the
      // last hook of a file.
      close: happy
        ? async () => {
            await win.happyDOM.abort();
            win.close();
          }
        : undefined,
    },
  });
  Object.defineProperty(document, "defaultView", {
    configurable: true, enumerable: true, get: () => globalThis,
  });
  // Vitest loads the first module after the document. A test must not see its
  // load event or an unfinished readyState.
  if (document.readyState === "loading" || document.readyState === "interactive")
    return new Promise((resolve) => win.addEventListener("load", () => resolve(), { once: true }));
}
