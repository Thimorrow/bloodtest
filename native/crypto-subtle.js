// Web Crypto over the same handles and native operations as node:crypto.
// Algorithms without a native implementation are rejected as unsupported.
function createSubtle(api, tools) {
  const {
    bytes, failure, call, output, digestSizes, importHandle, exportKey, exportJWK, exportRaw, secretHandle,
    deriveSecret, pairJob, handleOf: handleOfObject, signatureHeader, hmac, randomBytes, cryptoKeys,
  } = tools;
  const fail = (name, message) => { throw new DOMException(message, name); };
  const typeError = (code, message) => failure(TypeError, "ERR_" + code, message);
  const missing = (value, name) => {
    if (value === undefined) throw typeError("MISSING_OPTION", `Algorithm member "${name}" is required`);
  };
  const buffer = (data) => new Uint8Array(data).buffer;
  const usageNames = ["encrypt", "decrypt", "sign", "verify", "deriveKey", "deriveBits", "wrapKey", "unwrapKey"];
  const cipherUsages = ["encrypt", "decrypt", "wrapKey", "unwrapKey"];
  const derive = ["deriveKey", "deriveBits"];
  const signature = { public: ["verify"], private: ["sign"] };
  const algorithms = {
    "HMAC": { secret: ["sign", "verify"], hash: true },
    "AES-GCM": { secret: cipherUsages, aes: "gcm" },
    "AES-CBC": { secret: cipherUsages, aes: "cbc" },
    "AES-CTR": { secret: cipherUsages, aes: "ctr" },
    "PBKDF2": { secret: derive, kdf: true },
    "HKDF": { secret: derive, kdf: true },
    "ECDSA": { ...signature, kind: "ec", use: "sig" },
    "ECDH": { public: [], private: derive, kind: "ec", use: "enc" },
    "Ed25519": { ...signature, kind: "ed25519", use: "sig" },
    "X25519": { public: [], private: derive, kind: "x25519", use: "enc" },
    "RSASSA-PKCS1-v1_5": { ...signature, kind: "rsa", use: "sig", hash: true, jwa: "RS" },
    "RSA-PSS": { ...signature, kind: "rsa", use: "sig", hash: true, jwa: "PS" },
    "RSA-OAEP": {
      public: ["encrypt", "wrapKey"], private: ["decrypt", "unwrapKey"],
      kind: "rsa", use: "enc", hash: true, jwa: "RSA-OAEP",
    },
  };
  const curves = { "P-256": "prime256v1", "P-384": "secp384r1", "P-521": "secp521r1" };

  // Read each algorithm member once and copy its bytes before any await.
  function normalize(value, extra = {}) {
    const input = typeof value === "string" ? { name: value } : value;
    if (input === null || typeof input !== "object")
      throw typeError("INVALID_ARG_TYPE", "Expected an algorithm name or object");
    missing(input.name, "name");
    const name = Object.keys(algorithms).find((key) => key.toLowerCase() === String(input.name).toLowerCase());
    if (!name) fail("NotSupportedError", "Unrecognized algorithm name");
    const result = { name };
    for (const [key, read] of Object.entries(extra)) result[key] = read(input[key], key);
    return result;
  }
  function hashOf(value) {
    missing(value, "hash");
    const name = String(typeof value === "string" ? value : value?.name).toUpperCase();
    if (!/^SHA-(1|256|384|512)$/.test(name)) fail("NotSupportedError", "Unrecognized hash algorithm");
    return { name };
  }
  const digest = (hash) => hash.name.toLowerCase().replace("-", "");
  const optional = (read) => (value, key) => value === undefined ? undefined : read(value, key);
  function data(value, name = "data") {
    missing(value, name);
    if (!ArrayBuffer.isView(value) && !(value instanceof ArrayBuffer))
      throw typeError("INVALID_ARG_TYPE", `Expected "${name}" to be an ArrayBuffer or a view`);
    return bytes(value).slice();
  }
  const integer = (min, max) => (value, name) => {
    missing(value, name);
    const number = Math.trunc(Number(value));
    if (!(number >= min && number <= max)) throw typeError("OUT_OF_RANGE", `Invalid algorithm member "${name}"`);
    return number;
  };
  const uint32 = integer(0, 2 ** 32 - 1);

  const slots = new WeakMap();
  class CryptoKey {
    constructor() { throw typeError("ILLEGAL_CONSTRUCTOR", "Illegal constructor"); }
    get type() { return slot(this).handle.type; }
    get extractable() { return slot(this).extractable; }
    get algorithm() { return slot(this).algorithm; }
    get usages() { return slot(this).usages; }
  }
  Object.defineProperty(CryptoKey.prototype, Symbol.toStringTag, { value: "CryptoKey", configurable: true });
  function slot(key, name = "key") {
    const state = key !== null && typeof key === "object" ? slots.get(key) : undefined;
    if (!state) throw typeError("INVALID_ARG_TYPE", `Expected "${name}" to be a CryptoKey`);
    return state;
  }
  cryptoKeys.handleOf = (key) =>
    key !== null && typeof key === "object" ? slots.get(key)?.handle : undefined;
  function readUsages(value) {
    if (value === null || typeof value !== "object" || !value[Symbol.iterator])
      throw typeError("INVALID_ARG_TYPE", "Expected key usages");
    const usages = [...value];
    for (const usage of usages)
      if (!usageNames.includes(usage)) throw typeError("INVALID_ARG_VALUE", "Invalid key usage: " + String(usage));
    return usageNames.filter((name) => usages.includes(name));
  }
  function makeKey(handle, algorithm, extractable, usages, action = "importing") {
    const allowed = algorithms[algorithm.name][handle.type];
    if (!allowed || usages.some((usage) => !allowed.includes(usage)))
      fail("SyntaxError", `Unsupported key usage for a ${algorithm.name} key`);
    if (handle.type !== "public" && !usages.length)
      fail("SyntaxError", `Usages cannot be empty when ${action} a ${handle.type} key.`);
    const key = Object.create(CryptoKey.prototype);
    slots.set(key, { handle, algorithm, extractable: handle.type === "public" || !!extractable, usages });
    return key;
  }
  function usable(key, name, usage) {
    const state = slot(key);
    if (state.algorithm.name !== name) fail("InvalidAccessError", "Key algorithm mismatch");
    if (!state.usages.includes(usage)) fail("InvalidAccessError", `Unable to use this key to ${usage}`);
    return state;
  }
  // Native failures carry Node codes. The web API only reports DOM exceptions.
  function attempt(work, name = "OperationError", message = "The operation failed for an operation-specific reason") {
    try {
      return work();
    } catch (cause) {
      if (cause instanceof DOMException) throw cause;
      const unsupported = cause?.code === "ERR_CRYPTO_UNSUPPORTED_OPERATION";
      throw Object.defineProperty(
        new DOMException(unsupported ? cause.message : message, unsupported ? "NotSupportedError" : name),
        "cause", { value: cause, configurable: true, writable: true });
    }
  }

  // Attach the algorithm members that belong to one kind of key.
  function describe(params, handle) {
    const { name, hash, namedCurve } = params;
    const info = algorithms[name];
    if (info.kind && handle.details.kind !== info.kind) fail("DataError", "Invalid key type");
    if (info.kind === "rsa") {
      const { bits, exponent } = handle.details;
      const publicExponent = [];
      for (let rest = exponent; rest; rest = Math.floor(rest / 256)) publicExponent.unshift(rest % 256);
      return { name, modulusLength: bits, publicExponent: Uint8Array.from(publicExponent), hash };
    }
    if (info.kind === "ec") {
      if (handle.details.curve !== curves[namedCurve]) fail("DataError", "Named curve mismatch");
      return { name, namedCurve };
    }
    if (info.aes) {
      const length = handle.data.length * 8;
      if (![128, 192, 256].includes(length)) fail("DataError", "Invalid key length");
      return { name, length };
    }
    if (name === "HMAC") {
      const size = handle.data.length * 8;
      if (!size) fail("DataError", "Zero-length key is not supported");
      if (params.length !== undefined && params.length !== size) fail("DataError", "Invalid key length");
      return { name, length: size, hash };
    }
    return { name };
  }
  function keyParams(value) {
    const { name } = normalize(value);
    const info = algorithms[name];
    const extra = {};
    if (info.hash) extra.hash = hashOf;
    if (name === "HMAC") extra.length = optional(uint32);
    if (info.kind === "ec") extra.namedCurve = (curve) => {
      if (!Object.hasOwn(curves, curve)) fail("NotSupportedError", "Unrecognized namedCurve");
      return curve;
    };
    return normalize(value, extra);
  }
  function checkJWK(jwk, params, extractable, usages) {
    const { name, hash } = params;
    const info = algorithms[name];
    const kty = info.aes || name === "HMAC" ? "oct" : { rsa: "RSA", ec: "EC" }[info.kind] ?? "OKP";
    if (jwk.kty !== kty) fail("DataError", 'Invalid JWK "kty" Parameter');
    if (usages.length && jwk.use !== undefined && jwk.use !== (info.use ?? (info.aes ? "enc" : "sig")))
      fail("DataError", 'Invalid JWK "use" Parameter');
    if (jwk.key_ops !== undefined && (!Array.isArray(jwk.key_ops) ||
        new Set(jwk.key_ops).size !== jwk.key_ops.length || usages.some((usage) => !jwk.key_ops.includes(usage))))
      fail("DataError", "Key operations and usage mismatch");
    if (jwk.ext === false && extractable) fail("DataError", 'JWK "ext" Parameter and extractable mismatch');
    if (info.kind && info.kind !== "rsa" && jwk.crv !== (params.namedCurve ?? name))
      fail("DataError", 'JWK "crv" does not match the requested algorithm');
    if (jwk.alg === undefined) return;
    const expected = jwaName(params, (jwk.k?.length * 6) >> 3);
    if (expected && ![].concat(expected).includes(jwk.alg))
      fail("DataError", 'JWK "alg" does not match the requested algorithm');
  }
  function jwaName({ name, hash, namedCurve }, size) {
    const { aes, jwa } = algorithms[name];
    const bits = hash?.name.slice(4);
    if (aes) return `A${size * 8}${aes.toUpperCase()}`;
    if (name === "HMAC") return "HS" + bits;
    if (jwa === "RSA-OAEP") return bits === "1" ? jwa : `${jwa}-${bits}`;
    if (jwa) return jwa + bits;
    if (name === "ECDSA") return { "P-256": "ES256", "P-384": "ES384", "P-521": "ES512" }[namedCurve];
    return name === "Ed25519" ? ["Ed25519", "EdDSA"] : undefined;
  }

  function importSync(format, input, params, extractable, usages) {
    const info = algorithms[params.name];
    const unavailable = () => fail("NotSupportedError", `Unable to import ${params.name} using ${format} format`);
    let handle;
    if (format === "jwk") {
      if (info.kdf) unavailable();
      if (input === null || typeof input !== "object" || ArrayBuffer.isView(input) || input instanceof ArrayBuffer)
        throw typeError("INVALID_ARG_TYPE", "Expected a JSON Web Key");
      checkJWK(input, params, extractable, usages);
      if (!info.kind) {
        if (typeof input.k !== "string") fail("DataError", "Invalid keyData");
        handle = secretHandle(Buffer.from(input.k, "base64url"));
      } else {
        const jwk = Object.fromEntries(Object.entries(input).filter(([, value]) => typeof value === "string"));
        handle = attempt(() => importHandle({
          want: input.d === undefined ? "public" : "private", format, jwk,
        }), "DataError", "Invalid keyData");
      }
    } else {
      input = data(input, "keyData");
      if (!info.kind) {
        if (format !== "raw") unavailable();
        if (info.kdf && extractable) fail("SyntaxError", `${params.name} keys are not extractable`);
        handle = secretHandle(input);
      } else {
        if (format === "raw" ? info.kind === "rsa" : format !== "spki" && format !== "pkcs8") unavailable();
        const want = format === "pkcs8" ? "private" : "public";
        const header = format === "raw" ?
          { format: "raw-public", kind: info.kind, curve: curves[params.namedCurve] } : { format: "der", type: format };
        handle = attempt(() => importHandle({ want, ...header }, input), "DataError", "Invalid keyData");
      }
    }
    return makeKey(handle, describe(params, handle), extractable, usages);
  }
  function exportSync(format, key) {
    const { handle, algorithm, extractable, usages } = slot(key);
    if (!extractable) fail("InvalidAccessError", "key is not extractable");
    const info = algorithms[algorithm.name];
    if (format === "jwk" && !info.kdf) {
      const jwk = info.kind ? exportJWK(handle) : { kty: "oct", k: handle.data.toString("base64url") };
      const alg = algorithm.name === "ECDSA" ? undefined : jwaName(algorithm, handle.data.length);
      return { key_ops: usages.slice(), ext: true, ...jwk, ...(alg && { alg: [].concat(alg)[0] }) };
    }
    if (format === "raw" && !info.kind && !info.kdf) return buffer(handle.data);
    if (format === "raw" && info.kind !== "rsa" && handle.type === "public") return buffer(exportRaw(handle));
    if ((format === "spki" && handle.type === "public") || (format === "pkcs8" && handle.type === "private"))
      return buffer(exportKey(handle, { format: "der", type: format }));
    if (["raw", "spki", "pkcs8", "jwk"].includes(format))
      fail(info.kind && format !== "raw" ? "InvalidAccessError" : "NotSupportedError",
        `Unable to export ${algorithm.name} ${handle.type} key using ${format} format`);
    throw typeError("INVALID_ARG_VALUE", "Invalid key format: " + String(format));
  }

  function aesParams(value) {
    const { name } = normalize(value);
    const { aes } = algorithms[name];
    if (aes === "gcm") {
      const params = normalize(value, { iv: data, additionalData: optional(data), tagLength: optional(uint32) });
      params.tagLength ??= 128;
      if (![32, 64, 96, 104, 112, 120, 128].includes(params.tagLength))
        fail("OperationError", `${params.tagLength} is not a valid AES-GCM tag length`);
      if (!params.iv.length) fail("OperationError", "algorithm.iv must not be empty");
      return params;
    }
    if (aes === "cbc") {
      const params = normalize(value, { iv: data });
      if (params.iv.length !== 16) fail("OperationError", "algorithm.iv must contain exactly 16 bytes");
      return params;
    }
    if (aes === "ctr") {
      const params = normalize(value, { counter: data, length: integer(0, 255) });
      if (params.counter.length !== 16) fail("OperationError", "algorithm.counter must contain exactly 16 bytes");
      if (params.length < 1 || params.length > 128) fail("OperationError", "AES-CTR algorithm.length must be between 1 and 128");
      return params;
    }
    if (name === "RSA-OAEP") return normalize(value, { label: optional(data) });
    fail("NotSupportedError", "Unrecognized algorithm name");
  }
  // The counter occupies the low bits only. Split where those bits wrap.
  function counterMode(key, { counter, length }, input) {
    const number = BigInt("0x" + Buffer.from(counter).toString("hex"));
    const size = 1n << BigInt(length);
    const blocks = BigInt(Math.ceil(input.length / 16));
    if (blocks > size) fail("OperationError", "The counter would repeat");
    const run = (value, part) => part.length ? output({ op: "ctr" }, key,
      Buffer.from(value.toString(16).padStart(32, "0"), "hex"), part) : Buffer.alloc(0);
    const room = size - number % size;
    const split = room < blocks ? Number(room) * 16 : input.length;
    return Buffer.concat([run(number, input.subarray(0, split)), run(number - number % size, input.subarray(split))]);
  }
  function cipher(decrypt, params, { handle, algorithm }, input) {
    if (params.name === "RSA-OAEP") {
      const { label: oaepLabel = new Uint8Array() } = params;
      const hash = digest(algorithm.hash);
      return output({ op: decrypt ? "decrypt" : "encrypt", want: handle.type, hash, mgf: hash }, handle.data, input, oaepLabel);
    }
    const mode = algorithms[params.name].aes;
    if (mode === "ctr") return counterMode(handle.data, params, input);
    const name = `aes-${handle.data.length * 8}-${mode}`;
    const size = params.tagLength / 8;
    const options = mode === "gcm" ? { authTagLength: size } : undefined;
    const state = (decrypt ? api.createDecipheriv : api.createCipheriv)(name, handle.data, params.iv, options);
    if (params.additionalData) state.setAAD(params.additionalData);
    if (mode === "gcm" && decrypt) {
      if (input.length < size) fail("OperationError", "The provided data is too small.");
      state.setAuthTag(input.subarray(input.length - size));
      input = input.subarray(0, input.length - size);
    }
    const parts = [state.update(input), state.final()];
    if (mode === "gcm" && !decrypt) parts.push(state.getAuthTag());
    return Buffer.concat(parts);
  }
  function crypt(decrypt, usage, algorithm, key, input) {
    const params = aesParams(algorithm);
    const state = usable(key, params.name, usage);
    return buffer(attempt(() => cipher(decrypt, params, state, input)));
  }

  function signatureJob(algorithm, key, usage) {
    const { name } = normalize(algorithm);
    if (algorithms[name].use !== "sig" && name !== "HMAC") fail("NotSupportedError", "Unrecognized algorithm name");
    const params = normalize(algorithm,
      name === "ECDSA" ? { hash: hashOf } : name === "RSA-PSS" ? { saltLength: uint32 } : {});
    const state = usable(key, name, usage);
    const hash = params.hash ?? state.algorithm.hash;
    return { name, handle: state.handle, hash: hash && digest(hash), salt: params.saltLength };
  }
  const signOptions = ({ name, salt }) => ({ padding: name === "RSA-PSS" ? 6 : undefined, salt, p1363: true });

  function deriveBitsSync(algorithm, key, length, usage) {
    const { name } = normalize(algorithm);
    const info = algorithms[name];
    if (info.kdf) {
      const params = normalize(algorithm, name === "PBKDF2" ?
        { hash: hashOf, salt: data, iterations: uint32 } : { hash: hashOf, salt: data, info: data });
      const { handle } = usable(key, name, usage);
      if (length == null) fail("OperationError", "length cannot be null");
      if (length % 8) fail("OperationError", "length must be a multiple of 8");
      const hash = digest(params.hash);
      if (name === "PBKDF2" && !params.iterations) fail("OperationError", "iterations cannot be zero");
      if (name === "HKDF" && length / 8 > 255 * digestSizes[hash])
        fail("OperationError", "length exceeds the maximum derived bit length");
      if (!length) return new ArrayBuffer(0);
      return attempt(() => buffer(name === "PBKDF2" ?
        output({ op: "pbkdf2", hash, n: params.iterations, length: length / 8 }, handle.data, params.salt) :
        output({ op: "hkdf", hash, length: length / 8 }, handle.data, params.salt, params.info)));
    }
    if (name !== "ECDH" && name !== "X25519") fail("NotSupportedError", "Unrecognized algorithm name");
    const { public: peer } = normalize(algorithm, { public: (value) => slot(value, "algorithm.public") });
    const own = usable(key, name, usage);
    if (peer.handle.type !== "public") fail("InvalidAccessError", "algorithm.public must be a public key");
    if (peer.algorithm.name !== name) fail("InvalidAccessError", "The public and private keys must be of the same type");
    if (peer.algorithm.namedCurve !== own.algorithm.namedCurve) fail("InvalidAccessError", "Named curve mismatch");
    const secret = attempt(() => deriveSecret(own.handle, peer.handle));
    if (length == null) return buffer(secret);
    const size = Math.ceil(length / 8);
    if (size > secret.length) fail("OperationError", "derived bit length is too small");
    const result = new Uint8Array(secret.subarray(0, size));
    if (length % 8) result[size - 1] &= 0xff << (8 - length % 8);
    return result.buffer;
  }
  function keyLength(params, value) {
    const { name, hash } = params;
    if (algorithms[name].aes) {
      const { length } = normalize(value, { length: integer(0, 65535) });
      if (![128, 192, 256].includes(length)) fail("OperationError", "Invalid key length");
      return length;
    }
    if (name === "HMAC") {
      if (params.length === 0) fail("OperationError", "Zero-length key is not supported");
      return params.length ?? (/(384|512)$/.test(hash.name) ? 1024 : 512);
    }
    if (algorithms[name].kdf) return null;
    fail("NotSupportedError", `Unable to derive a ${name} key`);
  }

  const subtle = {
    async generateKey(algorithm, extractable, keyUsages) {
      const params = keyParams(algorithm);
      const { name } = params;
      const info = algorithms[name];
      const usages = readUsages(keyUsages);
      if (info.kdf) fail("NotSupportedError", "Unrecognized algorithm name");
      if (!info.kind) {
        const length = keyLength(params, algorithm);
        if (length % 8) fail("NotSupportedError", "Unsupported algorithm.length");
        const handle = secretHandle(randomBytes(length / 8));
        return makeKey(handle, describe(params, handle), extractable, usages, "creating");
      }
      const options = { namedCurve: curves[params.namedCurve] };
      if (info.kind === "rsa") {
        const { modulusLength, publicExponent } = normalize(algorithm, { modulusLength: uint32, publicExponent: data });
        options.modulusLength = modulusLength;
        options.publicExponent = Number(BigInt("0x0" + Buffer.from(publicExponent).toString("hex")));
      }
      if (usages.some((usage) => !info.public.includes(usage) && !info.private.includes(usage)))
        fail("SyntaxError", `Unsupported key usage for a ${name} key`);
      const [publicKey, privateKey] = attempt(() => pairJob(info.kind, options)()).map(handleOfObject)
        .map((handle) => makeKey(handle, describe(params, handle), extractable,
          usages.filter((usage) => info[handle.type].includes(usage)), "creating"));
      return { publicKey, privateKey };
    },
    async importKey(format, input, algorithm, extractable, keyUsages) {
      const params = keyParams(algorithm);
      const usages = readUsages(keyUsages);
      if (!["raw", "spki", "pkcs8", "jwk"].includes(format))
        throw typeError("INVALID_ARG_VALUE", "Invalid key format: " + String(format));
      return importSync(format, input, params, !!extractable, usages);
    },
    async exportKey(format, key) { return exportSync(format, key); },
    async sign(algorithm, key, input) {
      input = data(input);
      const job = signatureJob(algorithm, key, "sign");
      const { name, handle, hash } = job;
      if (name === "HMAC") return buffer(hmac(hash, handle.data, Buffer.from(input.buffer)));
      return buffer(attempt(() => output(signatureHeader("sign", handle, hash, signOptions(job)), handle.data, input)));
    },
    async verify(algorithm, key, signature, input) {
      signature = data(signature, "signature");
      input = data(input);
      const job = signatureJob(algorithm, key, "verify");
      const { name, handle, hash } = job;
      if (name === "HMAC") {
        const expected = hmac(hash, handle.data, Buffer.from(input.buffer));
        return expected.length === signature.length && api.timingSafeEqual(expected, signature);
      }
      return attempt(() => call(signatureHeader("verify", handle, hash, signOptions(job)),
        handle.data, input, signature).header.ok);
    },
    async encrypt(algorithm, key, input) { return crypt(false, "encrypt", algorithm, key, data(input)); },
    async decrypt(algorithm, key, input) { return crypt(true, "decrypt", algorithm, key, data(input)); },
    async deriveBits(algorithm, key, length = null) {
      return deriveBitsSync(algorithm, key, length === null ? null : uint32(length, "length"), "deriveBits");
    },
    async deriveKey(algorithm, key, derivedAlgorithm, extractable, keyUsages) {
      const params = keyParams(derivedAlgorithm);
      const usages = readUsages(keyUsages);
      const secret = deriveBitsSync(algorithm, key, keyLength(params, derivedAlgorithm), "deriveKey");
      return importSync("raw", secret, params, !!extractable, usages);
    },
    async wrapKey(format, key, wrappingKey, algorithm) {
      const exported = exportSync(format, key);
      const input = format === "jwk" ? new TextEncoder().encode(JSON.stringify(exported)) : new Uint8Array(exported);
      return crypt(false, "wrapKey", algorithm, wrappingKey, input);
    },
    async unwrapKey(format, wrapped, key, algorithm, keyAlgorithm, extractable, keyUsages) {
      const params = keyParams(keyAlgorithm);
      const usages = readUsages(keyUsages);
      let input = crypt(true, "unwrapKey", algorithm, key, data(wrapped, "wrappedKey"));
      if (format === "jwk")
        input = attempt(() => JSON.parse(new TextDecoder().decode(input)), "DataError", "Invalid wrapped JWK key");
      return importSync(format, input, params, !!extractable, usages);
    },
  };
  return {
    subtle, CryptoKey,
    fromHandle(handle, algorithm, extractable, keyUsages) {
      const params = keyParams(algorithm);
      return makeKey(handle, describe(params, handle), !!extractable, readUsages(keyUsages));
    },
  };
}
