function createClone(getBlobs, threadState = () => undefined, untransferable = new WeakSet(), isProxy = () => false) {
  const errorTypes = {
    Error, EvalError, RangeError, ReferenceError, SyntaxError, TypeError, URIError,
  };
  const views = {
    Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array,
    Int32Array, Uint32Array, Float32Array, Float64Array, BigInt64Array, BigUint64Array,
  };
  if (typeof Float16Array !== "undefined") views.Float16Array = Float16Array;
  // Read internal ranges even when a view shadows buffer, length or offset.
  const getter = (prototype, key) =>
    Function.call.bind(Object.getOwnPropertyDescriptor(prototype, key).get);
  const typedArray = Object.getPrototypeOf(Uint8Array.prototype);
  const viewType = getter(typedArray, Symbol.toStringTag);
  function range(proto, size) {
    return {
      buffer: getter(proto, "buffer"),
      offset: getter(proto, "byteOffset"),
      length: getter(proto, size),
    };
  }
  const typedRange = range(typedArray, "length");
  const dataRange = range(DataView.prototype, "byteLength");
  const transfer = ArrayBuffer.prototype.transfer;
  const detached = getter(ArrayBuffer.prototype, "detached");

  function fail(value) {
    const text = typeof value === "function" ? Function.prototype.toString.call(value)
      : typeof value === "object" && value !== null ? `#<${value.constructor?.name ?? "Object"}>` : String(value);
    throw new DOMException(text + " could not be cloned.", "DataCloneError");
  }

  return function structuredClone(value, options) {
    if (!arguments.length) throw TypeError("Expected a value to clone");
    if (options != null && Object(options) !== options)
      throw TypeError("Expected clone options");
    const transfers = new Set();
    const list = options?.transfer;
    if (list !== undefined) {
      if (Object(list) !== list) throw TypeError("Expected a transfer list");
      for (const item of list) {
        if (Object(item) !== item) throw TypeError("Expected an object");
        if (
          !transfer ||
          !(item instanceof ArrayBuffer) ||
          detached(item) ||
          untransferable.has(item) || threadState()?.noTransfer.has(item) ||
          transfers.has(item)
        ) fail(item);
        transfers.add(item);
      }
    }

    const seen = new Map();
    function copy(input) {
      if (typeof input === "symbol" || typeof input === "function") fail(input);
      if (input === null || typeof input !== "object") return input;
      if (seen.has(input)) return seen.get(input);
      if (isProxy(input)) fail({});

      let out;
      if (input instanceof ArrayBuffer) {
        if (detached(input)) fail(input);
        // Avoid user-controlled constructors or species on the source.
        const bytes = new Uint8Array(input);
        out = new ArrayBuffer(bytes.length, input.resizable
          ? { maxByteLength: input.maxByteLength } : undefined);
        new Uint8Array(out).set(bytes);
      } else if (ArrayBuffer.isView(input)) {
        const name = viewType(input);
        const View = name ? views[name] : DataView;
        const { buffer, offset, length } = name ? typedRange : dataRange;
        out = new View(copy(buffer(input)), offset(input), length(input));
      } else if (input instanceof Map) {
        out = new Map();
        seen.set(input, out);
        for (const [key, val] of Map.prototype.entries.call(input))
          out.set(copy(key), copy(val));
      } else if (input instanceof Set) {
        out = new Set();
        seen.set(input, out);
        for (const val of Set.prototype.values.call(input)) out.add(copy(val));
      } else if (input instanceof Date)
        out = new Date(Date.prototype.getTime.call(input));
      else if (input instanceof RegExp)
        out = new RegExp(input.source, input.flags);
      else if (getBlobs()?.bytesOf(input)) {
        const { Blob, File } = getBlobs();
        out = input instanceof File
          ? new File([input], input.name, {
              type: input.type,
              lastModified: input.lastModified,
            })
          : new Blob([input], { type: input.type });
      } else if (input instanceof Error) {
        if (threadState()?.noClone.has(input)) fail(input);
        if (input instanceof DOMException)
          out = new DOMException(input.message, input.name);
        else {
          const name = input.name;
          const Type = typeof name === "string" && Object.hasOwn(errorTypes, name)
            ? errorTypes[name] : Error;
          out = new Type(input.message);
          seen.set(input, out);
          if (Object.hasOwn(input, "cause"))
            Object.defineProperty(out, "cause", {
              value: copy(input.cause), writable: true, configurable: true,
            });
        }
        const stack = input.stack;
        if (typeof stack === "string") out.stack = stack;
      } else if (input instanceof Boolean)
        out = Object(Boolean.prototype.valueOf.call(input));
      else if (input instanceof Number)
        out = Object(Number.prototype.valueOf.call(input));
      else if (input instanceof String)
        out = Object(String.prototype.valueOf.call(input));
      else if (input instanceof BigInt)
        out = Object(BigInt.prototype.valueOf.call(input));
      else {
        const array = Array.isArray(input);
        if (!array && (threadState()?.noClone.has(input) ||
                       Object.prototype.toString.call(input) !== "[object Object]"))
          fail(input);
        out = array ? new Array(input.length) : {};
        seen.set(input, out);
        // Clone enumerable own string keys as data, including "__proto__".
        for (const key of Object.keys(input))
          Object.defineProperty(out, key, {
            value: copy(input[key]),
            writable: true,
            enumerable: true,
            configurable: true,
          });
      }
      seen.set(input, out);
      return out;
    }

    const result = copy(value);
    // A throwing getter or unsupported value must not detach any buffers.
    for (const item of transfers)
      if (detached(item) || untransferable.has(item) || threadState()?.noTransfer.has(item)) fail(item);
    for (const item of transfers) {
      try {
        transfer.call(item, 0);
      } catch {
        fail(item);
      }
    }
    return result;
  };
}
