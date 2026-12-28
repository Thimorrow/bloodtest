function createCrypto(timingSafe, binary, later, events, getSubtle) {
  function bytes(data) {
    if (ArrayBuffer.isView(data))
      return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
    if (data instanceof ArrayBuffer ||
        (typeof SharedArrayBuffer !== "undefined" && data instanceof SharedArrayBuffer))
      return new Uint8Array(data);
    throw TypeError("Expected binary data");
  }

  // Shared by the node:crypto module. Load the event helpers on failure only.
  const failure = (...args) => events().failure(...args);
  const invalidType = (...args) => events().invalidType(...args);
  function outOfRange(name, range, value) {
    let text = events().inspect(value);
    if (Number.isInteger(value) && Math.abs(value) > 2 ** 32)
      text = text.replace(/\B(?=(\d{3})+$)/g, "_");
    return failure(RangeError, "ERR_OUT_OF_RANGE",
      `The value of "${name}" is out of range. It must be ${range}. Received ${text}`);
  }
  function invalidValue(name, value, reason = "is invalid") {
    const kind = name.includes(".") ? "property" : "argument";
    return failure(TypeError, "ERR_INVALID_ARG_VALUE",
      `The ${kind} '${name}' ${reason}. Received ${events().inspect(value)}`);
  }
  function checkFunction(value) {
    if (typeof value !== "function") throw invalidType("callback", "of type function", value);
  }
  function checkInteger(value, name, min, max) {
    if (typeof value !== "number") throw invalidType(name, "of type number", value);
    if (!Number.isInteger(value)) throw outOfRange(name, "an integer", value);
    if (value < min || value > max) throw outOfRange(name, `>= ${min} && <= ${max}`, value);
  }

  // Match Node's checks first, then the limit of one native transfer.
  function elements(n, name, unit, max, limit = max) {
    if (typeof n !== "number") throw invalidType(name, "of type number", n);
    n *= unit;
    if (!(n >= 0 && n <= max)) throw outOfRange(name, `>= 0 && <= ${max}`, n);
    if (n > limit) throw RangeError("Invalid byte count (64 MiB limit)");
    return Math.trunc(n);
  }
  const maxInt = 2 ** 31 - 1;
  const maxBytes = 67108864;

  function randomBytes(n, callback) {
    const size = elements(n, "size", 1, maxInt, maxBytes);
    if (callback !== undefined) checkFunction(callback);
    const result = Buffer.from(binary("random", null, size).buffer);
    if (callback) return later(callback, null, result);
    return result;
  }

  function randomRange(view, offset, size) {
    if (!ArrayBuffer.isView(view) && !(view instanceof ArrayBuffer) &&
        !(typeof SharedArrayBuffer !== "undefined" && view instanceof SharedArrayBuffer))
      throw invalidType("buf", "an instance of ArrayBuffer or ArrayBufferView", view);
    const out = bytes(view);
    const unit = view.BYTES_PER_ELEMENT || 1;
    const at = elements(offset, "offset", unit, out.byteLength);
    const length = size === undefined ? out.byteLength - at : elements(size, "size", unit, maxInt);
    if (at + length > out.byteLength)
      throw outOfRange("size + offset", "<= " + out.byteLength, at + length);
    if (length > maxBytes) throw RangeError("Invalid byte count (64 MiB limit)");
    return () => {
      if (length) out.set(binary("random", null, length), at);
      return view;
    };
  }

  function randomFillSync(view, offset = 0, size) {
    return randomRange(view, offset, size)();
  }

  function getRandomValues(view) {
    if (!ArrayBuffer.isView(view) || view instanceof DataView ||
        view instanceof Float32Array || view instanceof Float64Array ||
        (typeof Float16Array === "function" && view instanceof Float16Array))
      throw new DOMException("Expected an integer typed array", "TypeMismatchError");
    if (view.byteLength > 65536)
      throw new DOMException("Requested more than 65536 bytes", "QuotaExceededError");
    return randomFillSync(view);
  }

  // Keep the entropy private to this VM. Consume every byte at most once.
  let entropy, cursor = 0;
  function randomUUID(options = {}) {
    if (!options || typeof options !== "object" || Array.isArray(options))
      throw TypeError("Expected UUID options");
    const { disableEntropyCache = false } = options;
    if (typeof disableEntropyCache !== "boolean")
      throw TypeError("disableEntropyCache must be a boolean");
    let b;
    if (disableEntropyCache) b = randomBytes(16);
    else {
      if (!entropy || cursor === entropy.length) {
        entropy = randomBytes(2048);
        cursor = 0;
      }
      b = entropy.subarray(cursor, cursor + 16);
      cursor += 16;
    }
    b[6] = (b[6] & 15) | 64;
    b[8] = (b[8] & 63) | 128;
    const s = b.toString("hex");
    return s.slice(0, 8) + "-" + s.slice(8, 12) + "-" + s.slice(12, 16) +
      "-" + s.slice(16, 20) + "-" + s.slice(20);
  }

  const subtle = {
    async digest(algorithm, input) {
      const id = typeof algorithm === "string" ? algorithm : algorithm?.name;
      if (!/^SHA-(1|256|384|512)$/i.test(id))
        throw new DOMException("Unknown digest", "NotSupportedError");
      return binary(id.toLowerCase().replace("-", ""), bytes(input), 0).buffer;
    },
  };
  // The remaining methods share their implementation with node:crypto.
  for (const name of ["generateKey", "importKey", "exportKey", "sign", "verify", "encrypt",
                      "decrypt", "deriveBits", "deriveKey", "wrapKey", "unwrapKey"])
    subtle[name] = async (...args) => getSubtle()[name](...args);
  const webcrypto = { getRandomValues, randomUUID, subtle };
  function binaryHex(value, name) {
    try {
      return Buffer.from(bytes(value)).toString("hex");
    } catch {
      throw invalidType(name, "an instance of ArrayBuffer, Buffer, TypedArray, or DataView", value);
    }
  }

  function timingSafeEqual(a, b) {
    const left = binaryHex(a, "buf1");
    const right = binaryHex(b, "buf2");
    if (left.length !== right.length)
      throw Object.assign(
        RangeError("Input buffers must have the same byte length"),
        {
          code: "ERR_CRYPTO_TIMING_SAFE_EQUAL_LENGTH",
        },
      );
    return timingSafe(left, right);
  }

  return {
    timingSafeEqual, getRandomValues, randomBytes, randomFillSync, randomUUID, subtle, webcrypto,
    // Internal to native/node-crypto.js.
    tools: {
      bytes, failure, invalidType, outOfRange, invalidValue, checkFunction, checkInteger, randomRange, later,
    },
  };
}
