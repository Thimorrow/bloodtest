function createCrypto(hmac, timingSafe, binary) {
  function bytes(data) {
    if (ArrayBuffer.isView(data))
      return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
    if (data instanceof ArrayBuffer ||
        (typeof SharedArrayBuffer !== "undefined" && data instanceof SharedArrayBuffer))
      return new Uint8Array(data);
    throw TypeError("Expected binary data");
  }

  function count(n) {
    if (typeof n !== "number") throw TypeError("Expected a numeric byte count");
    if (!Number.isSafeInteger(n) || n < 0 || n > 67108864)
      throw RangeError("Invalid byte count (64 MiB limit)");
    return n;
  }

  function randomBytes(n, callback) {
    if (callback !== undefined && typeof callback !== "function")
      throw TypeError("Expected a callback");
    const data = binary("random", null, count(n));
    const result = Buffer.from(data.buffer);
    if (callback) return process.nextTick(callback, null, result);
    return result;
  }

  function randomFillSync(view, offset = 0, size) {
    const out = bytes(view);
    const unit = view.BYTES_PER_ELEMENT || 1;
    const at = count(offset) * unit;
    const length = size === undefined ? out.byteLength - at : count(size) * unit;
    if (at > out.byteLength || length > out.byteLength - at)
      throw RangeError("Random fill is outside the buffer");
    if (length) out.set(binary("random", null, count(length)), at);
    return view;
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

  // Advertise only digests implemented by this native bridge. Callers may
  // freely modify the array returned by getHashes without changing support.
  const hashNames = ["md5", "sha1", "sha224", "sha256", "sha384", "sha512"];
  function getHashes() { return hashNames.slice(); }

  function hashName(name) {
    if (typeof name !== "string") throw TypeError("Expected a digest name");
    name = name.toLowerCase().replace(/^sha-/, "sha");
    if (!hashNames.includes(name))
      throw Error("Unsupported digest: " + name);
    return name;
  }

  function createHash(name, options) {
    const algorithm = hashName(name);
    if (options !== undefined) throw TypeError("Unsupported hash options");
    function state(chunks, size) {
      function active() {
        if (!chunks)
          throw Object.assign(Error("Digest already called"), {
            code: "ERR_CRYPTO_HASH_FINALIZED",
          });
      }
      return {
        update(value, encoding) {
          active();
          if (typeof value !== "string" && !ArrayBuffer.isView(value))
            throw TypeError("Expected a string or binary view");
          const item = typeof value === "string" ? Buffer.from(value, encoding) : Buffer.from(bytes(value));
          size = count(size + item.length);
          chunks.push(item);
          return this;
        },
        copy() {
          active();
          return state(chunks.slice(), size);
        },
        digest(encoding) {
          active();
          const source = chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size);
          chunks = null;
          const out = Buffer.from(binary(algorithm, source, 0).buffer);
          return encoding && encoding !== "buffer" ? out.toString(encoding) : out;
        },
      };
    }
    return state([], 0);
  }

  const subtle = {
    async digest(algorithm, input) {
      const id = typeof algorithm === "string" ? algorithm : algorithm?.name;
      if (!/^SHA-(1|256|384|512)$/i.test(id))
        throw new DOMException("Unknown digest", "NotSupportedError");
      return binary(hashName(id), bytes(input), 0).buffer;
    },
  };
  const webcrypto = { getRandomValues, randomUUID, subtle };
  function binaryHex(value, allowBuffer = true) {
    if (ArrayBuffer.isView(value))
      return Buffer.from(
        value.buffer,
        value.byteOffset,
        value.byteLength,
      ).toString("hex");
    if (
      allowBuffer &&
      (value instanceof ArrayBuffer ||
        (typeof SharedArrayBuffer !== "undefined" &&
          value instanceof SharedArrayBuffer))
    )
      return Buffer.from(value).toString("hex");
    throw TypeError("Expected binary data");
  }

  function createHmac(algorithm, key) {
    if (typeof algorithm !== "string")
      throw TypeError("Expected a digest name");
    if (algorithm.toLowerCase() !== "sha256")
      throw Error("Unsupported digest: " + algorithm);
    // Snapshot input bytes at each call, including mutable Buffer slices.
    let keyHex =
      typeof key === "string"
        ? Buffer.from(key).toString("hex")
        : binaryHex(key);
    let chunks = [];
    return {
      update(data, encoding) {
        if (!chunks)
          throw Object.assign(Error("Digest already called"), {
            code: "ERR_CRYPTO_HASH_FINALIZED",
          });
        chunks.push(
          typeof data === "string"
            ? Buffer.from(data, encoding).toString("hex")
            : binaryHex(data, false),
        );
        return this;
      },
      digest(encoding) {
        const hex = chunks ? hmac(keyHex, chunks.join("")) : "";
        chunks = null;
        keyHex = null;
        const result = Buffer.from(hex, "hex");
        return encoding ? result.toString(encoding) : result;
      },
    };
  }

  function timingSafeEqual(a, b) {
    const left = binaryHex(a);
    const right = binaryHex(b);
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
    getHashes, createHash, createHmac, timingSafeEqual, getRandomValues, randomBytes,
    randomFillSync, randomUUID, subtle, webcrypto,
  };
}
