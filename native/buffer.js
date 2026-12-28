// node:buffer, ported from Node.js lib/buffer.js and lib/internal/buffer.js.
// The functions above "Ported" replace the C++ bindings in src/node_buffer.cc.
function createBuffer(primordials, internals, host) {
  const {
    Array, ArrayBufferIsView, ArrayIsArray, ArrayPrototypeForEach, BigInt, Float32Array,
    Float64Array, MathFloor, MathMax, MathMin, MathTrunc, Number, NumberIsInteger, NumberIsNaN,
    NumberMAX_SAFE_INTEGER, NumberMIN_SAFE_INTEGER, ObjectDefineProperty,
    ObjectPrototypeHasOwnProperty, ObjectSetPrototypeOf, RegExpPrototypeSymbolReplace,
    StringPrototypeCharCodeAt, StringPrototypeSlice, StringPrototypeToLowerCase,
    StringPrototypeTrim, SymbolSpecies, SymbolToPrimitive, TypedArrayPrototypeFill,
    TypedArrayPrototypeGetBuffer, TypedArrayPrototypeGetByteLength,
    TypedArrayPrototypeGetByteOffset, TypedArrayPrototypeGetLength, TypedArrayPrototypeIndexOf, TypedArrayPrototypeLastIndexOf, TypedArrayPrototypeSet,
    TypedArrayPrototypeSubarray, Uint8Array, Uint8ArrayPrototype,
  } = primordials;
  const {
    ERR_BUFFER_OUT_OF_BOUNDS, ERR_INVALID_ARG_TYPE, ERR_INVALID_ARG_VALUE, ERR_INVALID_BUFFER_SIZE,
    ERR_OUT_OF_RANGE, ERR_UNKNOWN_ENCODING,
  } = internals.codes;
  const { validateArray, validateBuffer, validateInteger, validateNumber, validateString } = internals;
  const { isAnyArrayBuffer, isTypedArray, isUint8Array } = host.types;
  const isArrayBufferView = ArrayBufferIsView;
  // Arguments are checked against Node's limit. The constants report the engine's.
  const kMaxLength = NumberMAX_SAFE_INTEGER;
  const limits = { bytes: 0xffffffff, characters: 0x7fffffff };
  const validateOffset = (value, name, min = 0, max = kMaxLength) => validateInteger(value, name, min, max);
  const customInspectSymbol = Symbol.for('nodejs.util.inspect.custom');
  const encoder = new TextEncoder(), decoder = new TextDecoder('utf-8', { ignoreBOM: true });

  function normalizeEncoding(encoding) {
    if (encoding == null || encoding === '') return 'utf8';
    switch (StringPrototypeToLowerCase(`${encoding}`)) {
      case 'utf8': case 'utf-8': return 'utf8';
      case 'ucs2': case 'ucs-2': case 'utf16le': case 'utf-16le': return 'utf16le';
      case 'latin1': case 'binary': return 'latin1';
      case 'base64': return 'base64';
      case 'base64url': return 'base64url';
      case 'hex': return 'hex';
      case 'ascii': return 'ascii';
    }
  }
  const bytesOf = (view) => isUint8Array(view) ? view
    : new Uint8Array(view.buffer, view.byteOffset, view.byteLength);
  function bufferArgument(value) {
    if (!ArrayBufferIsView(value)) throw typeError('argument must be a buffer');
  }
  const typeError = (message) => Object.assign(TypeError(message), { code: 'ERR_INVALID_ARG_TYPE' });

  // JavaScriptCore zeroes its backing stores and no part of the pool is used
  // twice, so an unsafe buffer never shows data of another test.
  const createUnsafeBuffer = (size) => new FastBuffer(size);

  function byteLengthUtf8(text) {
    let size = 0;
    for (let i = 0; i < text.length; i++) {
      const code = StringPrototypeCharCodeAt(text, i);
      if (code < 0x80) size++;
      else if (code < 0x800) size += 2;
      else {
        size += 3;
        // A valid pair takes four bytes.
        if (code >= 0xd800 && code < 0xdc00) {
          const next = StringPrototypeCharCodeAt(text, i + 1);
          if (next >= 0xdc00 && next < 0xe000) { size++; i++; }
        }
      }
    }
    return size;
  }

  // Each encoder writes whole characters into bytes and returns their size.
  const hexDigit = (code) => code >= 48 && code <= 57 ? code - 48
    : (code |= 32) >= 97 && code <= 102 ? code - 87 : -1;
  // Node reads both alphabets, skips other characters and stops at padding. Like
  // for hex, it only looks at the low byte of each character.
  function base64Digit(code) {
    if (code >= 65 && code <= 90) return code - 65;
    if (code >= 97 && code <= 122) return code - 71;
    if (code >= 48 && code <= 57) return code + 4;
    return code === 43 || code === 45 ? 62 : code === 47 || code === 95 ? 63 : -1;
  }
  function writeBase64(bytes, text) {
    let bits = 0, pending = 0, written = 0;
    for (let i = 0; i < text.length && written < bytes.length; i++) {
      const code = StringPrototypeCharCodeAt(text, i) & 255;
      if (code === 61) break;
      const digit = base64Digit(code);
      if (digit < 0) continue;
      pending = ((pending << 6) | digit) & 0xffff;
      bits += 6;
      if (bits >= 8) bytes[written++] = pending >> (bits -= 8);
    }
    return written;
  }
  function writeLatin1(bytes, text) {
    const length = MathMin(bytes.length, text.length);
    for (let i = 0; i < length; i++) bytes[i] = StringPrototypeCharCodeAt(text, i);
    return length;
  }
  const writers = {
    utf8: (bytes, text) => encoder.encodeInto(text, bytes).written,
    latin1: writeLatin1, ascii: writeLatin1, base64: writeBase64, base64url: writeBase64,
    utf16le(bytes, text) {
      const length = MathMin(bytes.length >>> 1, text.length);
      for (let i = 0; i < length; i++) {
        const code = StringPrototypeCharCodeAt(text, i);
        bytes[2 * i] = code;
        bytes[2 * i + 1] = code >> 8;
      }
      return 2 * length;
    },
    hex(bytes, text) {
      const length = MathMin(bytes.length, text.length >>> 1);
      for (let i = 0; i < length; i++) {
        const high = hexDigit(StringPrototypeCharCodeAt(text, 2 * i) & 255);
        const low = hexDigit(StringPrototypeCharCodeAt(text, 2 * i + 1) & 255);
        if (high < 0 || low < 0) return i;
        bytes[i] = high * 16 + low;
      }
      return length;
    },
  };
  // C++ converts an index to a signed 64-bit integer.
  function arrayIndex(value, fallback) {
    if (value === undefined) return fallback;
    const index = MathTrunc(value) || 0;
    if (index < 0) throw Object.assign(RangeError('Index out of range'), { code: 'ERR_OUT_OF_RANGE' });
    return MathMin(index, 2 ** 63);
  }
  const writer = (encoding) => (buf, string, offset, length) => {
    bufferArgument(buf);
    if (typeof string !== 'string') throw typeError('argument must be a string');
    offset = arrayIndex(offset, 0);
    if (offset > buf.byteLength) throw new ERR_BUFFER_OUT_OF_BOUNDS('offset');
    length = MathMin(buf.byteLength - offset, arrayIndex(length, buf.byteLength - offset));
    if (length === 0) return 0;
    return writers[encoding](new Uint8Array(buf.buffer, buf.byteOffset + offset, length), string);
  };
  const utf8WriteStatic = writer('utf8'), latin1WriteStatic = writer('latin1');
  const asciiWriteStatic = writer('ascii'), ucs2Write = writer('utf16le'), hexWrite = writer('hex');
  const base64Write = writer('base64'), base64urlWrite = writer('base64url');

  const digits = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
  const codes = (bytes, mask) => {
    let text = '';
    for (let i = 0; i < bytes.length; i++) text += String.fromCharCode(bytes[i] & mask);
    return text;
  };
  function base64Text(bytes, alphabet, padding) {
    let text = '', i = 0;
    for (; i + 2 < bytes.length; i += 3) {
      const word = bytes[i] << 16 | bytes[i + 1] << 8 | bytes[i + 2];
      text += alphabet[word >> 18] + alphabet[word >> 12 & 63] + alphabet[word >> 6 & 63] + alphabet[word & 63];
    }
    const left = bytes.length - i;
    if (left) {
      const word = bytes[i] << 16 | (left > 1 ? bytes[i + 1] << 8 : 0);
      text += alphabet[word >> 18] + alphabet[word >> 12 & 63];
      text += left > 1 ? alphabet[word >> 6 & 63] + padding : padding + padding;
    }
    return text;
  }
  const readers = {
    utf8: (bytes) => decoder.decode(bytes),
    latin1: (bytes) => codes(bytes, 255),
    ascii: (bytes) => codes(bytes, 127),
    base64: (bytes) => base64Text(bytes, digits + '+/', '='),
    base64url: (bytes) => base64Text(bytes, digits + '-_', ''),
    // Raw code units. Lone surrogates survive and an odd last byte does not.
    utf16le(bytes) {
      let text = '';
      for (let i = 0; i + 1 < bytes.length; i += 2) text += String.fromCharCode(bytes[i] | bytes[i + 1] << 8);
      return text;
    },
    hex(bytes) {
      const chars = '0123456789abcdef';
      let text = '';
      for (let i = 0; i < bytes.length; i++) text += chars[bytes[i] >> 4] + chars[bytes[i] & 15];
      return text;
    },
  };
  const slicer = (encoding) => (buf, start, end) => {
    bufferArgument(buf);
    const length = buf.byteLength;
    if (length === 0) return '';
    start = arrayIndex(start, 0);
    end = arrayIndex(end, length);
    if (end <= start) return '';
    if (end > length) throw Object.assign(RangeError('Index out of range'), { code: 'ERR_OUT_OF_RANGE' });
    return readers[encoding](new Uint8Array(buf.buffer, buf.byteOffset + start, end - start));
  };
  const utf8Slice = slicer('utf8'), latin1Slice = slicer('latin1'), asciiSlice = slicer('ascii');
  const ucs2Slice = slicer('utf16le'), hexSlice = slicer('hex');
  const base64Slice = slicer('base64'), base64urlSlice = slicer('base64url');

  function compareRange(a, b, aStart, bStart, aEnd, bEnd) {
    const length = MathMin(aEnd - aStart, bEnd - bStart);
    for (let i = 0; i < length; i++) {
      const difference = a[aStart + i] - b[bStart + i];
      if (difference) return difference < 0 ? -1 : 1;
    }
    return Math.sign(aEnd - aStart - (bEnd - bStart));
  }
  const _compare = (a, b) => {
    a = bytesOf(a);
    return compareRange(a, b, 0, 0, a.length, b.length);
  };
  function compareOffset(source, target, targetStart, sourceStart, targetEnd, sourceEnd) {
    for (const [name, start, length] of [['source', sourceStart, source.length], ['target', targetStart, target.length]])
      if (start > length)
        throw Object.assign(RangeError(`The value of "${name}Start" is out of range.`), { code: 'ERR_OUT_OF_RANGE' });
    return compareRange(source, target, sourceStart, targetStart, sourceEnd, targetEnd);
  }
  function _copy(source, target, targetStart, sourceStart, length) {
    TypedArrayPrototypeSet(bytesOf(target),
      new Uint8Array(source.buffer, source.byteOffset + sourceStart, length), targetStart);
  }
  function bindingFill(buf, value, start, end, encoding) {
    if (start > end || end > buf.byteLength) return -2;
    const target = new Uint8Array(buf.buffer, buf.byteOffset + start, end - start);
    let written;
    if (ArrayBufferIsView(value)) {
      const source = bytesOf(value);
      written = MathMin(source.length, target.length);
      TypedArrayPrototypeSet(target, new Uint8Array(source.buffer, source.byteOffset, written));
    } else if (typeof value !== 'string') {
      TypedArrayPrototypeFill(target, value >>> 0 & 255);
      return;
    } else {
      // The last repetition can end inside a character.
      const pattern = fromString(value, encoding);
      written = MathMin(pattern.length, target.length);
      TypedArrayPrototypeSet(target, TypedArrayPrototypeSubarray(pattern, 0, written));
    }
    if (written >= target.length) return;
    if (written === 0) return -1;
    for (; written < target.length; written *= 2)
      TypedArrayPrototypeSet(target, new Uint8Array(target.buffer, target.byteOffset,
        MathMin(written, target.length - written)), written);
  }

  // The first index to compare, or -1 if there can be no match.
  function searchStart(length, offset, needle, forward) {
    if (offset < 0) {
      if (offset + length >= 0) return length + offset;
      return forward || needle === 0 ? 0 : -1;
    }
    if (offset + needle <= length) return offset;
    return needle === 0 ? length : forward ? -1 : length - 1;
  }
  function indexOfBuffer(buf, needle, offset, encoding, forward, limit) {
    buf = bytesOf(buf);
    needle = bytesOf(needle);
    const step = encoding === 'utf16le' ? 2 : 1, size = needle.length;
    let end = MathMin(MathTrunc(MathMax(limit, 0)), buf.length);
    end -= end % step;
    let at = searchStart(buf.length, MathTrunc(offset), size, forward);
    if (size === 0) return MathMin(at, end);
    if (at < 0 || size < step || size > end) return -1;
    if (at >= end) {
      if (forward) return -1;
      at = end - 1;
    }
    if (forward && at + size > end) return -1;
    // An odd last byte of a UTF-16 needle is ignored.
    const used = size - size % step;
    if (!forward) at = MathMin(at, end - used);
    const seek = forward ? TypedArrayPrototypeIndexOf : TypedArrayPrototypeLastIndexOf;
    for (at -= at % step; at >= 0 && at + used <= end; at += forward ? step : -step) {
      // Let the engine find the first byte. A match can sit between two units.
      const found = seek(buf, needle[0], at);
      if (found < 0) return -1;
      if (found !== at) {
        const skip = MathFloor((forward ? found - at : at - found) / step);
        at += forward ? skip * step : -skip * step;
        if (at < 0 || at + used > end) return -1;
      }
      let i = 0;
      while (i < used && buf[at + i] === needle[i]) i++;
      if (i === used) return at;
    }
    return -1;
  }
  const indexOfString = (buf, text, offset, encoding, forward, end) =>
    indexOfBuffer(buf, fromString(text, encoding), offset, encoding, forward, end);
  const indexOfNumber = (buf, value, offset, forward, end) =>
    indexOfBuffer(buf, new Uint8Array([value]), offset, 'latin1', forward, end);

  // Ported.
  // Temporary buffers to convert numbers.
  const float32Array = new Float32Array(1);
  const uInt8Float32Array = new Uint8Array(float32Array.buffer);
  const float64Array = new Float64Array(1);
  const uInt8Float64Array = new Uint8Array(float64Array.buffer);

  // Check endianness.
  float32Array[0] = -1; // 0xBF800000
  // Either it is [0, 0, 128, 191] or [191, 128, 0, 0]. It is not possible to
  // check this with `os.endianness()` because that is determined at compile time.
  const bigEndian = uInt8Float32Array[3] === 0;

  function checkBounds(buf, offset, byteLength) {
    validateNumber(offset, 'offset');
    if (buf[offset] === undefined || buf[offset + byteLength] === undefined)
      boundsError(offset, buf.length - (byteLength + 1));
  }

  function checkInt(value, min, max, buf, offset, byteLength) {
    if (value > max || value < min) {
      const n = typeof min === 'bigint' ? 'n' : '';
      let range;
      if (byteLength > 3) {
        if (min === 0 || min === 0n) {
          range = `>= 0${n} and < 2${n} ** ${(byteLength + 1) * 8}${n}`;
        } else {
          range = `>= -(2${n} ** ${(byteLength + 1) * 8 - 1}${n}) and ` +
                  `< 2${n} ** ${(byteLength + 1) * 8 - 1}${n}`;
        }
      } else {
        range = `>= ${min}${n} and <= ${max}${n}`;
      }
      throw new ERR_OUT_OF_RANGE('value', range, value);
    }
    checkBounds(buf, offset, byteLength);
  }

  function boundsError(value, length, type) {
    if (MathFloor(value) !== value) {
      validateNumber(value, type);
      throw new ERR_OUT_OF_RANGE(type || 'offset', 'an integer', value);
    }

    if (length < 0)
      throw new ERR_BUFFER_OUT_OF_BOUNDS();

    throw new ERR_OUT_OF_RANGE(type || 'offset',
                               `>= ${type ? 1 : 0} and <= ${length}`,
                               value);
  }

  // Read integers.
  function readBigUInt64LE(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 7];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 8);

    const lo = first +
      this[++offset] * 2 ** 8 +
      this[++offset] * 2 ** 16 +
      this[++offset] * 2 ** 24;

    const hi = this[++offset] +
      this[++offset] * 2 ** 8 +
      this[++offset] * 2 ** 16 +
      last * 2 ** 24;

    return BigInt(lo) + (BigInt(hi) << 32n);
  }

  function readBigUInt64BE(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 7];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 8);

    const hi = first * 2 ** 24 +
      this[++offset] * 2 ** 16 +
      this[++offset] * 2 ** 8 +
      this[++offset];

    const lo = this[++offset] * 2 ** 24 +
      this[++offset] * 2 ** 16 +
      this[++offset] * 2 ** 8 +
      last;

    return (BigInt(hi) << 32n) + BigInt(lo);
  }

  function readBigInt64LE(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 7];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 8);

    const val = this[offset + 4] +
      this[offset + 5] * 2 ** 8 +
      this[offset + 6] * 2 ** 16 +
      (last << 24); // Overflow
    return (BigInt(val) << 32n) +
      BigInt(first +
      this[++offset] * 2 ** 8 +
      this[++offset] * 2 ** 16 +
      this[++offset] * 2 ** 24);
  }

  function readBigInt64BE(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 7];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 8);

    const val = (first << 24) + // Overflow
      this[++offset] * 2 ** 16 +
      this[++offset] * 2 ** 8 +
      this[++offset];
    return (BigInt(val) << 32n) +
      BigInt(this[++offset] * 2 ** 24 +
      this[++offset] * 2 ** 16 +
      this[++offset] * 2 ** 8 +
      last);
  }

  function readUIntLE(offset, byteLength) {
    if (offset === undefined)
      throw new ERR_INVALID_ARG_TYPE('offset', 'number', offset);
    if (byteLength === 6)
      return readUInt48LE(this, offset);
    if (byteLength === 5)
      return readUInt40LE(this, offset);
    if (byteLength === 3)
      return readUInt24LE(this, offset);
    if (byteLength === 4)
      return readUInt32LE(this, offset);
    if (byteLength === 2)
      return readUInt16LE(this, offset);
    if (byteLength === 1)
      return readUInt8(this, offset);

    boundsError(byteLength, 6, 'byteLength');
  }

  function readUInt48LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 5];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 6);

    return first +
      buf[++offset] * 2 ** 8 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 24 +
      (buf[++offset] + last * 2 ** 8) * 2 ** 32;
  }

  function readUInt40LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 4];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 5);

    return first +
      buf[++offset] * 2 ** 8 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 24 +
      last * 2 ** 32;
  }

  function readUInt32LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 3];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 4);

    return first +
      buf[++offset] * 2 ** 8 +
      buf[++offset] * 2 ** 16 +
      last * 2 ** 24;
  }

  function readUInt24LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 2];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 3);

    return first + buf[++offset] * 2 ** 8 + last * 2 ** 16;
  }

  function readUInt16LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 1];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 2);

    return first + last * 2 ** 8;
  }

  function readUInt8(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const val = buf[offset];
    if (val === undefined)
      boundsError(offset, buf.length - 1);

    return val;
  }

  function readUIntBE(offset, byteLength) {
    if (offset === undefined)
      throw new ERR_INVALID_ARG_TYPE('offset', 'number', offset);
    if (byteLength === 6)
      return readUInt48BE(this, offset);
    if (byteLength === 5)
      return readUInt40BE(this, offset);
    if (byteLength === 3)
      return readUInt24BE(this, offset);
    if (byteLength === 4)
      return readUInt32BE(this, offset);
    if (byteLength === 2)
      return readUInt16BE(this, offset);
    if (byteLength === 1)
      return readUInt8(this, offset);

    boundsError(byteLength, 6, 'byteLength');
  }

  function readUInt48BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 5];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 6);

    return (first * 2 ** 8 + buf[++offset]) * 2 ** 32 +
      buf[++offset] * 2 ** 24 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 8 +
      last;
  }

  function readUInt40BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 4];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 5);

    return first * 2 ** 32 +
      buf[++offset] * 2 ** 24 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 8 +
      last;
  }

  function readUInt32BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 3];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 4);

    return first * 2 ** 24 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 8 +
      last;
  }

  function readUInt24BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 2];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 3);

    return first * 2 ** 16 + buf[++offset] * 2 ** 8 + last;
  }

  function readUInt16BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 1];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 2);

    return first * 2 ** 8 + last;
  }

  function readIntLE(offset, byteLength) {
    if (offset === undefined)
      throw new ERR_INVALID_ARG_TYPE('offset', 'number', offset);
    if (byteLength === 6)
      return readInt48LE(this, offset);
    if (byteLength === 5)
      return readInt40LE(this, offset);
    if (byteLength === 3)
      return readInt24LE(this, offset);
    if (byteLength === 4)
      return readInt32LE(this, offset);
    if (byteLength === 2)
      return readInt16LE(this, offset);
    if (byteLength === 1)
      return readInt8(this, offset);

    boundsError(byteLength, 6, 'byteLength');
  }

  function readInt48LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 5];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 6);

    const val = buf[offset + 4] + last * 2 ** 8;
    return (val | (val & 2 ** 15) * 0x1fffe) * 2 ** 32 +
      first +
      buf[++offset] * 2 ** 8 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 24;
  }

  function readInt40LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 4];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 5);

    return (last | (last & 2 ** 7) * 0x1fffffe) * 2 ** 32 +
      first +
      buf[++offset] * 2 ** 8 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 24;
  }

  function readInt32LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 3];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 4);

    return first +
      buf[++offset] * 2 ** 8 +
      buf[++offset] * 2 ** 16 +
      (last << 24); // Overflow
  }

  function readInt24LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 2];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 3);

    const val = first + buf[++offset] * 2 ** 8 + last * 2 ** 16;
    return val | (val & 2 ** 23) * 0x1fe;
  }

  function readInt16LE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 1];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 2);

    const val = first + last * 2 ** 8;
    return val | (val & 2 ** 15) * 0x1fffe;
  }

  function readInt8(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const val = buf[offset];
    if (val === undefined)
      boundsError(offset, buf.length - 1);

    return val | (val & 2 ** 7) * 0x1fffffe;
  }

  function readIntBE(offset, byteLength) {
    if (offset === undefined)
      throw new ERR_INVALID_ARG_TYPE('offset', 'number', offset);
    if (byteLength === 6)
      return readInt48BE(this, offset);
    if (byteLength === 5)
      return readInt40BE(this, offset);
    if (byteLength === 3)
      return readInt24BE(this, offset);
    if (byteLength === 4)
      return readInt32BE(this, offset);
    if (byteLength === 2)
      return readInt16BE(this, offset);
    if (byteLength === 1)
      return readInt8(this, offset);

    boundsError(byteLength, 6, 'byteLength');
  }

  function readInt48BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 5];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 6);

    const val = buf[++offset] + first * 2 ** 8;
    return (val | (val & 2 ** 15) * 0x1fffe) * 2 ** 32 +
      buf[++offset] * 2 ** 24 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 8 +
      last;
  }

  function readInt40BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 4];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 5);

    return (first | (first & 2 ** 7) * 0x1fffffe) * 2 ** 32 +
      buf[++offset] * 2 ** 24 +
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 8 +
      last;
  }

  function readInt32BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 3];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 4);

    return (first << 24) + // Overflow
      buf[++offset] * 2 ** 16 +
      buf[++offset] * 2 ** 8 +
      last;
  }

  function readInt24BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 2];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 3);

    const val = first * 2 ** 16 + buf[++offset] * 2 ** 8 + last;
    return val | (val & 2 ** 23) * 0x1fe;
  }

  function readInt16BE(buf, offset = 0) {
    validateNumber(offset, 'offset');
    const first = buf[offset];
    const last = buf[offset + 1];
    if (first === undefined || last === undefined)
      boundsError(offset, buf.length - 2);

    const val = first * 2 ** 8 + last;
    return val | (val & 2 ** 15) * 0x1fffe;
  }

  // Read floats
  function readFloatBackwards(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 3];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 4);

    uInt8Float32Array[3] = first;
    uInt8Float32Array[2] = this[++offset];
    uInt8Float32Array[1] = this[++offset];
    uInt8Float32Array[0] = last;
    return float32Array[0];
  }

  function readFloatForwards(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 3];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 4);

    uInt8Float32Array[0] = first;
    uInt8Float32Array[1] = this[++offset];
    uInt8Float32Array[2] = this[++offset];
    uInt8Float32Array[3] = last;
    return float32Array[0];
  }

  function readDoubleBackwards(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 7];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 8);

    uInt8Float64Array[7] = first;
    uInt8Float64Array[6] = this[++offset];
    uInt8Float64Array[5] = this[++offset];
    uInt8Float64Array[4] = this[++offset];
    uInt8Float64Array[3] = this[++offset];
    uInt8Float64Array[2] = this[++offset];
    uInt8Float64Array[1] = this[++offset];
    uInt8Float64Array[0] = last;
    return float64Array[0];
  }

  function readDoubleForwards(offset = 0) {
    validateNumber(offset, 'offset');
    const first = this[offset];
    const last = this[offset + 7];
    if (first === undefined || last === undefined)
      boundsError(offset, this.length - 8);

    uInt8Float64Array[0] = first;
    uInt8Float64Array[1] = this[++offset];
    uInt8Float64Array[2] = this[++offset];
    uInt8Float64Array[3] = this[++offset];
    uInt8Float64Array[4] = this[++offset];
    uInt8Float64Array[5] = this[++offset];
    uInt8Float64Array[6] = this[++offset];
    uInt8Float64Array[7] = last;
    return float64Array[0];
  }

  // Write integers.
  function writeBigU_Int64LE(buf, value, offset, min, max) {
    checkInt(value, min, max, buf, offset, 7);

    let lo = Number(value & 0xffffffffn);
    buf[offset++] = lo;
    lo = lo >> 8;
    buf[offset++] = lo;
    lo = lo >> 8;
    buf[offset++] = lo;
    lo = lo >> 8;
    buf[offset++] = lo;
    let hi = Number(value >> 32n & 0xffffffffn);
    buf[offset++] = hi;
    hi = hi >> 8;
    buf[offset++] = hi;
    hi = hi >> 8;
    buf[offset++] = hi;
    hi = hi >> 8;
    buf[offset++] = hi;
    return offset;
  }

  function writeBigUInt64LE(value, offset = 0) {
    return writeBigU_Int64LE(this, value, offset, 0n, 0xffffffffffffffffn);
  }

  function writeBigU_Int64BE(buf, value, offset, min, max) {
    checkInt(value, min, max, buf, offset, 7);

    let lo = Number(value & 0xffffffffn);
    buf[offset + 7] = lo;
    lo = lo >> 8;
    buf[offset + 6] = lo;
    lo = lo >> 8;
    buf[offset + 5] = lo;
    lo = lo >> 8;
    buf[offset + 4] = lo;
    let hi = Number(value >> 32n & 0xffffffffn);
    buf[offset + 3] = hi;
    hi = hi >> 8;
    buf[offset + 2] = hi;
    hi = hi >> 8;
    buf[offset + 1] = hi;
    hi = hi >> 8;
    buf[offset] = hi;
    return offset + 8;
  }

  function writeBigUInt64BE(value, offset = 0) {
    return writeBigU_Int64BE(this, value, offset, 0n, 0xffffffffffffffffn);
  }

  function writeBigInt64LE(value, offset = 0) {
    return writeBigU_Int64LE(
      this, value, offset, -0x8000000000000000n, 0x7fffffffffffffffn);
  }

  function writeBigInt64BE(value, offset = 0) {
    return writeBigU_Int64BE(
      this, value, offset, -0x8000000000000000n, 0x7fffffffffffffffn);
  }

  function writeUIntLE(value, offset, byteLength) {
    if (byteLength === 6)
      return writeU_Int48LE(this, value, offset, 0, 0xffffffffffff);
    if (byteLength === 5)
      return writeU_Int40LE(this, value, offset, 0, 0xffffffffff);
    if (byteLength === 3)
      return writeU_Int24LE(this, value, offset, 0, 0xffffff);
    if (byteLength === 4)
      return writeU_Int32LE(this, value, offset, 0, 0xffffffff);
    if (byteLength === 2)
      return writeU_Int16LE(this, value, offset, 0, 0xffff);
    if (byteLength === 1)
      return writeU_Int8(this, value, offset, 0, 0xff);

    boundsError(byteLength, 6, 'byteLength');
  }

  function writeU_Int48LE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 5);

    const newVal = MathFloor(value * 2 ** -32);
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    buf[offset++] = newVal;
    buf[offset++] = (newVal >>> 8);
    return offset;
  }

  function writeU_Int40LE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 4);

    const newVal = value;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    buf[offset++] = MathFloor(newVal * 2 ** -32);
    return offset;
  }

  function writeU_Int32LE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 3);

    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    return offset;
  }

  function writeUInt32LE(value, offset = 0) {
    return writeU_Int32LE(this, value, offset, 0, 0xffffffff);
  }

  function writeU_Int24LE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 2);

    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    value = value >>> 8;
    buf[offset++] = value;
    return offset;
  }

  function writeU_Int16LE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 1);

    buf[offset++] = value;
    buf[offset++] = (value >>> 8);
    return offset;
  }

  function writeUInt16LE(value, offset = 0) {
    return writeU_Int16LE(this, value, offset, 0, 0xffff);
  }

  function writeU_Int8(buf, value, offset, min, max) {
    value = +value;
    // `checkInt()` can not be used here because it checks two entries.
    validateNumber(offset, 'offset');
    if (value > max || value < min) {
      throw new ERR_OUT_OF_RANGE('value', `>= ${min} and <= ${max}`, value);
    }
    if (buf[offset] === undefined)
      boundsError(offset, buf.length - 1);

    buf[offset] = value;
    return offset + 1;
  }

  function writeUInt8(value, offset = 0) {
    return writeU_Int8(this, value, offset, 0, 0xff);
  }

  function writeUIntBE(value, offset, byteLength) {
    if (byteLength === 6)
      return writeU_Int48BE(this, value, offset, 0, 0xffffffffffff);
    if (byteLength === 5)
      return writeU_Int40BE(this, value, offset, 0, 0xffffffffff);
    if (byteLength === 3)
      return writeU_Int24BE(this, value, offset, 0, 0xffffff);
    if (byteLength === 4)
      return writeU_Int32BE(this, value, offset, 0, 0xffffffff);
    if (byteLength === 2)
      return writeU_Int16BE(this, value, offset, 0, 0xffff);
    if (byteLength === 1)
      return writeU_Int8(this, value, offset, 0, 0xff);

    boundsError(byteLength, 6, 'byteLength');
  }

  function writeU_Int48BE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 5);

    const newVal = MathFloor(value * 2 ** -32);
    buf[offset++] = (newVal >>> 8);
    buf[offset++] = newVal;
    buf[offset + 3] = value;
    value = value >>> 8;
    buf[offset + 2] = value;
    value = value >>> 8;
    buf[offset + 1] = value;
    value = value >>> 8;
    buf[offset] = value;
    return offset + 4;
  }

  function writeU_Int40BE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 4);

    buf[offset++] = MathFloor(value * 2 ** -32);
    buf[offset + 3] = value;
    value = value >>> 8;
    buf[offset + 2] = value;
    value = value >>> 8;
    buf[offset + 1] = value;
    value = value >>> 8;
    buf[offset] = value;
    return offset + 4;
  }

  function writeU_Int32BE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 3);

    buf[offset + 3] = value;
    value = value >>> 8;
    buf[offset + 2] = value;
    value = value >>> 8;
    buf[offset + 1] = value;
    value = value >>> 8;
    buf[offset] = value;
    return offset + 4;
  }

  function writeUInt32BE(value, offset = 0) {
    return writeU_Int32BE(this, value, offset, 0, 0xffffffff);
  }

  function writeU_Int24BE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 2);

    buf[offset + 2] = value;
    value = value >>> 8;
    buf[offset + 1] = value;
    value = value >>> 8;
    buf[offset] = value;
    return offset + 3;
  }

  function writeU_Int16BE(buf, value, offset, min, max) {
    value = +value;
    checkInt(value, min, max, buf, offset, 1);

    buf[offset++] = (value >>> 8);
    buf[offset++] = value;
    return offset;
  }

  function writeUInt16BE(value, offset = 0) {
    return writeU_Int16BE(this, value, offset, 0, 0xffff);
  }

  function writeIntLE(value, offset, byteLength) {
    if (byteLength === 6)
      return writeU_Int48LE(this, value, offset, -0x800000000000, 0x7fffffffffff);
    if (byteLength === 5)
      return writeU_Int40LE(this, value, offset, -0x8000000000, 0x7fffffffff);
    if (byteLength === 3)
      return writeU_Int24LE(this, value, offset, -0x800000, 0x7fffff);
    if (byteLength === 4)
      return writeU_Int32LE(this, value, offset, -0x80000000, 0x7fffffff);
    if (byteLength === 2)
      return writeU_Int16LE(this, value, offset, -0x8000, 0x7fff);
    if (byteLength === 1)
      return writeU_Int8(this, value, offset, -0x80, 0x7f);

    boundsError(byteLength, 6, 'byteLength');
  }

  function writeInt32LE(value, offset = 0) {
    return writeU_Int32LE(this, value, offset, -0x80000000, 0x7fffffff);
  }

  function writeInt16LE(value, offset = 0) {
    return writeU_Int16LE(this, value, offset, -0x8000, 0x7fff);
  }

  function writeInt8(value, offset = 0) {
    return writeU_Int8(this, value, offset, -0x80, 0x7f);
  }

  function writeIntBE(value, offset, byteLength) {
    if (byteLength === 6)
      return writeU_Int48BE(this, value, offset, -0x800000000000, 0x7fffffffffff);
    if (byteLength === 5)
      return writeU_Int40BE(this, value, offset, -0x8000000000, 0x7fffffffff);
    if (byteLength === 3)
      return writeU_Int24BE(this, value, offset, -0x800000, 0x7fffff);
    if (byteLength === 4)
      return writeU_Int32BE(this, value, offset, -0x80000000, 0x7fffffff);
    if (byteLength === 2)
      return writeU_Int16BE(this, value, offset, -0x8000, 0x7fff);
    if (byteLength === 1)
      return writeU_Int8(this, value, offset, -0x80, 0x7f);

    boundsError(byteLength, 6, 'byteLength');
  }

  function writeInt32BE(value, offset = 0) {
    return writeU_Int32BE(this, value, offset, -0x80000000, 0x7fffffff);
  }

  function writeInt16BE(value, offset = 0) {
    return writeU_Int16BE(this, value, offset, -0x8000, 0x7fff);
  }

  // Write floats.
  function writeDoubleForwards(val, offset = 0) {
    val = +val;
    checkBounds(this, offset, 7);

    float64Array[0] = val;
    this[offset++] = uInt8Float64Array[0];
    this[offset++] = uInt8Float64Array[1];
    this[offset++] = uInt8Float64Array[2];
    this[offset++] = uInt8Float64Array[3];
    this[offset++] = uInt8Float64Array[4];
    this[offset++] = uInt8Float64Array[5];
    this[offset++] = uInt8Float64Array[6];
    this[offset++] = uInt8Float64Array[7];
    return offset;
  }

  function writeDoubleBackwards(val, offset = 0) {
    val = +val;
    checkBounds(this, offset, 7);

    float64Array[0] = val;
    this[offset++] = uInt8Float64Array[7];
    this[offset++] = uInt8Float64Array[6];
    this[offset++] = uInt8Float64Array[5];
    this[offset++] = uInt8Float64Array[4];
    this[offset++] = uInt8Float64Array[3];
    this[offset++] = uInt8Float64Array[2];
    this[offset++] = uInt8Float64Array[1];
    this[offset++] = uInt8Float64Array[0];
    return offset;
  }

  function writeFloatForwards(val, offset = 0) {
    val = +val;
    checkBounds(this, offset, 3);

    float32Array[0] = val;
    this[offset++] = uInt8Float32Array[0];
    this[offset++] = uInt8Float32Array[1];
    this[offset++] = uInt8Float32Array[2];
    this[offset++] = uInt8Float32Array[3];
    return offset;
  }

  function writeFloatBackwards(val, offset = 0) {
    val = +val;
    checkBounds(this, offset, 3);

    float32Array[0] = val;
    this[offset++] = uInt8Float32Array[3];
    this[offset++] = uInt8Float32Array[2];
    this[offset++] = uInt8Float32Array[1];
    this[offset++] = uInt8Float32Array[0];
    return offset;
  }

  class FastBuffer extends Uint8Array {}

  function asciiWrite(buf, string, offset = 0, length) {
    offset = Number(offset);
    if (offset < 0 || offset > buf.byteLength) {
      throw new ERR_BUFFER_OUT_OF_BOUNDS('offset');
    }
    if (length === undefined) length = buf.byteLength - offset;
    else length = Number(length);
    if (length < 0 || length > buf.byteLength - offset) {
      throw new ERR_BUFFER_OUT_OF_BOUNDS('length');
    }
    return asciiWriteStatic(buf, string, offset, length);
  }

  function latin1Write(buf, string, offset = 0, length) {
    offset = Number(offset);
    if (offset < 0 || offset > buf.byteLength) {
      throw new ERR_BUFFER_OUT_OF_BOUNDS('offset');
    }
    if (length === undefined) length = buf.byteLength - offset;
    else length = Number(length);
    if (length < 0 || length > buf.byteLength - offset) {
      throw new ERR_BUFFER_OUT_OF_BOUNDS('length');
    }
    return latin1WriteStatic(buf, string, offset, length);
  }

  function utf8Write(buf, string, offset = 0, length) {
    offset = Number(offset);
    if (offset < 0 || offset > buf.byteLength) {
      throw new ERR_BUFFER_OUT_OF_BOUNDS('offset');
    }
    if (length === undefined) length = buf.byteLength - offset;
    else length = Number(length);
    if (length < 0 || length > buf.byteLength - offset) {
      throw new ERR_BUFFER_OUT_OF_BOUNDS('length');
    }
    return utf8WriteStatic(buf, string, offset, length);
  }

  function addBufferPrototypeMethods(proto) {
    proto.readBigUInt64LE = readBigUInt64LE;
    proto.readBigUInt64BE = readBigUInt64BE;
    proto.readBigUint64LE = readBigUInt64LE;
    proto.readBigUint64BE = readBigUInt64BE;
    proto.readBigInt64LE = readBigInt64LE;
    proto.readBigInt64BE = readBigInt64BE;
    proto.writeBigUInt64LE = writeBigUInt64LE;
    proto.writeBigUInt64BE = writeBigUInt64BE;
    proto.writeBigUint64LE = writeBigUInt64LE;
    proto.writeBigUint64BE = writeBigUInt64BE;
    proto.writeBigInt64LE = writeBigInt64LE;
    proto.writeBigInt64BE = writeBigInt64BE;

    proto.readUIntLE = readUIntLE;
    proto.readUInt32LE = function(offset) { return readUInt32LE(this, offset); };
    proto.readUInt16LE = function(offset) { return readUInt16LE(this, offset); };
    proto.readUInt8 = function(offset) { return readUInt8(this, offset); };
    proto.readUIntBE = readUIntBE;
    proto.readUInt32BE = function(offset) { return readUInt32BE(this, offset); };
    proto.readUInt16BE = function(offset) { return readUInt16BE(this, offset); };
    proto.readUintLE = readUIntLE;
    proto.readUint32LE = proto.readUInt32LE;
    proto.readUint16LE = proto.readUInt16LE;
    proto.readUint8 = proto.readUInt8;
    proto.readUintBE = readUIntBE;
    proto.readUint32BE = proto.readUInt32BE;
    proto.readUint16BE = proto.readUInt16BE;
    proto.readIntLE = readIntLE;
    proto.readInt32LE = function(offset) { return readInt32LE(this, offset); };
    proto.readInt16LE = function(offset) { return readInt16LE(this, offset); };
    proto.readInt8 = function(offset) { return readInt8(this, offset); };
    proto.readIntBE = readIntBE;
    proto.readInt32BE = function(offset) { return readInt32BE(this, offset); };
    proto.readInt16BE = function(offset) { return readInt16BE(this, offset); };

    proto.writeUIntLE = writeUIntLE;
    proto.writeUInt32LE = writeUInt32LE;
    proto.writeUInt16LE = writeUInt16LE;
    proto.writeUInt8 = writeUInt8;
    proto.writeUIntBE = writeUIntBE;
    proto.writeUInt32BE = writeUInt32BE;
    proto.writeUInt16BE = writeUInt16BE;
    proto.writeUintLE = writeUIntLE;
    proto.writeUint32LE = writeUInt32LE;
    proto.writeUint16LE = writeUInt16LE;
    proto.writeUint8 = writeUInt8;
    proto.writeUintBE = writeUIntBE;
    proto.writeUint32BE = writeUInt32BE;
    proto.writeUint16BE = writeUInt16BE;
    proto.writeIntLE = writeIntLE;
    proto.writeInt32LE = writeInt32LE;
    proto.writeInt16LE = writeInt16LE;
    proto.writeInt8 = writeInt8;
    proto.writeIntBE = writeIntBE;
    proto.writeInt32BE = writeInt32BE;
    proto.writeInt16BE = writeInt16BE;

    proto.readFloatLE = bigEndian ? readFloatBackwards : readFloatForwards;
    proto.readFloatBE = bigEndian ? readFloatForwards : readFloatBackwards;
    proto.readDoubleLE = bigEndian ? readDoubleBackwards : readDoubleForwards;
    proto.readDoubleBE = bigEndian ? readDoubleForwards : readDoubleBackwards;
    proto.writeFloatLE = bigEndian ? writeFloatBackwards : writeFloatForwards;
    proto.writeFloatBE = bigEndian ? writeFloatForwards : writeFloatBackwards;
    proto.writeDoubleLE = bigEndian ? writeDoubleBackwards : writeDoubleForwards;
    proto.writeDoubleBE = bigEndian ? writeDoubleForwards : writeDoubleBackwards;

    proto.asciiSlice = function(start, end) { return asciiSlice(this, start, end); };
    proto.base64Slice = function(start, end) { return base64Slice(this, start, end); };
    proto.base64urlSlice = function(start, end) { return base64urlSlice(this, start, end); };
    proto.latin1Slice = function(start, end) { return latin1Slice(this, start, end); };
    proto.hexSlice = function(start, end) { return hexSlice(this, start, end); };
    proto.ucs2Slice = function(start, end) { return ucs2Slice(this, start, end); };
    proto.utf8Slice = function(start, end) { return utf8Slice(this, start, end); };
    proto.asciiWrite = function(string, offset, length) { return asciiWrite(this, string, offset, length); };
    proto.base64Write = function(string, offset, length) { return base64Write(this, string, offset, length); };
    proto.base64urlWrite = function(string, offset, length) { return base64urlWrite(this, string, offset, length); };
    proto.latin1Write = function(string, offset, length) { return latin1Write(this, string, offset, length); };
    proto.hexWrite = function(string, offset, length) { return hexWrite(this, string, offset, length); };
    proto.ucs2Write = function(string, offset, length) { return ucs2Write(this, string, offset, length); };
    proto.utf8Write = function(string, offset, length) { return utf8Write(this, string, offset, length); };
  }

  FastBuffer.prototype.constructor = Buffer;
  Buffer.prototype = FastBuffer.prototype;
  addBufferPrototypeMethods(Buffer.prototype);

  Buffer.poolSize = 64 * 1024;
  let poolSize = 0, poolOffset = 0, allocPool, allocBuffer;

  function createPool() {
    poolSize = Buffer.poolSize;
    allocBuffer = createUnsafeBuffer(poolSize);
    allocPool = allocBuffer.buffer;
    host.untransferable.add(allocPool);
    poolOffset = 0;
  }
  function alignPool() {
    // Ensure aligned slices
    if (poolOffset & 0x7) {
      poolOffset |= 0x7;
      poolOffset++;
    }
  }

  function toInteger(n, defaultVal) {
    n = +n;
    if (!NumberIsNaN(n) &&
        n >= NumberMIN_SAFE_INTEGER &&
        n <= NumberMAX_SAFE_INTEGER) {
      return ((n % 1) === 0 ? n : MathFloor(n));
    }
    return defaultVal;
  }

  function copyImpl(source, target, targetStart, sourceStart, sourceEnd) {
    if (!ArrayBufferIsView(source))
      throw new ERR_INVALID_ARG_TYPE('source', ['Buffer', 'Uint8Array'], source);
    if (!ArrayBufferIsView(target))
      throw new ERR_INVALID_ARG_TYPE('target', ['Buffer', 'Uint8Array'], target);

    if (targetStart === undefined) {
      targetStart = 0;
    } else {
      targetStart = NumberIsInteger(targetStart) ? targetStart : toInteger(targetStart, 0);
      if (targetStart < 0)
        throw new ERR_OUT_OF_RANGE('targetStart', '>= 0', targetStart);
    }

    if (sourceStart === undefined) {
      sourceStart = 0;
    } else {
      sourceStart = NumberIsInteger(sourceStart) ? sourceStart : toInteger(sourceStart, 0);
      if (sourceStart < 0 || sourceStart > source.byteLength)
        throw new ERR_OUT_OF_RANGE('sourceStart', `>= 0 && <= ${source.byteLength}`, sourceStart);
    }

    if (sourceEnd === undefined) {
      sourceEnd = source.byteLength;
    } else {
      sourceEnd = NumberIsInteger(sourceEnd) ? sourceEnd : toInteger(sourceEnd, 0);
      if (sourceEnd < 0)
        throw new ERR_OUT_OF_RANGE('sourceEnd', '>= 0', sourceEnd);
    }

    if (targetStart >= target.byteLength || sourceStart >= sourceEnd)
      return 0;

    return _copyActual(source, target, targetStart, sourceStart, sourceEnd);
  }

  function _copyActual(source, target, targetStart, sourceStart, sourceEnd, isUint8Copy = false) {
    if (sourceEnd - sourceStart > target.byteLength - targetStart)
      sourceEnd = sourceStart + target.byteLength - targetStart;

    let nb = sourceEnd - sourceStart;
    const sourceLen = source.byteLength - sourceStart;
    if (nb > sourceLen)
      nb = sourceLen;

    if (nb <= 0)
      return 0;

    if (sourceStart === 0 && nb === sourceLen && (isUint8Copy || isUint8Array(target))) {
      TypedArrayPrototypeSet(target, source, targetStart);
    } else {
      _copy(source, target, targetStart, sourceStart, nb);
    }

    return nb;
  }

  /**
   * The Buffer() constructor is deprecated in documentation and should not be
   * used moving forward. Rather, developers should use one of the three new
   * factory APIs: Buffer.from(), Buffer.allocUnsafe() or Buffer.alloc() based on
   * their specific needs. There is no runtime deprecation because of the extent
   * to which the Buffer constructor is used in the ecosystem currently -- a
   * runtime deprecation would introduce too much breakage at this time. It's not
   * likely that the Buffer constructors would ever actually be removed.
   * Deprecation Code: DEP0005
   * @returns {Buffer}
   */
  function Buffer(arg, encodingOrOffset, length) {
    // Common case.
    if (typeof arg === 'number') {
      if (typeof encodingOrOffset === 'string') {
        throw new ERR_INVALID_ARG_TYPE('string', 'string', arg);
      }
      return Buffer.alloc(arg);
    }
    return Buffer.from(arg, encodingOrOffset, length);
  }

  ObjectDefineProperty(Buffer, SymbolSpecies, {
    __proto__: null,
    enumerable: false,
    configurable: true,
    get() { return FastBuffer; },
  });

  /**
   * Functionally equivalent to Buffer(arg, encoding) but throws a TypeError
   * if value is a number.
   * Buffer.from(str[, encoding])
   * Buffer.from(array)
   * Buffer.from(buffer)
   * Buffer.from(arrayBuffer[, byteOffset[, length]])
   * @param {any} value
   * @param {BufferEncoding|number} encodingOrOffset
   * @param {number} [length]
   * @returns {Buffer}
   */
  Buffer.from = function from(value, encodingOrOffset, length) {
    if (typeof value === 'string')
      return fromString(value, encodingOrOffset);

    if (typeof value === 'object' && value !== null) {
      if (isAnyArrayBuffer(value))
        return fromArrayBuffer(value, encodingOrOffset, length);

      const valueOf = value.valueOf && value.valueOf();
      if (valueOf != null &&
          valueOf !== value &&
          (typeof valueOf === 'string' || typeof valueOf === 'object')) {
        return from(valueOf, encodingOrOffset, length);
      }

      const b = fromObject(value);
      if (b)
        return b;

      if (typeof value[SymbolToPrimitive] === 'function') {
        const primitive = value[SymbolToPrimitive]('string');
        if (typeof primitive === 'string') {
          return fromString(primitive, encodingOrOffset);
        }
      }
    }

    throw new ERR_INVALID_ARG_TYPE(
      'first argument',
      ['string', 'Buffer', 'ArrayBuffer', 'Array', 'Array-like Object'],
      value,
    );
  };

  /**
   * Creates the Buffer as a copy of the underlying ArrayBuffer of the view
   * rather than the contents of the view.
   * @param {TypedArray} view
   * @param {number} [offset]
   * @param {number} [length]
   * @returns {Buffer}
   */
  Buffer.copyBytesFrom = function copyBytesFrom(view, offset, length) {
    if (!isTypedArray(view)) {
      throw new ERR_INVALID_ARG_TYPE('view', [ 'TypedArray' ], view);
    }

    const viewLength = TypedArrayPrototypeGetLength(view);
    if (viewLength === 0) {
      return new FastBuffer();
    }

    let start = 0;
    let end = viewLength;

    if (offset !== undefined) {
      validateInteger(offset, 'offset', 0);
      if (offset >= viewLength) return new FastBuffer();
      start = offset;
    }

    if (length !== undefined) {
      validateInteger(length, 'length', 0);
      // The old code used TypedArrayPrototypeSlice which clamps internally.
      end = MathMin(start + length, viewLength);
    }

    if (end <= start) return new FastBuffer();

    const viewByteLength = TypedArrayPrototypeGetByteLength(view);
    const elementSize = viewByteLength / viewLength;
    const srcByteOffset = TypedArrayPrototypeGetByteOffset(view) +
                          start * elementSize;
    const srcByteLength = (end - start) * elementSize;

    return fromArrayLike(new Uint8Array(
      TypedArrayPrototypeGetBuffer(view),
      srcByteOffset,
      srcByteLength));
  };

  // Identical to the built-in %TypedArray%.of(), but avoids using the deprecated
  // Buffer() constructor. Must use arrow function syntax to avoid automatically
  // adding a `prototype` property and making the function a constructor.
  //
  // Refs: https://tc39.github.io/ecma262/#sec-%typedarray%.of
  // Refs: https://esdiscuss.org/topic/isconstructor#content-11
  const of = (...items) => {
    const len = items.length;
    const newObj = new FastBuffer(len); // In heap for small sizes
    for (let k = 0; k < len; k++)
      newObj[k] = items[k];
    return newObj;
  };
  Buffer.of = of;

  ObjectSetPrototypeOf(Buffer, Uint8Array);

  /**
   * Creates a new filled Buffer instance.
   * alloc(size[, fill[, encoding]])
   * @returns {FastBuffer}
   */
  Buffer.alloc = function alloc(size, fill, encoding) {
    validateNumber(size, 'size', 0, kMaxLength);
    if (fill !== undefined && fill !== 0 && size > 0) {
      const buf = createUnsafeBuffer(size);
      return _fill(buf, fill, 0, buf.length, encoding);
    }
    return new FastBuffer(size);
  };

  /**
   * Equivalent to Buffer(num), by default creates a non-zero-filled Buffer
   * instance. If `--zero-fill-buffers` is set, will zero-fill the buffer.
   * @returns {FastBuffer}
   */
  Buffer.allocUnsafe = function allocUnsafe(size) {
    validateNumber(size, 'size', 0, kMaxLength);
    return allocate(size);
  };

  /**
   * Equivalent to SlowBuffer(num), by default creates a non-zero-filled
   * Buffer instance that is not allocated off the pre-initialized pool.
   * If `--zero-fill-buffers` is set, will zero-fill the buffer.
   * @param {number} size
   * @returns {FastBuffer|undefined}
   */
  Buffer.allocUnsafeSlow = function allocUnsafeSlow(size) {
    validateNumber(size, 'size', 0, kMaxLength);
    return createUnsafeBuffer(size);
  };

  // If --zero-fill-buffers command line argument is set, a zero-filled
  // buffer is returned.
  function SlowBuffer(size) {
    validateNumber(size, 'size', 0, kMaxLength);
    return createUnsafeBuffer(size);
  }

  ObjectSetPrototypeOf(SlowBuffer.prototype, Uint8ArrayPrototype);
  ObjectSetPrototypeOf(SlowBuffer, Uint8Array);

  function allocate(size) {
    if (size <= 0) {
      return new FastBuffer();
    }
    if (size < (Buffer.poolSize >>> 1)) {
      if (size > (poolSize - poolOffset))
        createPool();
      const b = new FastBuffer(allocPool, poolOffset, size);
      poolOffset += size;
      alignPool();
      return b;
    }
    return createUnsafeBuffer(size);
  }

  function fromStringFast(string, ops) {
    const maxLength = Buffer.poolSize >>> 1;

    let length = string.length; // Min length

    if (length >= maxLength)
      return createFromString(string, ops);

    length *= 4; // Max length (4 bytes per character)

    if (length >= maxLength)
      length = ops.byteLength(string); // Actual length

    if (length >= maxLength)
      return createFromString(string, ops, length);

    if (length > (poolSize - poolOffset))
      createPool();

    const actual = ops.write(allocBuffer, string, poolOffset, length);
    const b = new FastBuffer(allocPool, poolOffset, actual);

    poolOffset += actual;
    alignPool();
    return b;
  }

  function createFromString(string, ops, length = ops.byteLength(string)) {
    const buf = Buffer.allocUnsafeSlow(length);
    const actual = ops.write(buf, string, 0, length);
    return actual < length ? new FastBuffer(buf.buffer, 0, actual) : buf;
  }

  function fromString(string, encoding) {
    let ops;
    if (!encoding || encoding === 'utf8' || typeof encoding !== 'string') {
      ops = encodingOps.utf8;
    } else {
      ops = getEncodingOps(encoding);
      if (ops === undefined)
        throw new ERR_UNKNOWN_ENCODING(encoding);
    }

    return string.length === 0 ? new FastBuffer() : fromStringFast(string, ops);
  }

  function fromArrayBuffer(obj, byteOffset, length) {
    // Convert byteOffset to integer
    if (byteOffset === undefined) {
      byteOffset = 0;
    } else {
      byteOffset = +byteOffset;
      if (NumberIsNaN(byteOffset))
        byteOffset = 0;
    }

    const maxLength = obj.byteLength - byteOffset;

    if (maxLength < 0)
      throw new ERR_BUFFER_OUT_OF_BOUNDS('offset');

    if (length !== undefined) {
      // Convert length to non-negative integer.
      length = +length;
      if (length > 0) {
        if (length > maxLength)
          throw new ERR_BUFFER_OUT_OF_BOUNDS('length');
      } else {
        length = 0;
      }
    }

    return new FastBuffer(obj, byteOffset, length);
  }

  function fromArrayLike(obj) {
    const { length } = obj;
    if (length <= 0)
      return new FastBuffer();
    if (length < (Buffer.poolSize >>> 1)) {
      if (length > (poolSize - poolOffset))
        createPool();
      const b = new FastBuffer(allocPool, poolOffset, length);
      TypedArrayPrototypeSet(b, obj, 0);
      poolOffset += length;
      alignPool();
      return b;
    }
    return new FastBuffer(obj);
  }

  function fromObject(obj) {
    if (obj.length !== undefined || isAnyArrayBuffer(obj.buffer)) {
      if (typeof obj.length !== 'number') {
        return new FastBuffer();
      }
      return fromArrayLike(obj);
    }

    if (obj.type === 'Buffer' && ArrayIsArray(obj.data)) {
      return fromArrayLike(obj.data);
    }
  }

  // Static methods

  Buffer.isBuffer = function isBuffer(b) {
    return b instanceof Buffer;
  };

  Buffer.compare = function compare(buf1, buf2) {
    if (!isUint8Array(buf1)) {
      throw new ERR_INVALID_ARG_TYPE('buf1', ['Buffer', 'Uint8Array'], buf1);
    }

    if (!isUint8Array(buf2)) {
      throw new ERR_INVALID_ARG_TYPE('buf2', ['Buffer', 'Uint8Array'], buf2);
    }

    if (buf1 === buf2) {
      return 0;
    }

    return _compare(buf1, buf2);
  };

  Buffer.isEncoding = function isEncoding(encoding) {
    return typeof encoding === 'string' && encoding.length !== 0 &&
           normalizeEncoding(encoding) !== undefined;
  };

  Buffer.concat = function concat(list, length) {
    validateArray(list, 'list');

    if (list.length === 0)
      return new FastBuffer();

    if (length === undefined) {
      length = 0;
      for (let i = 0; i < list.length; i++) {
        const buf = list[i];
        if (!isUint8Array(buf)) {
          // TODO(BridgeAR): This should not be of type ERR_INVALID_ARG_TYPE.
          // Instead, find the proper error code for this.
          throw new ERR_INVALID_ARG_TYPE(
            `list[${i}]`, ['Buffer', 'Uint8Array'], buf);
        }
        length += TypedArrayPrototypeGetByteLength(buf);
      }

      const buffer = allocate(length);
      let pos = 0;
      for (let i = 0; i < list.length; i++) {
        const buf = list[i];
        const bufLength = TypedArrayPrototypeGetByteLength(buf);
        TypedArrayPrototypeSet(buffer, buf, pos);
        pos += bufLength;
      }

      if (pos < length) {
        TypedArrayPrototypeFill(buffer, 0, pos, length);
      }
      return buffer;
    }

    validateOffset(length, 'length');
    for (let i = 0; i < list.length; i++) {
      if (!isUint8Array(list[i])) {
        // TODO(BridgeAR): This should not be of type ERR_INVALID_ARG_TYPE.
        // Instead, find the proper error code for this.
        throw new ERR_INVALID_ARG_TYPE(
          `list[${i}]`, ['Buffer', 'Uint8Array'], list[i]);
      }
    }

    const buffer = allocate(length);
    let pos = 0;
    for (let i = 0; i < list.length; i++) {
      const buf = list[i];
      const bufLength = TypedArrayPrototypeGetByteLength(buf);
      if (pos + bufLength > length) {
        TypedArrayPrototypeSet(buffer,
                               TypedArrayPrototypeSubarray(buf, 0, length - pos),
                               pos);
        pos = length;
        break;
      }
      TypedArrayPrototypeSet(buffer, buf, pos);
      pos += bufLength;
    }

    // Note: `length` is always equal to `buffer.length` at this point
    if (pos < length) {
      // Zero-fill the remaining bytes if the specified `length` was more than
      // the actual total length, i.e. if we have some remaining allocated bytes
      // there were not initialized.
      TypedArrayPrototypeFill(buffer, 0, pos, length);
    }

    return buffer;
  };

  function base64ByteLength(str, bytes) {
    // Handle padding
    if (StringPrototypeCharCodeAt(str, bytes - 1) === 0x3D)
      bytes--;
    if (bytes > 1 && StringPrototypeCharCodeAt(str, bytes - 1) === 0x3D)
      bytes--;

    // Base64 ratio: 3/4
    return (bytes * 3) >>> 2;
  }

  const encodingOps = {
    utf8: {
      encoding: 'utf8',
      encodingVal: 'utf8',
      byteLength: byteLengthUtf8,
      write: utf8Write,
      slice: utf8Slice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfString(buf, val, byteOffset, 'utf8', dir, end),
    },
    ucs2: {
      encoding: 'ucs2',
      encodingVal: 'utf16le',
      byteLength: (string) => string.length * 2,
      write: ucs2Write,
      slice: ucs2Slice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfString(buf, val, byteOffset, 'utf16le', dir, end),
    },
    utf16le: {
      encoding: 'utf16le',
      encodingVal: 'utf16le',
      byteLength: (string) => string.length * 2,
      write: ucs2Write,
      slice: ucs2Slice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfString(buf, val, byteOffset, 'utf16le', dir, end),
    },
    latin1: {
      encoding: 'latin1',
      encodingVal: 'latin1',
      byteLength: (string) => string.length,
      write: latin1Write,
      slice: latin1Slice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfString(buf, val, byteOffset, 'latin1', dir, end),
    },
    ascii: {
      encoding: 'ascii',
      encodingVal: 'ascii',
      byteLength: (string) => string.length,
      write: asciiWrite,
      slice: asciiSlice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfBuffer(buf,
                      fromStringFast(val, encodingOps.ascii),
                      byteOffset,
                      'ascii',
                      dir,
                      end),
    },
    base64: {
      encoding: 'base64',
      encodingVal: 'base64',
      byteLength: (string) => base64ByteLength(string, string.length),
      write: base64Write,
      slice: base64Slice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfBuffer(buf,
                      fromStringFast(val, encodingOps.base64),
                      byteOffset,
                      'base64',
                      dir,
                      end),
    },
    base64url: {
      encoding: 'base64url',
      encodingVal: 'base64url',
      byteLength: (string) => base64ByteLength(string, string.length),
      write: base64urlWrite,
      slice: base64urlSlice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfBuffer(buf,
                      fromStringFast(val, encodingOps.base64url),
                      byteOffset,
                      'base64url',
                      dir,
                      end),
    },
    hex: {
      encoding: 'hex',
      encodingVal: 'hex',
      byteLength: (string) => string.length >>> 1,
      write: hexWrite,
      slice: hexSlice,
      indexOf: (buf, val, byteOffset, dir, end) =>
        indexOfBuffer(buf,
                      fromStringFast(val, encodingOps.hex),
                      byteOffset,
                      'hex',
                      dir,
                      end),
    },
  };
  function getEncodingOps(encoding) {
    encoding += '';
    switch (encoding.length) {
      case 4:
        if (encoding === 'utf8') return encodingOps.utf8;
        if (encoding === 'ucs2') return encodingOps.ucs2;
        encoding = StringPrototypeToLowerCase(encoding);
        if (encoding === 'utf8') return encodingOps.utf8;
        if (encoding === 'ucs2') return encodingOps.ucs2;
        break;
      case 5:
        if (encoding === 'utf-8') return encodingOps.utf8;
        if (encoding === 'ascii') return encodingOps.ascii;
        if (encoding === 'ucs-2') return encodingOps.ucs2;
        encoding = StringPrototypeToLowerCase(encoding);
        if (encoding === 'utf-8') return encodingOps.utf8;
        if (encoding === 'ascii') return encodingOps.ascii;
        if (encoding === 'ucs-2') return encodingOps.ucs2;
        break;
      case 7:
        if (encoding === 'utf16le' ||
            StringPrototypeToLowerCase(encoding) === 'utf16le')
          return encodingOps.utf16le;
        break;
      case 8:
        if (encoding === 'utf-16le' ||
            StringPrototypeToLowerCase(encoding) === 'utf-16le')
          return encodingOps.utf16le;
        break;
      case 6:
        if (encoding === 'latin1' || encoding === 'binary')
          return encodingOps.latin1;
        if (encoding === 'base64') return encodingOps.base64;
        encoding = StringPrototypeToLowerCase(encoding);
        if (encoding === 'latin1' || encoding === 'binary')
          return encodingOps.latin1;
        if (encoding === 'base64') return encodingOps.base64;
        break;
      case 3:
        if (encoding === 'hex' || StringPrototypeToLowerCase(encoding) === 'hex')
          return encodingOps.hex;
        break;
      case 9:
        if (encoding === 'base64url' ||
            StringPrototypeToLowerCase(encoding) === 'base64url')
          return encodingOps.base64url;
        break;
    }
  }

  function byteLength(string, encoding) {
    if (typeof string !== 'string') {
      if (isArrayBufferView(string) || isAnyArrayBuffer(string)) {
        return string.byteLength;
      }

      throw new ERR_INVALID_ARG_TYPE(
        'string', ['string', 'Buffer', 'ArrayBuffer'], string,
      );
    }

    const len = string.length;
    if (len === 0)
      return 0;

    if (!encoding || encoding === 'utf8') {
      return byteLengthUtf8(string);
    }

    if (encoding === 'ascii') {
      return len;
    }

    const ops = getEncodingOps(encoding);
    if (ops === undefined) {
      // TODO (ronag): Makes more sense to throw here.
      // throw new ERR_UNKNOWN_ENCODING(encoding);
      return byteLengthUtf8(string);
    }

    return ops.byteLength(string);
  }

  Buffer.byteLength = byteLength;

  // For backwards compatibility.
  ObjectDefineProperty(Buffer.prototype, 'parent', {
    __proto__: null,
    enumerable: true,
    get() {
      if (!(this instanceof Buffer))
        return undefined;
      return this.buffer;
    },
  });
  ObjectDefineProperty(Buffer.prototype, 'offset', {
    __proto__: null,
    enumerable: true,
    get() {
      if (!(this instanceof Buffer))
        return undefined;
      return this.byteOffset;
    },
  });

  Buffer.prototype.copy =
    function copy(target, targetStart, sourceStart, sourceEnd) {
      return copyImpl(this, target, targetStart, sourceStart, sourceEnd);
    };

  // No need to verify that "buf.length <= MAX_UINT32" since it's a read-only
  // property of a typed array.
  // This behaves neither like String nor Uint8Array in that we set start/end
  // to their upper/lower bounds if the value passed is out of range.
  Buffer.prototype.toString = function toString(encoding, start, end) {
    if (arguments.length === 0) {
      return utf8Slice(this, 0, this.length);
    }

    const bufferLength = TypedArrayPrototypeGetLength(this);

    if (start <= 0)
      start = 0;
    else if (start >= bufferLength)
      return '';
    else
      start = MathTrunc(start) || 0;

    if (end === undefined || end > bufferLength)
      end = bufferLength;
    else
      end = MathTrunc(end) || 0;

    if (end <= start)
      return '';

    if (encoding === undefined)
      return utf8Slice(this, start, end);

    const ops = getEncodingOps(encoding);
    if (ops === undefined)
      throw new ERR_UNKNOWN_ENCODING(encoding);

    return ops.slice(this, start, end);
  };

  Buffer.prototype.equals = function equals(otherBuffer) {
    if (!isUint8Array(otherBuffer)) {
      throw new ERR_INVALID_ARG_TYPE(
        'otherBuffer', ['Buffer', 'Uint8Array'], otherBuffer);
    }

    if (this === otherBuffer)
      return true;
    const len = TypedArrayPrototypeGetByteLength(this);
    if (len !== TypedArrayPrototypeGetByteLength(otherBuffer))
      return false;

    return len === 0 || _compare(this, otherBuffer) === 0;
  };

  let INSPECT_MAX_BYTES = 50;
  // Override how buffers are presented by util.inspect().
  Buffer.prototype[customInspectSymbol] = function inspect(recurseTimes, ctx) {
    const max = INSPECT_MAX_BYTES;
    const actualMax = MathMin(max, this.length);
    const remaining = this.length - max;
    let str = StringPrototypeTrim(RegExpPrototypeSymbolReplace(
      /(.{2})/g, hexSlice(this, 0, actualMax), '$1 '));
    if (remaining > 0)
      str += ` ... ${remaining} more byte${remaining > 1 ? 's' : ''}`;
    // Inspect special properties as well, if possible.
    if (ctx) {
      let extras = false;
      const filter = ctx.showHidden ? 0 : 2;
      const obj = { __proto__: null };
      ArrayPrototypeForEach(host.getOwnNonIndexProperties(this, filter),
                            (key) => {
                              extras = true;
                              obj[key] = this[key];
                            });
      if (extras) {
        if (this.length !== 0)
          str += ', ';
        // '[Object: null prototype] {'.length === 26
        // This is guarded with a test.
        str += StringPrototypeSlice(host.inspect(obj, {
          ...ctx,
          breakLength: Infinity,
          compact: true,
        }), 27, -2);
      }
    }
    let constructorName = 'Buffer';
    try {
      const { constructor } = this;
      if (typeof constructor === 'function' && ObjectPrototypeHasOwnProperty(constructor, 'name')) {
        constructorName = constructor.name;
      }
    } catch { /* Ignore error and use default name */ }
    return `<${constructorName} ${str}>`;
  };
  Buffer.prototype.inspect = Buffer.prototype[customInspectSymbol];

  Buffer.prototype.compare = function compare(target,
                                              targetStart,
                                              targetEnd,
                                              sourceStart,
                                              sourceEnd) {
    if (!isUint8Array(target)) {
      throw new ERR_INVALID_ARG_TYPE('target', ['Buffer', 'Uint8Array'], target);
    }
    if (arguments.length === 1)
      return _compare(this, target);

    if (targetStart === undefined)
      targetStart = 0;
    else
      validateOffset(targetStart, 'targetStart');

    if (targetEnd === undefined)
      targetEnd = target.length;
    else
      validateOffset(targetEnd, 'targetEnd', 0, target.length);

    if (sourceStart === undefined)
      sourceStart = 0;
    else
      validateOffset(sourceStart, 'sourceStart');

    if (sourceEnd === undefined)
      sourceEnd = this.length;
    else
      validateOffset(sourceEnd, 'sourceEnd', 0, this.length);

    if (sourceStart >= sourceEnd)
      return (targetStart >= targetEnd ? 0 : -1);
    if (targetStart >= targetEnd)
      return 1;

    return compareOffset(this, target, targetStart, sourceStart, targetEnd,
                         sourceEnd);
  };

  // Finds either the first index of `val` in `buffer` at offset >= `byteOffset`,
  // OR the last index of `val` in `buffer` at offset <= `byteOffset`.
  //
  // Arguments:
  // - buffer - a Buffer to search
  // - val - a string, Buffer, or number
  // - byteOffset - an index into `buffer`; will be clamped to an int32
  // - end - absolute exclusive end of the search range
  // - encoding - an optional encoding, relevant if val is a string
  // - dir - true for indexOf, false for lastIndexOf
  function bidirectionalIndexOf(buffer, val, byteOffset, end, encoding, dir) {
    validateBuffer(buffer);

    if (typeof byteOffset === 'string') {
      encoding = byteOffset;
      byteOffset = undefined;
    } else if (byteOffset > 0x7fffffff) {
      byteOffset = 0x7fffffff;
    } else if (byteOffset < -0x80000000) {
      byteOffset = -0x80000000;
    }
    // Coerce to Number. Values like null and [] become 0.
    byteOffset = +byteOffset;
    // If the offset is undefined, "foo", {}, coerces to NaN, search whole buffer.
    if (NumberIsNaN(byteOffset)) {
      byteOffset = dir ? 0 : (buffer.length || buffer.byteLength);
    }
    dir = !!dir;  // Cast to bool.

    if (typeof val === 'number')
      return indexOfNumber(buffer, val >>> 0, byteOffset, dir, end);

    let ops;
    if (encoding === undefined)
      ops = encodingOps.utf8;
    else
      ops = getEncodingOps(encoding);

    if (typeof val === 'string') {
      if (ops === undefined)
        throw new ERR_UNKNOWN_ENCODING(encoding);
      return ops.indexOf(buffer, val, byteOffset, dir, end);
    }

    if (isUint8Array(val)) {
      const encodingVal =
        (ops === undefined ? 'utf8' : ops.encodingVal);
      return indexOfBuffer(buffer, val, byteOffset, encodingVal, dir, end);
    }

    throw new ERR_INVALID_ARG_TYPE(
      'value', ['number', 'string', 'Buffer', 'Uint8Array'], val,
    );
  }

  Buffer.prototype.indexOf = function indexOf(val, offset, end, encoding) {
    if (typeof end === 'string') {
      encoding = end;
      end = this.length;
    } else if (end === undefined) {
      end = this.length;
    }
    return bidirectionalIndexOf(this, val, offset, end, encoding, true);
  };

  Buffer.prototype.lastIndexOf = function lastIndexOf(val, offset, end, encoding) {
    if (typeof end === 'string') {
      encoding = end;
      end = this.length;
    } else if (end === undefined) {
      end = this.length;
    }
    return bidirectionalIndexOf(this, val, offset, end, encoding, false);
  };

  Buffer.prototype.includes = function includes(val, offset, end, encoding) {
    if (typeof end === 'string') {
      encoding = end;
      end = this.length;
    } else if (end === undefined) {
      end = this.length;
    }
    return bidirectionalIndexOf(this, val, offset, end, encoding, true) !== -1;
  };

  // Usage:
  //    buffer.fill(number[, offset[, end]])
  //    buffer.fill(buffer[, offset[, end]])
  //    buffer.fill(string[, offset[, end]][, encoding])
  Buffer.prototype.fill = function fill(value, offset, end, encoding) {
    return _fill(this, value, offset, end, encoding);
  };

  function _fill(buf, value, offset, end, encoding) {
    if (typeof value === 'string') {
      if (offset === undefined || typeof offset === 'string') {
        encoding = offset;
        offset = 0;
        end = buf.length;
      } else if (typeof end === 'string') {
        encoding = end;
        end = buf.length;
      }

      const normalizedEncoding = normalizeEncoding(encoding);
      if (normalizedEncoding === undefined) {
        validateString(encoding, 'encoding');
        throw new ERR_UNKNOWN_ENCODING(encoding);
      }

      if (value.length === 0) {
        // If value === '' default to zero.
        value = 0;
      } else if (value.length === 1) {
        // Fast path: If `value` fits into a single byte, use that numeric value.
        // ASCII shares this branch with utf8 since code < 128 covers the full
        // ASCII range; anything outside falls through to C++ bindingFill.
        if (normalizedEncoding === 'utf8' || normalizedEncoding === 'ascii') {
          const code = StringPrototypeCharCodeAt(value, 0);
          if (code < 128) {
            value = code;
          }
        } else if (normalizedEncoding === 'latin1') {
          value = StringPrototypeCharCodeAt(value, 0);
        }
      }
    } else {
      encoding = undefined;
    }

    if (offset === undefined) {
      offset = 0;
      end = buf.length;
    } else {
      validateOffset(offset, 'offset');
      // Invalid ranges are not set to a default, so can range check early.
      if (end === undefined) {
        end = buf.length;
      } else {
        validateOffset(end, 'end', 0, buf.length);
      }
      if (offset >= end)
        return buf;
    }


    if (typeof value === 'number') {
      // OOB check
      const byteLen = TypedArrayPrototypeGetByteLength(buf);
      const fillLength = end - offset;
      if (offset > end || fillLength + offset > byteLen)
        throw new ERR_BUFFER_OUT_OF_BOUNDS();

      TypedArrayPrototypeFill(buf, value, offset, end);
    } else {
      const res = bindingFill(buf, value, offset, end, encoding);
      if (res < 0) {
        if (res === -1)
          throw new ERR_INVALID_ARG_VALUE('value', value);
        throw new ERR_BUFFER_OUT_OF_BOUNDS();
      }
    }

    return buf;
  }

  Buffer.prototype.write = function write(string, offset, length, encoding) {
    const bufferLength = TypedArrayPrototypeGetLength(this);
    // Buffer#write(string);
    if (offset === undefined) {
      return utf8Write(this, string, 0, bufferLength);
    }
    // Buffer#write(string, encoding)
    if (length === undefined && typeof offset === 'string') {
      encoding = offset;
      length = bufferLength;
      offset = 0;

    // Buffer#write(string, offset[, length][, encoding])
    } else {
      validateOffset(offset, 'offset', 0, bufferLength);

      const remaining = bufferLength - offset;

      if (length === undefined) {
        length = remaining;
      } else if (typeof length === 'string') {
        encoding = length;
        length = remaining;
      } else {
        validateOffset(length, 'length', 0, bufferLength);
        if (length > remaining)
          length = remaining;
      }
    }

    if (!encoding || encoding === 'utf8')
      return utf8Write(this, string, offset, length);
    if (encoding === 'ascii')
      return asciiWrite(this, string, offset, length);

    const ops = getEncodingOps(encoding);
    if (ops === undefined)
      throw new ERR_UNKNOWN_ENCODING(encoding);
    return ops.write(this, string, offset, length);
  };

  Buffer.prototype.toJSON = function toJSON() {
    const bufferLength = TypedArrayPrototypeGetLength(this);
    if (bufferLength > 0) {
      const data = new Array(bufferLength);
      for (let i = 0; i < bufferLength; ++i)
        data[i] = this[i];
      return { type: 'Buffer', data };
    }
    return { type: 'Buffer', data: [] };
  };

  function adjustOffset(offset, length) {
    // Use Math.trunc() to convert offset to an integer value that can be larger
    // than an Int32. Hence, don't use offset | 0 or similar techniques.
    offset = MathTrunc(offset);
    if (offset === 0) {
      return 0;
    }
    if (offset < 0) {
      offset += length;
      return offset > 0 ? offset : 0;
    }
    if (offset < length) {
      return offset;
    }
    return NumberIsNaN(offset) ? 0 : length;
  }

  Buffer.prototype.subarray = function subarray(start, end) {
    const srcLength = TypedArrayPrototypeGetLength(this);
    start = adjustOffset(start, srcLength);
    end = end !== undefined ? adjustOffset(end, srcLength) : srcLength;
    const newLength = end > start ? end - start : 0;
    return new FastBuffer(this.buffer, this.byteOffset + start, newLength);
  };

  Buffer.prototype.slice = function slice(start, end) {
    return this.subarray(start, end);
  };

  function swap(b, n, m) {
    const i = b[n];
    b[n] = b[m];
    b[m] = i;
  }

  Buffer.prototype.swap16 = function swap16() {
    const len = TypedArrayPrototypeGetLength(this);
    if (len % 2 !== 0)
      throw new ERR_INVALID_BUFFER_SIZE('16-bits');
    for (let i = 0; i < len; i += 2)
      swap(this, i, i + 1);
    return this;
  };

  Buffer.prototype.swap32 = function swap32() {
    const len = TypedArrayPrototypeGetLength(this);
    if (len % 4 !== 0)
      throw new ERR_INVALID_BUFFER_SIZE('32-bits');
    for (let i = 0; i < len; i += 4) {
      swap(this, i, i + 3);
      swap(this, i + 1, i + 2);
    }
    return this;
  };

  Buffer.prototype.swap64 = function swap64() {
    const len = TypedArrayPrototypeGetLength(this);
    if (len % 8 !== 0)
      throw new ERR_INVALID_BUFFER_SIZE('64-bits');
    for (let i = 0; i < len; i += 8) {
      swap(this, i, i + 7);
      swap(this, i + 1, i + 6);
      swap(this, i + 2, i + 5);
      swap(this, i + 3, i + 4);
    }
    return this;
  };

  Buffer.prototype.toLocaleString = Buffer.prototype.toString;

  // ICU replaces what the target cannot encode with a question mark.
  function transcode(source, fromEncoding, toEncoding) {
    if (!isUint8Array(source)) {
      throw new ERR_INVALID_ARG_TYPE('source', ['Buffer', 'Uint8Array'], source);
    }
    if (source.length === 0) return new FastBuffer();
    const from = normalizeEncoding(fromEncoding), to = normalizeEncoding(toEncoding);
    const supported = ['ascii', 'latin1', 'utf16le', 'utf8'];
    if (!supported.includes(from) || !supported.includes(to))
      throw Object.assign(Error('Unable to transcode Buffer [U_ILLEGAL_ARGUMENT_ERROR]'),
        { code: 'U_ILLEGAL_ARGUMENT_ERROR', errno: 1 });
    let text = readers[from === 'ascii' ? 'latin1' : from](source);
    if (from === 'ascii') text = text.replace(/[\x80-\xff]/g, '\ufffd');
    if (to === 'latin1') text = text.replace(/[^\0-\xff]/gu, '?');
    if (to === 'ascii') text = text.replace(/[^\0-\x7f]/gu, '?');
    return Buffer.from(text, to);
  }

  function contents(input) {
    if (!isTypedArray(input) && !isAnyArrayBuffer(input))
      throw new ERR_INVALID_ARG_TYPE('input', ['ArrayBuffer', 'Buffer', 'TypedArray'], input);
    if (input.detached || input.buffer?.detached)
      throw Object.assign(Error('Cannot validate on a detached buffer'), { code: 'ERR_INVALID_STATE' });
    return isTypedArray(input) ? bytesOf(input) : new Uint8Array(input);
  }
  function isUtf8(input) {
    const bytes = contents(input);
    try { new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes); return true; } catch { return false; }
  }
  function isAscii(input) {
    return contents(input).every((byte) => byte < 128);
  }

  // The build drops the names of function expressions.
  for (const owner of [Buffer, Buffer.prototype])
    for (const [name, { value }] of Object.entries(Object.getOwnPropertyDescriptors(owner)))
      if (typeof value === 'function' && !value.name) ObjectDefineProperty(value, 'name', { value: name, configurable: true });

  const module = {
    Buffer,
    SlowBuffer: host.deprecate(SlowBuffer,
      'SlowBuffer() is deprecated. Please use Buffer.allocUnsafeSlow()', 'DEP0030'),
    transcode, isUtf8, isAscii,
    kMaxLength: limits.bytes, kStringMaxLength: limits.characters,
  };
  ObjectDefineProperty(module, 'constants', {
    enumerable: true, value: Object.defineProperties({}, {
      MAX_LENGTH: { value: limits.bytes, enumerable: true },
      MAX_STRING_LENGTH: { value: limits.characters, enumerable: true },
    }),
  });
  ObjectDefineProperty(module, 'INSPECT_MAX_BYTES', {
    configurable: true, enumerable: true,
    get() { return INSPECT_MAX_BYTES; },
    set(val) {
      validateNumber(val, 'INSPECT_MAX_BYTES', 0);
      INSPECT_MAX_BYTES = val;
    },
  });
  return module;
}
