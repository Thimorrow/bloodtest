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

    static isBuffer(value) {
      return value instanceof Buffer;
    }

    static byteLength(value, encoding) {
      if (isStorage(value) || ArrayBuffer.isView(value))
        return value.byteLength;
      if (typeof value !== "string")
        throw TypeError("Expected a string, ArrayBuffer or view");
      const chars = alphabet(encoding);
      if (!chars) return encoder.encode(value).length;
      if (chars === hex) return Math.floor(value.length / 2);
      // Like Node, estimate from the input length even for malformed data.
      const padding = value.endsWith("==") ? 2 : value.endsWith("=") ? 1 : 0;
      return Math.floor(((value.length - padding) * 3) / 4);
    }

    slice(start, end) {
      return this.subarray(start, end);
    }

    toString(encoding, start = 0, end = this.length) {
      const chars = alphabet(encoding);
      const bytes = this.subarray(Math.max(0, start), Math.max(0, end));
      if (!chars) return decoder.decode(bytes);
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
  return Buffer;
}
