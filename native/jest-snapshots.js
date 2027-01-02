// Compare Jest and Vitest v1 snapshots in memory. A .snap file is data: only
// accept the literal assignments they write, never evaluate JS from disk.
// With --update, host.snapshotUse receives every checked snapshot instead.
// Blood writes them after the file, see engine/snapshot_update.blood.
function createJestSnapshots(
  { equal, Asymmetric, getFS, getPath, snapshotFormat, snapshotUse, checkInline, RealError },
  samples,
  mismatch,
  serializers = [],
  vitest = false,
) {
  const SnapshotError = RealError ?? Error;
  const label = vitest ? "Vitest" : "Jest";
  const format = snapshotFormat ?? {};
  const color = { open: "", close: "" };
  // Serializers receive the complete pretty-format configuration. The adapter
  // owns the plugin list, newest first, so it outlives a single file.
  const defaults = {
    callToJSON: true,
    colors: { comment: color, content: color, prop: color, tag: color, value: color },
    compareKeys: undefined,
    escapeRegex: format.escapeRegex !== false,
    escapeString: Boolean(format.escapeString),
    indent: " ".repeat(format.indent ?? 2),
    maxDepth: Infinity,
    maxWidth: Infinity,
    min: false,
    plugins: serializers,
    printBasicPrototype: Boolean(format.printBasicPrototype),
    printFunctionName: false,
    spacingInner: "\n",
    spacingOuter: "\n",
  };
  // print() cannot honor changes to these. Never ignore one silently.
  const fixed = [
    "callToJSON", "compareKeys", "maxDepth", "maxWidth", "min",
    "printFunctionName", "spacingInner", "spacingOuter",
  ];
  const counters = new Map();
  let used = [];
  let snapshots;
  function read() {
    if (snapshots) return snapshots;
    const entries = new Map();
    const path = getPath();
    const slash = path.lastIndexOf("/");
    const file =
      path.slice(0, slash + 1) +
      "__snapshots__/" +
      path.slice(slash + 1) +
      ".snap";
    const fs = getFS();
    if (!fs.statSync(file, { throwIfNoEntry: false }))
      return (snapshots = entries);
    const data = fs.readFileSync(file, "utf8").replace(/\r\n?/g, "\n");
    if (
      !/^\/\/ (?:Jest Snapshot v1, https:\/\/(?:jestjs\.io\/docs\/snapshot-testing|goo\.gl\/fbAQLP)|Vitest Snapshot v1, https:\/\/vitest\.dev\/guide\/snapshot\.html)(?:\n|$)/.test(
        data,
      )
    )
      throw Error("Invalid " + label + " snapshot header in " + file);
    let at = data.indexOf("\n");
    if (at < 0) at = data.length;
    const tick = String.fromCharCode(96);
    function invalid() {
      throw Error("Invalid " + label + " snapshot data at offset " + at + " in " + file);
    }
    function space() {
      while (at < data.length && /\s/.test(data[at])) at++;
    }
    function token(text) {
      space();
      if (!data.startsWith(text, at)) invalid();
      at += text.length;
    }
    function literal() {
      token(tick);
      let value = "";
      while (at < data.length) {
        const c = data[at++];
        if (c === tick) return value;
        if (c === "$" && data[at] === "{") invalid();
        if (c !== "\\") value += c;
        else {
          const escaped = data[at++];
          if (
            escaped !== "\\" &&
            escaped !== tick &&
            !(escaped === "$" && data[at] === "{")
          )
            invalid();
          value += escaped;
        }
      }
      invalid();
    }
    space();
    while (at < data.length) {
      token("exports[");
      const key = literal();
      if (entries.has(key) || !/ [1-9]\d*$/.test(key)) invalid();
      token("]");
      token("=");
      entries.set(key, literal());
      token(";");
      space();
    }
    return (snapshots = entries);
  }
  function unsupported() {
    throw TypeError(
      "Unsupported " + label + " snapshot value or property matcher",
    );
  }
  function dom(value, indent, parents, depth, config) {
    // Match real DOM instances only. A plain object with a nodeType
    // property is still ordinary application data.
    const next = indent + config.indent;
    const child = (v) => print(v, next, parents, depth + 1, config);
    const line = "\n" + next;
    const end = "\n" + indent;
    if (value.nodeType === 3 || value.nodeType === 8) {
      const text = value.data.replaceAll("<", "&lt;").replaceAll(">", "&gt;");
      return value.nodeType === 8 ? "<!--" + text + "-->" : text;
    }
    const fragment = value.nodeType === 11;
    if (!fragment && value.nodeType !== 1) unsupported();
    const tag = fragment ? "DocumentFragment" : value.tagName.toLowerCase();
    let result = "<" + tag;
    const names = fragment ? [] : value.getAttributeNames().sort();
    for (const name of names)
      result += line + name + "=" + child(value.getAttribute(name));
    const shadow = !fragment && value.shadowRoot?.children;
    if (!value.childNodes.length && !shadow?.length)
      return result + (names.length ? end : " ") + "/>";
    result += (names.length ? end : "") + ">";
    if (shadow?.length) {
      const deeper = next + config.indent;
      result += line + "#shadow-root";
      for (const node of shadow)
        result += "\n" + deeper + print(node, deeper, parents, depth + 1, config);
    }
    // Keep adjacent text nodes distinct. React can split interpolations
    // into separate nodes even when textContent is identical.
    for (const node of value.childNodes) result += line + child(node);
    return result + end + "</" + tag + ">";
  }
  function serialize(plugin, value, indent, parents, depth, config) {
    let text;
    // pretty-format prefers the newer shape when a plugin has both.
    if (plugin.serialize != null)
      text = plugin.serialize(value, config, indent, depth, [...parents], printer);
    else {
      const next = indent + config.indent;
      text = plugin.print(
        value,
        (v) => print(v, indent, parents, depth, config),
        (lines) => next + lines.replace(/\n/g, "\n" + next),
        {
          edgeSpacing: config.spacingOuter,
          min: config.min,
          spacing: config.spacingInner,
        },
        config.colors,
      );
    }
    if (typeof text !== "string")
      throw TypeError(
        "A snapshot serializer must return a string, got " + typeof text,
      );
    return text;
  }
  function printer(value, config, indent, depth, refs) {
    for (const key of fixed)
      if (config[key] !== defaults[key])
        throw TypeError("Unsupported pretty-format option: " + key);
    return print(value, indent, new Set(refs), depth, config);
  }
  function print(
    value,
    indent = "",
    parents = new Set(),
    depth = 0,
    config = defaults,
  ) {
    for (const plugin of config.plugins)
      if (plugin.test(value))
        return serialize(plugin, value, indent, parents, depth, config);
    if (typeof value === "string")
      return (
        '"' +
        (config.escapeString ? value.replace(/["\\]/g, "\\$&") : value) +
        '"'
      );
    if (typeof value === "bigint") return value + "n";
    if (Object.is(value, -0)) return "-0";
    if (value === null || !["object", "function"].includes(typeof value))
      return String(value);
    if (value instanceof Asymmetric) {
      const sample = samples.get(value);
      if (!sample) unsupported();
      const { name, arg, inverse } = sample;
      if (name === "any") return "Any<" + arg.name + ">";
      if (name === "anything") return "Anything";
      if (name === "arrayOf")
        return (
          (inverse ? "NotArrayOf " : "ArrayOf ") +
          print(arg, indent, parents, depth, config)
        );
      if (name === "closeTo")
        return (
          (inverse ? "NumberNotCloseTo " : "NumberCloseTo ") +
          String(arg) +
          " (" +
          sample.precision +
          (sample.precision === 1 ? " digit)" : " digits)")
        );
      const names = {
        stringMatching: "StringMatching",
        stringContaining: "StringContaining",
        arrayContaining: "ArrayContaining",
        objectContaining: "ObjectContaining",
      };
      if (!Object.hasOwn(names, name)) unsupported();
      const kind = names[name];
      return (
        (inverse ? kind.replace(/(Matching|Containing)/, "Not$1") : kind) +
        " " +
        print(
          name === "stringMatching" ? new RegExp(arg) : arg,
          indent,
          parents,
          depth,
          config,
        )
      );
    }
    if (value instanceof Date)
      return Number.isNaN(+value) ? "Date { NaN }" : value.toISOString();
    if (value instanceof Error)
      return "[" + Error.prototype.toString.call(value) + "]";
    if (value instanceof RegExp)
      return !config.escapeRegex
        ? String(value)
        : String(value).replace(/[$()*+.?[\\\]^{|}]/g, "\\$&");
    // The runners print these differently. Comparing them only fails.
    if (snapshotUse && (
      "$$typeof" in value || "@@__IMMUTABLE_ITERABLE__@@" in value || "@@__IMMUTABLE_RECORD__@@" in value ||
      typeof value.toJSON === "function" || Object.prototype.toString.call(value) === "[object Arguments]" ||
      (Array.isArray(value) ? value.constructor !== Array : Object.hasOwn(value, "constructor"))
    )) unsupported();
    if (parents.has(value)) return "[Circular]";
    parents.add(value);
    try {
      if (typeof value === "function") {
        // The label of a Vitest mock differs between major versions.
        if (vitest && ("mock" in value || "_isMockFunction" in value))
          unsupported();
        if (value._isMockFunction !== true) return "[Function]";
        const name = value.getMockName();
        const label =
          "[MockFunction" + (name === "jest.fn()" ? "" : " " + name) + "]";
        if (!value.mock.calls.length) return label;
        return (
          label +
          " " +
          print(
            { calls: value.mock.calls, results: value.mock.results },
            indent,
            parents,
            depth,
            config,
          )
        );
      }
      const next = indent + config.indent;
      const child = (v) => print(v, next, parents, depth + 1, config);
      let open = "{",
        close = "}",
        rows;
      const domType = (name) =>
        globalThis.__bloodtest_dom__ &&
        typeof globalThis[name] === "function" &&
        value instanceof globalThis[name];
      if (domType("Node")) return dom(value, indent, parents, depth, config);
      if (domType("NodeList") || domType("HTMLCollection")) {
        open = value.constructor.name + " [";
        close = "]";
        rows = Array.from(value, child);
      } else if (domType("NamedNodeMap") || domType("DOMStringMap")) {
        const attributes = domType("NamedNodeMap");
        const entries = attributes
          ? Array.from(value, (attr) => [attr.name, attr.value])
          : Object.entries(value);
        open = attributes ? "NamedNodeMap {" : "DOMStringMap {";
        rows = entries
          .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
          .map(([key, v]) => child(key) + ": " + child(v));
      } else if (value instanceof Map) {
        open = "Map {";
        rows = Array.from(value, ([k, v]) => child(k) + " => " + child(v));
      } else if (value instanceof Set) {
        open = "Set {";
        rows = Array.from(value, child);
      } else if (
        Array.isArray(value) ||
        (ArrayBuffer.isView(value) && !(value instanceof DataView))
      ) {
        open =
          (Array.isArray(value) && !config.printBasicPrototype
            ? ""
            : value.constructor.name + " ") + "[";
        close = "]";
        rows = Array.from({ length: value.length }, (_, i) =>
          Object.hasOwn(value, i) ? child(value[i]) : "",
        );
      } else {
        const proto = Object.getPrototypeOf(value);
        if (
          (proto !== null && proto !== Object.prototype) ||
          typeof value.toJSON === "function"
        )
          unsupported();
        if (config.printBasicPrototype) open = "Object {";
        const keys = Object.keys(value).sort();
        for (const key of Object.getOwnPropertySymbols(value))
          if (Object.prototype.propertyIsEnumerable.call(value, key))
            keys.push(key);
        rows = keys.map((key) => child(key) + ": " + child(value[key]));
      }
      if (!rows.length) return open + close;
      return (
        open +
        "\n" +
        rows.map((row) => next + row + ",").join("\n") +
        "\n" +
        indent +
        close
      );
    } finally {
      parents.delete(value);
    }
  }
  function unindent(text) {
    const lines = text.split("\n");
    if (lines.length < 3 || lines[0].trim() || lines.at(-1).trim()) return text;
    const indent = /^[ \t]+/.exec(lines[1])?.[0];
    const body = lines.slice(1, -1);
    if (!indent || !body.every((line) => !line || line.startsWith(indent)))
      return text;
    return (
      "\n" + body.map((line) => line.slice(indent.length)).join("\n") + "\n"
    );
  }
  function merge(value, properties) {
    if (
      !properties ||
      typeof properties !== "object" ||
      properties instanceof Asymmetric
    )
      return properties;
    if (
      !vitest &&
      value instanceof RegExp &&
      properties instanceof RegExp
    )
      return { ...value };
    if (
      !Array.isArray(properties) &&
      Object.getPrototypeOf(properties) !== Object.prototype
    )
      return value;
    if (
      !Array.isArray(value) &&
      Object.getPrototypeOf(value) !== Object.prototype
    )
      unsupported();
    const copy = Array.isArray(value) ? value.slice() : { ...value };
    for (const key of Object.keys(properties)) {
      if (!Object.hasOwn(copy, key) || key === "__proto__") unsupported();
      copy[key] = merge(copy[key], properties[key]);
    }
    return copy;
  }
  function thrown(value, promise) {
    // Vitest serializes the thrown value itself, Jest only its message.
    if (vitest) {
      if (typeof value !== "function") {
        if (promise) return value;
        throw TypeError("Expected a throwing function");
      }
      try {
        value();
      } catch (reason) {
        return reason;
      }
      throw Error("Expected function to throw for snapshot");
    }
    let error = value;
    if (!promise) {
      if (typeof value !== "function")
        throw TypeError("Expected a throwing function");
      error = undefined;
      try {
        value();
      } catch (reason) {
        error = reason;
      }
    }
    if (!(error instanceof Error))
      throw Error("Expected an error for Jest snapshot");
    let text = error.message;
    const seen = new Set();
    while (error instanceof Error && "cause" in error) {
      if (seen.has(error)) unsupported();
      seen.add(error);
      error = error.cause;
      if (error instanceof Error) text += "\nCause: " + error.message;
      else if (typeof error === "string") text += "\nCause: " + error;
    }
    return text;
  }
  function increment(name) {
    const count = (counters.get(name) ?? 0) + 1;
    counters.set(name, count);
    return count;
  }
  function match(method, value, args, promise, state) {
    const inline = method.endsWith("InlineSnapshot");
    const error = method.startsWith("toThrow");
    let site = "";
    if (inline && typeof args[0] === "string" && args[0].startsWith("\0snapshot:")) {
      site = args[0].slice(10);
      args = args.slice(1);
    }
    if (error) value = thrown(value, promise);
    const props = !error && typeof args[0] === "object" && args[0] !== null;
    const text = args[props ? 1 : 0];
    if (
      args.length > (props ? 2 : 1) ||
      (text !== undefined && typeof text !== "string") ||
      (inline && text === undefined && !snapshotUse)
    )
      throw TypeError(
        "Expected a supplied " + label + " snapshot or a string hint",
      );
    const title = state.currentTestName;
    if (typeof title !== "string")
      throw Error("Snapshots require a running test");
    const fullName =
      !inline && text ? title + (vitest ? " > " : ": ") + text : title;
    const count = increment(fullName);
    const key =
      (vitest
        ? fullName.replace(/\r\n?/g, "\n")
        : fullName.replaceAll("\r", "\\r").replaceAll("\n", "\\n")) +
      " " +
      count;
    if (props) {
      if (
        value === null ||
        typeof value !== "object" ||
        !equal(value, args[0], vitest ? "subset" : "jestSubset")
      )
        throw mismatch(
          Error(label + " snapshot properties do not match: " + key),
        );
      value = merge(value, args[0]);
    }
    let expected = inline ? text && unindent(text) : read().get(key);
    if (expected === undefined && !snapshotUse)
      throw Error("Missing " + label + " snapshot: " + key);
    if (!inline) {
      snapshots.delete(key);
      if (vitest) used.push([state.currentTestName, fullName, key, expected]);
    }
    let actual = print(value).replace(/\r\n?/g, "\n");
    if (actual.includes("\n")) actual = "\n" + actual + "\n";
    if (snapshotUse) {
      const same = expected !== undefined && (vitest ? actual.trim() === expected.trim() : actual === expected);
      // JavaScriptCore words its own errors differently than Node.
      if (!same && (!actual.isWellFormed() || (actual.includes("(evaluating '") && value instanceof Object) ||
          (error && actual.includes("(evaluating '"))))
        unsupported();
      // Without serializers a smaller check reads inline snapshots later. Only
      // write what it accepts.
      if (inline && checkInline && !serializers.length && !globalThis.__bloodtest_dom__) {
        if (props) unsupported();
        checkInline(value, actual);
      }
      return snapshotUse(!vitest, { test: state.currentTestName, key: inline ? "" : key, site, value: actual, same, props });
    }
    if (vitest) [actual, expected] = [actual.trim(), expected.trim()];
    if (actual !== expected)
      throw mismatch(
        SnapshotError(
          label +
            " snapshot mismatch: " +
            key +
            "\nExpected: " +
            expected +
            "\nReceived: " +
            actual,
        ),
      );
  }
  return {
    match,
    increment,
    // A retried test compares the same snapshots again, from the start.
    restart(name) {
      counters.delete(name);
      for (const [test, counter, key, value] of used) {
        if (test !== name) continue;
        counters.delete(counter);
        snapshots.set(key, value);
      }
      used = used.filter(([test]) => test !== name);
    },
    verify() {
      if (snapshotUse) return;
      const entries = read();
      if (entries.size)
        throw Error(
          "Obsolete " + label + " snapshot: " + entries.keys().next().value,
        );
    },
  };
}
