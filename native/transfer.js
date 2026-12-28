// Values from a global setup reach other VMs as JSON. Objects live in a table,
// so that cycles and shared references survive like in a structured clone.
function createTransfer() {
  const views = [
    Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array, Int32Array,
    Uint32Array, Float32Array, Float64Array, BigInt64Array, BigUint64Array, DataView,
  ];
  const errors = [Error, EvalError, RangeError, ReferenceError, SyntaxError, TypeError, URIError];
  const boxes = [Boolean, Number, String, BigInt];
  const find = (types, value) => types.findIndex((type) => value instanceof type);

  // The input is already a structured clone, so nothing in it runs user code.
  function encode(value) {
    const seen = new Map(), table = [];
    function add(input) {
      if (input === undefined) return ["u"];
      if (typeof input === "bigint") return ["i", String(input)];
      if (typeof input === "number" && (!Number.isFinite(input) || Object.is(input, -0)))
        return ["n", Object.is(input, -0) ? "-0" : String(input)];
      if (input === null || typeof input !== "object") return input;
      if (seen.has(input)) return ["@", seen.get(input)];
      const index = table.push(null) - 1;
      seen.set(input, index);
      table[index] = describe(input);
      return ["@", index];
    }
    const entries = (input) => Object.keys(input).flatMap((key) => [key, add(input[key])]);
    function describe(input) {
      if (Array.isArray(input)) return ["array", input.length, ...entries(input)];
      if (input instanceof Map) return ["map", ...[...input].flat().map(add)];
      if (input instanceof Set) return ["set", ...[...input].map(add)];
      if (input instanceof Date) return ["date", add(+input)];
      if (input instanceof RegExp) return ["regex", input.source, input.flags];
      if (input instanceof ArrayBuffer) return ["buffer", ...new Uint8Array(input)];
      if (ArrayBuffer.isView(input))
        return ["view", find(views, input), add(input.buffer), input.byteOffset, input.length ?? input.byteLength];
      if (input instanceof Error && !(input instanceof DOMException))
        return ["error", errors.findLastIndex((type) => input instanceof type), input.message, input.stack ?? null,
          ...(Object.hasOwn(input, "cause") ? [add(input.cause)] : [])];
      const box = find(boxes, input);
      if (box >= 0) return ["box", add(input.valueOf())];
      if (Object.getPrototypeOf(input) !== Object.prototype)
        throw TypeError(Object.prototype.toString.call(input) + " is unsupported by the native engine");
      return ["object", ...entries(input)];
    }
    return [add(value), table];
  }

  function decode([root, table]) {
    const made = [];
    const read = (item) => {
      if (!Array.isArray(item)) return item;
      const [tag, value] = item;
      return tag === "u" ? undefined : tag === "i" ? BigInt(value) : tag === "n" ? Number(value) : object(value);
    };
    function fill(target, items) {
      for (let i = 0; i < items.length; i += 2)
        Object.defineProperty(target, items[i], {
          value: read(items[i + 1]), writable: true, enumerable: true, configurable: true,
        });
      return target;
    }
    function object(index) {
      if (index in made) return made[index];
      const [tag, ...rest] = table[index];
      switch (tag) {
        case "array": return fill(made[index] = Array(rest[0]), rest.slice(1));
        case "object": return fill(made[index] = {}, rest);
        case "map": {
          const map = made[index] = new Map();
          for (let i = 0; i < rest.length; i += 2) map.set(read(rest[i]), read(rest[i + 1]));
          return map;
        }
        case "set": {
          const set = made[index] = new Set();
          for (const item of rest) set.add(read(item));
          return set;
        }
        case "date": return made[index] = new Date(read(rest[0]));
        case "regex": return made[index] = new RegExp(...rest);
        case "buffer": return made[index] = Uint8Array.from(rest).buffer;
        case "view": return made[index] = new views[rest[0]](read(rest[1]), rest[2], rest[3]);
        case "box": return made[index] = Object(read(rest[0]));
        case "error": {
          const error = made[index] = new errors[rest[0]](rest[1]);
          if (rest[2] !== null) error.stack = rest[2];
          if (rest.length > 3)
            Object.defineProperty(error, "cause", { value: read(rest[3]), writable: true, configurable: true });
          return error;
        }
      }
    }
    return read(root);
  }
  return { encode, decode };
}
