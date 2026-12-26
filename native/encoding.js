function createEncoding() {
  return { encoder, decoder, atob, btoa };

  function invalidCharacter() {
    throw new DOMException("Invalid character", "InvalidCharacterError");
  }
  function btoa(input) {
    if (!arguments.length) throw TypeError("Expected a binary string");
    const text = `${input}`;
    const bytes = Buffer.alloc(text.length);
    for (let i = 0; i < text.length; i++) {
      const code = text.charCodeAt(i);
      if (code > 255) invalidCharacter();
      bytes[i] = code;
    }
    return bytes.toString("base64");
  }
  function atob(input) {
    if (!arguments.length) throw TypeError("Expected a base64 string");
    // Validate before using Buffer's more permissive base64 decoder.
    let text = `${input}`.replace(/[\t\n\f\r ]/g, "");
    if (text.length % 4 === 0) text = text.replace(/={1,2}$/, "");
    if (text.length % 4 === 1 || /[^A-Za-z0-9+/]/.test(text))
      invalidCharacter();
    const bytes = Buffer.from(text, "base64");
    let result = "";
    for (let i = 0; i < bytes.length; i += 4096)
      result += String.fromCharCode(...bytes.subarray(i, i + 4096));
    return result;
  }

  function utf8Length(source) {
    let size = 0;
    for (let i = 0; i < source.length; i++) {
      const cp = source.codePointAt(i);
      size += cp < 0x80 ? 1 : cp < 0x800 ? 2 : cp < 0x10000 ? 3 : 4;
      if (cp > 0xffff) i++;
    }
    return size;
  }
  function writeUTF8(source, dest) {
    let read = 0;
    let written = 0;
    while (read < source.length && written < dest.length) {
      let cp = source.codePointAt(read);
      if (cp >= 0xd800 && cp <= 0xdfff) cp = 0xfffd;
      if (cp < 0x80) dest[written++] = cp;
      else {
        const extra = cp < 0x800 ? 1 : cp < 0x10000 ? 2 : 3;
        if (written + extra >= dest.length) break;
        const lead = extra === 1 ? 0xc0 : extra === 2 ? 0xe0 : 0xf0;
        dest[written++] = lead | (cp >> (6 * extra));
        for (let shift = 6 * (extra - 1); shift >= 0; shift -= 6)
          dest[written++] = 0x80 | ((cp >> shift) & 63);
      }
      read += cp > 0xffff ? 2 : 1;
    }
    return { read, written };
  }
  function encoder() {
    return class TextEncoder {
      #encoding = "utf-8";
      get encoding() {
        return this.#encoding;
      }
      #source(value) {
        return `${value}`;
      }
      encode(input = "") {
        const source = this.#source(input);
        const bytes = new Uint8Array(utf8Length(source));
        writeUTF8(source, bytes);
        return bytes;
      }
      encodeInto(input, dest) {
        const source = this.#source(input);
        if (!(dest instanceof Uint8Array) || !ArrayBuffer.isView(dest))
          throw TypeError("Expected a Uint8Array destination");
        return writeUTF8(source, dest);
      }
    };
  }

  function asBytes(input) {
    if (ArrayBuffer.isView(input))
      return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
    if (
      input === undefined ||
      input instanceof ArrayBuffer ||
      (typeof SharedArrayBuffer !== "undefined" &&
        input instanceof SharedArrayBuffer)
    )
      return new Uint8Array(input);
    throw TypeError("Expected an ArrayBuffer or view");
  }
  function options(value) {
    if (value != null && Object(value) !== value)
      throw TypeError("Expected an options object");
    return value;
  }
  function decoder(loadTables) {
    const utf8 =
      /^[\t\n\f\r ]*(?:utf-?8|unicode-1-1-utf-8|unicode11utf8|(?:x-)?unicode20utf8)[\t\n\f\r ]*$/i;
    function canonical(name) {
      switch (name.toLowerCase().replace(/^[\t\n\f\r ]+|[\t\n\f\r ]+$/g, "")) {
        case "csunicode": case "iso-10646-ucs-2": case "ucs-2": case "unicode":
        case "unicodefeff": case "utf-16": case "utf-16le":
          return "utf-16le";
        case "unicodefffe": case "utf-16be":
          return "utf-16be";
        case "cp1251": case "x-cp1251": case "windows-1251":
          return "windows-1251";
        case "ascii": case "us-ascii": case "cp1252": case "x-cp1252":
        case "windows-1252": case "iso-8859-1": case "latin1":
          return "windows-1252";
        case "big5": case "big5-hkscs": case "cn-big5": case "csbig5": case "x-x-big5":
          return "big5";
        case "csshiftjis": case "ms932": case "ms_kanji": case "shift-jis":
        case "shift_jis": case "sjis": case "windows-31j": case "x-sjis":
          return "shift_jis";
        default: throw RangeError("Unsupported encoding: " + name);
      }
    }
    return class TextDecoder {
      #encoding = "utf-8";
      #fatal;
      #ignoreBOM;
      #pending;
      #table;
      constructor(label = "utf-8", opts) {
        const name = `${label}`;
        this.#fatal = !!options(opts)?.fatal;
        this.#ignoreBOM = !!opts?.ignoreBOM;
        if (!utf8.test(name)) {
          this.#encoding = canonical(name);
          if (this.#encoding === "utf-16le" || this.#encoding === "utf-16be") return;
          if (!loadTables) throw RangeError("Unsupported encoding: " + name);
          this.#table = loadTables()[this.#encoding];
        }
      }
      get encoding() {
        return this.#encoding;
      }
      get fatal() {
        return this.#fatal;
      }
      get ignoreBOM() {
        return this.#ignoreBOM;
      }
      decode(input = undefined, opts) {
        const bytes = asBytes(input);
        const stream = !!options(opts)?.stream;
        if (this.#table) return this.#legacy(bytes, stream);
        if (this.#encoding !== "utf-8") return this.#utf16(bytes, stream);
        const state = this.#pending ?? {
          needed: 0,
          lower: 0x80,
          upper: 0xbf,
          first: true,
        };
        this.#pending = stream ? state : undefined;
        let result = "";
        const points = [];
        for (let i = 0; i < bytes.length; i++) {
          const b = bytes[i];
          let cp;
          if (state.needed) {
            const valid = b >= state.lower && b <= state.upper;
            state.lower = 0x80;
            state.upper = 0xbf;
            if (valid) {
              state.cp = (state.cp << 6) | (b & 63);
              if (--state.needed) continue;
              cp = state.cp;
            } else {
              // Replace the valid prefix, then retry this byte as a lead.
              state.needed = 0;
              i--;
            }
          } else if (b < 0x80) cp = b;
          else if (b >= 0xc2 && b <= 0xf4) {
            state.needed = b < 0xe0 ? 1 : b < 0xf0 ? 2 : 3;
            state.cp = b & (63 >> state.needed);
            // Exclude overlong sequences, surrogates and values above U+10FFFF.
            if (b === 0xe0) state.lower = 0xa0;
            if (b === 0xed) state.upper = 0x9f;
            if (b === 0xf0) state.lower = 0x90;
            if (b === 0xf4) state.upper = 0x8f;
            continue;
          }
          if (cp === undefined) cp = this.#invalid();
          if (state.first) {
            state.first = false;
            if (cp === 0xfeff && !this.#ignoreBOM) continue;
          }
          points.push(cp);
          if (points.length === 4096) {
            result += String.fromCodePoint(...points);
            points.length = 0;
          }
        }
        if (!stream && state.needed) points.push(this.#invalid());
        return result + String.fromCodePoint(...points);
      }
      #utf16(bytes, stream) {
        const little = this.#encoding === "utf-16le";
        let { byte, high, first } = this.#pending ?? { first: true };
        let carriedHigh = high !== undefined;
        // Only a successful decode can already have consumed the stream's BOM.
        this.#pending = stream ? { first } : undefined;
        let result = "";
        const units = [];
        for (let i = 0; i < bytes.length; i++) {
          if (byte === undefined) {
            byte = bytes[i];
            continue;
          }
          let unit = little ? byte | (bytes[i] << 8) : (byte << 8) | bytes[i];
          if (units.length >= 4096) {
            result += String.fromCharCode(...units);
            units.length = 0;
          }
          const low = unit >= 0xdc00 && unit <= 0xdfff;
          if (high !== undefined) {
            // A non-trailing unit starts the next character. After a fatal
            // split-pair error Node's streaming decoder retains its first byte
            // only if the leading surrogate started in an earlier chunk.
            if (!low && carriedHigh && stream && this.#fatal) this.#pending.byte = byte;
            units.push(low ? high : this.#invalid());
            high = undefined;
            first = false;
          } else if (low) {
            unit = this.#invalid();
          }
          byte = undefined;
          if (unit >= 0xd800 && unit <= 0xdbff) {
            high = unit;
            carriedHigh = i === 0;
            continue;
          }
          if (first) {
            first = false;
            if (unit === 0xfeff && !this.#ignoreBOM) continue;
          }
          units.push(unit);
        }
        if (stream) this.#pending = { byte, high, first };
        // A high surrogate followed by one dangling byte is one incomplete
        // prefix, not two independent decoding failures.
        else if (byte !== undefined || high !== undefined) units.push(this.#invalid());
        return result + String.fromCharCode(...units);
      }
      #legacy(bytes, stream) {
        const { singles, trails } = this.#table;
        let row = this.#pending;
        this.#pending = undefined;
        let out = "";
        for (let i = 0; i < bytes.length; i++) {
          const b = bytes[i];
          let char;
          if (row) {
            char = row[b];
            row = undefined;
            if (char === "\uffff") {
              // The invalid prefix ends before this byte. Reprocess it.
              i--;
              char = "\ufffd";
            }
          } else {
            char = singles[b];
            if (char === "\uffff") {
              row = trails[b];
              continue;
            }
          }
          if (char === "\ufffd") this.#invalid();
          out += char;
        }
        if (stream) this.#pending = row;
        else if (row) out += String.fromCharCode(this.#invalid());
        return out;
      }
      #invalid() {
        if (this.#fatal)
          throw Object.assign(
            TypeError("The encoded data was not valid for encoding " + this.#encoding),
            { code: "ERR_ENCODING_INVALID_ENCODED_DATA" },
          );
        return 0xfffd;
      }
    };
  }
}
