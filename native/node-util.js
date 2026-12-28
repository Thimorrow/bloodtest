// The rest of node:util. createUtil covers what the console and the runtime
// need at startup. This file loads when a project imports node:util itself.
function completeUtil(util, internals, host) {
  const { codes, validateString, validateBoolean, validateFunction, validateNumber,
    validateObject, validateOneOf, validateInteger } = internals;
  const { inspect } = util;
  const { systemErrors, signals, isNodeStream } = host;

  const seq = (code) => `\x1b[${code}m`;
  // Reopen an outer style after an inner one of the same kind closes it.
  function restyle(text, close, open, keepClose) {
    let result = "", last = 0;
    for (let at = text.indexOf(close); at !== -1; at = text.indexOf(close, last)) {
      const after = at + close.length;
      if (after >= text.length) break;
      result += text.slice(last, at) + (keepClose ? close + open : open);
      last = after;
    }
    return result + text.slice(last);
  }
  function styleText(format, text, options) {
    const validate = options?.validateStream ?? true;
    validateString(text, "text");
    if (options !== undefined) validateObject(options, "options");
    validateBoolean(validate, "options.validateStream");
    let plain = false;
    if (validate) {
      const stream = options?.stream ?? process.stdout;
      if (!isNodeStream(stream))
        throw new codes.ERR_INVALID_ARG_TYPE("stream", ["ReadableStream", "WritableStream", "Stream"], stream);
      const force = process.env.FORCE_COLOR;
      if (force !== undefined) plain = !["", "1", "true", "2", "3"].includes(force);
      else plain = !(stream.isTTY &&
        (typeof stream.getColorDepth === "function" ? stream.getColorDepth() > 2 : true));
    }
    let open = "", close = "", body = text;
    for (const key of Array.isArray(format) ? format : [format]) {
      if (key === "none") continue;
      let start, end, keep = false;
      if (typeof key === "string" && key[0] === "#") {
        if (!/^#(?:[\da-f]{3}|[\da-f]{6})$/i.test(key))
          throw new codes.ERR_INVALID_ARG_VALUE("format", key, "must be a valid hex color (#RGB or #RRGGBB)");
        const hex = key.length === 4 ? key.slice(1).replace(/./g, "$&$&") : key.slice(1);
        start = seq("38;2;" + hex.match(/../g).map((pair) => parseInt(pair, 16)).join(";"));
        end = seq(39);
      } else {
        const pair = inspect.colors[key];
        if (!pair) validateOneOf(key, "format", Object.getOwnPropertyNames(inspect.colors));
        start = seq(pair[0]);
        end = seq(pair[1]);
        keep = pair[0] === 1 || pair[0] === 2;
      }
      open += start;
      close = end + close;
      body = restyle(body, end, start, keep);
    }
    return plain ? text : open + body + close;
  }

  function callbackify(original) {
    validateFunction(original, "original");
    function callbackified(...args) {
      const last = args.pop();
      validateFunction(last, "last argument");
      const callback = last.bind(this);
      Reflect.apply(original, this, args).then(
        (value) => process.nextTick(callback, null, value),
        (reason) => process.nextTick(() => {
          // A callback reads null and undefined as success, so wrap them.
          if (!reason) reason = Object.assign(new codes.ERR_FALSY_VALUE_REJECTION(), { reason });
          return callback(reason);
        }),
      );
    }
    const descriptors = Object.getOwnPropertyDescriptors(original);
    if (typeof descriptors.length?.value === "number") descriptors.length.value++;
    if (typeof descriptors.name?.value === "string") descriptors.name.value += "Callbackified";
    return Object.defineProperties(callbackified, descriptors);
  }

  function errorNumber(value) {
    validateNumber(value, "err");
    if (value >= 0 || !Number.isSafeInteger(value))
      throw new codes.ERR_OUT_OF_RANGE("err", "a negative integer", value);
    return systemErrors.find(([number]) => number === value);
  }

  function getCallSites(count = 10, options) {
    if (options === undefined && typeof count === "object") {
      options = count;
      count = 10;
    }
    if (options !== undefined) {
      validateObject(options, "options");
      if (options.sourceMap !== undefined) validateBoolean(options.sourceMap, "options.sourceMap");
    }
    validateInteger(count, "frameCount", 1, 200);
    const limit = Error.stackTraceLimit;
    Error.stackTraceLimit = count + 1;
    const stack = Error().stack;
    Error.stackTraceLimit = limit;
    return stack.split("\n").slice(1, count + 1).map((frame) => {
      const [, functionName = "", scriptName = "", line = 0, column = 0] =
        /^(?:([^@]*)@)?(.*?)(?::(\d+):(\d+))?$/.exec(frame);
      return {
        functionName, scriptId: "0", scriptName,
        lineNumber: +line, columnNumber: +column, column: +column,
      };
    });
  }

  function parseEnv(content) {
    validateString(content, "content");
    const result = {};
    const trim = (text) => text.replace(/^[ \t\n]+|[ \t\n]+$/g, "");
    let rest = trim(content.replaceAll("\r", ""));
    const skipLine = (from = 0) => {
      const end = rest.indexOf("\n", from);
      rest = end === -1 ? "" : rest.slice(end + 1);
    };
    while (rest) {
      if (rest[0] === "\n" || rest[0] === "#") {
        skipLine();
        continue;
      }
      const equal = rest.indexOf("="), newline = rest.indexOf("\n");
      if (equal === -1 || (newline !== -1 && equal > newline)) {
        if (newline === -1) break;
        rest = trim(rest.slice(newline + 1));
        continue;
      }
      let key = trim(rest.slice(0, equal));
      rest = rest.slice(equal + 1);
      if (key.startsWith("export ")) key = trim(key.slice(7));
      if (!rest || rest[0] === "\n") {
        result[key] = "";
        rest = rest.slice(1);
        continue;
      }
      if (!key) {
        skipLine();
        continue;
      }
      rest = trim(rest);
      const quote = rest[0];
      if (quote === '"' || quote === "'" || quote === "`") {
        const end = rest.indexOf(quote, 1);
        if (end !== -1) {
          const value = rest.slice(1, end);
          result[key] = quote === '"' ? value.replaceAll("\\n", "\n") : value;
          skipLine(end + 1);
          continue;
        }
      }
      const end = rest.indexOf("\n");
      const line = end === -1 ? rest : rest.slice(0, end);
      result[key] = trim(quote && "\"'`".includes(quote) ? line : line.split("#", 1)[0]);
      rest = end === -1 ? "" : rest.slice(end + 1);
    }
    return result;
  }

  // Myers' algorithm in the variant Node uses, so ties resolve identically.
  function diff(actual, expected) {
    if (actual === expected) return [];
    for (const [value, name] of [[actual, "actual"], [expected, "expected"]])
      if (Array.isArray(value)) internals.validateStringArray(value, name);
      else validateString(value, name);
    const n = actual.length, m = expected.length, max = n + m;
    const v = new Int32Array(2 * max + 1);
    const trace = [];
    const fromAbove = (k, d, row) => k === -d || (k !== d && row[k + max - 1] < row[k + max + 1]);
    search: for (let d = 0; d <= max; d++) {
      trace.push(v.slice());
      for (let k = -d; k <= d; k += 2) {
        let x = fromAbove(k, d, v) ? v[k + max + 1] : v[k + max - 1] + 1;
        let y = x - k;
        while (x < n && y < m && actual[x] === expected[y]) {
          x++;
          y++;
        }
        v[k + max] = x;
        if (x >= n && y >= m) break search;
      }
    }
    const result = [];
    let x = n, y = m;
    for (let d = trace.length - 1; d >= 0; d--) {
      const row = trace[d], k = x - y;
      const before = fromAbove(k, d, row) ? k + 1 : k - 1;
      const px = row[before + max], py = px - before;
      while (x > px && y > py) {
        result.push([0, actual[--x]]);
        y--;
      }
      if (d > 0) result.push(x > px ? [1, actual[--x]] : [-1, expected[--y]]);
    }
    return result.reverse();
  }

  // Load the larger ports only when somebody reads the property.
  function lazy(names, load) {
    for (const name of names)
      Object.defineProperty(util, name, {
        configurable: true, enumerable: true,
        get() {
          const value = load(name);
          Object.defineProperty(util, name, { value, writable: true, enumerable: true, configurable: true });
          return value;
        },
        set(value) {
          Object.defineProperty(util, name, { value, writable: true, enumerable: true, configurable: true });
        },
      });
  }
  let mime;
  lazy(["parseArgs"], () => host.parseArgs(internals));
  lazy(["MIMEType", "MIMEParams"], (name) => (mime ??= host.mime(internals))[name]);

  return Object.assign(util, {
    callbackify, styleText, getCallSites, parseEnv, diff,
    stripVTControlCharacters: internals.stripVTControlCharacters,
    getSystemErrorMap: () => new Map(systemErrors.map(([number, name, message]) => [number, [name, message]])),
    getSystemErrorName: (value) => errorNumber(value)?.[1] ?? "Unknown system error " + value,
    getSystemErrorMessage: (value) => errorNumber(value)?.[2] ?? "Unknown system error " + value,
    isArray: util.deprecate(Array.isArray,
      "The `util.isArray` API is deprecated. Please use `Array.isArray()` instead.", "DEP0044"),
    _extend: util.deprecate(function _extend(target, source) {
      return source === null || typeof source !== "object" ? target : Object.assign(target, source);
    }, "The `util._extend` API is deprecated. Please use Object.assign() instead.", "DEP0060"),
    toUSVString: (value) => `${value}`.toWellFormed(),
    transferableAbortController: () => new AbortController(),
    transferableAbortSignal(signal) {
      if (!(signal instanceof AbortSignal))
        throw new codes.ERR_INVALID_ARG_TYPE("signal", "AbortSignal", signal);
      return signal;
    },
    async aborted(signal, resource) {
      if (!(signal instanceof AbortSignal))
        throw Object.assign(TypeError("signal is not of type AbortSignal."), { code: "ERR_INVALID_ARG_TYPE" });
      validateObject(resource, "resource", { array: true, fn: true });
      if (signal.aborted) return;
      return new Promise((resolve) => signal.addEventListener("abort", resolve, { once: true }));
    },
    convertProcessSignalToExitCode(signal) {
      validateOneOf(signal, "signalCode", Object.keys(signals));
      return 128 + signals[signal];
    },
  });
}
