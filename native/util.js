// Node utility helpers for the single JavaScriptCore realm. Built-in
// accessors check internal slots rather than trusting Symbol.toStringTag.
function createUtil(getEvents, warn) {
  function accepts(method, value) {
    if (!method || value === null || typeof value !== "object") return false;
    try {
      Reflect.apply(method, value, []);
      return true;
    } catch {
      return false;
    }
  }
  const getter = (proto, key) =>
    Object.getOwnPropertyDescriptor(proto, key).get;
  const arrayLength = getter(ArrayBuffer.prototype, "byteLength");
  const typedName = getter(
    Object.getPrototypeOf(Uint8Array.prototype),
    Symbol.toStringTag,
  );
  const regexpSource = getter(RegExp.prototype, "source");
  const viewBuffer = getter(DataView.prototype, "buffer");
  let sharedLength;
  function isSharedArrayBuffer(value) {
    if (value === null || typeof value !== "object") return false;
    if (sharedLength === undefined) {
      // A host can expose shared Wasm buffers without a global constructor.
      let ctor = globalThis.SharedArrayBuffer;
      if (!ctor) {
        try {
          const { buffer } = new WebAssembly.Memory({
            initial: 0,
            maximum: 1,
            shared: true,
          });
          if (
            Object.prototype.toString.call(buffer) ===
            "[object SharedArrayBuffer]"
          )
            ctor = buffer.constructor;
        } catch {
          // Shared memories are optional in JavaScriptCore.
        }
      }
      sharedLength = ctor ? getter(ctor.prototype, "byteLength") : null;
    }
    return accepts(sharedLength, value);
  }
  const isArrayBuffer = (value) => accepts(arrayLength, value);
  const typed = (value) =>
    ArrayBuffer.isView(value) ? typedName.call(value) : undefined;
  const types = {
    isArrayBuffer,
    isSharedArrayBuffer,
    isAnyArrayBuffer: (value) =>
      isArrayBuffer(value) || isSharedArrayBuffer(value),
    isArrayBufferView: ArrayBuffer.isView,
    isTypedArray: (value) => typed(value) !== undefined,
    isDataView: (value) => accepts(viewBuffer, value),
    isDate: (value) => accepts(Date.prototype.getTime, value),
    isRegExp: (value) =>
      value !== RegExp.prototype && accepts(regexpSource, value),
    isMap: (value) => accepts(Map.prototype.has, value),
    isSet: (value) => accepts(Set.prototype.has, value),
    isWeakMap: (value) => accepts(WeakMap.prototype.has, value),
    isWeakSet: (value) => accepts(WeakSet.prototype.has, value),
    isNativeError: Error.isError ?? ((value) => value instanceof Error),
    // Do not probe by subscribing a handler: doing so marks a rejected
    // promise as handled and could turn an actual test failure into a pass.
    isPromise: (value) => value instanceof Promise,
  };
  for (const kind of [
    "Uint8",
    "Uint8Clamped",
    "Uint16",
    "Uint32",
    "Int8",
    "Int16",
    "Int32",
    "Float16",
    "Float32",
    "Float64",
    "BigInt64",
    "BigUint64",
  ]) {
    const name = kind + "Array";
    types["is" + name] = (value) => typed(value) === name;
  }
  const boxes = [String, Number, Boolean, BigInt, Symbol].map((ctor) => {
    const valueOf = ctor.prototype.valueOf;
    return (types["is" + ctor.name + "Object"] = (value) =>
      accepts(valueOf, value));
  });
  types.isBoxedPrimitive = (value) => boxes.some((check) => check(value));

  const customPromise = Symbol.for("nodejs.util.promisify.custom");
  function promisify(fn) {
    if (typeof fn !== "function")
      throw getEvents().invalidType("original", "of type function", fn);
    let wrapped = fn[customPromise];
    if (wrapped) {
      if (typeof wrapped !== "function")
        throw getEvents().invalidType(
          "util.promisify.custom",
          "of type function",
          wrapped,
        );
    } else {
      wrapped = function (...args) {
        return new Promise((resolve, reject) => {
          args.push((error, result) =>
            error ? reject(error) : resolve(result),
          );
          Reflect.apply(fn, this, args);
        });
      };
      Object.setPrototypeOf(wrapped, Object.getPrototypeOf(fn));
      const descriptors = Object.getOwnPropertyDescriptors(fn);
      delete descriptors[customPromise];
      Object.defineProperties(wrapped, descriptors);
    }
    return Object.defineProperty(wrapped, customPromise, {
      value: wrapped,
      configurable: true,
    });
  }
  promisify.custom = customPromise;

  const customInspect = Symbol.for("nodejs.util.inspect.custom");
  function inspect(value, options, depth, colors) {
    const opts =
      typeof options === "object" && options !== null
        ? options
        : { showHidden: !!options, depth, colors: !!colors };
    if (opts.customInspect !== false && value != null) {
      const custom = value[customInspect];
      if (typeof custom === "function" && custom !== inspect) {
        const level = opts.depth === undefined ? 2 : opts.depth;
        const output = custom.call(
          value,
          level,
          { ...opts, depth: level },
          inspect,
        );
        if (typeof output === "string") return output;
        value = output;
      }
    }
    return getEvents().inspect(value);
  }
  inspect.custom = customInspect;
  const warnedCodes = new Set();
  function deprecate(fn, message, code) {
    if (typeof fn !== "function" || (code !== undefined && typeof code !== "string"))
      throw Object.assign(TypeError("Invalid deprecation arguments"), { code: "ERR_INVALID_ARG_TYPE" });
    if (process.noDeprecation) return fn;
    let warned = false;
    function deprecated(...args) {
      if (!warned && (code === undefined || !warnedCodes.has(code))) {
        warned = true;
        if (code !== undefined) warnedCodes.add(code);
        const warning = Object.assign(Error(message), { name: "DeprecationWarning" });
        if (code !== undefined) warning.code = code;
        if (process.throwDeprecation) throw warning;
        if (typeof process.emitWarning === "function") process.emitWarning(warning);
        else warn(String(warning));
      }
      if (new.target) return Reflect.construct(fn, args, new.target);
      return Reflect.apply(fn, this, args);
    }
    Object.setPrototypeOf(deprecated, fn);
    if (fn.prototype) deprecated.prototype = fn.prototype;
    Object.defineProperty(deprecated, "length", { value: fn.length, configurable: true });
    return deprecated;
  }
  return { types, inspect, promisify, deprecate };
}
