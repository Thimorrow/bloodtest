// The digest, key derivation and cipher half of node:crypto. JavaScript owns
// validation and streaming state. Every primitive runs in Go's libraries.
function createNodeCrypto(base, host) {
  const {
    bytes, failure, invalidType, outOfRange, invalidValue, checkFunction, checkInteger, randomRange, later,
  } = base.tools;
  const maxInt = 2 ** 31 - 1;
  // Limits of one transfer to the host and of generated output.
  const maxBytes = 536870912, maxDerived = 67108864;
  const encoder = new TextEncoder();
  const decoder = new TextDecoder();
  const empty = Buffer.alloc(0);

  function checkString(value, name) {
    if (typeof value !== "string") throw invalidType(name, "of type string", value);
  }
  function checkObject(value, name) {
    if (value === null || typeof value !== "object" || Array.isArray(value))
      throw invalidType(name, "of type object", value);
  }
  function unsupported(what) {
    return failure(Error, "ERR_CRYPTO_UNSUPPORTED_OPERATION", what + " is unsupported by the native runtime");
  }
  function invalidState(method) {
    return failure(Error, "ERR_CRYPTO_INVALID_STATE",
      method ? "Invalid state for operation " + method : "Invalid state");
  }

  // See compiler/crypto_ops.go for the frame layout. Building the frame copies
  // every input, so callers may change their buffers before a job completes.
  function frame(header, inputs) {
    const chunks = [encoder.encode(JSON.stringify(header)), ...inputs];
    const size = chunks.reduce((sum, chunk) => sum + 4 + chunk.length, 0);
    if (size > maxBytes) throw RangeError("Crypto input exceeds 512 MiB limit");
    const data = new Uint8Array(size);
    const view = new DataView(data.buffer);
    let at = 0;
    for (const chunk of chunks) {
      view.setUint32(at, chunk.length, true);
      data.set(chunk, at + 4);
      at += 4 + chunk.length;
    }
    return data;
  }
  function nativeFailure({ code, error: message }) {
    const Base = {
      ERR_CRYPTO_INVALID_SCRYPT_PARAMS: RangeError, ERR_CRYPTO_INVALID_KEYLEN: RangeError,
      ERR_CRYPTO_INVALID_KEYTYPE: RangeError, ERR_CRYPTO_INVALID_JWK: TypeError,
      ERR_CRYPTO_INVALID_CURVE: TypeError, ERR_INVALID_ARG_VALUE: TypeError,
    }[code] ?? Error;
    const error = code ? failure(Base, code, message) : Base(message);
    const openssl = /^error:\w+:(.*)::(.*)$/.exec(message);
    if (openssl) [, error.library, error.reason] = openssl;
    return error;
  }
  function run(data) {
    const out = host.binary("crypto", data, 0);
    const view = new DataView(out.buffer);
    const chunks = [];
    for (let at = 0; at < out.length;) {
      const size = view.getUint32(at, true);
      chunks.push(out.subarray(at + 4, at += 4 + size));
    }
    const header = JSON.parse(decoder.decode(chunks[0]));
    if (header.error !== undefined) throw nativeFailure(header);
    return { header, chunks: chunks.slice(1) };
  }
  const own = (chunk) => Buffer.from(chunk.slice().buffer);
  const call = (header, ...inputs) => run(frame(header, inputs));
  const output = (header, ...inputs) => own(call(header, ...inputs).chunks[0]);

  // Async callbacks arrive on the real host queue, after promise jobs. The
  // work runs on this file's own thread, so other files keep going.
  function defer(callback, work, finish = (value) => [value]) {
    later(() => {
      let result;
      try {
        result = finish(work());
      } catch (error) {
        callback(error);
        return;
      }
      callback(null, ...result);
    });
  }

  // Inputs. Node reads unknown encodings of plain data as UTF-8.
  const known = (encoding) => typeof encoding === "string" && Buffer.isEncoding(encoding);
  function source(value, name, encoding, types = "ArrayBuffer, Buffer, TypedArray, or DataView") {
    if (typeof value === "string")
      return Buffer.from(value, encoding === "buffer" ? "utf8" : encoding);
    try {
      return bytes(value);
    } catch {
      throw invalidType(name, "of type string or an instance of " + types, value);
    }
  }
  function message(data, encoding) {
    if (typeof data === "string") {
      if (known(encoding) && encoding.toLowerCase() === "hex" && data.length % 2)
        throw failure(TypeError, "ERR_INVALID_ARG_VALUE",
          `The argument 'encoding' is invalid for data of length ${data.length}. Received '${encoding}'`);
      return Buffer.from(data, known(encoding) ? encoding : "utf8");
    }
    if (!ArrayBuffer.isView(data))
      throw invalidType("data", "of type string or an instance of Buffer, TypedArray, or DataView", data);
    return Buffer.from(bytes(data));
  }
  const encoded = (result, encoding) => known(encoding) ? result.toString(encoding) : result;

  // Names follow OpenSSL, which ignores case. Only list what Go implements.
  const digestSizes = { shake128: 16, shake256: 32 };
  const digests = new Map();
  const hashNames = [];
  for (const [name, size, ...aliases] of [
    ["md5", 16, "RSA-MD5", "md5WithRSAEncryption", "ssl3-md5"],
    ["sha1", 20, "RSA-SHA1", "RSA-SHA1-2", "sha-1", "sha1WithRSAEncryption", "ssl3-sha1"],
    ...[224, 256, 384, 512].map((bits) => ["sha" + bits, bits / 8, "RSA-SHA" + bits,
      "sha-" + bits, "sha2-" + bits, `sha${bits}WithRSAEncryption`]),
    ...[224, 256].map((bits) => ["sha512-" + bits, bits / 8, "RSA-SHA512/" + bits,
      "sha-512/" + bits, "sha2-512/" + bits, `sha512-${bits}WithRSAEncryption`]),
    ...[224, 256, 384, 512].map((bits) => ["sha3-" + bits, bits / 8, "RSA-SHA3-" + bits,
      "id-rsassa-pkcs1-v1_5-with-sha3-" + bits]),
    ["shake128", 16, "shake-128"], ["shake256", 32, "shake-256"],
  ]) {
    digestSizes[name] = size;
    for (const alias of [name, ...aliases]) {
      hashNames.push(alias);
      digests.set(alias.toLowerCase(), name);
    }
  }
  hashNames.sort();
  const getHashes = () => hashNames.slice();
  const isXOF = (name) => name.startsWith("shake");

  function hashName(name) {
    const algorithm = digests.get(name.toLowerCase());
    if (!algorithm) throw Error("Unsupported digest: " + name);
    return algorithm;
  }
  // Keyed constructions need a fixed output size.
  function digestName(name) {
    const algorithm = digests.get(name.toLowerCase());
    if (!algorithm || isXOF(algorithm))
      throw failure(TypeError, "ERR_CRYPTO_INVALID_DIGEST", "Invalid digest: " + name);
    return algorithm;
  }
  function outputSize(algorithm, length, name) {
    if (length === undefined) return digestSizes[algorithm];
    checkInteger(length, name, 0, 2 ** 32 - 1);
    if (!isXOF(algorithm) && length !== digestSizes[algorithm])
      throw nativeFailure({
        code: "ERR_OSSL_EVP_NOT_XOF_OR_INVALID_LENGTH",
        error: "error:030000B2:digital envelope routines::not XOF or invalid length",
      });
    return length;
  }
  const digest = (algorithm, data, length) => output({ op: "hash", hash: algorithm, length }, data);

  // Chunks of a message until its one native call.
  class Message {
    chunks = [];
    size = 0;
    add(chunk) {
      if (chunk.length > maxBytes - this.size) throw RangeError("Crypto input exceeds 512 MiB limit");
      this.size += chunk.length;
      this.chunks.push(chunk);
    }
    copy() {
      return Object.assign(new Message(), { chunks: this.chunks.slice(), size: this.size });
    }
    all() {
      return this.chunks.length === 1 ? this.chunks[0] : Buffer.concat(this.chunks, this.size);
    }
  }

  // Hashes, ciphers and signatures are streams, but most callers never use
  // them as such. Load node:stream when code first reaches for one of its
  // members, and create the stream state of an instance on first use.
  const states = new WeakMap();
  function streamPrototype(kind, keys) {
    const proto = {};
    let parent;
    const load = () => {
      if (!parent) {
        parent = host.stream()[kind].prototype;
        Object.setPrototypeOf(proto, parent);
      }
      return parent;
    };
    for (const key of keys)
      Object.defineProperty(proto, key, {
        configurable: true,
        get() {
          const state = states.get(this);
          if (!state || state.streaming) return undefined;
          state.streaming = true;
          load();
          host.stream()[kind].call(this, state.options);
          return this[key];
        },
        set(value) {
          Object.defineProperty(this, key, { value, writable: true, enumerable: true, configurable: true });
        },
      });
    return Object.setPrototypeOf(proto, new Proxy({}, {
      get: (_, key, self) => Reflect.get(load(), key, self),
      set: (_, key, value, self) => Reflect.set(load(), key, value, self),
      has: (_, key) => Reflect.has(load(), key),
      getPrototypeOf: load,
    }));
  }
  const transform = streamPrototype("Transform", ["_readableState", "_writableState"]);
  const writable = streamPrototype("Writable", ["_writableState"]);
  function inherit(type, parent, methods) {
    type.prototype = Object.create(parent, {
      constructor: { value: type, writable: true, configurable: true },
    });
    for (const [name, value] of Object.entries(methods))
      Object.defineProperty(type.prototype, name, { value, writable: true, enumerable: true, configurable: true });
  }
  function step(work) {
    return function (chunk, encoding, done) {
      let result;
      try {
        result = work.call(this, chunk, encoding);
      } catch (error) {
        return done(error);
      }
      done(null, result);
    };
  }
  const finish = (work) => function (done) {
    let result;
    try {
      result = work.call(this);
    } catch (error) {
      return done(error);
    }
    done(null, result);
  };

  function finalized() {
    return failure(Error, "ERR_CRYPTO_HASH_FINALIZED", "Digest already called");
  }
  function update(data, encoding) {
    const state = states.get(this);
    if (state.done) throw finalized();
    state.message.add(message(data, encoding));
    return this;
  }
  const absorb = step(function (chunk, encoding) { states.get(this).message.add(message(chunk, encoding)); });

  function Hash(algorithm, options) {
    if (!new.target) return new Hash(algorithm, options);
    checkString(algorithm, "algorithm");
    if (options?.functionName !== undefined || options?.customization !== undefined)
      throw unsupported("cSHAKE customization");
    const name = hashName(algorithm);
    const length = outputSize(name, options?.outputLength, "options.outputLength");
    states.set(this, { name, length, options, message: new Message() });
  }
  inherit(Hash, transform, {
    update,
    copy(options) {
      const state = states.get(this);
      if (state.done) throw finalized();
      const copy = new Hash(state.name, { outputLength: state.length, ...options });
      states.get(copy).message = state.message.copy();
      return copy;
    },
    digest(encoding) {
      const state = states.get(this);
      if (state.done) throw finalized();
      const result = digest(state.name, state.message.all(), state.length);
      state.done = true;
      state.message = null;
      return encoded(result, encoding);
    },
    _transform: absorb,
    _flush: finish(function () { return this.digest(); }),
  });

  function hash(algorithm, input, options) {
    checkString(algorithm, "algorithm");
    if (typeof input !== "string" && !ArrayBuffer.isView(input))
      throw invalidType("input", "of type string or an instance of Buffer, TypedArray, or DataView", input);
    if (typeof options === "string") options = { outputEncoding: options };
    else if (options !== undefined) checkObject(options, "options");
    if (options?.functionName !== undefined || options?.customization !== undefined)
      throw unsupported("cSHAKE customization");
    const encoding = options?.outputEncoding ?? "hex";
    checkString(encoding, "outputEncoding");
    if (!known(encoding) && encoding.toLowerCase() !== "buffer") throw invalidValue("outputEncoding", encoding);
    const name = digests.get(algorithm.toLowerCase());
    if (!name) throw Error(`Digest method ${algorithm} is not supported`);
    const length = outputSize(name, options?.outputLength, "outputLength");
    return encoded(digest(name, source(input, "input"), length), encoding);
  }

  function hmac(name, key, data) {
    if (name === "sha256")
      return Buffer.from(host.hmac(Buffer.from(key).toString("hex"), data.toString("hex")), "hex");
    return output({ op: "hmac", hash: name }, key, data);
  }
  function Hmac(algorithm, key, options) {
    if (!(this instanceof Hmac)) return new Hmac(algorithm, key, options);
    checkString(algorithm, "hmac");
    const secret = keys.secretBytes(key, options?.encoding);
    states.set(this, { name: digestName(algorithm), key: Buffer.from(secret), options, message: new Message() });
  }
  inherit(Hmac, transform, {
    update,
    digest(encoding) {
      const state = states.get(this);
      const result = state.done ? Buffer.alloc(0) : hmac(state.name, state.key, state.message.all());
      state.done = true;
      state.message = state.key = null;
      return encoded(result, encoding);
    },
    _transform: absorb,
    _flush: finish(function () { return this.digest(); }),
  });

  // Key derivation. Validate everything before scheduling, like Node.
  function derivedLength(value, name) {
    if (value > maxDerived) throw RangeError("Derived key exceeds 64 MiB limit");
    return value + 0;
  }
  function scryptJob(password, salt, length, options) {
    password = source(password, "password");
    salt = source(salt, "salt");
    checkInteger(length, "keylen", 0, maxInt);
    const params = { N: 16384, r: 8, p: 1, maxmem: 32 << 20 };
    if (options) {
      for (const [name, alias] of [["N", "cost"], ["r", "blockSize"], ["p", "parallelization"]]) {
        for (const key of [name, alias]) {
          const value = options[key];
          if (value === undefined) continue;
          if (key === alias && options[name] !== undefined)
            throw failure(TypeError, "ERR_INCOMPATIBLE_OPTION_PAIR",
              `Option "${name}" cannot be used in combination with option "${alias}"`);
          checkInteger(value, key, 0, 2 ** 32 - 1);
          if (value) params[name] = value;
        }
      }
      if (options.maxmem !== undefined) {
        checkInteger(options.maxmem, "maxmem", 0, Number.MAX_SAFE_INTEGER);
        if (options.maxmem) params.maxmem = options.maxmem;
      }
    }
    const { N, r, p, maxmem } = params;
    const invalid = (detail = "") =>
      failure(RangeError, "ERR_CRYPTO_INVALID_SCRYPT_PARAMS", "Invalid scrypt params" + detail);
    if (N < 2 || !Number.isInteger(Math.log2(N)) || p * r >= 2 ** 30 || N >= 2 ** (16 * r)) throw invalid();
    if (128 * r * p + 128 * r * (N + 2) > maxmem)
      throw invalid(": error:030000AC:digital envelope routines::memory limit exceeded");
    length = derivedLength(length);
    const data = frame({ op: "scrypt", n: N, r, p, length }, [password, salt]);
    return () => length ? own(run(data).chunks[0]) : Buffer.alloc(0);
  }
  function scrypt(password, salt, length, options, callback) {
    if (callback === undefined) [callback, options] = [options, undefined];
    const work = scryptJob(password, salt, length, options);
    checkFunction(callback);
    defer(callback, work);
  }
  const scryptSync = (password, salt, length, options) => scryptJob(password, salt, length, options)();

  function pbkdf2Job(password, salt, iterations, length, algorithm, checkCallback) {
    checkString(algorithm, "digest");
    password = source(password, "password");
    salt = source(salt, "salt");
    checkInteger(iterations, "iterations", 1, maxInt);
    checkInteger(length, "keylen", 0, maxInt);
    checkCallback?.();
    const name = digestName(algorithm);
    length = derivedLength(length);
    const data = frame({ op: "pbkdf2", hash: name, n: iterations, length }, [password, salt]);
    return () => {
      if (!length) throw Error("Deriving bits failed");
      return own(run(data).chunks[0]);
    };
  }
  function pbkdf2(password, salt, iterations, length, algorithm, callback) {
    if (typeof algorithm === "function") [callback, algorithm] = [algorithm, undefined];
    defer(callback, pbkdf2Job(password, salt, iterations, length, algorithm, () => checkFunction(callback)));
  }
  const pbkdf2Sync = (password, salt, iterations, length, algorithm) =>
    pbkdf2Job(password, salt, iterations, length, algorithm)();

  function hkdfJob(algorithm, key, salt, info, length, checkCallback) {
    checkString(algorithm, "digest");
    const types = "ArrayBuffer, TypedArray, DataView, or Buffer";
    const secret = keys.isKeyObject(key) ? keys.secretBytes(key) : source(key, "ikm", undefined, "SecretKeyObject, " + types);
    salt = source(salt, "salt", undefined, types);
    info = source(info, "info", undefined, types);
    checkInteger(length, "length", 0, Number.MAX_SAFE_INTEGER);
    if (info.length > 1024) throw outOfRange("info", "must not contain more than 1024 bytes", info.length);
    checkCallback?.();
    const name = digestName(algorithm);
    if (length > 255 * digestSizes[name])
      throw failure(RangeError, "ERR_CRYPTO_INVALID_KEYLEN", "Invalid key length");
    const data = frame({ op: "hkdf", hash: name, length: length + 0 }, [secret, salt, info]);
    return () => {
      if (!length) throw Error("Deriving bits failed");
      return own(run(data).chunks[0]).buffer;
    };
  }
  function hkdf(algorithm, key, salt, info, length, callback) {
    defer(callback, hkdfJob(algorithm, key, salt, info, length, () => checkFunction(callback)));
  }
  const hkdfSync = (...args) => hkdfJob(...args.slice(0, 5))();

  // Random values.
  function randomFill(view, offset, size, callback) {
    if (typeof offset === "function") [callback, offset, size] = [offset, 0, undefined];
    else if (typeof size === "function") [callback, size] = [size, undefined];
    const fill = randomRange(view, offset ?? 0, size);
    checkFunction(callback);
    defer(callback, fill);
  }
  let pool, cursor = 0;
  function randomInt(min, max, callback) {
    const single = max === undefined || typeof max === "function";
    if (single) [min, max, callback] = [0, min, max];
    if (callback !== undefined) checkFunction(callback);
    if (!Number.isSafeInteger(min)) throw invalidType("min", "a safe integer", min);
    if (!Number.isSafeInteger(max)) throw invalidType("max", "a safe integer", max);
    if (max <= min) throw outOfRange("max", `greater than the value of "min" (${min})`, max);
    const range = max - min;
    const limit = 2 ** 48 - 1;
    if (range > limit) throw outOfRange(single ? "max" : "max - min", "<= " + limit, range);
    // Reject the incomplete last interval, so every result is equally likely.
    const end = limit - (limit % range);
    let value;
    do {
      if (!pool || cursor === pool.length) {
        pool = base.randomBytes(6 * 256);
        cursor = 0;
      }
      value = pool.readUIntBE(cursor, 6);
      cursor += 6;
    } while (value >= end);
    value = (value % range) + min;
    if (callback === undefined) return value;
    later(callback, undefined, value);
  }

  // Ciphers.
  const modes = {
    cbc: { nids: [419, 423, 427], blockSize: 16, ivLength: 16 },
    ctr: { nids: [904, 905, 906], blockSize: 1, ivLength: 16 },
    gcm: { nids: [895, 898, 901], blockSize: 1, ivLength: 12 },
  };
  const ciphers = new Map();
  for (const [mode, { nids, blockSize, ivLength }] of Object.entries(modes))
    [128, 192, 256].forEach((bits, i) => {
      const alias = mode === "gcm" ? `id-aes${bits}-gcm` : mode === "cbc" ? "aes" + bits : undefined;
      const info = {
        mode, name: mode === "gcm" ? alias : `aes-${bits}-${mode}`, nid: nids[i],
        blockSize, ivLength, keyLength: bits / 8,
      };
      ciphers.set(`aes-${bits}-${mode}`, info);
      if (alias) ciphers.set(alias, info);
    });
  const getCiphers = () => [...ciphers.keys()].sort();
  function getCipherInfo(name, options) {
    if (typeof name !== "string" && typeof name !== "number")
      throw invalidType("nameOrNid", "one of type string or number", name);
    if (typeof name === "number") checkInteger(name, "nameOrNid", -(2 ** 31), maxInt);
    if (options !== undefined) checkObject(options, "options");
    const { keyLength, ivLength } = options ?? {};
    if (keyLength !== undefined) checkInteger(keyLength, "options.keyLength", -(2 ** 31), maxInt);
    if (ivLength !== undefined) checkInteger(ivLength, "options.ivLength", -(2 ** 31), maxInt);
    const info = typeof name === "string" ? ciphers.get(name.toLowerCase()) :
      [...ciphers.values()].find((item) => item.nid === name);
    if (!info || (keyLength !== undefined && keyLength !== info.keyLength)) return undefined;
    if (ivLength !== undefined && (info.mode === "gcm" ? ivLength < 1 : ivLength !== info.ivLength))
      return undefined;
    return { ...info, ivLength: ivLength ?? info.ivLength };
  }

  const tagLengths = [4, 8, 12, 13, 14, 15, 16];
  function invalidTag(length) {
    return failure(TypeError, "ERR_CRYPTO_INVALID_AUTH_TAG", "Invalid authentication tag length: " + length);
  }
  function initCipher(self, decrypt, name, key, iv, options) {
    checkString(name, "cipher");
    const secret = keys.secretBytes(key, options?.encoding);
    if (iv !== null) iv = source(iv, "iv");
    const length = options?.authTagLength ?? undefined;
    if (length !== undefined && length >>> 0 !== length) throw invalidValue("options.authTagLength", length);
    const info = ciphers.get(name.toLowerCase());
    if (!info)
      throw failure(Error, "ERR_CRYPTO_UNKNOWN_CIPHER", `Unknown cipher: ${name} is unsupported by the native runtime`);
    if (secret.length !== info.keyLength)
      throw failure(RangeError, "ERR_CRYPTO_INVALID_KEYLEN", "Invalid key length");
    if (!iv || (info.mode === "gcm" ? !iv.length : iv.length !== info.ivLength))
      throw failure(TypeError, "ERR_CRYPTO_INVALID_IV", "Invalid initialization vector");
    if (info.mode === "gcm" && length !== undefined && !tagLengths.includes(length)) throw invalidTag(length);
    states.set(self, {
      mode: info.mode, decrypt, key: Buffer.from(secret), iv: Buffer.from(iv), options, padding: true,
      tagLength: length, pending: empty, offset: 0, aad: new Message(), message: new Message(),
    });
  }
  function crypt(state, data) {
    if (!data.length) return Buffer.alloc(0);
    const { mode, key, iv, offset: skip, decrypt } = state;
    return output({ op: mode, skip, decrypt }, key, iv, data);
  }
  function finalBlockLength() {
    return nativeFailure({
      code: "ERR_OSSL_WRONG_FINAL_BLOCK_LENGTH", error: "error:1C80006B:Provider routines::wrong final block length",
    });
  }
  function updateCipher(state, data) {
    if (state.done) throw Error("Trying to add data in unsupported state");
    state.started = true;
    if (state.mode !== "cbc") {
      if (state.mode === "gcm" && data.length > maxBytes - state.message.size)
        throw RangeError("Crypto input exceeds 512 MiB limit");
      const result = crypt(state, data);
      state.offset += data.length;
      // The authentication tag covers the complete ciphertext.
      if (state.mode === "gcm" && data.length) state.message.add(state.decrypt ? data : Buffer.from(result));
      return result;
    }
    const input = state.pending.length ? Buffer.concat([state.pending, data]) : data;
    // The last full block may hold padding. Keep it until final().
    const held = state.decrypt && state.padding && input.length && input.length % 16 === 0 ? 16 : input.length % 16;
    const ready = input.subarray(0, input.length - held);
    state.pending = Buffer.from(input.subarray(input.length - held));
    const result = crypt(state, ready);
    if (ready.length) state.iv = Buffer.from((state.decrypt ? ready : result).subarray(-16));
    return result;
  }
  function finalCipher(state) {
    if (state.done) throw invalidState();
    state.done = true;
    const { mode, key, iv, decrypt, pending, padding } = state;
    if (mode === "gcm") {
      const inputs = [key, iv, state.aad.all(), state.message.all()];
      const accepted = !decrypt ? undefined :
        !!state.tag && call({ op: "gcmCheck" }, ...inputs, state.tag).header.ok;
      if (!decrypt) state.tag = output({ op: "gcmTag" }, ...inputs).subarray(0, state.tagLength ?? 16);
      state.message = state.aad = null;
      if (accepted === false) throw Error("Unsupported state or unable to authenticate data");
      return Buffer.alloc(0);
    }
    if (mode === "ctr") return Buffer.alloc(0);
    if (!padding) {
      if (pending.length) throw finalBlockLength();
      return Buffer.alloc(0);
    }
    if (!decrypt) {
      const pad = 16 - pending.length;
      return crypt(state, Buffer.concat([pending, Buffer.alloc(pad, pad)]));
    }
    if (pending.length !== 16) throw finalBlockLength();
    const block = crypt(state, pending);
    const pad = block[15];
    if (pad < 1 || pad > 16 || block.subarray(16 - pad).some((byte) => byte !== pad))
      throw nativeFailure({ code: "ERR_OSSL_BAD_DECRYPT", error: "error:1C800064:Provider routines::bad decrypt" });
    return Buffer.from(block.subarray(0, 16 - pad));
  }
  function decode(state, result, encoding, last) {
    if (!encoding || encoding === "buffer") return result;
    const next = new (host.decoder())(encoding);
    state.decoder ??= next;
    if (state.decoder.encoding !== next.encoding)
      throw invalidValue("outputEncoding", encoding, `cannot be changed from '${state.decoder.encoding}'`);
    return last ? state.decoder.end(result) : state.decoder.write(result);
  }
  const cipherMethods = {
    update(data, inputEncoding, outputEncoding) {
      const state = states.get(this);
      return decode(state, updateCipher(state, message(data, inputEncoding)), outputEncoding);
    },
    final(outputEncoding) {
      const state = states.get(this);
      return decode(state, finalCipher(state), outputEncoding, true);
    },
    setAutoPadding(padding) {
      const state = states.get(this);
      if (state.done) throw invalidState("setAutoPadding");
      state.padding = !!padding;
      return this;
    },
    setAAD(data, options) {
      const state = states.get(this);
      const length = options?.plaintextLength ?? undefined;
      if (length !== undefined && length >>> 0 !== length) throw invalidValue("options.plaintextLength", length);
      data = source(data, "aadbuf", options?.encoding);
      if (state.mode !== "gcm" || state.done || state.started) throw invalidState("setAAD");
      state.aad.add(Buffer.from(data));
      return this;
    },
    _transform: step(function (chunk, encoding) {
      return updateCipher(states.get(this), message(chunk, encoding));
    }),
    _flush: finish(function () { return finalCipher(states.get(this)); }),
  };
  function Cipheriv(name, key, iv, options) {
    if (!(this instanceof Cipheriv)) return new Cipheriv(name, key, iv, options);
    initCipher(this, false, name, key, iv, options);
  }
  inherit(Cipheriv, transform, {
    ...cipherMethods,
    getAuthTag() {
      const { mode, done, tag } = states.get(this);
      if (mode !== "gcm" || !done || !tag) throw invalidState("getAuthTag");
      return Buffer.from(tag);
    },
  });
  function Decipheriv(name, key, iv, options) {
    if (!(this instanceof Decipheriv)) return new Decipheriv(name, key, iv, options);
    initCipher(this, true, name, key, iv, options);
  }
  inherit(Decipheriv, transform, {
    ...cipherMethods,
    setAuthTag(tag, encoding) {
      const state = states.get(this);
      tag = source(tag, "buffer", encoding);
      if (state.mode !== "gcm" || state.done || state.tag) throw invalidState("setAuthTag");
      if (!tagLengths.includes(tag.length) || (state.tagLength !== undefined && state.tagLength !== tag.length))
        throw invalidTag(tag.length);
      state.tag = Buffer.from(tag);
      return this;
    },
  });

  const tools = {
    ...base.tools, checkString, checkObject, unsupported, invalidState, nativeFailure, call, output, own, defer,
    source, message, encoded, digestSizes, digests, isXOF, Message, states, writable, inherit, step,
    ciphers, maxInt, randomBytes: base.randomBytes, timingSafeEqual: base.timingSafeEqual, hmac,
    // Replaced once a file uses Web Crypto keys. Before that none can exist.
    cryptoKeys: { handleOf: () => undefined },
    loadSubtle: () => (subtle ??= host.createSubtle(api, { ...tools, ...keys })),
  };
  const keys = host.createKeys(tools);

  let constants, subtle;
  const api = {
    createCipheriv: (name, key, iv, options) => new Cipheriv(name, key, iv, options),
    createDecipheriv: (name, key, iv, options) => new Decipheriv(name, key, iv, options),
    createHash: (algorithm, options) => new Hash(algorithm, options),
    createHmac: (algorithm, key, options) => new Hmac(algorithm, key, options),
    getCiphers, getCipherInfo, getHashes, hash, hkdf, hkdfSync, pbkdf2, pbkdf2Sync, scrypt, scryptSync,
    randomBytes: base.randomBytes, pseudoRandomBytes: base.randomBytes, randomFill, randomFillSync: base.randomFillSync, randomInt,
    randomUUID: base.randomUUID, timingSafeEqual: base.timingSafeEqual, getRandomValues: base.getRandomValues,
    getFips: () => 0, Cipheriv, Decipheriv, Hash, Hmac, ...keys.api,
    get constants() {
      return (constants ??= Object.freeze(Object.assign(Object.create(null), Object.fromEntries(
        Object.entries(host.constants()).filter(([name]) =>
          /^(OPENSSL_|SSL_|ENGINE_|DH_|RSA_|TLS1_|POINT_|default)/.test(name)),
      ))));
    },
    webcrypto: base.webcrypto, subtle: base.subtle,
  };
  return {
    api,
    get subtle() { return tools.loadSubtle().subtle; },
    get CryptoKey() { return tools.loadSubtle().CryptoKey; },
  };
}
