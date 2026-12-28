// Whole-buffer compression and bounded, buffered Transform streams. The
// native decoder enforces the output limit before allocating the JS view.
function createZlib(binary, { Transform }, Buffer) {
  const maxBytes = 512 * 1024 * 1024;
  // Decoded size up to which a decoder passes on data with every chunk.
  const eagerBytes = 256 * 1024;
  const flushMark = Buffer.alloc(0);
  // Options with an effect on the bytes that the native codecs cannot honor.
  const unsupported = ["flush", "finishFlush", "windowBits", "memLevel", "strategy", "dictionary",
    "info", "params", "rejectGarbageAfterEnd", "pledgedSrcSize"];
  const constants = {
    Z_NO_FLUSH: 0, Z_PARTIAL_FLUSH: 1, Z_SYNC_FLUSH: 2, Z_FULL_FLUSH: 3,
    Z_FINISH: 4, Z_BLOCK: 5, Z_OK: 0, Z_STREAM_END: 1, Z_NEED_DICT: 2,
    Z_ERRNO: -1, Z_STREAM_ERROR: -2, Z_DATA_ERROR: -3, Z_MEM_ERROR: -4,
    Z_BUF_ERROR: -5, Z_VERSION_ERROR: -6, Z_NO_COMPRESSION: 0,
    Z_BEST_SPEED: 1, Z_BEST_COMPRESSION: 9, Z_DEFAULT_COMPRESSION: -1,
    Z_DEFAULT_STRATEGY: 0, Z_FILTERED: 1, Z_HUFFMAN_ONLY: 2, Z_RLE: 3,
    Z_FIXED: 4, Z_MIN_CHUNK: 64, Z_DEFAULT_CHUNK: 16384, Z_MAX_CHUNK: Infinity,
    Z_MIN_LEVEL: -1, Z_MAX_LEVEL: 9, Z_DEFAULT_LEVEL: -1,
    Z_MIN_WINDOWBITS: 8, Z_MAX_WINDOWBITS: 15, Z_DEFAULT_WINDOWBITS: 15,
    Z_MIN_MEMLEVEL: 1, Z_MAX_MEMLEVEL: 9, Z_DEFAULT_MEMLEVEL: 8,
    ZSTD_d_windowLogMax: 100, ZSTD_error_prefix_unknown: 10,
    ZSTD_error_frameParameter_windowTooLarge: 16, ZSTD_error_checksum_wrong: 22,
    ZSTD_error_dictionary_wrong: 32,
  };
  const api = { constants, ...constants };
  function bytes(input) {
    if (typeof input === "string") return Buffer.from(input);
    if (ArrayBuffer.isView(input))
      return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
    if (input instanceof ArrayBuffer) return new Uint8Array(input);
    throw TypeError("Expected a string, ArrayBuffer or view");
  }
  // The encoders choose their own window. Mode and size hints only affect the
  // ratio, never the decoded result. A parameter that would is rejected.
  const levels = {
    brotliCompress: { key: 1, initial: 11, min: 0, max: 11, hints: [0, 2, 3, 4, 5] },
    zstdCompress: { key: 100, initial: 3, min: -131072, max: 22, hints: [200, 201] },
  };
  function encoderLevel(op, params = {}) {
    const { key, initial, min, max, hints } = levels[op];
    let level = initial;
    for (const [param, value] of Object.entries(params)) {
      if (Number(param) === key) level = value;
      else if (!hints.includes(Number(param))) throw Error("Unsupported compression parameter: " + param);
    }
    if (!Number.isInteger(level) || level < min || level > max)
      throw Object.assign(RangeError("Invalid compression level"), { code: "ERR_ZLIB_INITIALIZATION_FAILED" });
    return Math.max(0, level);
  }
  function options(opt, op) {
    if (opt === undefined) return levels[op] ? { level: levels[op].initial } : {};
    if (opt === null || typeof opt !== "object") throw TypeError("Expected zlib options");
    let windowLog = 0;
    for (const [key, value] of Object.entries(opt)) {
      if (value === undefined) continue;
      if (["level", "chunkSize", "maxOutputLength", "signal", "highWaterMark"].includes(key))
        continue;
      if (key === "params" && levels[op]) continue;
      if (key === "flush" && op === "brotliCompress" && value === 0) continue;
      if (key === "finishFlush" && op === "brotliCompress" && value === 2) continue;
      if (key === "pledgedSrcSize" && op === "zstdCompress") continue;
      if (key === "params" && op === "zstdDecompress") {
        if (!value || typeof value !== "object") throw TypeError("Expected Zstd parameters");
        for (const [param, n] of Object.entries(value)) {
          if (param !== String(constants.ZSTD_d_windowLogMax))
            throw Error("Unsupported Zstd parameter: " + param);
          if (!Number.isInteger(n) || (n !== 0 && (n < 10 || n > 31)))
            throw Object.assign(RangeError("Invalid Zstd window limit"), {code:"ERR_ZLIB_INITIALIZATION_FAILED"});
          windowLog = n;
        }
        continue;
      }
      if (key === "strategy" && Number.isInteger(value) && value >= 0 && value <= 4) continue;
      if ((key === "flush" || key === "finishFlush") && value === constants.Z_SYNC_FLUSH &&
          ["gunzip", "inflate", "inflateRaw", "unzip"].includes(op)) continue;
      if (key === "flush" && value === 0) continue;
      if (key === "finishFlush" && value === 4) continue;
      if (key === "windowBits" && value === 15) continue;
      if (key === "memLevel" && value === 8) continue;
      if (unsupported.includes(key)) throw Error("Unsupported zlib option: " + key);
    }
    if (levels[op]) opt = { ...opt, level: encoderLevel(op, opt.params) };
    const { level = -1, chunkSize = 16384, maxOutputLength = maxBytes } = opt;
    if (!levels[op] && (!Number.isInteger(level) || level < -1 || level > 9))
      throw RangeError("Invalid compression level");
    if (!Number.isInteger(chunkSize) || chunkSize < 64)
      throw RangeError("Expected chunkSize >= 64");
    if (!Number.isInteger(maxOutputLength) || maxOutputLength < 1)
      throw RangeError("Invalid maxOutputLength");
    if (maxOutputLength > maxBytes) opt = { ...opt, maxOutputLength: maxBytes };
    return windowLog ? {...opt, windowLog} : opt;
  }
  for (const name of ["Gzip", "Gunzip", "Deflate", "DeflateRaw", "Inflate", "InflateRaw",
                       "Unzip", "BrotliDecompress", "ZstdDecompress", "BrotliCompress", "ZstdCompress"]) {
    const op = name[0].toLowerCase() + name.slice(1);
    const encoder = name === "BrotliCompress" || name === "ZstdCompress";
    const compress = name === "Gzip" || name.startsWith("Deflate") || encoder;
    function run(input, opt = {}) {
      const { level = -1, maxOutputLength = maxBytes } = opt;
      // Some codecs create the matching encoder even when only reading.
      // Decline unsupported encoding strategies before producing any bytes.
      if (compress && opt.strategy && opt.strategy !== constants.Z_HUFFMAN_ONLY)
        throw Error("Unsupported compression strategy: " + opt.strategy);
      const data = bytes(input);
      if (data.length > maxBytes) throw RangeError("Input exceeds 512 MiB limit");
      let result;
      try {
        let operation = op;
        if (op === "zstdDecompress" && opt.windowLog) operation += ":" + opt.windowLog;
        else if (opt.finishFlush === constants.Z_SYNC_FLUSH) operation += ":sync";
        if (encoder) result = binary(op, data, opt.level);
        else result = binary(operation, data, compress ? (opt.strategy === constants.Z_HUFFMAN_ONLY ? -2 : level) : maxOutputLength);
      } catch (e) {
        if (e.message.includes("maxOutputLength"))
          throw Object.assign(RangeError(e.message), { code: "ERR_BUFFER_TOO_LARGE" });
        e.code = e.message.startsWith("ZSTD_error_") ? e.message :
          e.message.includes("EOF") ? "Z_BUF_ERROR" : "Z_DATA_ERROR";
        e.errno = constants[e.code];
        throw e;
      }
      if (result.length > maxOutputLength)
        throw Object.assign(RangeError("Result exceeds maxOutputLength"), { code: "ERR_BUFFER_TOO_LARGE" });
      return Buffer.from(result.buffer);
    }
    const configOf = opts => options(opts, op);
    function Codec(opts) {
      if (!(this instanceof Codec)) return new Codec(opts);
      const config = { ...configOf(opts) };
      const partial = ["gunzip", "inflate", "inflateRaw", "unzip"].includes(op);
      // Frames of these formats can follow each other in one stream.
      const framed = op === "gzip" || op === "zstdCompress";
      let chunks = [];
      let size = 0, total = 0, sent = 0, checked = 0, frames = 0;
      const emit = (output, from) => {
        const step = config.chunkSize ?? 16384;
        for (let i = from; i < output.length; i += step)
          this.push(output.subarray(i, i + step));
      };
      Transform.call(this, {
        signal: config.signal,
        highWaterMark: config.highWaterMark,
        transform(chunk, encoding, done) {
          if (chunk === flushMark) {
            if (!framed || !size) return done();
            try { emit(run(Buffer.concat(chunks, size), config), 0); }
            catch (error) { return done(error); }
            chunks = [];
            size = 0;
            frames++;
            return done();
          }
          if (chunk.length > maxBytes - size)
            return done(RangeError("Input exceeds 512 MiB limit"));
          chunks.push(Buffer.from(chunk));
          size += chunk.length;
          total += chunk.length;
          // A response can stay open for long. Decode the prefix again while
          // that is cheap, and later only each time the input has doubled.
          if (partial && (sent <= eagerBytes || size >= 2 * checked)) {
            checked = size;
            try {
              const output = run(Buffer.concat(chunks, size), { ...config, finishFlush: constants.Z_SYNC_FLUSH });
              emit(output, sent);
              sent = output.length;
            } catch (error) {
              if (error.code !== "Z_BUF_ERROR") return done(error);
            }
          }
          done();
        },
        flush(done) {
          this.bytesWritten = total;
          if (frames && !size) return done();
          let output;
          try {
            output = run(Buffer.concat(chunks, size), config);
          } catch (e) {
            return done(e);
          } finally {
            chunks = null;
          }
          emit(output, sent);
          done();
        },
      });
    }
    Object.defineProperty(Codec, "name", { value: name });
    Object.setPrototypeOf(Codec.prototype, Transform.prototype);
    // Formats without frames keep their output until the end.
    Codec.prototype.flush = function flush(kind, callback) {
      if (typeof kind === "function") callback = kind;
      if (this.writableEnded || this.destroyed) {
        if (callback) process.nextTick(callback);
      } else this.write(flushMark, callback);
    };
    Codec.prototype.close = function close(callback) {
      if (callback) this.once("close", callback);
      this.destroy();
    };
    api[name] = Codec;
    api["create" + name] = (opts) => new Codec(opts);
    api[op + "Sync"] = (input, opts) => run(input, configOf(opts));
    api[op] = (input, opts, callback) => {
      if (typeof opts === "function") [opts, callback] = [undefined, opts];
      if (typeof callback !== "function") throw TypeError("Expected a callback");
      const data = Buffer.from(bytes(input));
      const config = { ...configOf(opts) };
      process.nextTick(() => {
        let out;
        try { out = run(data, config); }
        catch (error) { callback(error); return; }
        callback(null, out);
      });
    };
  }
  return api;
}
