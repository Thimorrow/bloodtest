// Node utility helpers for the single JavaScriptCore realm. Built-in
// accessors check internal slots rather than trusting Symbol.toStringTag.
function createUtil(getEvents, warn, host) {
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

  // Function.prototype.toString cannot be spoofed and keeps the modifiers of
  // every form. Only "async (" is ambiguous: a method of that name, or an
  // async arrow function. The prototype settles that case.
  const sourceOf = Function.prototype.toString;
  const AsyncFunction = Object.getPrototypeOf(async () => {});
  const comments = "(?:\\s|/\\*[^]*?\\*/|//[^\\n]*\\n)*";
  const generator = new RegExp(`^(?:async${comments})?(?:function${comments})?\\*`);
  const asynchronous = new RegExp(`^async(?:${comments}\\*|(?=[\\s/])${comments}[^\\s/(=,;])`);
  function source(value) {
    return typeof value === "function" && !host.isProxy(value) ? sourceOf.call(value) : "";
  }
  // These objects have no side-effect-free brand check in JavaScriptCore.
  // Compare the prototype and the built-in tag instead.
  const tagOf = (value) => value !== null && typeof value === "object" && !host.isProxy(value)
    ? Object.prototype.toString.call(value) : "";
  const MapIterator = Object.getPrototypeOf(new Map().entries());
  const SetIterator = Object.getPrototypeOf(new Set().values());
  const generators = [function* () {}, async function* () {}]
    .map((fn) => Object.getPrototypeOf(fn.prototype));
  const inherits = (proto, value) => Object.prototype.isPrototypeOf.call(proto, value);
  Object.assign(types, {
    isProxy: host.isProxy,
    isExternal: () => false,
    isAsyncFunction(value) {
      const text = source(value);
      return asynchronous.test(text) ||
        (text.startsWith("async") && inherits(AsyncFunction, value));
    },
    isGeneratorFunction: (value) => generator.test(source(value)),
    isGeneratorObject: (value) => /^\[object (?:Async)?Generator\]$/.test(tagOf(value)) &&
      generators.some((proto) => inherits(proto, value)) && !Object.hasOwn(value, Symbol.toStringTag),
    isArgumentsObject: (value) => tagOf(value) === "[object Arguments]" && !(Symbol.toStringTag in value),
    isMapIterator: (value) => tagOf(value) === "[object Map Iterator]" && inherits(MapIterator, value),
    isSetIterator: (value) => tagOf(value) === "[object Set Iterator]" && inherits(SetIterator, value),
    isModuleNamespaceObject(value) {
      if (tagOf(value) !== "[object Module]" || Object.getPrototypeOf(value) !== null ||
          Object.isExtensible(value))
        return false;
      const tag = Object.getOwnPropertyDescriptor(value, Symbol.toStringTag);
      return tag?.value === "Module" && !tag.writable && !tag.configurable &&
        Object.keys(value).every((key) => Object.getOwnPropertyDescriptor(value, key).writable);
    },
    isKeyObject: (value) => host.isInstance("KeyObject", value),
    isCryptoKey: (value) => host.isInstance("CryptoKey", value),
  });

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
  return { types, promisify, deprecate };
}
