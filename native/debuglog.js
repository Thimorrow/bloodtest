// Read only the test environment captured at startup. Host NODE_DEBUG is
// private, and later writes to process.env do not enable existing loggers.
function createDebugLog(selector, log, getInspect) {
  const patterns = selector
    ? selector
        .toUpperCase()
        .split(",")
        .map((s) => s.split("*"))
    : [];
  const outputs = new Map();

  function matches(name, parts) {
    if (parts.length === 1) return name === parts[0];
    const end = parts[parts.length - 1];
    if (!name.startsWith(parts[0]) || !name.endsWith(end)) return false;
    let pos = parts[0].length;
    for (let i = 1; i < parts.length - 1; i++) {
      const match = name.indexOf(parts[i], pos);
      if (match < 0) return false;
      pos = match + parts[i].length;
    }
    return pos + end.length <= name.length;
  }

  function message(args) {
    const display = (value) =>
      typeof value === "string" ? value : getInspect()(value);
    if (typeof args[0] !== "string" || args.length < 2)
      return args.map(display).join(" ");
    let next = 1;
    const body = args[0].replace(/%[sdifjoOc%]/g, (token) => {
      if (next === args.length) return token;
      if (token === "%%") return "%";
      const value = args[next++];
      switch (token) {
        case "%c":
          return "";
        case "%s":
          return display(value);
        case "%o":
        case "%O":
          return getInspect()(value);
        case "%j":
          try {
            return JSON.stringify(value);
          } catch (error) {
            if (
              error instanceof TypeError &&
              /circular|cyclic/i.test(error.message)
            )
              return "[Circular]";
            throw error;
          }
        default:
          if (typeof value === "symbol") return "NaN";
          if (typeof value === "bigint" && token !== "%f") return value + "n";
          const number =
            token === "%i"
              ? parseInt(value)
              : token === "%f"
                ? parseFloat(value)
                : Number(value);
          return Object.is(number, -0) ? "-0" : String(number);
      }
    });
    return [body, ...args.slice(next).map(display)].join(" ");
  }

  function status(fn, get) {
    return Object.defineProperty(fn, "enabled", {
      configurable: true,
      enumerable: true,
      get,
    });
  }

  function debuglog(section, callback) {
    let output,
      initialized = false;
    function resolve() {
      if (output) return output;
      const name = String.prototype.toUpperCase.call(section);
      output = outputs.get(name);
      if (!output) {
        const enabled = patterns.some((parts) => matches(name, parts));
        // Native logs carry the test path. There is no separate Node PID.
        const sink = enabled
          ? (...args) => log(name + ": " + message(args))
          : function noop() {};
        output = status(sink, () => enabled);
        outputs.set(name, output);
      }
      return output;
    }
    function logger(...args) {
      const write = resolve();
      if (!initialized) {
        initialized = true;
        if (typeof callback === "function") callback(write);
      }
      return write(...args);
    }
    return status(logger, () => {
      const enabled = resolve().enabled;
      if (!enabled) initialized = true;
      return enabled;
    });
  }

  return { debuglog, format: (...args) => message(args) };
}
