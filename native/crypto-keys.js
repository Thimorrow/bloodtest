// KeyObject and the asymmetric half of node:crypto. A handle holds the raw
// secret, or the PKCS #8 or SPKI encoding that Go parses for each operation.
function createCryptoKeys(tools) {
  const {
    bytes, failure, invalidType, invalidValue, checkFunction, checkInteger, checkString, checkObject,
    unsupported, invalidState, nativeFailure, call, output, own, defer, source, message, encoded,
    digests, isXOF, Message, states, writable, inherit, step, ciphers, maxInt, randomBytes,
  } = tools;
  const binaryTypes = "ArrayBuffer, Buffer, TypedArray, or DataView";
  const none = new Uint8Array();

  class Handle {
    constructor(type, data, details = {}) {
      this.type = type;
      this.data = data;
      this.details = details;
    }
  }
  let handleOf, isKeyObject;
  class KeyObject {
    #handle;
    constructor(type, handle) {
      if (!["secret", "public", "private"].includes(type)) throw invalidValue("type", type);
      if (!(handle instanceof Handle)) throw invalidType("handle", "of type object", handle);
      this.#handle = handle;
    }
    static {
      isKeyObject = (value) => value !== null && typeof value === "object" && #handle in value;
      handleOf = (key) => key.#handle;
    }
    get type() { return this.#handle.type; }
    equals(other) {
      if (!isKeyObject(other)) throw invalidType("otherKeyObject", "an instance of KeyObject", other);
      const { type, data } = this.#handle;
      return type === other.#handle.type && data.length === other.#handle.data.length &&
        tools.timingSafeEqual(data, other.#handle.data);
    }
    toCryptoKey(algorithm, extractable, usages) {
      return tools.loadSubtle().fromHandle(this.#handle, algorithm, extractable, usages);
    }
    static from(key) {
      const handle = cryptoKeyHandle(key);
      if (!handle) throw invalidType("key", "an instance of CryptoKey", key);
      return wrap(handle);
    }
  }
  Object.defineProperty(KeyObject.prototype, Symbol.toStringTag, { value: "KeyObject", configurable: true });
  class SecretKeyObject extends KeyObject {
    get symmetricKeySize() { return handleOf(this).data.length; }
    export(options) {
      const { data } = handleOf(this);
      if (options !== undefined) {
        checkObject(options, "options");
        if (![undefined, "buffer", "jwk"].includes(options.format))
          throw invalidValue("options.format", options.format, "must be one of: undefined, 'buffer', 'jwk'");
        if (options.format === "jwk") return { kty: "oct", k: data.toString("base64url") };
      }
      return Buffer.from(data);
    }
  }
  class AsymmetricKeyObject extends KeyObject {
    get asymmetricKeyType() { return handleOf(this).details.kind; }
    get asymmetricKeyDetails() {
      const { bits, exponent, curve } = handleOf(this).details;
      if (bits) return { modulusLength: bits, publicExponent: BigInt(exponent) };
      return curve ? { namedCurve: curve } : {};
    }
  }
  class PublicKeyObject extends AsymmetricKeyObject {
    export(options) {
      const handle = handleOf(this);
      if (options?.format === "jwk") return exportJWK(handle);
      if (options?.format === "raw-public") return exportRaw(handle, options.type);
      return exportKey(handle, parseEncoding(options, handle.details.kind, true));
    }
  }
  class PrivateKeyObject extends AsymmetricKeyObject {
    export(options) {
      const handle = handleOf(this);
      const format = options?.format;
      if (options?.passphrase !== undefined && format !== "pem" && format !== "der")
        throw incompatible(format, "does not support encryption");
      if (format === "jwk") return exportJWK(handle);
      if (format === "raw-private") return exportRaw(handle);
      return exportKey(handle, parseEncoding(options, handle.details.kind, false));
    }
  }
  const wrap = (handle) =>
    new { secret: SecretKeyObject, public: PublicKeyObject, private: PrivateKeyObject }[handle.type](handle.type, handle);
  const cryptoKeyHandle = (key) => tools.cryptoKeys.handleOf(key);

  function incompatible(encoding, reason) {
    return failure(Error, "ERR_CRYPTO_INCOMPATIBLE_KEY_OPTIONS", `The selected key encoding ${encoding} ${reason}.`);
  }
  function wrongType(actual, expected) {
    return failure(TypeError, "ERR_CRYPTO_INVALID_KEY_OBJECT_TYPE",
      `Invalid key object type ${actual}, expected ${expected}.`);
  }

  // Encodings of asymmetric keys. An input without a key type may be PEM.
  function parseEncoding(options, kind, isPublic, name = "options") {
    checkObject(options, "options");
    const input = kind === undefined;
    const { format = input ? "pem" : undefined, type, cipher, passphrase, encoding } = options;
    if (!["pem", "der", "jwk"].includes(format)) {
      if (["raw-public", "raw-private", "raw-seed"].includes(format)) throw unsupported("key format " + format);
      throw invalidValue(name + ".format", format);
    }
    if (type !== undefined || (format !== "jwk" && (!input || format === "der"))) {
      if (type === "pkcs1") {
        if (!input && kind !== "rsa") throw incompatible(type, "can only be used for RSA keys");
      } else if (type === "sec1" && isPublic !== true) {
        if (!input && kind !== "ec") throw incompatible(type, "can only be used for EC keys");
      } else if (!(type === "spki" && isPublic !== false) && !(type === "pkcs8" && isPublic !== true))
        throw invalidValue(name + ".type", type);
    }
    const result = { format, type };
    if (isPublic === true) return result;
    const text = (value) => typeof value === "string" ||
      ArrayBuffer.isView(value) || value instanceof ArrayBuffer;
    if (!input && cipher != null) {
      if (typeof cipher !== "string") throw invalidValue(name + ".cipher", cipher);
      if (format === "der" && type !== "pkcs8") throw incompatible(type, "does not support encryption");
      const info = ciphers.get(cipher.toLowerCase());
      if (info?.mode !== "cbc")
        throw failure(Error, "ERR_CRYPTO_UNKNOWN_CIPHER",
          `Unknown cipher: ${cipher} is unsupported for private keys by the native runtime`);
      result.cipher = info.name;
    } else if (!input && passphrase !== undefined)
      throw invalidValue(name + ".cipher", cipher, "is required when a passphrase is specified");
    if ((input ? passphrase !== undefined : cipher != null) && !text(passphrase))
      throw invalidValue(name + ".passphrase", passphrase);
    if (passphrase !== undefined) result.passphrase = source(passphrase, name + ".passphrase", encoding);
    return result;
  }
  function exportKey({ type: want, data }, { format, type, cipher, passphrase = none }) {
    if (format === "jwk") return exportJWK({ type: want, data });
    const result = output({ op: "exportKey", want, format, type, cipher }, data, passphrase);
    return format === "pem" ? result.toString("latin1") : result;
  }
  function exportJWK({ type: want, data }) {
    const { jwk } = call({ op: "exportKey", want, format: "jwk" }, data, none).header;
    // Go sorts object keys. Keep the order in which Node writes them.
    const order = {
      RSA: ["kty", "n", "e", "d", "p", "q", "dp", "dq", "qi"], EC: ["kty", "x", "y", "crv", "d"],
      OKP: ["kty", "crv", "x", "d"],
    }[jwk.kty];
    return Object.fromEntries(order.filter((name) => name in jwk).map((name) => [name, jwk[name]]));
  }
  function exportRaw(handle, form = "uncompressed") {
    const { kind } = handle.details;
    if (!["ec", "ed25519", "x25519"].includes(kind))
      throw incompatible(handle.type === "public" ? "raw-public" : "raw-private", `does not support ${kind} keys`);
    const jwk = exportJWK(handle);
    if (handle.type === "private") return Buffer.from(jwk.d, "base64url");
    const x = Buffer.from(jwk.x, "base64url");
    if (kind !== "ec") return x;
    if (form !== "uncompressed" && form !== "compressed")
      throw invalidValue("options.type", form, "must be one of: 'compressed', 'uncompressed'");
    return encodePoint(Buffer.concat([Buffer.of(4), x, Buffer.from(jwk.y, "base64url")]), form);
  }

  function importHandle(header, data = none, passphrase) {
    const result = call({ op: "importKey", secret: passphrase !== undefined, ...header }, data, passphrase ?? none);
    const { type, ...details } = result.header;
    return new Handle(type, own(result.chunks[0]), details);
  }
  function publicHalf(handle) {
    return importHandle({ want: "public", format: "der", type: "pkcs8" }, handle.data);
  }
  // Modes: "create" makes a new key, "consume" uses one for an operation.
  function asymmetric(key, want, mode, name = "key") {
    const accepted = (value) => {
      const handle = isKeyObject(value) ? handleOf(value) : cryptoKeyHandle(value);
      if (!handle) return undefined;
      if (mode === "create" && want === "private") throw invalidInput(name, value);
      if (handle.type !== "private") {
        if (want === "private" || mode === "create") throw wrongType(handle.type, "private");
        if (handle.type !== "public") throw wrongType(handle.type, "private or public");
      }
      return mode === "create" ? publicHalf(handle) : handle;
    };
    const invalidInput = (label, value) => invalidType(label,
      `of type string or an instance of ArrayBuffer, Buffer, TypedArray, ${
        mode === "create" && want === "private" ? "or DataView" : "DataView, KeyObject, or CryptoKey"}`, value);
    const isData = (value) => typeof value === "string" || ArrayBuffer.isView(value) || value instanceof ArrayBuffer;
    if (isData(key)) return importHandle({ want, format: "pem" }, source(key, name));
    const direct = accepted(key);
    if (direct) return direct;
    if (key === null || typeof key !== "object") throw invalidInput(name, key);
    const { key: data, format, encoding } = key;
    const nested = !isData(data) && accepted(data);
    if (nested) return nested;
    if (format === "jwk") {
      checkObject(data, name + ".key");
      const jwk = {};
      for (const field of ["kty", "crv", "n", "e", "d", "p", "q", "dp", "dq", "qi", "x", "y"])
        if (typeof data[field] === "string") jwk[field] = data[field];
      return importHandle({ want, format, jwk });
    }
    if (format === "raw-public" || format === "raw-private") {
      if (want === "private" && format === "raw-public") throw invalidValue(name + ".format", format);
      if (!isData(data) || typeof data === "string") throw invalidType(name + ".key", "an instance of " + binaryTypes, data);
      checkString(key.asymmetricKeyType, name + ".asymmetricKeyType");
      if (key.asymmetricKeyType === "ec") checkString(key.namedCurve, name + ".namedCurve");
      return importHandle({
        want, format, kind: key.asymmetricKeyType,
        curve: key.asymmetricKeyType === "ec" ? curveName(key.namedCurve) : undefined,
      }, bytes(data));
    }
    if (!isData(data)) throw invalidInput(name + ".key", data);
    const { passphrase, ...header } = parseEncoding(key, undefined, want === "private" ? false : undefined, name);
    return importHandle({ want, ...header }, source(data, name, encoding), passphrase);
  }
  const createPrivateKey = (key) => wrap(asymmetric(key, "private", "create"));
  const createPublicKey = (key) => wrap(asymmetric(key, "public", "create"));

  function secretBytes(key, encoding) {
    const handle = isKeyObject(key) ? handleOf(key) : cryptoKeyHandle(key);
    if (handle) {
      if (handle.type !== "secret") throw wrongType(handle.type, "secret");
      return handle.data;
    }
    return source(key, "key", encoding, "ArrayBuffer, Buffer, TypedArray, DataView, KeyObject, or CryptoKey");
  }
  function secretHandle(data, details) {
    return new Handle("secret", Buffer.from(data), details);
  }
  function createSecretKey(key, encoding) {
    if (typeof key === "string") return wrap(secretHandle(source(key, "key", encoding)));
    try {
      return wrap(secretHandle(bytes(key)));
    } catch {
      throw invalidType("key", "an instance of " + binaryTypes, key);
    }
  }

  // Key generation.
  const curveNames = { "P-224": "secp224r1", "P-256": "prime256v1", "P-384": "secp384r1", "P-521": "secp521r1" };
  const agreementCurves = ["prime256v1", "secp384r1", "secp521r1"];
  function invalidCurve(name) {
    return failure(TypeError, "ERR_CRYPTO_INVALID_CURVE",
      `Invalid EC curve name: ${name} is unsupported by the native runtime`);
  }
  function curveName(name) {
    if (Object.hasOwn(curveNames, name)) return curveNames[name];
    if (!Object.values(curveNames).includes(name)) throw invalidCurve(name);
    return name;
  }
  function pairJob(kind, options) {
    checkString(kind, "type");
    if (options !== undefined) checkObject(options, "options");
    const encodings = [["publicKeyEncoding", true], ["privateKeyEncoding", false]].map(([name, isPublic]) => {
      const value = options?.[name];
      if (value == null) return undefined;
      if (typeof value !== "object") throw invalidValue("options." + name, value);
      return parseEncoding(value, kind, isPublic, "options." + name);
    });
    const header = { op: "generateKey", kind };
    if (kind === "rsa") {
      checkObject(options, "options");
      checkInteger(options.modulusLength, "options.modulusLength", 0, 2 ** 32 - 1);
      const exponent = options.publicExponent ?? 0x10001;
      checkInteger(exponent, "options.publicExponent", 0, 2 ** 32 - 1);
      if (exponent !== 0x10001) throw unsupported("RSA public exponent " + exponent);
      header.length = options.modulusLength;
    } else if (kind === "ec") {
      checkObject(options, "options");
      checkString(options.namedCurve, "options.namedCurve");
      const { paramEncoding = "named" } = options;
      if (paramEncoding === "explicit") throw unsupported("explicit EC parameter encoding");
      if (paramEncoding !== null && paramEncoding !== "named") throw invalidValue("options.paramEncoding", paramEncoding);
      header.curve = curveName(options.namedCurve);
    } else if (kind !== "ed25519" && kind !== "x25519") {
      if (/^(rsa-pss|dsa|dh|ed448|x448|(ml|slh)-.*)$/.test(kind)) throw unsupported("key type " + kind);
      throw invalidValue("type", kind, "must be a supported key type");
    }
    return () => {
      const { header: { type, ...details }, chunks } = call(header);
      return ["public", "private"].map((half, i) => {
        const handle = new Handle(half, own(chunks[i]), details);
        return encodings[i] ? exportKey(handle, encodings[i]) : wrap(handle);
      });
    };
  }
  function generateKeyPairSync(kind, options) {
    const [publicKey, privateKey] = pairJob(kind, options)();
    return { publicKey, privateKey };
  }
  function generateKeyPair(kind, options, callback) {
    if (typeof options === "function") [callback, options] = [options, undefined];
    checkFunction(callback);
    defer(callback, pairJob(kind, options), (pair) => pair);
  }
  // A promise can only carry one value, so Node names both halves.
  Object.defineProperty(generateKeyPair, Symbol.for("nodejs.util.promisify.custom"), {
    configurable: true,
    value: (kind, options) => new Promise((resolve, reject) =>
      generateKeyPair(kind, options, (error, publicKey, privateKey) =>
        error ? reject(error) : resolve({ publicKey, privateKey }))),
  });
  function secretJob(kind, options) {
    checkString(kind, "type");
    checkObject(options, "options");
    const { length } = options;
    if (kind === "hmac") checkInteger(length, "options.length", 8, maxInt);
    else if (kind !== "aes") throw invalidValue("type", kind, "must be a supported key type");
    else if (![128, 192, 256].includes(length))
      throw invalidValue("options.length", length, "must be one of: 128, 192, 256");
    return () => wrap(secretHandle(randomBytes(Math.floor(length / 8))));
  }
  const generateKeySync = (kind, options) => secretJob(kind, options)();
  function generateKey(kind, options, callback) {
    if (typeof options === "function") [callback, options] = [options, undefined];
    checkFunction(callback);
    defer(callback, secretJob(kind, options));
  }

  // Signatures.
  function integerOption(options, name) {
    const value = options?.[name];
    if (value !== undefined && value !== value >> 0) throw invalidValue("options." + name, value);
    return value;
  }
  function signatureOptions(key) {
    const padding = integerOption(key, "padding");
    // The default is the longest salt for signing and any salt for checking.
    const salt = integerOption(key, "saltLength") ?? -2;
    const { dsaEncoding = "der", context } = key ?? {};
    if (dsaEncoding !== "der" && dsaEncoding !== "ieee-p1363") throw invalidValue("options.dsaEncoding", dsaEncoding);
    if (context !== undefined) {
      if (!ArrayBuffer.isView(context))
        throw invalidType("options.context", "an instance of Buffer, TypedArray, or DataView", context);
      if (context.byteLength) throw unsupported("a signature context");
    }
    return { padding, salt, p1363: dsaEncoding === "ieee-p1363" };
  }
  function signatureHeader(op, handle, hash, { padding, ...options }) {
    const { kind } = handle.details;
    if (kind === "rsa" && ![undefined, 1, 6].includes(padding)) throw unsupported("RSA signature padding " + padding);
    if (kind === "rsa" || kind === "ec") hash ??= "sha256";
    return { op, hash, want: handle.type, padding: padding === 6 ? "pss" : "pkcs1", ...options };
  }
  function signatureDigest(name, message = "Invalid digest: " + name) {
    const algorithm = digests.get(name.toLowerCase());
    if (!algorithm) throw failure(TypeError, "ERR_CRYPTO_INVALID_DIGEST", message);
    if (isXOF(algorithm))
      throw nativeFailure({ code: "ERR_OSSL_INVALID_DIGEST", error: "error:1C80007A:Provider routines::invalid digest" });
    return algorithm;
  }
  function missingKey() {
    return failure(Error, "ERR_CRYPTO_SIGN_KEY_REQUIRED", "No key provided to sign");
  }
  function complete(work, callback) {
    if (callback === undefined) return work();
    defer(callback, work);
  }
  function sign(algorithm, data, key, callback) {
    if (algorithm != null) checkString(algorithm, "algorithm");
    if (callback !== undefined) checkFunction(callback);
    data = Buffer.from(source(data, "data"));
    if (!key) throw missingKey();
    const options = signatureOptions(key);
    const handle = asymmetric(key, "private", "consume");
    const hash = algorithm == null ? undefined : signatureDigest(algorithm);
    const header = signatureHeader("sign", handle, hash, options);
    return complete(() => output(header, handle.data, data), callback);
  }
  function verify(algorithm, data, key, signature, callback) {
    if (algorithm != null) checkString(algorithm, "algorithm");
    if (callback !== undefined) checkFunction(callback);
    data = Buffer.from(source(data, "data"));
    const options = signatureOptions(key);
    signature = Buffer.from(source(signature, "signature"));
    const handle = asymmetric(key, "public", "consume");
    const hash = algorithm == null ? undefined : signatureDigest(algorithm);
    const header = signatureHeader("verify", handle, hash, options);
    return complete(() => call(header, handle.data, data, signature).header.ok, callback);
  }
  function active(self) {
    const state = states.get(self);
    if (!state.message) throw failure(Error, "ERR_CRYPTO_INVALID_STATE", "Not initialised");
    return state;
  }
  function takeMessage(self, handle) {
    const state = active(self);
    if (handle.details.kind !== "rsa" && handle.details.kind !== "ec")
      throw failure(Error, "ERR_CRYPTO_UNSUPPORTED_OPERATION", "Unsupported crypto operation");
    const data = state.message.all();
    state.message = null;
    return { data, hash: state.name };
  }
  const signatureMethods = {
    update(data, encoding) {
      active(this).message.add(message(data, encoding));
      return this;
    },
    _write: step(function (chunk, encoding) { this.update(chunk, encoding); }),
  };
  function initSignature(self, algorithm, options) {
    checkString(algorithm, "algorithm");
    states.set(self, { name: signatureDigest(algorithm, "Invalid digest"), options, message: new Message() });
  }
  function Sign(algorithm, options) {
    if (!(this instanceof Sign)) return new Sign(algorithm, options);
    initSignature(this, algorithm, options);
  }
  inherit(Sign, writable, {
    ...signatureMethods,
    sign(key, encoding) {
      if (!key) throw missingKey();
      const handle = asymmetric(key, "private", "consume", "privateKey");
      const options = signatureOptions(key);
      const { data, hash } = takeMessage(this, handle);
      return encoded(output(signatureHeader("sign", handle, hash, options), handle.data, data), encoding);
    },
  });
  function Verify(algorithm, options) {
    if (!(this instanceof Verify)) return new Verify(algorithm, options);
    initSignature(this, algorithm, options);
  }
  inherit(Verify, writable, {
    ...signatureMethods,
    verify(key, signature, encoding) {
      const handle = asymmetric(key, "public", "consume");
      const options = signatureOptions(key);
      signature = source(signature, "signature", encoding);
      const { data, hash } = takeMessage(this, handle);
      return call(signatureHeader("verify", handle, hash, options), handle.data, data, signature).header.ok;
    },
  });

  // RSA encryption. Only OAEP: PKCS #1 v1.5 decryption needs OpenSSL's
  // implicit rejection, which the Go library does not provide.
  function rsa(op, want) {
    return (key, data) => {
      const handle = asymmetric(key, want, "consume", want === "private" ? "privateKey" : "key");
      const { padding = 4, oaepHash = "sha1", mgf1Hash, oaepLabel, encoding } = key;
      checkString(oaepHash, "key.oaepHash");
      if (mgf1Hash !== undefined) checkString(mgf1Hash, "key.mgf1Hash");
      const label = oaepLabel === undefined ? none : source(oaepLabel, "key.oaepLabel", encoding);
      data = source(data, "buffer", encoding);
      if (padding !== 4) throw unsupported("RSA encryption padding " + padding);
      const [hash, mgf] = [oaepHash, mgf1Hash ?? oaepHash].map((name) => {
        const algorithm = digests.get(name.toLowerCase());
        if (!algorithm || isXOF(algorithm))
          throw failure(Error, "ERR_OSSL_EVP_INVALID_DIGEST", "Invalid digest used");
        return algorithm;
      });
      return output({ op, want: handle.type, hash, mgf }, handle.data, data, label);
    };
  }

  // Key agreement.
  function deriveSecret(privateHandle, publicHandle) {
    return output({ op: "derive", want: publicHandle.type }, privateHandle.data, publicHandle.data);
  }
  function diffieHellman(options, callback) {
    checkObject(options, "options");
    if (callback !== undefined) checkFunction(callback);
    for (const name of ["privateKey", "publicKey"])
      if (options[name] === undefined) throw invalidValue("options." + name, undefined);
    const other = asymmetric(options.publicKey, "public", "consume", "options.publicKey");
    const mine = asymmetric(options.privateKey, "private", "consume", "options.privateKey");
    const kinds = [mine.details.kind, other.details.kind];
    if (kinds[0] !== kinds[1] || !["ec", "x25519"].includes(kinds[0]))
      throw failure(Error, "ERR_CRYPTO_INCOMPATIBLE_KEY",
        `Incompatible key types for Diffie-Hellman: ${kinds[0]} and ${kinds[1]}`);
    return complete(() => deriveSecret(mine, other), callback);
  }
  function encodePoint(point, format) {
    if (!format || format === "uncompressed") return Buffer.from(point);
    if (format !== "compressed" && format !== "hybrid")
      throw failure(TypeError, "ERR_CRYPTO_ECDH_INVALID_FORMAT", "Invalid ECDH format: " + format);
    const out = Buffer.from(format === "compressed" ? point.subarray(0, (point.length + 1) / 2) : point);
    out[0] = (format === "compressed" ? 2 : 6) | (point[point.length - 1] & 1);
    return out;
  }
  const failedKey = (kind) =>
    failure(Error, "ERR_CRYPTO_OPERATION_FAILED", `Failed to get ECDH ${kind} key`);
  function ECDH(curve) {
    if (!(this instanceof ECDH)) return new ECDH(curve);
    checkString(curve, "curve");
    if (!agreementCurves.includes(curve)) throw invalidCurve(curve);
    states.set(this, { curve });
  }
  inherit(ECDH, Object.prototype, {
    generateKeys(encoding, format) {
      const state = states.get(this);
      const [, handle] = pairJob("ec", { namedCurve: state.curve })().map(handleOf);
      this.setPrivateKey(exportRaw(handle));
      return this.getPublicKey(encoding, format);
    },
    setPrivateKey(key, encoding) {
      const state = states.get(this);
      const scalar = Buffer.from(source(key, "key", encoding));
      state.point = output({ op: "ecdhPublic", curve: state.curve }, scalar);
      state.scalar = scalar;
      return this;
    },
    getPrivateKey(encoding) {
      const { scalar } = states.get(this);
      if (!scalar) throw failedKey("private");
      // OpenSSL returns the number without leading zeros.
      const start = scalar.findIndex((byte) => byte !== 0);
      return encoded(Buffer.from(scalar.subarray(start)), encoding);
    },
    getPublicKey(encoding, format) {
      const { point } = states.get(this);
      const result = point && encodePoint(point, format);
      if (!result) throw failedKey("public");
      return encoded(result, encoding);
    },
    computeSecret(key, inputEncoding, outputEncoding) {
      const { curve, scalar } = states.get(this);
      const point = source(key, "key", inputEncoding);
      if (!scalar) {
        output({ op: "ecdhPoint", curve }, point); // An invalid point is reported first.
        throw invalidState("computeSecret");
      }
      return encoded(output({ op: "ecdhDerive", curve }, scalar, point), outputEncoding);
    },
  });
  ECDH.convertKey = function convertKey(key, curve, inputEncoding, outputEncoding, format) {
    checkString(curve, "curve");
    key = source(key, "key", inputEncoding);
    const point = output({ op: "ecdhPoint", curve: curveName(curve) }, key);
    return encoded(encodePoint(point, format), outputEncoding);
  };

  return {
    isKeyObject, secretBytes, secretHandle, asymmetric, importHandle, exportKey, exportJWK, exportRaw, publicHalf,
    deriveSecret, pairJob, handleOf, signatureHeader, wrap,
    api: {
      createPrivateKey, createPublicKey, createSecretKey, generateKeyPair, generateKeyPairSync, generateKey,
      generateKeySync, createSign: (algorithm, options) => new Sign(algorithm, options),
      createVerify: (algorithm, options) => new Verify(algorithm, options), sign, verify,
      createECDH: (curve) => new ECDH(curve), getCurves: () => agreementCurves.slice(), diffieHellman,
      publicEncrypt: rsa("encrypt", "public"), privateDecrypt: rsa("decrypt", "private"),
      ECDH, KeyObject, Sign, Verify,
    },
  };
}
