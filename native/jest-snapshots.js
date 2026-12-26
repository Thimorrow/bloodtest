// Compare Jest v1 snapshots in memory. A .snap file is data: only accept
// the literal assignments written by Jest, never evaluate JS from disk.
function createJestSnapshots(
  { equal, Asymmetric, getFS, getPath, snapshotFormat },
  samples,
  mismatch,
) {
  const format = snapshotFormat ?? {};
  const pad = " ".repeat(format.indent ?? 2);
  const counters = new Map();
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
      !/^\/\/ Jest Snapshot v1, https:\/\/jestjs\.io\/docs\/snapshot-testing(?:\n|$)/.test(
        data,
      )
    )
      throw Error("Invalid Jest snapshot header in " + file);
    let at = data.indexOf("\n");
    if (at < 0) at = data.length;
    const tick = String.fromCharCode(96);
    function invalid() {
      throw Error("Invalid Jest snapshot data at offset " + at + " in " + file);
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
    throw TypeError("Unsupported Jest snapshot value or property matcher");
  }
  function dom(value, indent, parents) {
    // Match real DOM instances only. A plain object with a nodeType
    // property is still ordinary application data.
    const next = indent + pad;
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
      result +=
        line + name + "=" + print(value.getAttribute(name), next, parents);
    if (!value.childNodes.length)
      return result + (names.length ? end : " ") + "/>";
    result += (names.length ? end : "") + ">";
    // Keep adjacent text nodes distinct. React can split interpolations
    // into separate nodes even when textContent is identical.
    for (const child of value.childNodes)
      result += line + print(child, next, parents);
    return result + end + "</" + tag + ">";
  }
  function print(value, indent = "", parents = new Set()) {
    if (typeof value === "string")
      return (
        '"' +
        (format.escapeString ? value.replace(/["\\]/g, "\\$&") : value) +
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
          (inverse ? "NotArrayOf " : "ArrayOf ") + print(arg, indent, parents)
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
        )
      );
    }
    if (value instanceof Date)
      return Number.isNaN(+value) ? "Date { NaN }" : value.toISOString();
    if (value instanceof Error)
      return "[" + Error.prototype.toString.call(value) + "]";
    if (value instanceof RegExp)
      return format.escapeRegex === false
        ? String(value)
        : String(value).replace(/[$()*+.?[\\\]^{|}]/g, "\\$&");
    if (parents.has(value)) return "[Circular]";
    parents.add(value);
    try {
      if (typeof value === "function") {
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
          )
        );
      }
      const next = indent + pad;
      const child = (v) => print(v, next, parents);
      let open = "{",
        close = "}",
        rows;
      const domType = (name) =>
        globalThis.__bloodtest_jsdom__ &&
        typeof globalThis[name] === "function" &&
        value instanceof globalThis[name];
      if (domType("Node")) return dom(value, indent, parents);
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
          (Array.isArray(value) && !format.printBasicPrototype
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
        if (format.printBasicPrototype) open = "Object {";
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
  function match(method, value, args, promise, state) {
    const inline = method.endsWith("InlineSnapshot");
    const error = method.startsWith("toThrow");
    if (error) value = thrown(value, promise);
    const props = !error && typeof args[0] === "object" && args[0] !== null;
    const text = args[props ? 1 : 0];
    if (
      args.length > (props ? 2 : 1) ||
      (text !== undefined && typeof text !== "string") ||
      (inline && text === undefined)
    )
      throw TypeError("Expected a supplied Jest snapshot or a string hint");
    const title = state.currentTestName;
    if (typeof title !== "string")
      throw Error("Snapshots require a running test");
    const fullName = !inline && text ? title + ": " + text : title;
    const count = (counters.get(fullName) ?? 0) + 1;
    counters.set(fullName, count);
    const key =
      fullName.replaceAll("\r", "\\r").replaceAll("\n", "\\n") + " " + count;
    if (props) {
      if (
        value === null ||
        typeof value !== "object" ||
        !equal(value, args[0], "subset")
      )
        throw mismatch(Error("Jest snapshot properties do not match: " + key));
      value = merge(value, args[0]);
    }
    const expected = inline ? unindent(text) : read().get(key);
    if (expected === undefined) throw Error("Missing Jest snapshot: " + key);
    if (!inline) snapshots.delete(key);
    let actual = print(value).replace(/\r\n?/g, "\n");
    if (actual.includes("\n")) actual = "\n" + actual + "\n";
    if (actual !== expected)
      throw mismatch(
        Error(
          "Jest snapshot mismatch: " +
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
    verify() {
      const entries = read();
      if (entries.size)
        throw Error("Obsolete Jest snapshot: " + entries.keys().next().value);
    },
  };
}
