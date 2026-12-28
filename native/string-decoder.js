// Readable streams and the standalone module use the same chunk boundaries.
function createStringDecoder({ failure, invalidType }, Buffer) {
  // Chunks and encodings. Buffer decides which encodings it can convert and
  // throws for the others.
  const encodings = {
    utf8: "utf8",
    "utf-8": "utf8",
    ucs2: "utf16le",
    "ucs-2": "utf16le",
    utf16le: "utf16le",
    "utf-16le": "utf16le",
    latin1: "latin1",
    binary: "latin1",
    base64: "base64",
    base64url: "base64url",
    hex: "hex",
    ascii: "ascii",
  };
  function encodingName(value) {
    const key = String(value).toLowerCase();
    if (typeof value !== "string" || !Object.hasOwn(encodings, key))
      throw failure(
        TypeError,
        "ERR_UNKNOWN_ENCODING",
        "Unknown encoding: " + value,
      );
    return encodings[key];
  }
  function toBuffer(view) {
    return Buffer.isBuffer(view)
      ? view
      : Buffer.from(view.buffer, view.byteOffset, view.byteLength);
  }

  // Older libraries such as iconv-lite 0.4 call StringDecoder on an object of
  // their own. Returning that object installs the private state on it.
  class Receiver {
    constructor(self) { return self; }
  }
  class Decoder extends Receiver {
    #tail = Buffer.alloc(4);
    #total = 0;
    #used = 0;
    #mode;

    constructor(self, label) {
      super(self);
      this.encoding = this.#mode = label == null || label === "" ? "utf8" : encodingName(label);
    }
    get lastNeed() { return this.#total - this.#used; }
    get lastTotal() { return this.#total; }
    get lastChar() { return this.#tail.subarray(); }

    #flush() {
      const n = this.#used;
      this.#total = this.#used = 0;
      return this.#tail.toString(this.#mode, 0, n);
    }
    write(chunk) {
      if (typeof chunk === "string") return chunk;
      if (!ArrayBuffer.isView(chunk))
        throw invalidType("buf", "an instance of Buffer, TypedArray, or DataView", chunk);
      const bytes = toBuffer(chunk);
      const utf8 = this.#mode === "utf8";
      let start = 0, end = bytes.length, prefix = "";
      // Complete a pending unit first. An unexpected UTF-8 lead byte
      // starts a new unit, so leave it for the decoder below.
      if (this.#used) {
        while (this.#used < this.#total) {
          if (start === end) return "";
          if (utf8 && (bytes[start] & 0xc0) !== 0x80) break;
          this.#tail[this.#used++] = bytes[start++];
        }
        prefix = this.#flush();
      }
      if (start === end) return prefix;
      if (utf8) {
        let i = end - 1;
        while (i > start && end - i < 4 && (bytes[i] & 0xc0) === 0x80) i--;
        const lead = bytes[i];
        const size = (lead & 0xe0) === 0xc0 ? 2 :
          (lead & 0xf0) === 0xe0 ? 3 : (lead & 0xf8) === 0xf0 ? 4 : 0;
        if (size > end - i) {
          this.#total = size;
          end = i;
        }
      } else if (this.#mode === "utf16le") {
        if ((end - start) % 2) {
          this.#total = 2;
          end--;
        } else if ((bytes[end - 1] & 0xfc) === 0xd8) {
          this.#total = 4;
          end -= 2;
        }
      } else if (this.#mode === "base64" || this.#mode === "base64url") {
        const trailing = (end - start) % 3;
        if (trailing) {
          this.#total = 3;
          end -= trailing;
        }
      }
      // Never retain the producer's chunk, which may be reused or detached.
      if (end < bytes.length) {
        this.#used = bytes.length - end;
        this.#tail.set(bytes.subarray(end));
      }
      return prefix + bytes.toString(this.#mode, start, end);
    }
    end(chunk) {
      const result = chunk === undefined ? "" : this.write(chunk);
      return this.#used ? result + this.#flush() : result;
    }
    text(chunk, offset) {
      this.#total = this.#used = 0;
      return this.write(chunk.slice(offset));
    }
  }
  function StringDecoder(encoding) {
    new Decoder(this, encoding);
  }
  const { constructor: _, ...methods } = Object.getOwnPropertyDescriptors(Decoder.prototype);
  Object.defineProperties(StringDecoder.prototype, methods);
  return { StringDecoder, encodingName, toBuffer };
}
