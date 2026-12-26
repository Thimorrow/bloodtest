// Compare supplied Vitest snapshots only. Reject shapes that would need
// plugins or custom serialization rather than discarding part of the value.
function checkInlineSnapshot(value, snapshot) {
  function unsupported() {
    throw TypeError("Unsupported value in inline snapshot");
  }
  const parents = new Set();
  function print(x, indent) {
    if (typeof x === "string") return '"' + x + '"';
    if (typeof x === "bigint") return x + "n";
    if (Object.is(x, -0)) return "-0";
    if (typeof x === "symbol" || typeof x === "function") unsupported();
    if (x === null || typeof x !== "object") return String(x);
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
    const next = indent + "  ";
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
