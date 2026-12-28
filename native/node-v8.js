// node:v8 without V8. serialize and deserialize speak wire format 15, so the
// bytes match Node's. Heap numbers describe JavaScriptCore's heap.
function createV8({ codes, validateString, unsupported }, { Buffer, heapCall, totalMemory, flags }) {
  const errorTags = {
    EvalError: "E", RangeError: "R", ReferenceError: "F", SyntaxError: "S", TypeError: "T", URIError: "U",
  };
  const regexpFlags = { g: 1, i: 2, m: 4, y: 8, u: 16, s: 32, d: 128, v: 256 };
  // Subtags of a plain Serializer, in the order of DefaultSerializer's index.
  const viewTypes = [
    ["Int8Array", "b"], ["Uint8Array", "B"], ["Uint8ClampedArray", "C"], ["Int16Array", "w"],
    ["Uint16Array", "W"], ["Int32Array", "d"], ["Uint32Array", "D"], ["Float32Array", "f"],
    ["Float64Array", "F"], ["DataView", "?"], ["Buffer", ""], ["BigInt64Array", "q"],
    ["BigUint64Array", "Q"], ["Float16Array", "h"],
  ];
  const typeOf = (view) => view instanceof DataView ? "DataView"
    : Object.getOwnPropertyDescriptor(Object.getPrototypeOf(Uint8Array.prototype), Symbol.toStringTag)
      .get.call(view);
  const isInt32 = (value) => Object.is(value | 0, value);
  const uint32 = (value) => Number(value) >>> 0;

  class Serializer {
    #bytes = new Uint8Array(64);
    #view = new DataView(this.#bytes.buffer);
    #size = 0;
    #seen = new Map();
    #transferred = new Map();
    #hostViews = false;

    #reserve(count) {
      const size = this.#size + count;
      if (size > this.#bytes.length) {
        const bytes = new Uint8Array(Math.max(size, this.#bytes.length * 2));
        bytes.set(this.#bytes);
        this.#bytes = bytes;
        this.#view = new DataView(bytes.buffer);
      }
      const at = this.#size;
      this.#size = size;
      return at;
    }
    #byte(value) { const at = this.#reserve(1); this.#bytes[at] = value; }
    #tag(text) { this.#byte(text.charCodeAt(0)); }
    #varint(value) {
      while (value > 127) {
        this.#byte(value % 128 + 128);
        value = Math.floor(value / 128);
      }
      this.#byte(value);
    }
    #raw(bytes) { const at = this.#reserve(bytes.length); this.#bytes.set(bytes, at); }
    #double(value) { const at = this.#reserve(8); this.#view.setFloat64(at, value, true); }
    #bigint(value) {
      const negative = value < 0n;
      let rest = negative ? -value : value;
      const digits = [];
      for (; rest; rest >>= 64n) digits.push(rest & 0xffffffffffffffffn);
      this.#varint(digits.length * 16 + Number(negative));
      for (const digit of digits) { const at = this.#reserve(8); this.#view.setBigUint64(at, digit, true); }
    }
    #string(text) {
      if (/^[\0-\xff]*$/.test(text)) {
        this.#tag('"');
        this.#varint(text.length);
        const at = this.#reserve(text.length);
        for (let i = 0; i < text.length; i++) this.#bytes[at + i] = text.charCodeAt(i);
        return;
      }
      const length = text.length * 2;
      const width = Math.max(1, Math.ceil(length.toString(2).length / 7));
      if ((this.#size + 1 + width) % 2) this.#byte(0);
      this.#tag("c");
      this.#varint(length);
      const at = this.#reserve(length);
      for (let i = 0; i < text.length; i++) this.#view.setUint16(at + 2 * i, text.charCodeAt(i), true);
    }
    #fail(value) {
      const shown = typeof value === "symbol" ? String(value) : typeof value === "function"
        ? Function.prototype.toString.call(value) : `#<${value.constructor?.name ?? "Object"}>`;
      throw new this._getDataCloneError(shown + " could not be cloned.");
    }
    #number(value) {
      if (isInt32(value)) {
        this.#tag("I");
        this.#varint(((value << 1) ^ (value >> 31)) >>> 0);
      } else {
        this.#tag("N");
        this.#double(value);
      }
    }
    #properties(object, keys) {
      let count = 0;
      for (const key of keys) {
        // A getter can remove later properties while this loop runs.
        if (!Object.prototype.propertyIsEnumerable.call(object, key)) continue;
        const index = uint32(key);
        if (String(index) === key && index !== 4294967295) this.#number(index);
        else this.#string(key);
        this.#value(object[key]);
        count++;
      }
      return count;
    }
    #value(value) {
      switch (typeof value) {
        case "undefined": return this.#tag("_");
        case "boolean": return this.#tag(value ? "T" : "F");
        case "number": return this.#number(value);
        case "string": return this.#string(value);
        case "bigint": this.#tag("Z"); return this.#bigint(value);
        case "symbol": case "function": this.#fail(value);
      }
      if (value === null) return this.#tag("0");
      const view = ArrayBuffer.isView(value);
      // A view refers to its buffer, which has to come first in the stream.
      if (view && !this.#hostViews && !this.#seen.has(value)) this.#value(value.buffer);
      if (this.#seen.has(value)) {
        this.#tag("^");
        return this.#varint(this.#seen.get(value));
      }
      this.#seen.set(value, this.#seen.size);
      if (view) {
        if (this.#hostViews) {
          this.#tag("\\");
          return this._writeHostObject(value);
        }
        const [, subtag] = viewTypes.find(([name]) => name === typeOf(value));
        this.#tag("V");
        this.#tag(subtag);
        this.#varint(value.byteOffset);
        this.#varint(value.byteLength);
        return this.#varint(0);
      }
      if (Array.isArray(value)) return this.#array(value);
      if (value instanceof ArrayBuffer) {
        if (this.#transferred.has(value)) {
          this.#tag("t");
          return this.#varint(this.#transferred.get(value));
        }
        if (value.detached) throw new this._getDataCloneError("An ArrayBuffer is detached and could not be cloned.");
        this.#tag(value.resizable ? "~" : "B");
        this.#varint(value.byteLength);
        if (value.resizable) this.#varint(value.maxByteLength);
        return this.#raw(new Uint8Array(value));
      }
      if (value instanceof Date) { this.#tag("D"); return this.#double(+value); }
      if (value instanceof Boolean) return this.#tag(value.valueOf() ? "y" : "x");
      if (value instanceof Number) { this.#tag("n"); return this.#double(value.valueOf()); }
      if (value instanceof BigInt) { this.#tag("z"); return this.#bigint(value.valueOf()); }
      if (value instanceof String) { this.#tag("s"); return this.#string(value.valueOf()); }
      if (value instanceof RegExp) {
        this.#tag("R");
        this.#string(value.source);
        return this.#varint([...value.flags].reduce((bits, flag) => bits | regexpFlags[flag], 0));
      }
      if (value instanceof Map) {
        const entries = [...Map.prototype.entries.call(value)].flat(1);
        this.#tag(";");
        for (const item of entries) this.#value(item);
        this.#tag(":");
        return this.#varint(entries.length);
      }
      if (value instanceof Set) {
        const items = [...Set.prototype.values.call(value)];
        this.#tag("'");
        for (const item of items) this.#value(item);
        this.#tag(",");
        return this.#varint(items.length);
      }
      if (value instanceof Error) return this.#error(value);
      if (value instanceof WeakMap || value instanceof WeakSet || value instanceof Promise ||
          value instanceof WeakRef || Object.prototype.toString.call(value) === "[object Generator]")
        this.#fail(value);
      this.#tag("o");
      const count = this.#properties(value, Object.keys(value));
      this.#tag("{");
      this.#varint(count);
    }
    #array(value) {
      const { length } = value;
      const keys = Object.keys(value);
      let dense = keys.length >= length;
      for (let i = 0; dense && i < length; i++) dense = keys[i] === String(i);
      if (!dense) {
        this.#tag("a");
        this.#varint(length);
        const count = this.#properties(value, keys);
        this.#tag("@");
        this.#varint(count);
        return this.#varint(length);
      }
      this.#tag("A");
      this.#varint(length);
      // V8 stores an array of numbers unboxed as soon as one is not an int32.
      const doubles = value.every((item) => typeof item === "number") && !value.every(isInt32);
      for (let i = 0; i < length; i++) {
        if (doubles) {
          this.#tag("N");
          this.#double(value[i]);
        } else if (i in value) this.#value(value[i]);
        else this.#tag("-");
      }
      const count = this.#properties(value, keys.slice(length));
      this.#tag("$");
      this.#varint(count);
      this.#varint(length);
    }
    #error(value) {
      const own = (key) => Object.getOwnPropertyDescriptor(value, key);
      this.#tag("r");
      const { name, stack } = value;
      if (Object.hasOwn(errorTags, name)) this.#tag(errorTags[name]);
      if (own("message") && "value" in own("message")) {
        this.#tag("m");
        this.#string(String(value.message));
      }
      if (typeof stack === "string") {
        this.#tag("s");
        this.#string(stack);
      }
      if (own("cause") && "value" in own("cause")) {
        this.#tag("c");
        this.#value(value.cause);
      }
      this.#tag(".");
    }

    writeHeader() { this.#byte(255); this.#byte(15); }
    writeValue(value) { this.#value(value); return true; }
    releaseBuffer() {
      const result = Buffer.from(this.#bytes.slice(0, this.#size).buffer);
      this.#bytes = new Uint8Array(64);
      this.#view = new DataView(this.#bytes.buffer);
      this.#size = 0;
      return result;
    }
    transferArrayBuffer(id, buffer) { this.#transferred.set(buffer, uint32(id)); }
    writeUint32(value) { this.#varint(uint32(value)); }
    writeUint64(high, low) {
      let value = BigInt(uint32(high)) << 32n | BigInt(uint32(low));
      for (; value > 127n; value >>= 7n) this.#byte(Number(value & 127n) | 128);
      this.#byte(Number(value));
    }
    writeDouble(value) { this.#double(Number(value)); }
    writeRawBytes(source) {
      if (!ArrayBuffer.isView(source) && !(source instanceof ArrayBuffer))
        throw new codes.ERR_INVALID_ARG_TYPE("source", ["ArrayBuffer", "Buffer", "TypedArray", "DataView"], source);
      this.#raw(source instanceof ArrayBuffer ? new Uint8Array(source)
        : new Uint8Array(source.buffer, source.byteOffset, source.byteLength));
    }
    _setTreatArrayBufferViewsAsHostObjects(flag) { this.#hostViews = !!flag; }
  }
  Serializer.prototype._getDataCloneError = Error;

  class Deserializer {
    #at = 0;
    #view;
    #objects = [];
    #transferred = new Map();
    #version = 0;
    constructor(buffer) {
      if (!ArrayBuffer.isView(buffer))
        throw new codes.ERR_INVALID_ARG_TYPE("buffer", ["Buffer", "TypedArray", "DataView"], buffer);
      this.buffer = buffer;
      this.#view = new DataView(buffer.buffer, buffer.byteOffset, buffer.byteLength);
    }
    #fail() { throw Error("Unable to deserialize cloned data."); }
    #byte() {
      if (this.#at >= this.#view.byteLength) this.#fail();
      return this.#view.getUint8(this.#at++);
    }
    #tag() {
      let byte;
      do byte = this.#byte(); while (byte === 0);
      return String.fromCharCode(byte);
    }
    #varint() {
      let value = 0, scale = 1, byte;
      do {
        byte = this.#byte();
        value += (byte & 127) * scale;
        scale *= 128;
      } while (byte & 128);
      return value;
    }
    #take(count) {
      if (count > this.#view.byteLength - this.#at) this.#fail();
      const start = this.#at;
      this.#at += count;
      return start;
    }
    #bytes(count) {
      return new Uint8Array(this.#view.buffer, this.#view.byteOffset + this.#take(count), count);
    }
    #double() { return this.#view.getFloat64(this.#take(8), true); }
    #bigint() {
      const field = this.#varint(), length = Math.floor(field / 2);
      const start = this.#take(length);
      let value = 0n;
      for (let i = length - 1; i >= 0; i--) value = value << 8n | BigInt(this.#view.getUint8(start + i));
      return field % 2 ? -value : value;
    }
    #string(tag = this.#tag()) {
      if (tag === "S") return Buffer.from(this.#bytes(this.#varint())).toString("utf8");
      if (tag !== '"' && tag !== "c") this.#fail();
      return Buffer.from(this.#bytes(this.#varint())).toString(tag === "c" ? "utf16le" : "latin1");
    }
    #remember(value) { this.#objects.push(value); return value; }
    #properties(object, end) {
      for (let count = 0; ; count++) {
        const tag = this.#tag();
        if (tag === end) {
          if (this.#varint() !== count) this.#fail();
          return object;
        }
        const key = this.#read(tag);
        Object.defineProperty(object, key, {
          value: this.#read(), writable: true, enumerable: true, configurable: true,
        });
      }
    }
    #read(tag = this.#tag()) {
      switch (tag) {
        case "_": return undefined;
        case "0": return null;
        case "T": return true;
        case "F": return false;
        case "I": { const n = this.#varint(); return (n >>> 1) ^ -(n & 1); }
        case "U": return this.#varint();
        case "N": return this.#double();
        case "Z": return this.#bigint();
        case '"': case "c": case "S": return this.#string(tag);
        case "^": {
          const id = this.#varint();
          if (id >= this.#objects.length) this.#fail();
          return this.#withView(this.#objects[id]);
        }
        case "o": return this.#properties(this.#remember({}), "{");
        case "a": {
          const array = this.#remember(new Array(this.#varint()));
          this.#properties(array, "@");
          this.#varint();
          return array;
        }
        case "A": {
          const length = this.#varint();
          if (length > this.#view.byteLength - this.#at) this.#fail();
          const array = this.#remember(new Array(length));
          for (let i = 0; i < length; i++) {
            const next = this.#tag();
            if (next !== "-") array[i] = this.#read(next);
          }
          this.#properties(array, "$");
          this.#varint();
          return array;
        }
        case "D": return this.#remember(new Date(this.#double()));
        case "y": return this.#remember(Object(true));
        case "x": return this.#remember(Object(false));
        case "n": return this.#remember(Object(this.#double()));
        case "z": return this.#remember(Object(this.#bigint()));
        case "s": return this.#remember(Object(this.#string()));
        case "R": {
          const source = this.#string(), bits = this.#varint();
          return this.#remember(new RegExp(source,
            Object.keys(regexpFlags).filter((flag) => bits & regexpFlags[flag]).join("")));
        }
        case ";": {
          const map = this.#remember(new Map());
          for (let count = 0, next; ; count += 2) {
            if ((next = this.#tag()) === ":") {
              if (this.#varint() !== count) this.#fail();
              return map;
            }
            const key = this.#read(next);
            map.set(key, this.#read());
          }
        }
        case "'": {
          const set = this.#remember(new Set());
          for (let count = 0, next; ; count++) {
            if ((next = this.#tag()) === ",") {
              if (this.#varint() !== count) this.#fail();
              return set;
            }
            set.add(this.#read(next));
          }
        }
        case "B": case "~": {
          const length = this.#varint();
          const max = tag === "~" ? { maxByteLength: this.#varint() } : undefined;
          const buffer = new ArrayBuffer(length, max);
          new Uint8Array(buffer).set(this.#bytes(length));
          return this.#withView(this.#remember(buffer));
        }
        case "t": {
          const id = this.#varint();
          if (!this.#transferred.has(id)) this.#fail();
          return this.#withView(this.#remember(this.#transferred.get(id)));
        }
        case "r": return this.#error();
        case "\\": {
          const id = this.#objects.push(undefined) - 1;
          return (this.#objects[id] = this._readHostObject());
        }
        default: this.#fail();
      }
    }
    // An array buffer can be followed by a view of it.
    #withView(buffer) {
      if (!(buffer instanceof ArrayBuffer) || this.#at >= this.#view.byteLength ||
          this.#view.getUint8(this.#at) !== 86)
        return buffer;
      this.#at++;
      const subtag = String.fromCharCode(this.#byte());
      const offset = this.#varint(), length = this.#varint();
      this.#varint();
      const type = viewTypes.find(([, code]) => code && code === subtag);
      if (!type) this.#fail();
      const Type = globalThis[type[0]];
      return this.#remember(new Type(buffer, offset, length / (Type.BYTES_PER_ELEMENT ?? 1)));
    }
    #error() {
      const id = this.#objects.push(undefined) - 1;
      let Type = Error, message, stack, cause;
      for (;;) {
        const tag = String.fromCharCode(this.#varint());
        if (tag === ".") break;
        if (tag === "m") message = this.#string();
        else if (tag === "s") stack = this.#string();
        else if (tag === "c") cause = { cause: this.#read() };
        else {
          const name = Object.keys(errorTags).find((key) => errorTags[key] === tag);
          if (!name) this.#fail();
          Type = globalThis[name];
        }
      }
      const error = new Type(message, cause);
      Object.defineProperty(error, "stack", { value: stack, writable: true, configurable: true });
      return (this.#objects[id] = error);
    }

    readHeader() {
      if (this.#view.byteLength > this.#at && this.#view.getUint8(this.#at) === 255) {
        this.#at++;
        this.#version = this.#varint();
        if (this.#version > 15) throw Error("Unable to deserialize cloned data due to invalid or unsupported version.");
      }
      return true;
    }
    readValue() { return this.#read(); }
    getWireFormatVersion() { return this.#version; }
    transferArrayBuffer(id, buffer) { this.#transferred.set(uint32(id), buffer); }
    readUint32() { return this.#varint() >>> 0; }
    readUint64() {
      let value = 0n, shift = 0n, byte;
      do {
        byte = this.#byte();
        value |= BigInt(byte & 127) << shift;
        shift += 7n;
      } while (byte & 128);
      return [Number(value >> 32n & 0xffffffffn), Number(value & 0xffffffffn)];
    }
    readDouble() { return this.#double(); }
    _readRawBytes(length) { return this.#take(length); }
    readRawBytes(length) {
      const offset = this._readRawBytes(length);
      return Buffer.from(this.buffer.buffer, this.buffer.byteOffset + offset, length);
    }
  }

  class DefaultSerializer extends Serializer {
    constructor() {
      super();
      this._setTreatArrayBufferViewsAsHostObjects(true);
    }
    _writeHostObject(view) {
      const name = view.constructor === Buffer ? "Buffer" : typeOf(view);
      this.writeUint32(viewTypes.findIndex(([type]) => type === name));
      this.writeUint32(view.byteLength);
      this.writeRawBytes(new Uint8Array(view.buffer, view.byteOffset, view.byteLength));
    }
  }
  class DefaultDeserializer extends Deserializer {
    _readHostObject() {
      const name = viewTypes[this.readUint32()]?.[0];
      if (!name) throw Error("Unable to deserialize cloned data.");
      const length = this.readUint32();
      const start = this.buffer.byteOffset + this._readRawBytes(length);
      if (name === "Buffer") return Buffer.from(this.buffer.buffer, start, length);
      const Type = globalThis[name], size = Type.BYTES_PER_ELEMENT ?? 1;
      if (start % size === 0) return new Type(this.buffer.buffer, start, length / size);
      return new Type(this.buffer.buffer.slice(start, start + length), 0, length / size);
    }
  }
  function serialize(value) {
    const serializer = new DefaultSerializer();
    serializer.writeHeader();
    serializer.writeValue(value);
    return serializer.releaseBuffer();
  }
  function deserialize(buffer) {
    const deserializer = new DefaultDeserializer(buffer);
    deserializer.readHeader();
    return deserializer.readValue();
  }
  function getHeapStatistics() {
    const { heapCapacity = 0, heapSize = 0, extraMemorySize = 0 } = heapCall() ?? {};
    const total = Math.max(heapCapacity, heapSize), limit = totalMemory();
    return {
      total_heap_size: total, total_heap_size_executable: 0, total_physical_size: total,
      total_available_size: Math.max(0, limit - heapSize), used_heap_size: heapSize,
      heap_size_limit: limit, malloced_memory: 0, peak_malloced_memory: 0, does_zap_garbage: 0,
      number_of_native_contexts: 1, number_of_detached_contexts: 0, total_global_handles_size: 0,
      used_global_handles_size: 0, external_memory: extraMemorySize,
    };
  }
  const missing = (...names) =>
    Object.fromEntries(names.map((name) => [name.split(".").pop(), unsupported("v8." + name)]));
  return {
    Serializer, Deserializer, DefaultSerializer, DefaultDeserializer, serialize, deserialize,
    getHeapStatistics,
    isStringOneByteRepresentation(content) {
      validateString(content, "content");
      return /^[\0-\xff]*$/.test(content);
    },
    // Only the collector has an equivalent. Other V8 flags tune V8 itself, and
    // V8 ignores the ones it does not know.
    setFlagsFromString(text) {
      validateString(text, "flags");
      for (const [, no, name] of text.matchAll(/(?:^|\s)--?(no-?|no_)?([\w-]+)/g))
        if (/^expose[-_]gc$/.test(name)) flags.gc = !no;
    },
    // No coverage is ever collected, so there is nothing to write or stop.
    takeCoverage() {},
    stopCoverage() {},
    startupSnapshot: {
      isBuildingSnapshot: () => false,
      ...missing("startupSnapshot.addSerializeCallback", "startupSnapshot.addDeserializeCallback",
        "startupSnapshot.addAfterUserSerializeCallback", "startupSnapshot.setDeserializeMainFunction"),
    },
    promiseHooks: missing("promiseHooks.createHook", "promiseHooks.onInit", "promiseHooks.onBefore",
      "promiseHooks.onAfter", "promiseHooks.onSettled"),
    ...missing("cachedDataVersionTag", "getHeapSnapshot", "getHeapSpaceStatistics",
      "getHeapCodeStatistics", "getCppHeapStatistics", "writeHeapSnapshot",
      "queryObjects", "setHeapSnapshotNearHeapLimit", "GCProfiler", "startCpuProfile"),
  };
}
