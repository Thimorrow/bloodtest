// Compare supplied Vitest snapshots only. Reject shapes that would need
// plugins or custom serialization rather than discarding part of the value.
function checkInlineSnapshot(value, snapshot) {
  function unsupported() {
    throw TypeError("Unsupported value in inline snapshot");
  }
  // Vitest prints these through snapshot plugins, even on functions and errors.
  function plugin(x) {
    return (
      "$$typeof" in x ||
      "@@__IMMUTABLE_ITERABLE__@@" in x ||
      "@@__IMMUTABLE_RECORD__@@" in x
    );
  }
  const parents = new Set();
  function print(x, indent) {
    if (typeof x === "string") return '"' + x + '"';
    if (typeof x === "bigint") return x + "n";
    if (Object.is(x, -0)) return "-0";
    if (typeof x === "symbol") unsupported();
    if (typeof x === "function") {
      // Mocks have their own format, which differs between Vitest versions.
      if (plugin(x) || "mock" in x || "_isMockFunction" in x) unsupported();
      return "[Function]";
    }
    if (x === null || typeof x !== "object") return String(x);
    // Vitest prints only the name and message of an error, or of an object
    // tagged as one. Reject causes and aggregates instead of hiding them.
    if (Object.prototype.toString.call(x) === "[object Error]") {
      if (plugin(x) || "cause" in x || x instanceof AggregateError)
        unsupported();
      return "[" + Error.prototype.toString.call(x) + "]";
    }
    if (
      parents.has(x) ||
      "toJSON" in x ||
      Object.getOwnPropertySymbols(x).length
    )
      unsupported();
    if (x instanceof Error) {
      if (Object.keys(x).length || "cause" in x || "errors" in x) unsupported();
      return "[" + Error.prototype.toString.call(x) + "]";
    }
    const next = indent + "  ";
    if (Object.getPrototypeOf(x) === Map.prototype) {
      if (Object.keys(x).length || Object.hasOwn(x, "entries")) unsupported();
      parents.add(x);
      const lines = Array.from(
        x.entries(),
        ([key, value]) =>
          next + print(key, next) + " => " + print(value, next) + ",",
      );
      parents.delete(x);
      return lines.length
        ? "Map {\n" + lines.join("\n") + "\n" + indent + "}"
        : "Map {}";
    }
    const array = Array.isArray(x);
    if (
      Object.getPrototypeOf(x) !== (array ? Array.prototype : Object.prototype)
    )
      unsupported();
    const keys = Object.keys(x);
    if (
      array &&
      (keys.length !== x.length || keys.some((key, i) => key !== String(i)))
    )
      unsupported();
    if (!array) keys.sort();
    parents.add(x);
    const lines = keys.map((key) => {
      const entry = Object.getOwnPropertyDescriptor(x, key);
      if (!entry || !("value" in entry)) unsupported();
      return (
        next + (array ? "" : '"' + key + '": ') + print(entry.value, next) + ","
      );
    });
    parents.delete(x);
    const body = lines.length ? "\n" + lines.join("\n") + "\n" + indent : "";
    return array ? "[" + body + "]" : "{" + body + "}";
  }
  const lines = snapshot.split("\n");
  if (lines.length > 2 && !lines[0].trim() && !lines.at(-1).trim()) {
    const indent = lines[1].match(/^[ \t]*/)[0];
    const body = lines.slice(1, -1);
    if (indent && body.every((line) => !line || line.startsWith(indent)))
      snapshot = body.map((line) => line.slice(indent.length)).join("\n");
  }
  const actual = print(value, "").replace(/\r\n?/g, "\n");
  if (actual !== snapshot.trim())
    throw Error(
      "Inline snapshot mismatch\nExpected: " +
        snapshot.trim() +
        "\nReceived: " +
        actual,
    );
}
