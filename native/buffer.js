function createBuffer() {
  const encoder = new TextEncoder();
  const decoder = new TextDecoder("utf-8", { ignoreBOM: true });
  const hex = "0123456789abcdef";
  const base = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
  const base64 = base + "+/";
  const base64url = base + "-_";

  function alphabet(encoding = "utf8") {
    switch (encoding.toLowerCase()) {
      case "utf8":
      case "utf-8":
        return "";
      case "ascii":
        return "ascii";
      case "binary":
      case "latin1":
        return "latin1";
      case "ucs2":
      case "ucs-2":
      case "utf16le":
      case "utf-16le":
        return "utf16le";
      case "hex":
        return hex;
      case "base64":
        return base64;
      case "base64url":
        return base64url;
      default:
        throw TypeError("Unsupported Buffer encoding: " + encoding);
    }
  }

  function isStorage(value) {
    return (
      value instanceof ArrayBuffer ||
      (typeof SharedArrayBuffer !== "undefined" &&
        value instanceof SharedArrayBuffer)
    );
  }

  function decode(text, chars) {
    if (!chars) return new Buffer(encoder.encode(text).buffer);
    if (chars === "latin1" || chars === "ascii" || chars === "utf16le") {
      const wide = chars === "utf16le";
      const out = new Buffer(text.length * (wide ? 2 : 1));
      for (let i = 0, j = 0; i < text.length; i++) {
        const code = text.charCodeAt(i);
        out[j++] = code;
        if (wide) out[j++] = code >> 8;
      }
      return out;
    }
    const width = chars === hex ? 4 : 6;
    const out = new Buffer(Math.floor((text.length * width) / 8));
    let bits = 0,
      pending = 0,
      written = 0;
    for (let i = 0; i < text.length; i++) {
      const c = String.fromCharCode(text.charCodeAt(i) & 255);
      let digit;
      if (chars === hex) {
        digit = hex.indexOf(c.toLowerCase());
        if (digit < 0) break;
      } else {
        // Node accepts both alphabets, skips junk and stops at padding.
        if (c === "=") break;
        digit = c === "-" ? 62 : c === "_" ? 63 : base64.indexOf(c);
        if (digit < 0) continue;
      }
      pending = (pending << width) | digit;
      bits += width;
      if (bits >= 8) {
        bits -= 8;
        out[written++] = pending >> bits;
      }
    }
    return written === out.length ? out : out.subarray(0, written);
  }

  function checkRange(bytes, offset, length) {
    if (typeof length !== "number" || typeof offset !== "number")
      throw Object.assign(TypeError("Expected numeric offset and byteLength"), {
        code: "ERR_INVALID_ARG_TYPE",
      });
    if (!Number.isInteger(length) || length < 1 || length > 6)
      throw Object.assign(RangeError("Invalid byteLength"), { code: "ERR_OUT_OF_RANGE" });
    if (length > bytes.length)
      throw Object.assign(RangeError("Attempt to access memory outside buffer bounds"), {
        code: "ERR_BUFFER_OUT_OF_BOUNDS",
      });
    if (!Number.isInteger(offset) || offset < 0 || offset > bytes.length - length)
      throw Object.assign(RangeError("Invalid offset"), { code: "ERR_OUT_OF_RANGE" });
  }

  function writeInteger(bytes, value, offset, length, little, signed) {
    value = +value;
    checkRange(bytes, offset, length);
    const modulus = 2 ** (length * 8);
    const bound = signed ? modulus / 2 : modulus;
    if (value < (signed ? -bound : 0) || value > bound - 1)
      throw Object.assign(RangeError("Invalid integer value"), { code: "ERR_OUT_OF_RANGE" });
    value = Math.trunc(value);
    if (value < 0) value += modulus;
    for (let i = 0; i < length; i++) {
      bytes[offset + (little ? i : length - 1 - i)] = value;
      value = Math.floor(value / 256);
    }
    return offset + length;
  }

  function readInteger(bytes, offset, length, little, signed) {
    checkRange(bytes, offset, length);
    // Multiplication keeps the high bits of 40- and 48-bit readings.
    let value = 0;
    for (let i = 0; i < length; i++)
      value = value * 256 + bytes[offset + (little ? length - 1 - i : i)];
    if (signed && value >= 2 ** (length * 8 - 1)) value -= 2 ** (length * 8);
    return value;
  }

  function search(bytes, value, offset, encoding, reverse) {
    if (typeof offset === "string") {
      encoding = offset;
      offset = undefined;
    }
    let start = Math.trunc(+offset);
    if (Number.isNaN(start)) start = reverse ? bytes.length : 0;
    if (start < 0) start += bytes.length;
    const seek = reverse ? Uint8Array.prototype.lastIndexOf : Uint8Array.prototype.indexOf;
    if (typeof value === "number") {
      if (reverse && start < 0) return -1;
      return seek.call(bytes, value & 255, Math.max(0, start));
    }
    if (typeof value === "string") value = Buffer.from(value, encoding);
    if (!(value instanceof Uint8Array))
      throw TypeError("Expected a number, string, Buffer or Uint8Array");
    if (!value.length) return Math.min(bytes.length, Math.max(0, start));
    const wide = typeof encoding === "string" && /^(ucs-?2|utf-?16le)$/i.test(encoding);
    const last = bytes.length - value.length;
    let pos = reverse ? Math.min(last, start) : Math.max(0, start);
    if (wide) pos -= pos % 2;
    while (pos >= 0 && pos <= last) {
      pos = seek.call(bytes, value[0], pos);
      if (pos < 0 || pos > last) break;
      if (!wide || pos % 2 === 0) {
        let i = 1;
        while (i < value.length && bytes[pos + i] === value[i]) i++;
        if (i === value.length) return pos;
      }
      pos += reverse ? -1 : 1;
    }
    return -1;
  }

  class Buffer extends Uint8Array {
    static from(value, encodingOrOffset, length) {
      if (typeof value === "string")
        return decode(value, alphabet(encodingOrOffset || "utf8"));
      if (isStorage(value))
        return new Buffer(value, encodingOrOffset, length < 0 ? 0 : length);
      if (Array.isArray(value) || ArrayBuffer.isView(value))
        return new Buffer(value);
      throw TypeError("Expected a string, array, ArrayBuffer or view");
    }

    static alloc(size, fill = 0, encoding) {
      if (typeof size !== "number") throw TypeError("Expected a numeric size");
      if (!Number.isFinite(size) || size < 0)
        throw RangeError("Invalid Buffer size");
      const out = new Buffer(size);
      if (typeof fill === "number") return fill === 0 ? out : out.fill(fill);
      if (fill === "" || !out.length) return out;
      let pattern;
      if (typeof fill === "string") pattern = Buffer.from(fill, encoding);
      else if (ArrayBuffer.isView(fill))
        pattern = new Uint8Array(fill.buffer, fill.byteOffset, fill.byteLength);
      else throw TypeError("Expected a number, string or view for Buffer fill");
      if (!pattern.length) throw TypeError("Invalid Buffer fill");
      for (let i = 0; i < out.length; i++) out[i] = pattern[i % pattern.length];
      return out;
    }

    // JavaScriptCore zeroes its backing stores. Never expose a previous
    // allocation from another test through either Node allocator.
    static allocUnsafe(size) {
      return Buffer.alloc(size);
    }

    static allocUnsafeSlow(size) {
      return Buffer.alloc(size);
    }

    static isBuffer(value) {
      return value instanceof Buffer;
    }

    static isEncoding(name) {
      if (typeof name !== "string" || !name) return false;
      try {
        alphabet(name);
        return true;
      } catch {
        return false;
      }
    }

    static concat(list, length) {
      if (!Array.isArray(list)) throw TypeError("Expected an array of buffers");
      if (!list.length) return Buffer.alloc(0);
      if (length !== undefined) {
        if (typeof length !== "number") throw TypeError("Expected a numeric length");
        if (!Number.isSafeInteger(length) || length < 0 || length > 0xffffffff)
          throw RangeError("Invalid buffer length");
      }
      let total = 0;
      for (const item of list) {
        if (!(item instanceof Uint8Array)) throw TypeError("Expected Uint8Array or Buffer");
        total += item.length;
      }
      const result = Buffer.alloc(length ?? total);
      let offset = 0;
      for (const item of list) {
        const remaining = result.length - offset;
        if (!remaining) break;
        result.set(item.length <= remaining ? item : item.subarray(0, remaining), offset);
        offset += Math.min(item.length, remaining);
      }
      return result;
    }

    static compare(a, b) {
      if (!(a instanceof Uint8Array) || !(b instanceof Uint8Array))
        throw TypeError("Expected Uint8Array or Buffer");
      for (let i = 0, n = Math.min(a.length, b.length); i < n; i++)
        if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
      return Math.sign(a.length - b.length);
    }

    equals(other) {
      return Buffer.compare(this, other) === 0;
    }

    toJSON() {
      return { type: "Buffer", data: Array.from(this) };
    }

    static byteLength(value, encoding) {
      if (isStorage(value) || ArrayBuffer.isView(value))
        return value.byteLength;
      if (typeof value !== "string")
        throw TypeError("Expected a string, ArrayBuffer or view");
      const chars = alphabet(encoding);
      if (!chars) return encoder.encode(value).length;
      if (chars === "latin1" || chars === "ascii") return value.length;
      if (chars === "utf16le") return value.length * 2;
      if (chars === hex) return Math.floor(value.length / 2);
      // Like Node, estimate from the input length even for malformed data.
      const padding = value.endsWith("==") ? 2 : value.endsWith("=") ? 1 : 0;
      return Math.floor(((value.length - padding) * 3) / 4);
    }

    slice(start, end) {
      return this.subarray(start, end);
    }

    indexOf(value, offset, encoding) {
      return search(this, value, offset, encoding, false);
    }
    lastIndexOf(value, offset, encoding) {
      return search(this, value, offset, encoding, true);
    }
    includes(value, offset, encoding) {
      return this.indexOf(value, offset, encoding) !== -1;
    }

    copy(target, at = 0, start = 0, end = this.length) {
      if (!(target instanceof Uint8Array)) throw TypeError("Expected Uint8Array or Buffer");
      at = Math.trunc(Number(at)) || 0;
      start = Math.trunc(Number(start)) || 0;
      end = Math.trunc(Number(end)) || 0;
      if (at < 0 || start < 0 || start > this.length || end < 0)
        throw RangeError("Invalid buffer copy range");
      const length = Math.min(target.length - at, this.length - start, end - start);
      if (length <= 0) return 0;
      // TypedArray.set handles both overlapping and disjoint views.
      target.set(this.subarray(start, start + length), at);
      return length;
    }

    write(text, offset = 0, length, encoding) {
      if (typeof text !== "string") throw TypeError("Expected text to write");
      if (typeof offset === "string" && length === undefined) {
        encoding = offset;
        offset = 0;
      } else if (typeof length === "string") {
        encoding = length;
        length = undefined;
      }
      if (length === undefined) length = this.length - offset;
      if (typeof offset !== "number" || typeof length !== "number")
        throw TypeError("Expected numeric offset and length");
      if (!Number.isInteger(offset) || offset < 0 || offset > this.length ||
          !Number.isInteger(length) || length < 0 || length > this.length)
        throw RangeError("Invalid write range");
      const target = this.subarray(offset, offset + length);
      const chars = alphabet(encoding || "utf8");
      if (!chars) return encoder.encodeInto(text, target).written;
      const bytes = decode(text, chars);
      let n = Math.min(bytes.length, target.length);
      if (chars === "utf16le") n -= n % 2;
      target.set(bytes.subarray(0, n));
      return n;
    }

    toString(encoding, start = 0, end = this.length) {
      const chars = alphabet(encoding);
      const bytes = this.subarray(Math.max(0, start), Math.max(0, end));
      if (!chars) return decoder.decode(bytes);
      if (chars === "ascii" || chars === "latin1" || chars === "utf16le") {
        // Node treats UTF-16 as raw code units here. Preserve lone
        // surrogates and discard an unmatched final byte.
        let text = "";
        if (chars === "utf16le") {
          for (let i = 0; i + 1 < bytes.length; i += 2)
            text += String.fromCharCode(bytes[i] | (bytes[i + 1] << 8));
        } else {
          const mask = chars === "ascii" ? 127 : 255;
          for (const byte of bytes) text += String.fromCharCode(byte & mask);
        }
        return text;
      }
      const width = chars === hex ? 4 : 6;
      let bits = 0,
        pending = 0,
        result = "";
      for (const byte of bytes) {
        pending = (pending << 8) | byte;
        bits += 8;
        while (bits >= width) {
          bits -= width;
          result += chars[(pending >> bits) & (chars.length - 1)];
        }
      }
      if (bits) result += chars[(pending << (width - bits)) & 63];
      if (chars === base64 && bits) result += bits === 2 ? "==" : "=";
      return result;
    }
  }
  // Node's encoding-specific slice methods take byte offsets. They are
  // stricter than toString() for non-empty ranges past the end of a view.
  function sliceIndex(value, fallback) {
    if (value === undefined) return fallback;
    const index = Math.trunc(value) || 0;
    if (index < 0)
      throw Object.assign(RangeError("Index out of range"), { code: "ERR_OUT_OF_RANGE" });
    // The host converts both bounds to signed 64-bit integers first.
    return Math.min(index, 2 ** 63);
  }
  const decodeSlice = Buffer.prototype.toString;
  for (const encoding of ["utf8", "ucs2", "ascii", "latin1", "hex", "base64", "base64url"]) {
    Buffer.prototype[encoding + "Slice"] = function (start, end) {
      if (!ArrayBuffer.isView(this))
        throw Object.assign(TypeError("argument must be a buffer"), { code: "ERR_INVALID_ARG_TYPE" });
      const length = this.byteLength;
      if (!length) return "";
      start = sliceIndex(start, 0);
      end = sliceIndex(end, length);
      if (end <= start) return "";
      if (end > length)
        throw Object.assign(RangeError("Index out of range"), { code: "ERR_OUT_OF_RANGE" });
      const bytes = this instanceof Uint8Array
        ? this
        : new Uint8Array(this.buffer, this.byteOffset, length);
      return decodeSlice.call(bytes, encoding, start, end);
    };
  }
  for (const signed of [false, true])
    for (const little of [false, true]) {
      const base = signed ? "readInt" : "readUInt";
      const order = little ? "LE" : "BE";
      for (const size of [0, 1, 2, 4]) {
        if (size === 1 && little) continue;
        const name = base + (size ? size * 8 : "") + (size === 1 ? "" : order);
        const fn = size
          ? function (offset = 0) { return readInteger(this, offset, size, little, signed); }
          : function (offset, length) { return readInteger(this, offset, length, little, signed); };
        const writer = size
          ? function (value, offset = 0) { return writeInteger(this, value, offset, size, little, signed); }
          : function (value, offset, length) { return writeInteger(this, value, offset, length, little, signed); };
        for (const [key, value] of [[name, fn], [name.replace("read", "write"), writer]]) {
          Object.defineProperty(value, "name", { value: key });
          const descriptor = { value, writable: true, configurable: true };
          Object.defineProperty(Buffer.prototype, key, descriptor);
          if (!signed)
            Object.defineProperty(Buffer.prototype, key.replace("UInt", "Uint"), descriptor);
        }
      }
    }
  // Node exposes its static Buffer API as enumerable own properties.
  // Wrappers such as safer-buffer copy these methods before decoding text.
  for (const key of ["from", "alloc", "allocUnsafe", "allocUnsafeSlow", "isBuffer",
    "isEncoding", "concat", "compare", "byteLength"])
    Object.defineProperty(Buffer, key, { enumerable: true });
  return Buffer;
}
