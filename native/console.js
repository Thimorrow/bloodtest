// An explicit node:console import shares the test's reporter. Instances
// instead write to the supplied in-memory streams, including Transforms.
function createConsole(reporter, util, now, replaceable) {
  const { types } = util;
  const inspect = (...args) => util.inspect(...args);

  function streamError(name) {
    throw Object.assign(
      TypeError("Console expects a writable stream instance for " + name),
      {
        code: "ERR_CONSOLE_WRITABLE_STREAM",
      },
    );
  }

  // Node's table columns count displayed cells, not UTF-16 units. Keep the
  // common ASCII path cheap and count a joined emoji as one grapheme.
  let segmenter;
  function width(text) {
    const plain = text.replace(/\x1b\[[\d;]*m/g, "");
    if (/^[\x20-\x7e]*$/.test(plain)) return plain.length;
    segmenter ??= new Intl.Segmenter("en", { granularity: "grapheme" });
    let count = 0;
    for (const { segment } of segmenter.segment(plain.normalize("NFC"))) {
      if (/^[\p{M}\p{Cc}\p{Cf}]+$/u.test(segment)) continue;
      const wide =
        /[\p{Emoji_Presentation}\u1100-\u115f\u2329-\u232a\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe10-\ufe19\ufe30-\ufe6f\uff01-\uff60\uffe0-\uffe6\u{20000}-\u{3fffd}]/u;
      count += wide.test(segment) || segment.includes("\ufe0f") ? 2 : 1;
    }
    return count;
  }

  function duration(ms) {
    if (ms < 1000) return Number(ms.toFixed(3)) + "ms";
    if (ms < 60000) return (ms / 1000).toFixed(3) + "s";
    const hours = Math.floor(ms / 3600000), minutes = Math.floor(ms / 60000) % 60;
    const pad = (value) => String(value).padStart(2, "0");
    const [seconds, fraction] = ((ms % 60000) / 1000).toFixed(3).split(".");
    return (hours ? hours + ":" + pad(minutes) : minutes) + ":" + pad(seconds) + "." + fraction +
      ` (${hours ? "h:m" : ""}m:ss.mmm)`;
  }

  function grid(header, rows) {
    const widths = header.map(width);
    for (const row of rows)
      for (let i = 0; i < widths.length; i++)
        widths[i] = Math.max(widths[i], width(row[i]));
    const bar = (left, mid, right) =>
      left + widths.map((n) => "─".repeat(n + 2)).join(mid) + right;
    const line = (row) =>
      "│ " +
      row.map((s, i) => s + " ".repeat(widths[i] - width(s))).join(" │ ") +
      " │";
    return [
      bar("┌", "┬", "┐"),
      line(header),
      bar("├", "┼", "┤"),
      ...rows.map(line),
      bar("└", "┴", "┘"),
    ].join("\n");
  }

  function table(data, properties, options) {
    if (properties !== undefined && !Array.isArray(properties))
      throw Object.assign(TypeError("Expected an array of table properties"), {
        code: "ERR_INVALID_ARG_TYPE",
      });
    if (data === null || typeof data !== "object") return util.formatWithOptions(options, data);
    function cell(value) {
      const depth = value !== null && typeof value === "object" && !Array.isArray(value) &&
        Object.keys(value).length > 2 ? -1 : 0;
      return inspect(value, { depth, maxArrayLength: 3, breakLength: Infinity, ...options });
    }
    if (types.isMap(data)) {
      return grid(
        ["(iteration index)", "Key", "Values"],
        Array.from(data, ([key, value], i) => [
          String(i),
          cell(key),
          cell(value),
        ]),
      );
    }
    if (types.isSet(data)) {
      return grid(
        ["(iteration index)", "Values"],
        Array.from(data, (v, i) => [String(i), cell(v)]),
      );
    }
    const records = Object.entries(data);
    const object = (v) =>
      v !== null && (typeof v === "object" || typeof v === "function");
    const keys = new Set(properties);
    let scalar = false;
    if (!properties) {
      for (const [, value] of records) {
        if (object(value)) for (const key of Object.keys(value)) keys.add(key);
        else scalar = true;
      }
    }
    const columns = [...keys];
    const headings = ["(index)", ...columns.map(String)];
    if (scalar) headings.push("Values");
    const rows = records.map(([index, value]) => {
      const row = [index];
      for (const key of columns)
        row.push(
          object(value) && Object.hasOwn(value, key) ? cell(value[key]) : "",
        );
      if (scalar) row.push(object(value) ? "" : cell(value));
      return row;
    });
    return grid(headings, rows);
  }

  class Console {
    #out;
    #err;
    #ignore;
    #options;
    #indent = "";
    #step;
    #counts = new Map();
    #timers = new Map();
    constructor(target, ...rest) {
      const opts =
        typeof target?.write === "function"
          ? { stdout: target, stderr: rest[0], ignoreErrors: rest[1] }
          : (target ?? {});
      const {
        stdout,
        stderr = stdout,
        groupIndentation = 2,
        inspectOptions = {},
        colorMode = "auto",
      } = opts;
      if (typeof stdout?.write !== "function") streamError("stdout");
      if (typeof stderr?.write !== "function") streamError("stderr");
      if (
        !Number.isInteger(groupIndentation) ||
        groupIndentation < 0 ||
        groupIndentation > 1000
      )
        throw Object.assign(RangeError("Invalid groupIndentation"), {
          code: "ERR_OUT_OF_RANGE",
        });
      if (opts.colorMode !== undefined && inspectOptions?.colors !== undefined)
        throw Object.assign(
          TypeError("Cannot combine colorMode and inspectOptions.colors"),
          { code: "ERR_INCOMPATIBLE_OPTION_PAIR" },
        );
      this.#out = stdout;
      this.#err = stderr;
      this.#ignore = opts.ignoreErrors !== false;
      this.#options = { colors: colorMode === true, ...inspectOptions };
      this.#step = " ".repeat(groupIndentation);
      for (const key of Object.getOwnPropertyNames(Console.prototype))
        if (key !== "constructor") this[key] = this[key].bind(this);
    }
    #format(args) {
      return args.length === 1 && typeof args[0] === "string" ? args[0]
        : util.formatWithOptions(this.#options, ...args);
    }
    #write(stream, body) {
      const indent = this.#indent;
      const line = indent
        ? indent + body.replaceAll("\n", "\n" + indent)
        : body;
      try {
        stream.write(line + "\n");
      } catch (error) {
        if (!this.#ignore) throw error;
      }
    }
    log(...args) {
      this.#write(this.#out, this.#format(args));
    }
    info(...args) {
      this.log(...args);
    }
    debug(...args) {
      this.log(...args);
    }
    error(...args) {
      this.#write(this.#err, this.#format(args));
    }
    warn(...args) {
      this.error(...args);
    }
    dir(value, options) {
      this.#write(
        this.#out,
        inspect(value, { customInspect: false, ...this.#options, ...options }),
      );
    }
    dirxml(...args) {
      this.log(...args);
    }
    assert(condition, ...args) {
      if (condition) return;
      if (typeof args[0] === "string") args[0] = "Assertion failed: " + args[0];
      else args.unshift("Assertion failed");
      this.warn(...args);
    }
    count(label = "default") {
      const key = String(label),
        n = (this.#counts.get(key) ?? 0) + 1;
      this.#counts.set(key, n);
      this.log(key + ": " + n);
    }
    countReset(label = "default") {
      this.#counts.delete(String(label));
    }
    time(label = "default") {
      label = `${label}`;
      if (this.#timers.has(label))
        process.emitWarning(`Label '${label}' already exists for console.time()`);
      else this.#timers.set(label, now(false));
    }
    #report(name, label, data) {
      label = `${label}`;
      const start = this.#timers.get(label);
      if (start === undefined)
        process.emitWarning(`No such label '${label}' for console.${name}()`);
      else this.log("%s: %s", label, duration(now(false) - start), ...data);
      return label;
    }
    timeEnd(label = "default") {
      this.#timers.delete(this.#report("timeEnd", label, []));
    }
    timeLog(label = "default", ...data) {
      this.#report("timeLog", label, data);
    }
    trace(...args) {
      const error = { name: "Trace", message: this.#format(args) };
      Error.captureStackTrace(error, this.trace);
      const { name, message, stack } = error;
      this.error(name + (message && ": " + message) + "\n" + String(stack).replace(/^Trace.*\n/, "")
        .replace(/^/gm, "    at "));
    }
    clear() {
      if (this.#out.isTTY && process.env.TERM !== "dumb") this.#out.write("\x1b[1;1H\x1b[0J");
    }
    // Only an attached inspector would show these. There never is one.
    profile() {}
    profileEnd() {}
    timeStamp() {}
    context() {
      return reporter;
    }
    group(...args) {
      if (args.length) this.log(...args);
      this.#indent += this.#step;
    }
    groupCollapsed(...args) {
      this.group(...args);
    }
    groupEnd() {
      if (this.#step) this.#indent = this.#indent.slice(0, -this.#step.length);
    }
    table(data, properties) {
      this.#write(this.#out, table(data, properties, this.#options));
    }
  }

  const output = new Console({
    stdout: { write: (text) => reporter.log(text.slice(0, -1)) },
    ignoreErrors: false,
  });
  for (const key of Object.keys(output))
    if (!(key in reporter) || replaceable(reporter[key])) reporter[key] = output[key];
  reporter.Console = Console;
  return reporter;
}
