function createCrypto(hmac, timingSafe) {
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

  return { createHmac, timingSafeEqual };
}
