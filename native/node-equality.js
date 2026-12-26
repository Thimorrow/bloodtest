// Compare internal values before the normal enumerable-property walk. A
// matching prototype alone doesn't distinguish two empty-looking built-ins.
function sameNodeValue(a, b, mode, stack, equal, sameEntries) {
  const tag = Object.prototype.toString.call(a);
  const other = Object.prototype.toString.call(b);
  if (tag !== other) {
    // With prototype checks disabled, Node can throw comparing a view
    // with raw storage. Don't turn that into a passing negative assertion.
    if (
      mode === "nodeSkipPrototype" &&
      ((a instanceof DataView && b instanceof ArrayBuffer) ||
        (b instanceof DataView && a instanceof ArrayBuffer))
    )
      throw TypeError("Unsupported DataView and ArrayBuffer comparison");
    return false;
  }
  if (
    ArrayBuffer.isView(a) ||
    ArrayBuffer.isView(b) ||
    tag === "[object ArrayBuffer]" ||
    tag === "[object SharedArrayBuffer]"
  ) {
    const bytes = (x) =>
      ArrayBuffer.isView(x)
        ? new Uint8Array(x.buffer, x.byteOffset, x.byteLength)
        : new Uint8Array(x);
    const left = bytes(a),
      right = bytes(b);
    if (left.length !== right.length) return false;
    for (let i = 0; i < left.length; i++)
      if (left[i] !== right[i]) return false;
    return true;
  }
  switch (tag) {
    case "[object Arguments]":
    case "[object Object]":
      return true; // Including user classes with the same prototype.
    case "[object Map]":
    case "[object Set]":
      return a.size === b.size && sameEntries(a, b, mode, stack);
    case "[object Date]":
      return Object.is(
        Date.prototype.getTime.call(a),
        Date.prototype.getTime.call(b),
      );
    case "[object RegExp]":
      return (
        a.source === b.source &&
        a.flags === b.flags &&
        a.lastIndex === b.lastIndex
      );
    case "[object Error]":
      return (
        a.name === b.name &&
        a.message === b.message &&
        Object.hasOwn(a, "cause") === Object.hasOwn(b, "cause") &&
        equal(a.cause, b.cause, mode, stack) &&
        equal(a.errors, b.errors, mode, stack)
      );
    case "[object Number]":
    case "[object Boolean]":
    case "[object String]":
    case "[object BigInt]":
    case "[object Symbol]": {
      const unbox = globalThis[tag.slice(8, -1)].prototype.valueOf;
      return Object.is(unbox.call(a), unbox.call(b));
    }
    case "[object Promise]":
    case "[object WeakMap]":
    case "[object WeakSet]":
      return false; // Identity was already checked.
    case "[object URL]":
      return a.href === b.href;
    default:
      // A user-defined tag alone does not make an ordinary record exotic.
      // Its enumerable keys (including the tag) are compared by the caller.
      if (
        Object.hasOwn(a, Symbol.toStringTag) &&
        Object.hasOwn(b, Symbol.toStringTag)
      )
        return true;
      throw TypeError("Unsupported object in isDeepStrictEqual: " + tag);
  }
}
