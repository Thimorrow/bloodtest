// Node streams over in-memory data. The state machine, event order and error
// codes follow Node 24. There is no file, socket or process behind any stream.
function createStream(events, Buffer) {
  const {
    EventEmitter,
    AbortError,
    kRejection,
    nextTick,
    microtask,
    inspect,
    failure,
    invalidType,
    unsupported,
    checkFunction,
    checkLimit,
    checkObject,
    checkSignal,
    onAbort,
    aborted,
  } = events;
  const nop = () => {};
  const kConstruct = Symbol("kConstruct");
  const kDestroy = Symbol("kDestroy");
  const promisify = Symbol.for("nodejs.util.promisify.custom");

  const prematureClose = () =>
    failure(Error, "ERR_STREAM_PREMATURE_CLOSE", "Premature close");
  const destroyedError = (name) =>
    failure(
      Error,
      "ERR_STREAM_DESTROYED",
      `Cannot call ${name} after a stream was destroyed`,
    );
  const nullValues = () =>
    failure(
      TypeError,
      "ERR_STREAM_NULL_VALUES",
      "May not write null values to stream",
    );
  const calledTwice = () =>
    failure(Error, "ERR_MULTIPLE_CALLBACK", "Callback called multiple times");
  const missingMethod = (name) =>
    failure(
      Error,
      "ERR_METHOD_NOT_IMPLEMENTED",
      `The ${name} method is not implemented`,
    );
  const badReturn = (expected, name, value) =>
    failure(
      TypeError,
      "ERR_INVALID_RETURN_VALUE",
      `Expected ${expected} to be returned from the "${name}" function but got ${
        value?.constructor?.name
          ? "an instance of " + value.constructor.name
          : "type " + typeof value
      }.`,
    );
  function bothErrors(inner, outer) {
    if (!inner || !outer || inner === outer) return inner || outer;
    if (Array.isArray(outer.errors)) {
      outer.errors.push(inner);
      return outer;
    }
    const error = new AggregateError([outer, inner], outer.message);
    error.code = outer.code;
    return error;
  }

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
  function invalidChunk(chunk) {
    return invalidType(
      "chunk",
      "of type string or an instance of Buffer, TypedArray, or DataView",
      chunk,
    );
  }
  function concat(chunks, length) {
    if (chunks.length === 1) return chunks[0];
    return Buffer.concat(chunks, length);
  }
  // Join characters that are split over several chunks.
  function createDecoder(label) {
    const encoding = encodingName(label);
    if (encoding === "utf8") {
      let decoder = new TextDecoder("utf-8", { ignoreBOM: true });
      return {
        encoding,
        write: (chunk) =>
          typeof chunk === "string"
            ? chunk
            : decoder.decode(chunk, { stream: true }),
        end: () => decoder.decode(),
      };
    }
    Buffer.alloc(0).toString(encoding);
    const size = encoding.startsWith("base64") ? 3 : encoding === "utf16le" ? 2 : 1;
    let rest = Buffer.alloc(0);
    return {
      encoding,
      write(chunk) {
        if (typeof chunk === "string") return chunk;
        const all = rest.length
          ? concat([rest, chunk], rest.length + chunk.length)
          : chunk;
        let end = all.length - (all.length % size);
        // Don't split a surrogate pair across two consumer callbacks.
        if (encoding === "utf16le" && end >= 2 && (all[end - 1] & 0xfc) === 0xd8)
          end -= 2;
        // Copy the tail, since the producer may reuse its chunk.
        rest = Buffer.from(all.subarray(end));
        return all.subarray(0, end).toString(encoding);
      },
      end() {
        const text = rest.toString(encoding);
        rest = Buffer.alloc(0);
        return text;
      },
    };
  }

  let byteLimit = 65536,
    objectLimit = 16;
  function defaultLimit(objectMode) {
    return objectMode ? objectLimit : byteLimit;
  }
  function limit(options, objectMode, side, duplex) {
    let name = "highWaterMark";
    let value = options?.[name];
    if (value == null && duplex) {
      name = side;
      value = options?.[side];
    }
    if (value == null) return defaultLimit(objectMode);
    if (!Number.isInteger(value) || value < 0)
      throw failure(
        TypeError,
        "ERR_INVALID_ARG_VALUE",
        `The property 'options.${name}' is invalid. Received ${inspect(value)}`,
      );
    return value;
  }

  // The base class only knows the pipe() of early Node versions.
  function Stream(options) {
    EventEmitter.call(this, options);
  }
  function inherit(ctor, parent) {
    Object.setPrototypeOf(ctor.prototype, parent.prototype);
    Object.setPrototypeOf(ctor, parent);
  }
  function getters(ctor, table) {
    for (const [name, get] of Object.entries(table)) {
      const [read, write] = Array.isArray(get) ? get : [get];
      Object.defineProperty(ctor.prototype, name, {
        configurable: true,
        enumerable: false,
        get: read,
        set: write,
      });
    }
  }
  inherit(Stream, EventEmitter);
  Stream.prototype.pipe = function pipe(dest, options) {
    const source = this;
    let ended = false;
    function ondata(chunk) {
      if (dest.writable && dest.write(chunk) === false) source.pause?.();
    }
    function ondrain() {
      if (source.readable) source.resume?.();
    }
    function onend() {
      if (ended) return;
      ended = true;
      dest.end();
    }
    function onclose() {
      if (ended) return;
      ended = true;
      if (typeof dest.destroy === "function") dest.destroy();
    }
    function onerror(error) {
      cleanup();
      if (this.listenerCount("error") === 0) this.emit("error", error);
    }
    const added = [
      [source, "data", ondata],
      [dest, "drain", ondrain],
      [source, "end", cleanup],
      [source, "close", cleanup],
      [dest, "close", cleanup],
    ];
    if (!dest._isStdio && options?.end !== false)
      added.push([source, "end", onend], [source, "close", onclose]);
    function cleanup() {
      for (const [target, type, listener] of added)
        target.removeListener(type, listener);
      source.removeListener("error", onerror);
      dest.removeListener("error", onerror);
    }
    for (const [target, type, listener] of added) target.on(type, listener);
    source.prependListener("error", onerror);
    dest.prependListener("error", onerror);
    dest.emit("pipe", source);
    return dest;
  };

  // Shared construction, destruction and error reporting.
  function states(stream) {
    return [stream._writableState, stream._readableState].filter(Boolean);
  }
  function setBoth(stream, key, value) {
    for (const state of states(stream)) state[key] = value;
  }
  function recordError(stream, error) {
    if (!error) return;
    for (const state of states(stream)) state.errored ??= error;
  }
  function emitError(stream, error) {
    if (states(stream).some((s) => s.errorEmitted)) return;
    setBoth(stream, "errorEmitted", true);
    stream.emit("error", error);
  }
  function emitClose(stream) {
    setBoth(stream, "closeEmitted", true);
    if (states(stream).some((s) => s.emitClose)) stream.emit("close");
  }
  function destroy(error, callback) {
    const all = states(this);
    if (all.some((s) => s.destroyed)) {
      if (typeof callback === "function") callback();
      return this;
    }
    recordError(this, error);
    setBoth(this, "destroyed", true);
    if (all[0] && !all[0].constructed)
      this.once(kDestroy, (failed) => {
        finishDestroy(this, bothErrors(failed, error), callback);
      });
    else finishDestroy(this, error, callback);
    return this;
  }
  function finishDestroy(stream, error, callback) {
    let called = false;
    function done(failed) {
      if (called) return;
      called = true;
      recordError(stream, failed);
      setBoth(stream, "closed", true);
      if (typeof callback === "function") callback(failed);
      nextTick(() => {
        // An unhandled error must not suppress the close event.
        try {
          if (failed) emitError(stream, failed);
        } finally {
          emitClose(stream);
        }
      });
    }
    try {
      stream._destroy(error || null, done);
    } catch (thrown) {
      done(thrown);
    }
  }
  function errorOrDestroy(stream, error, later) {
    const all = states(stream);
    if (all.some((s) => s.destroyed)) return;
    if (all.some((s) => s.autoDestroy)) stream.destroy(error);
    else if (error) {
      recordError(stream, error);
      if (later) nextTick(emitError, stream, error);
      else emitError(stream, error);
    }
  }
  function construct(stream, callback) {
    if (typeof stream._construct !== "function") return;
    setBoth(stream, "constructed", false);
    stream.once(kConstruct, callback);
    if (stream.listenerCount(kConstruct) > 1) return; // The other Duplex half.
    nextTick(() => {
      let called = false;
      function done(error) {
        if (called) return errorOrDestroy(stream, error ?? calledTwice());
        called = true;
        setBoth(stream, "constructed", true);
        if (states(stream).some((s) => s.destroyed))
          stream.emit(kDestroy, error);
        else if (error) errorOrDestroy(stream, error, true);
        else stream.emit(kConstruct);
      }
      try {
        stream._construct((error) => nextTick(done, error));
      } catch (error) {
        nextTick(done, error);
      }
    });
  }
  // Destroy a stream that some other operation no longer needs. An unfinished
  // one has to report that it was cut short.
  function destroyer(stream, error) {
    if (!stream || isDestroyed(stream)) return;
    if (!error && !isFinished(stream)) error = new AbortError();
    if (typeof stream.destroy === "function") stream.destroy(error);
    else if (typeof stream.close === "function") stream.close();
  }
  function asyncDispose() {
    let error;
    if (!this.destroyed) {
      error = isFinished(this) ? null : new AbortError();
      this.destroy(error);
    }
    return new Promise((resolve, reject) => {
      eos(this, null, (failed) =>
        failed && failed !== error ? reject(failed) : resolve(null),
      );
    });
  }

  // Questions about any object that looks like a stream.
  function isNodeStream(value) {
    return Boolean(
      value &&
      (value._readableState ||
        value._writableState ||
        (typeof value.write === "function" && typeof value.on === "function") ||
        (typeof value.pipe === "function" && typeof value.on === "function")),
    );
  }
  function isReadableNodeStream(value) {
    return Boolean(
      value &&
      typeof value.pipe === "function" &&
      typeof value.on === "function" &&
      (!value._writableState || value._readableState?.readable !== false) &&
      (!value._writableState || value._readableState),
    );
  }
  function isWritableNodeStream(value) {
    return Boolean(
      value &&
      typeof value.write === "function" &&
      typeof value.on === "function" &&
      (!value._readableState || value._writableState?.writable !== false),
    );
  }
  function isDestroyed(stream) {
    if (!isNodeStream(stream)) return null;
    const state = states(stream)[0];
    return Boolean(stream.destroyed || state?.destroyed);
  }
  function isWritableEnded(stream) {
    if (!isWritableNodeStream(stream)) return null;
    if (stream.writableEnded === true) return true;
    const state = stream._writableState;
    if (state?.errored) return false;
    return typeof state?.ended === "boolean" ? state.ended : null;
  }
  function isWritableFinished(stream, strict) {
    if (!isWritableNodeStream(stream)) return null;
    if (stream.writableFinished === true) return true;
    const state = stream._writableState;
    if (state?.errored) return false;
    if (typeof state?.finished !== "boolean") return null;
    return (
      state.finished || (strict === false && state.ended && state.length === 0)
    );
  }
  function isReadableFinished(stream, strict) {
    if (!isReadableNodeStream(stream)) return null;
    const state = stream._readableState;
    if (state?.errored) return false;
    if (typeof state?.endEmitted !== "boolean") return null;
    return (
      state.endEmitted ||
      (strict === false && state.ended && state.length === 0)
    );
  }
  function webReadable(stream) {
    return (
      typeof stream?.getReader === "function" &&
      stream instanceof ReadableStream
    );
  }
  function webWritable(stream) {
    return (
      typeof stream?.getWriter === "function" &&
      stream instanceof WritableStream
    );
  }
  function isReadable(stream) {
    if (webReadable(stream)) return stream._state === "readable";
    if (typeof stream?.readable !== "boolean") return null;
    if (isDestroyed(stream)) return false;
    return (
      isReadableNodeStream(stream) &&
      stream.readable &&
      !isReadableFinished(stream)
    );
  }
  function isWritable(stream) {
    if (webWritable(stream)) return stream._state === "writable";
    if (typeof stream?.writable !== "boolean") return null;
    if (isDestroyed(stream)) return false;
    return (
      isWritableNodeStream(stream) &&
      stream.writable &&
      !isWritableEnded(stream)
    );
  }
  function isFinished(stream) {
    if (!isNodeStream(stream)) return null;
    if (isDestroyed(stream)) return true;
    return isReadable(stream) !== true && isWritable(stream) !== true;
  }
  function isErrored(stream) {
    if (webReadable(stream) || webWritable(stream))
      return stream._state === "errored";
    return Boolean(
      stream &&
      (stream.readableErrored ??
        stream.writableErrored ??
        stream._readableState?.errorEmitted ??
        stream._writableState?.errorEmitted),
    );
  }
  function isDisturbed(stream) {
    if (webReadable(stream)) return stream._disturbed;
    return Boolean(
      stream && (stream.readableDidRead ?? stream.readableAborted),
    );
  }
  function isIterable(value, kind) {
    if (value == null) return false;
    const async = typeof value[Symbol.asyncIterator] === "function";
    if (kind === "async") return async;
    return async || typeof value[Symbol.iterator] === "function";
  }

  function commonState(options, stream, objectKey, limitKey) {
    const duplex = stream instanceof Duplex;
    const objectMode = Boolean(
      options?.objectMode || (duplex && options?.[objectKey]),
    );
    return {
      objectMode,
      highWaterMark: limit(options, objectMode, limitKey, duplex),
      length: 0,
      ended: false,
      constructed: true,
      sync: true,
      destroyed: false,
      errored: null,
      errorEmitted: false,
      closed: false,
      closeEmitted: false,
      emitClose: options?.emitClose !== false,
      autoDestroy: options?.autoDestroy !== false,
      defaultEncoding: options?.defaultEncoding
        ? encodingName(options.defaultEncoding)
        : "utf8",
    };
  }
  function adopt(stream, options, names) {
    if (!options) return;
    for (const name of names)
      if (typeof options[name] === "function")
        stream["_" + name] = options[name];
    if (options.signal) addAbortSignal(options.signal, stream);
  }

  function ReadableState(options, stream) {
    Object.assign(
      this,
      commonState(
        options,
        stream,
        "readableObjectMode",
        "readableHighWaterMark",
      ),
      {
        buffer: [],
        pipes: [],
        // Null means that no consumer has chosen a mode yet.
        flowing: null,
        paused: null,
        endEmitted: false,
        reading: false,
        needReadable: false,
        emittedReadable: false,
        // The data ended before anyone listened for "readable".
        endPending: false,
        readableListening: false,
        resumeScheduled: false,
        readingMore: false,
        dataEmitted: false,
        awaitDrain: new Set(),
        severalPipes: false,
        decoder: null,
        encoding: null,
      },
    );
    if (options?.encoding) {
      this.decoder = createDecoder(options.encoding);
      this.encoding = this.decoder.encoding;
    }
  }
  function Readable(options) {
    if (!(this instanceof Readable)) return new Readable(options);
    this._readableState = new ReadableState(options, this);
    Stream.call(this, options);
    adopt(this, options, ["read", "destroy", "construct"]);
    constructReadable(this);
  }
  function constructReadable(stream) {
    construct(stream, () => {
      if (stream._readableState.needReadable) maybeReadMore(stream);
    });
  }
  inherit(Readable, Stream);
  Readable.ReadableState = ReadableState;
  Readable.prototype.destroy = destroy;
  Readable.prototype._destroy = function (error, callback) {
    callback(error);
  };
  Readable.prototype[kRejection] = function (error) {
    this.destroy(error);
  };
  if (Symbol.asyncDispose)
    Readable.prototype[Symbol.asyncDispose] = asyncDispose;
  Readable.prototype._read = function () {
    throw missingMethod("_read()");
  };

  function size(state, chunk) {
    return state.objectMode ? 1 : chunk.length;
  }
  function wantsMore(state) {
    return (
      !state.ended && (state.length < state.highWaterMark || state.length === 0)
    );
  }
  function insert(stream, chunk, encoding, front) {
    const state = stream._readableState;
    if (chunk === null) {
      state.reading = false;
      endOfData(stream);
      return false;
    }
    if (!state.objectMode) {
      if (typeof chunk === "string") {
        encoding ||= state.defaultEncoding;
        if (state.encoding !== encoding) {
          chunk = Buffer.from(chunk, encoding);
          if (front && state.encoding) chunk = chunk.toString(state.encoding);
          else encoding = "";
        }
      } else if (ArrayBuffer.isView(chunk)) {
        chunk = toBuffer(chunk);
        encoding = "";
      } else if (chunk !== undefined) {
        errorOrDestroy(stream, invalidChunk(chunk));
        return false;
      }
      if (!chunk?.length) {
        if (front) return wantsMore(state);
        state.reading = false;
        maybeReadMore(stream);
        return wantsMore(state);
      }
    }
    if (front ? state.endEmitted : state.ended) {
      errorOrDestroy(
        stream,
        front
          ? failure(
              Error,
              "ERR_STREAM_UNSHIFT_AFTER_END_EVENT",
              "stream.unshift() after end event",
            )
          : failure(
              Error,
              "ERR_STREAM_PUSH_AFTER_EOF",
              "stream.push() after EOF",
            ),
      );
      return false;
    }
    if (state.destroyed || state.errored) return false;
    if (!front) {
      state.reading = false;
      if (state.decoder && !encoding) {
        chunk = state.decoder.write(chunk);
        if (!state.objectMode && !chunk.length) {
          maybeReadMore(stream);
          return wantsMore(state);
        }
      }
    }
    if (
      state.flowing &&
      state.length === 0 &&
      !state.sync &&
      stream.listenerCount("data") > 0
    ) {
      state.awaitDrain.clear();
      state.dataEmitted = true;
      stream.emit("data", chunk);
    } else {
      state.length += size(state, chunk);
      if (front) state.buffer.unshift(chunk);
      else state.buffer.push(chunk);
      if (state.needReadable) emitReadable(stream);
    }
    maybeReadMore(stream);
    return wantsMore(state);
  }
  Readable.prototype.push = function push(chunk, encoding) {
    return insert(this, chunk, encoding, false);
  };
  Readable.prototype.unshift = function unshift(chunk, encoding) {
    return insert(this, chunk, encoding, true);
  };
  function endOfData(stream) {
    const state = stream._readableState;
    if (state.ended) return;
    const tail = state.decoder?.end();
    if (tail) {
      state.buffer.push(tail);
      state.length += size(state, tail);
    }
    state.ended = true;
    if (state.sync) {
      if (
        state.flowing ||
        state.needReadable ||
        stream.listenerCount("readable") > 0
      )
        emitReadable(stream);
      else state.endPending = true;
    } else {
      state.needReadable = false;
      state.emittedReadable = true;
      readableNow(stream);
    }
  }
  function emitReadable(stream) {
    const state = stream._readableState;
    state.needReadable = false;
    if (state.emittedReadable) return;
    state.emittedReadable = true;
    nextTick(readableNow, stream);
  }
  function readableNow(stream) {
    const state = stream._readableState;
    if (!state.destroyed && !state.errored && (state.length || state.ended)) {
      stream.emit("readable");
      state.emittedReadable = false;
    }
    if (!state.flowing && !state.ended && state.length <= state.highWaterMark)
      state.needReadable = true;
    flow(stream);
  }
  function maybeReadMore(stream) {
    const state = stream._readableState;
    if (state.readingMore || state.reading || !state.constructed) return;
    state.readingMore = true;
    nextTick(() => {
      while (
        !state.reading &&
        !state.ended &&
        (state.length < state.highWaterMark ||
          (state.flowing && state.length === 0))
      ) {
        const before = state.length;
        stream.read(0);
        if (state.length === before) break;
      }
      state.readingMore = false;
    });
  }

  Readable.prototype.isPaused = function isPaused() {
    const state = this._readableState;
    return state.paused === true || state.flowing === false;
  };
  Readable.prototype.setEncoding = function setEncoding(encoding) {
    const state = this._readableState;
    const decoder = createDecoder(encoding);
    let text = "";
    for (const chunk of state.buffer) text += decoder.write(chunk);
    if (state.ended) text += decoder.end();
    state.decoder = decoder;
    state.encoding = decoder.encoding;
    state.buffer = text ? [text] : [];
    state.length = text.length;
    return this;
  };
  function amount(n, state) {
    if (n <= 0 || (state.length === 0 && state.ended)) return 0;
    if (state.objectMode) return 1;
    if (Number.isNaN(n))
      return state.flowing && state.length
        ? state.buffer[0].length
        : state.length;
    if (n <= state.length) return n;
    return state.ended ? state.length : 0;
  }
  function take(n, state) {
    if (state.length === 0) return null;
    const { buffer } = state;
    if (state.objectMode) return buffer.shift();
    if (n >= state.length) {
      const all = state.decoder
        ? buffer.join("")
        : concat(buffer, state.length);
      state.buffer = [];
      return all;
    }
    const parts = [];
    let left = n;
    while (left > 0) {
      const chunk = buffer[0];
      if (chunk.length <= left) {
        parts.push(buffer.shift());
        left -= chunk.length;
      } else {
        parts.push(chunk.slice(0, left));
        buffer[0] = chunk.slice(left);
        left = 0;
      }
    }
    if (parts.length === 1) return parts[0];
    return state.decoder ? parts.join("") : concat(parts, n);
  }
  Readable.prototype.read = function read(n) {
    if (n === undefined) n = NaN;
    else if (!Number.isInteger(n)) n = Number.parseInt(n, 10);
    const state = this._readableState;
    const wanted = n;
    if (n > state.highWaterMark) {
      if (n > 0x40000000)
        throw failure(
          RangeError,
          "ERR_OUT_OF_RANGE",
          `The value of "size" is out of range. It must be <= 1GiB. Received ${n}`,
        );
      state.highWaterMark = 2 ** Math.ceil(Math.log2(n));
    }
    if (n !== 0) state.emittedReadable = state.endPending = false;
    const full = state.highWaterMark
      ? state.length >= state.highWaterMark
      : state.length > 0;
    if (n === 0 && state.needReadable && (full || state.ended)) {
      if (state.length === 0 && state.ended) endReadable(this);
      else emitReadable(this);
      return null;
    }
    n = amount(n, state);
    if (n === 0 && state.ended) {
      if (state.length === 0) endReadable(this);
      return null;
    }
    const refill =
      state.needReadable ||
      state.length === 0 ||
      state.length - n < state.highWaterMark;
    if (
      refill &&
      !state.ended &&
      !state.reading &&
      !state.destroyed &&
      !state.errored &&
      state.constructed
    ) {
      state.reading = true;
      state.sync = true;
      if (state.length === 0) state.needReadable = true;
      try {
        this._read(state.highWaterMark);
      } catch (error) {
        errorOrDestroy(this, error);
      }
      state.sync = false;
      // A synchronous push may have made more data available.
      if (!state.reading) n = amount(wanted, state);
    }
    const result = n > 0 ? take(n, state) : null;
    if (result === null) {
      if (state.length <= state.highWaterMark) state.needReadable = true;
      n = 0;
    } else {
      state.length -= n;
      state.awaitDrain.clear();
    }
    if (state.length === 0) {
      if (!state.ended) state.needReadable = true;
      if (wanted !== n && state.ended) endReadable(this);
    }
    if (result !== null && !state.errorEmitted && !state.closeEmitted) {
      state.dataEmitted = true;
      this.emit("data", result);
    }
    return result;
  };
  function endReadable(stream) {
    const state = stream._readableState;
    if (state.endEmitted) return;
    state.ended = true;
    nextTick(() => {
      if (
        state.errored ||
        state.closeEmitted ||
        state.endEmitted ||
        state.length
      )
        return;
      state.endEmitted = true;
      stream.emit("end");
      if (stream.writable && stream.allowHalfOpen === false) {
        nextTick(() => {
          if (stream.writable && !stream.writableEnded && !stream.destroyed)
            stream.end();
        });
      } else if (state.autoDestroy) {
        const other = stream._writableState;
        if (
          !other ||
          (other.autoDestroy && (other.finished || other.writable === false))
        )
          stream.destroy();
      }
    });
  }

  function flow(stream) {
    const state = stream._readableState;
    while (state.flowing && stream.read() !== null);
  }
  Readable.prototype.resume = function resume() {
    const state = this._readableState;
    if (!state.flowing) {
      // With a readable listener, that listener keeps control.
      state.flowing = !state.readableListening;
      if (!state.resumeScheduled) {
        state.resumeScheduled = true;
        nextTick(() => {
          if (!state.reading) this.read(0);
          state.resumeScheduled = false;
          this.emit("resume");
          flow(this);
          if (state.flowing && !state.reading) this.read(0);
        });
      }
    }
    state.paused = false;
    return this;
  };
  Readable.prototype.pause = function pause() {
    const state = this._readableState;
    if (state.flowing !== false) {
      state.flowing = false;
      this.emit("pause");
    }
    state.paused = true;
    return this;
  };
  Readable.prototype.on = function on(type, listener) {
    Stream.prototype.on.call(this, type, listener);
    const state = this._readableState;
    if (type === "data") {
      if (this.listenerCount("readable") > 0) state.readableListening = true;
      if (state.flowing !== false) this.resume();
    } else if (
      type === "readable" &&
      !state.endEmitted &&
      !state.readableListening
    ) {
      state.readableListening = state.needReadable = true;
      state.flowing = false;
      state.emittedReadable = false;
      if (state.length) emitReadable(this);
      else {
        if (state.endPending) {
          state.endPending = false;
          emitReadable(this);
        }
        if (!state.reading) nextTick(() => this.read(0));
      }
    }
    return this;
  };
  Readable.prototype.addListener = Readable.prototype.on;
  function updateListening(stream) {
    const state = stream._readableState;
    state.readableListening = stream.listenerCount("readable") > 0;
    if (state.resumeScheduled && state.paused === false) state.flowing = true;
    else if (stream.listenerCount("data") > 0) stream.resume();
    else if (!state.readableListening) state.flowing = null;
  }
  Readable.prototype.removeListener = function removeListener(type, listener) {
    Stream.prototype.removeListener.call(this, type, listener);
    if (type === "readable") nextTick(updateListening, this);
    return this;
  };
  Readable.prototype.off = Readable.prototype.removeListener;
  Readable.prototype.removeAllListeners = function removeAllListeners(type) {
    Stream.prototype.removeAllListeners.apply(this, arguments);
    if (type === "readable" || type === undefined)
      nextTick(updateListening, this);
    return this;
  };

  Readable.prototype.pipe = function pipe(dest, options) {
    const source = this;
    const state = source._readableState;
    if (state.pipes.length === 1) state.severalPipes = true;
    state.pipes.push(dest);
    const last = options?.end === false ? unpipe : onend;
    let ondrain,
      done = false;
    if (state.endEmitted) nextTick(last);
    else source.once("end", last);
    dest.on("unpipe", onunpipe);
    function onunpipe(readable, info) {
      if (readable !== source || !info || info.hasUnpiped) return;
      info.hasUnpiped = true;
      dest.removeListener("close", onclose);
      dest.removeListener("finish", onfinish);
      if (ondrain) dest.removeListener("drain", ondrain);
      dest.removeListener("error", onerror);
      dest.removeListener("unpipe", onunpipe);
      source.removeListener("end", onend);
      source.removeListener("end", unpipe);
      source.removeListener("data", ondata);
      done = true;
      // The other destinations must not wait for this one.
      if (
        ondrain &&
        (state.severalPipes || state.awaitDrain.size) &&
        (!dest._writableState || dest._writableState.needDrain)
      )
        ondrain();
    }
    function onend() {
      dest.end();
    }
    function wait() {
      if (!done) {
        if (state.pipes.includes(dest)) state.awaitDrain.add(dest);
        if (state.pipes.length === 1) state.severalPipes = false;
        source.pause();
      }
      if (!ondrain) {
        ondrain = () => {
          state.awaitDrain.delete(dest);
          if (!state.awaitDrain.size && source.listenerCount("data"))
            source.resume();
        };
        dest.on("drain", ondrain);
      }
    }
    function ondata(chunk) {
      try {
        if (dest.write(chunk) === false) wait();
      } catch (error) {
        dest.destroy(error);
      }
    }
    source.on("data", ondata);
    function onerror(error) {
      unpipe();
      dest.removeListener("error", onerror);
      if (dest.listenerCount("error") > 0) return;
      const other = dest._writableState || dest._readableState;
      if (other && !other.errorEmitted) errorOrDestroy(dest, error);
      else dest.emit("error", error);
    }
    dest.prependListener("error", onerror);
    function onclose() {
      dest.removeListener("finish", onfinish);
      unpipe();
    }
    function onfinish() {
      dest.removeListener("close", onclose);
      unpipe();
    }
    function unpipe() {
      source.unpipe(dest);
    }
    dest.once("close", onclose);
    dest.once("finish", onfinish);
    dest.emit("pipe", source);
    if (dest.writableNeedDrain === true) wait();
    else if (!state.flowing) source.resume();
    return dest;
  };
  Readable.prototype.unpipe = function unpipe(dest) {
    const state = this._readableState;
    if (!state.pipes.length) return this;
    const removed = dest
      ? state.pipes.filter((p) => p === dest).slice(0, 1)
      : state.pipes;
    if (!removed.length) return this;
    if (dest) state.pipes.splice(state.pipes.indexOf(dest), 1);
    else state.pipes = [];
    if (!state.pipes.length) this.pause();
    for (const target of removed)
      target.emit("unpipe", this, { hasUnpiped: false });
    return this;
  };

  // Adapt a stream that only has the event interface of early Node versions.
  Readable.prototype.wrap = function wrap(old) {
    let paused = false;
    old.on("data", (chunk) => {
      if (!this.push(chunk) && old.pause) {
        paused = true;
        old.pause();
      }
    });
    old.on("end", () => this.push(null));
    old.on("error", (error) => errorOrDestroy(this, error));
    old.on("close", () => destroyer(this));
    old.on("destroy", () => destroyer(this));
    this._read = () => {
      if (!paused || !old.resume) return;
      paused = false;
      old.resume();
    };
    return this;
  };
  Readable.wrap = (source, options) =>
    new Readable({
      objectMode: source.readableObjectMode ?? source.objectMode ?? true,
      ...options,
      destroy(error, callback) {
        destroyer(source, error);
        callback(error);
      },
    }).wrap(source);

  async function* iterate(stream, options) {
    let wake = nop;
    let error; // Undefined while open, null after a clean end.
    const next = () => {
      wake();
      wake = nop;
    };
    stream.on("readable", next);
    const cleanup = eos(stream, { writable: false }, (failed) => {
      error = failed ? bothErrors(error, failed) : null;
      next();
    });
    try {
      for (;;) {
        const chunk = stream.destroyed ? null : stream.read();
        if (chunk !== null) yield chunk;
        else if (error) throw error;
        else if (error === null) return;
        else
          await new Promise((resolve) => {
            wake = resolve;
          });
      }
    } catch (failed) {
      error = bothErrors(error, failed);
      throw error;
    } finally {
      // The other half of a duplex can still be in use after the end.
      const halfOpen =
        error === null &&
        stream.allowHalfOpen === true &&
        stream.writable === true &&
        stream.writableEnded !== true;
      if (
        !halfOpen &&
        (error || options?.destroyOnReturn !== false) &&
        (error === undefined || stream._readableState?.autoDestroy)
      )
        destroyer(stream, null);
      else {
        stream.off("readable", next);
        cleanup();
      }
    }
  }
  Readable.prototype[Symbol.asyncIterator] = function () {
    return iterator(this);
  };
  Readable.prototype.iterator = function (options) {
    if (options !== undefined) checkObject(options, "options");
    return iterator(this, options);
  };
  function iterator(stream, options) {
    const result = iterate(stream, options);
    result.stream = stream;
    return result;
  }
  Readable.prototype.toArray = async function toArray(options) {
    if (options != null) checkObject(options, "options");
    const signal = options?.signal;
    checkSignal(signal, "options.signal");
    if (signal?.aborted) throw aborted(signal);
    const stop = signal && onAbort(signal, () => this.destroy(aborted(signal)));
    const result = [];
    try {
      for await (const chunk of this) result.push(chunk);
    } finally {
      stop?.();
    }
    return result;
  };

  getters(Readable, {
    readable: [
      function () {
        const state = this._readableState;
        return Boolean(
          state &&
          state.readable !== false &&
          !state.destroyed &&
          !state.errorEmitted &&
          !state.endEmitted,
        );
      },
      function (value) {
        if (this._readableState) this._readableState.readable = Boolean(value);
      },
    ],
    readableDidRead() {
      return this._readableState.dataEmitted;
    },
    readableAborted() {
      const state = this._readableState;
      return Boolean(
        state.readable !== false &&
        (state.destroyed || state.errored) &&
        !state.endEmitted,
      );
    },
    readableHighWaterMark() {
      return this._readableState.highWaterMark;
    },
    readableBuffer() {
      return this._readableState?.buffer;
    },
    readableFlowing: [
      function () {
        return this._readableState.flowing;
      },
      function (value) {
        if (this._readableState) this._readableState.flowing = value;
      },
    ],
    readableLength() {
      return this._readableState.length;
    },
    readableObjectMode() {
      return this._readableState?.objectMode ?? false;
    },
    readableEncoding() {
      return this._readableState?.encoding ?? null;
    },
    readableEnded() {
      return this._readableState?.endEmitted ?? false;
    },
    errored() {
      return this._readableState?.errored ?? null;
    },
    closed() {
      return this._readableState?.closed ?? false;
    },
    destroyed: [
      function () {
        return this._readableState?.destroyed ?? false;
      },
      function (value) {
        if (this._readableState) this._readableState.destroyed = value;
      },
    ],
  });

  Readable.from = function from(iterable, options) {
    if (typeof iterable === "string" || iterable instanceof Buffer)
      return new Readable({
        objectMode: true,
        ...options,
        read() {
          this.push(iterable);
          this.push(null);
        },
      });
    if (!isIterable(iterable))
      throw invalidType("iterable", "an instance of Iterable", iterable);
    const async = isIterable(iterable, "async");
    const source = async
      ? iterable[Symbol.asyncIterator]()
      : iterable[Symbol.iterator]();
    const stream = new Readable({
      objectMode: true,
      highWaterMark: 1,
      ...options,
    });
    let reading = false;
    stream._read = () => {
      if (reading) return;
      reading = true;
      next();
    };
    stream._destroy = (error, callback) => {
      close(error).then(
        () => nextTick(callback, error),
        (failed) => nextTick(callback, failed || error),
      );
    };
    async function close(error) {
      if (error != null && typeof source.throw === "function") {
        const { value, done } = await source.throw(error);
        await value;
        if (done) return;
      }
      if (typeof source.return === "function")
        await (
          await source.return()
        ).value;
    }
    async function next() {
      try {
        for (;;) {
          const result = source.next();
          const { value, done } = async ? await result : result;
          if (done) return void stream.push(null);
          const chunk = typeof value?.then === "function" ? await value : value;
          if (chunk === null) throw nullValues();
          if (!stream.push(chunk)) break;
        }
        reading = false;
      } catch (error) {
        reading = false;
        stream.destroy(error);
      }
    }
    return stream;
  };

  // The web side comes from the runtime's own ReadableStream.
  Readable.fromWeb = function fromWeb(source, options) {
    if (typeof source?.getReader !== "function")
      throw invalidType(
        "readableStream",
        "an instance of ReadableStream",
        source,
      );
    if (options !== undefined) checkObject(options, "options");
    const reader = source.getReader();
    let closed = false;
    const stream = new Readable({
      highWaterMark: options?.highWaterMark,
      encoding: options?.encoding,
      objectMode: options?.objectMode,
      signal: options?.signal,
      read() {
        reader.read().then(
          ({ done, value }) => nextTick(() => stream.push(done ? null : value)),
          (error) => stream.destroy(error),
        );
      },
      destroy(error, callback) {
        const finish = () => nextTick(callback, error);
        if (closed) return finish();
        reader.cancel(error).then(finish, finish);
      },
    });
    reader.closed.then(
      () => {
        closed = true;
      },
      (error) => {
        closed = true;
        stream.destroy(error);
      },
    );
    return stream;
  };
  Readable.toWeb = function toWeb(stream, options) {
    if (!isReadableNodeStream(stream) || !stream._readableState)
      throw invalidType(
        "streamReadable",
        "an instance of stream.Readable",
        stream,
      );
    const objectMode = stream.readableObjectMode;
    const highWaterMark = stream.readableHighWaterMark;
    const strategy =
      options?.strategy ??
      (objectMode
        ? new CountQueuingStrategy({ highWaterMark })
        : { highWaterMark, size: (chunk) => chunk.byteLength ?? chunk.length });
    let controller,
      open = true;
    const result = new ReadableStream(
      {
        start(value) {
          controller = value;
        },
        pull() {
          stream.resume();
        },
        cancel(reason) {
          open = false;
          destroyer(stream, reason);
        },
      },
      strategy,
    );
    stream.pause();
    eos(stream, { writable: false }, (error) => {
      stream.on("error", nop); // The web stream has already reported it.
      if (!open) return;
      open = false;
      if (error) controller.error(error);
      else controller.close();
    });
    stream.on("data", (chunk) => {
      if (!open) return;
      controller.enqueue(
        Buffer.isBuffer(chunk) && !objectMode ? new Uint8Array(chunk) : chunk,
      );
      if (controller.desiredSize <= 0) stream.pause();
    });
    return result;
  };

  function WritableState(options, stream) {
    Object.assign(
      this,
      commonState(
        options,
        stream,
        "writableObjectMode",
        "writableHighWaterMark",
      ),
      {
        decodeStrings: options?.decodeStrings !== false,
        buffered: [],
        needDrain: false,
        ending: false,
        finished: false,
        finalCalled: false,
        prefinished: false,
        writing: false,
        corked: 0,
        processing: false,
        pendingcb: 0,
        writecb: null,
        writelen: 0,
        onfinish: [],
        repeated: null,
        afterPending: false,
        onwrite: (error) => onwrite(stream, error),
      },
    );
  }
  function Writable(options) {
    if (!(this instanceof Writable)) return new Writable(options);
    this._writableState = new WritableState(options, this);
    Stream.call(this, options);
    adopt(this, options, writableMethods);
    constructWritable(this);
  }
  const writableMethods = ["write", "writev", "destroy", "final", "construct"];
  function constructWritable(stream) {
    construct(stream, () => {
      const state = stream._writableState;
      if (!state.writing) clearBuffer(stream);
      finishMaybe(stream);
    });
  }
  inherit(Writable, Stream);
  Writable.WritableState = WritableState;
  // A Duplex counts as a Writable although it inherits from Readable.
  Object.defineProperty(Writable, Symbol.hasInstance, {
    value(object) {
      if (Function.prototype[Symbol.hasInstance].call(this, object))
        return true;
      return (
        this === Writable && object?._writableState instanceof WritableState
      );
    },
  });
  Writable.prototype.pipe = function pipe() {
    errorOrDestroy(
      this,
      failure(Error, "ERR_STREAM_CANNOT_PIPE", "Cannot pipe, not readable"),
    );
  };
  function write(stream, chunk, encoding, callback) {
    const state = stream._writableState;
    if (typeof encoding === "function") {
      callback = encoding;
      encoding = null;
    }
    if (typeof callback !== "function") callback = nop;
    if (chunk === null) throw nullValues();
    if (!state.objectMode) {
      if (!encoding) encoding = state.defaultEncoding;
      else if (encoding !== "buffer") encodingName(encoding);
      if (typeof chunk === "string") {
        if (encoding === "buffer") encodingName(encoding);
        if (state.decodeStrings) {
          chunk = Buffer.from(chunk, encoding);
          encoding = "buffer";
        }
      } else if (ArrayBuffer.isView(chunk)) {
        chunk = toBuffer(chunk);
        encoding = "buffer";
      } else throw invalidChunk(chunk);
    }
    let error;
    if (state.ending)
      error = failure(Error, "ERR_STREAM_WRITE_AFTER_END", "write after end");
    else if (state.destroyed) error = destroyedError("write");
    if (error) {
      nextTick(callback, error);
      errorOrDestroy(stream, error, true);
      return error;
    }
    state.pendingcb++;
    const length = size(state, chunk);
    state.length += length;
    if (state.writing || state.corked || state.errored || !state.constructed)
      state.buffered.push({ chunk, encoding, callback });
    else {
      startWrite(state, length, callback);
      stream._write(chunk, encoding, state.onwrite);
      state.sync = false;
    }
    // A write that already completed leaves nothing to wait for.
    const more = state.length < state.highWaterMark || state.length === 0;
    if (!more) state.needDrain = true;
    return more && !state.errored && !state.destroyed;
  }
  function startWrite(state, length, callback) {
    state.writelen = length;
    state.writecb = callback;
    state.writing = true;
    state.sync = true;
  }
  Writable.prototype.write = function (chunk, encoding, callback) {
    return write(this, chunk, encoding, callback) === true;
  };
  Writable.prototype.cork = function cork() {
    this._writableState.corked++;
  };
  Writable.prototype.uncork = function uncork() {
    const state = this._writableState;
    if (!state.corked) return;
    state.corked--;
    if (!state.writing) clearBuffer(this);
  };
  Writable.prototype.setDefaultEncoding = function (encoding) {
    if (typeof encoding === "string") encoding = encoding.toLowerCase();
    encodingName(encoding);
    this._writableState.defaultEncoding = encoding;
    return this;
  };
  Writable.prototype._write = function (chunk, encoding, callback) {
    if (!this._writev) throw missingMethod("_write()");
    this._writev([{ chunk, encoding }], callback);
  };
  Writable.prototype._writev = null;

  function onwrite(stream, error) {
    const state = stream._writableState;
    const { sync, writecb: callback } = state;
    if (typeof callback !== "function")
      return errorOrDestroy(stream, calledTwice());
    state.writing = false;
    state.writecb = null;
    state.length -= state.writelen;
    state.writelen = 0;
    if (error) {
      recordError(stream, error);
      const fail = () => {
        state.pendingcb--;
        callback(error);
        errorBuffer(state);
        errorOrDestroy(stream, error);
      };
      if (sync) nextTick(fail);
      else fail();
      return;
    }
    if (state.buffered.length) clearBuffer(stream);
    if (!sync) return afterWrite(stream, callback, 1);
    // Repeated synchronous writes with one callback share a deferred step.
    // Without a callback a byte stream defers nothing except a drain event.
    const deferred =
      state.objectMode || (state.needDrain && state.length === 0);
    if (callback !== nop && state.repeated?.callback === callback)
      state.repeated.count++;
    else if (callback !== nop || (deferred && !state.afterPending)) {
      const step = { callback, count: 1 };
      state.afterPending = true;
      if (callback !== nop) state.repeated = step;
      nextTick(() => {
        if (callback !== nop) state.repeated = null;
        afterWrite(stream, callback, step.count);
      });
    } else {
      state.pendingcb--;
      if (state.ending) finishMaybe(stream, true);
    }
  }
  function afterWrite(stream, callback, count) {
    const state = stream._writableState;
    state.afterPending = false;
    if (
      !state.ending &&
      !state.destroyed &&
      state.length === 0 &&
      state.needDrain
    ) {
      state.needDrain = false;
      stream.emit("drain");
    }
    while (count-- > 0) {
      state.pendingcb--;
      callback(null);
    }
    if (state.destroyed) errorBuffer(state);
    if (state.ending) finishMaybe(stream, true);
  }
  // Every accepted write and end callback hears about a failure.
  function errorBuffer(state) {
    if (state.writing) return;
    for (const { chunk, callback } of state.buffered.splice(0)) {
      state.length -= size(state, chunk);
      state.pendingcb--;
      callback(state.errored ?? destroyedError("write"));
    }
    for (const callback of state.onfinish.splice(0))
      callback(state.errored ?? destroyedError("end"));
  }
  function clearBuffer(stream) {
    const state = stream._writableState;
    if (
      state.corked ||
      state.processing ||
      state.destroyed ||
      !state.constructed ||
      !state.buffered.length
    )
      return;
    state.processing = true;
    if (state.buffered.length > 1 && stream._writev) {
      const chunks = state.buffered.splice(0);
      state.pendingcb -= chunks.length - 1;
      chunks.allBuffers = chunks.every((c) => c.encoding === "buffer");
      const silent = chunks.every((c) => c.callback === nop);
      startWrite(
        state,
        state.length,
        silent
          ? nop
          : (error) => {
              for (const { callback } of chunks) callback(error);
            },
      );
      stream._writev(chunks, state.onwrite);
      state.sync = false;
    } else
      while (state.buffered.length && !state.writing) {
        const { chunk, encoding, callback } = state.buffered.shift();
        startWrite(state, size(state, chunk), callback);
        stream._write(chunk, encoding, state.onwrite);
        state.sync = false;
      }
    state.processing = false;
  }

  Writable.prototype.end = function end(chunk, encoding, callback) {
    const state = this._writableState;
    if (typeof chunk === "function") {
      callback = chunk;
      chunk = encoding = null;
    } else if (typeof encoding === "function") {
      callback = encoding;
      encoding = null;
    }
    let error;
    if (chunk != null) {
      const result = write(this, chunk, encoding);
      if (result instanceof Error) error = result;
    }
    if (state.corked) {
      state.corked = 1;
      this.uncork();
    }
    if (!error) {
      if (!state.errored && !state.ending) {
        state.ending = true;
        finishMaybe(this, true);
        state.ended = true;
      } else if (state.finished)
        error = failure(
          Error,
          "ERR_STREAM_ALREADY_FINISHED",
          "Cannot call end after a stream was finished",
        );
      else if (state.destroyed) error = destroyedError("end");
    }
    if (typeof callback === "function") {
      if (error) nextTick(callback, error);
      else if (state.errored) nextTick(callback, state.errored);
      else if (state.finished) nextTick(callback, null);
      else state.onfinish.push(callback);
    }
    return this;
  };
  function needFinish(state) {
    return (
      state.ending &&
      !state.destroyed &&
      state.constructed &&
      state.length === 0 &&
      !state.errored &&
      !state.buffered.length &&
      !state.processing &&
      !state.finished &&
      !state.writing &&
      !state.errorEmitted &&
      !state.closeEmitted
    );
  }
  function callFinal(stream) {
    const state = stream._writableState;
    let called = false;
    function done(error) {
      if (called) return errorOrDestroy(stream, error ?? calledTwice());
      called = true;
      state.pendingcb--;
      if (error) {
        for (const callback of state.onfinish.splice(0)) callback(error);
        errorOrDestroy(stream, error, state.sync);
      } else if (needFinish(state)) {
        state.prefinished = true;
        stream.emit("prefinish");
        state.pendingcb++;
        nextTick(finish, stream);
      }
    }
    state.sync = true;
    state.pendingcb++;
    try {
      stream._final(done);
    } catch (error) {
      done(error);
    }
    state.sync = false;
  }
  function finishMaybe(stream, later) {
    const state = stream._writableState;
    if (!needFinish(state)) return;
    if (!state.prefinished && !state.finalCalled) {
      if (typeof stream._final === "function" && !state.destroyed) {
        state.finalCalled = true;
        callFinal(stream);
      } else {
        state.prefinished = true;
        stream.emit("prefinish");
      }
    }
    if (state.pendingcb !== 0) return;
    if (later) {
      state.pendingcb++;
      nextTick(() => {
        if (needFinish(state)) finish(stream);
        else state.pendingcb--;
      });
    } else if (needFinish(state)) {
      state.pendingcb++;
      finish(stream);
    }
  }
  function finish(stream) {
    const state = stream._writableState;
    state.pendingcb--;
    state.finished = true;
    for (const callback of state.onfinish.splice(0)) callback(null);
    stream.emit("finish");
    if (!state.autoDestroy) return;
    const other = stream._readableState;
    if (
      !other ||
      (other.autoDestroy && (other.endEmitted || other.readable === false))
    )
      stream.destroy();
  }
  Writable.prototype.destroy = function (error, callback) {
    const state = this._writableState;
    if (!state.destroyed && (state.buffered.length || state.onfinish.length))
      nextTick(errorBuffer, state);
    destroy.call(this, error, callback);
    return this;
  };
  Writable.prototype._destroy = Readable.prototype._destroy;
  Writable.prototype[kRejection] = Readable.prototype[kRejection];
  if (Symbol.asyncDispose)
    Writable.prototype[Symbol.asyncDispose] = asyncDispose;

  const writableGetters = {
    writable: [
      function () {
        const state = this._writableState;
        return Boolean(
          state &&
          state.writable !== false &&
          !state.destroyed &&
          !state.errored &&
          !state.ending &&
          !state.ended,
        );
      },
      function (value) {
        if (this._writableState) this._writableState.writable = Boolean(value);
      },
    ],
    writableFinished() {
      return this._writableState?.finished ?? false;
    },
    writableObjectMode() {
      return this._writableState?.objectMode ?? false;
    },
    writableBuffer() {
      return this._writableState?.buffered;
    },
    writableEnded() {
      return this._writableState?.ending ?? false;
    },
    writableNeedDrain() {
      const state = this._writableState;
      return Boolean(
        state && !state.destroyed && !state.ending && state.needDrain,
      );
    },
    writableHighWaterMark() {
      return this._writableState?.highWaterMark;
    },
    writableCorked() {
      return this._writableState?.corked ?? 0;
    },
    writableLength() {
      return this._writableState?.length;
    },
  };
  getters(Writable, {
    ...writableGetters,
    writableAborted() {
      const state = this._writableState;
      return Boolean(
        state.writable !== false &&
        (state.destroyed || state.errored) &&
        !state.finished,
      );
    },
    errored() {
      return this._writableState?.errored ?? null;
    },
    closed() {
      return this._writableState?.closed ?? false;
    },
    destroyed: [
      function () {
        return this._writableState?.destroyed ?? false;
      },
      function (value) {
        if (this._writableState) this._writableState.destroyed = value;
      },
    ],
  });

  function Duplex(options) {
    if (!(this instanceof Duplex)) return new Duplex(options);
    this._readableState = new ReadableState(options, this);
    this._writableState = new WritableState(options, this);
    Stream.call(this, options);
    this.allowHalfOpen = options?.allowHalfOpen !== false;
    if (options?.readable === false)
      Object.assign(this._readableState, {
        readable: false,
        ended: true,
        endEmitted: true,
      });
    if (options?.writable === false)
      Object.assign(this._writableState, {
        writable: false,
        ending: true,
        ended: true,
        finished: true,
      });
    adopt(this, options, ["read", ...writableMethods]);
    constructReadable(this);
    constructWritable(this);
  }
  inherit(Duplex, Readable);
  for (const name of [
    "write",
    "cork",
    "uncork",
    "setDefaultEncoding",
    "_write",
    "_writev",
    "end",
    "destroy",
  ])
    Duplex.prototype[name] = Writable.prototype[name];
  getters(Duplex, {
    ...writableGetters,
    destroyed: [
      function () {
        return Boolean(
          this._readableState?.destroyed && this._writableState?.destroyed,
        );
      },
      function (value) {
        setBoth(this, "destroyed", value);
      },
    ],
  });

  const kCallback = Symbol("kCallback");
  function Transform(options) {
    if (!(this instanceof Transform)) return new Transform(options);
    // A zero read limit would otherwise stall the first write.
    if (options?.readableHighWaterMark === 0 && options.highWaterMark == null)
      options = {
        ...options,
        writableHighWaterMark: options.writableHighWaterMark || 0,
      };
    Duplex.call(this, options);
    this._readableState.sync = false;
    this[kCallback] = null;
    adopt(this, options && { ...options, signal: undefined }, [
      "transform",
      "flush",
    ]);
    // A subclass can replace _final. The readable side still has to end.
    this.on("prefinish", () => {
      if (this._final !== final) final.call(this);
    });
  }
  inherit(Transform, Duplex);
  function final(callback) {
    const done = (error, data) => {
      if (error) {
        if (callback) callback(error);
        else this.destroy(error);
        return;
      }
      if (data != null) this.push(data);
      this.push(null);
      callback?.();
    };
    if (typeof this._flush === "function" && !this.destroyed) this._flush(done);
    else done();
  }
  Transform.prototype._final = final;
  Transform.prototype._transform = function () {
    throw missingMethod("_transform()");
  };
  Transform.prototype._write = function (chunk, encoding, callback) {
    const readable = this._readableState;
    const before = readable.length;
    this._transform(chunk, encoding, (error, value) => {
      if (error) return callback(error);
      if (value != null) this.push(value);
      if (
        this._writableState.ended ||
        before === readable.length ||
        readable.length < readable.highWaterMark
      )
        callback();
      else this[kCallback] = callback; // Wait until someone reads.
    });
  };
  Transform.prototype._read = function () {
    const callback = this[kCallback];
    if (!callback) return;
    this[kCallback] = null;
    callback();
  };
  function PassThrough(options) {
    if (!(this instanceof PassThrough)) return new PassThrough(options);
    Transform.call(this, options);
  }
  inherit(PassThrough, Transform);
  PassThrough.prototype._transform = function (chunk, encoding, callback) {
    callback(null, chunk);
  };

  // Two in-memory streams, each of which reads what the other one writes.
  function duplexPair(options) {
    class Side extends Duplex {
      other = null;
      callback = null;
      _read() {
        const { callback } = this;
        this.callback = null;
        callback?.();
      }
      _write(chunk, encoding, callback) {
        if (!chunk.length && !this._writableState.objectMode)
          return nextTick(callback);
        this.other.push(chunk);
        this.other.callback = callback;
      }
      _final(callback) {
        this.other.on("end", callback);
        this.other.push(null);
      }
    }
    const a = new Side(options),
      b = new Side(options);
    a.other = b;
    b.other = a;
    return [a, b];
  }

  // Completion of one stream.
  function closeFollows(stream) {
    const [state] = states(stream);
    return Boolean(
      state?.autoDestroy && state.emitClose && state.closed === false,
    );
  }
  // A reader's closed promise would lock the stream, and releasing the
  // lock would reject it early. Observe only the selected instances of the
  // pinned web-streams-polyfill instead. Restore the original data property
  // after the last listener leaves. Never read or drain the stream here.
  const webObservers = new WeakMap();
  function observeWeb(stream, notify) {
    let observers = webObservers.get(stream);
    if (!observers) {
      const field = Object.getOwnPropertyDescriptor(stream, "_state");
      if (!field?.configurable || !field.writable)
        throw unsupported("stream.finished() with an unobservable web stream");
      const listeners = new Set();
      const read = () => field.value;
      function restore() {
        webObservers.delete(stream);
        const current = Object.getOwnPropertyDescriptor(stream, "_state");
        if (current?.configurable && current.get === read)
          Object.defineProperty(stream, "_state", field);
      }
      Object.defineProperty(stream, "_state", {
        configurable: true,
        enumerable: field.enumerable,
        get: read,
        set(state) {
          field.value = state;
          if (state !== "closed" && state !== "errored") return;
          restore();
          // On readable errors the polyfill sets _storedError immediately
          // after changing _state. Let it finish before notifying callers.
          for (const listener of listeners) listener();
          listeners.clear();
        },
      });
      observers = { listeners, restore };
      webObservers.set(stream, observers);
    }
    const { listeners, restore } = observers;
    listeners.add(notify);
    return () => {
      if (listeners.delete(notify) && !listeners.size) restore();
    };
  }
  function webFinished(stream, signal, callback) {
    let called = false;
    let stopSignal, stopWatching;
    function cleanup() {
      called = true;
      stopSignal?.();
      stopWatching?.();
    }
    function done(error) {
      if (called) return;
      cleanup();
      callback.call(stream, error);
    }
    const abort = () => done(aborted(signal));
    const notify = () => done(stream._storedError);
    if (signal?.aborted) nextTick(abort);
    else {
      if (stream._state === "closed" || stream._state === "errored")
        nextTick(notify);
      else {
        // Register each reaction in the caller's async context. A different
        // request can be the one that eventually closes this stream.
        let resolve;
        const closed = new Promise((done) => { resolve = done; });
        stopWatching = observeWeb(stream, resolve);
        closed.then(() => nextTick(notify));
      }
      if (signal) stopSignal = onAbort(signal, abort);
    }
    return cleanup;
  }
  function eos(stream, options, callback) {
    if (options == null) options = {};
    else checkObject(options, "options");
    checkFunction(callback, "callback");
    checkSignal(options.signal, "options.signal");
    if (webReadable(stream) || webWritable(stream))
      return webFinished(stream, options.signal, callback);
    if (!isNodeStream(stream))
      throw invalidType(
        "stream",
        "an instance of ReadableStream, WritableStream, or Stream",
        stream,
      );
    const readable = options.readable ?? isReadableNodeStream(stream);
    const writable = options.writable ?? isWritableNodeStream(stream);
    const r = stream._readableState,
      w = stream._writableState;
    let waitForClose =
      closeFollows(stream) &&
      isReadableNodeStream(stream) === readable &&
      isWritableNodeStream(stream) === writable;
    let readDone = isReadableFinished(stream, false);
    let writeDone = isWritableFinished(stream, false);
    let called = false;
    let stopSignal;
    function done(error) {
      if (called) return;
      called = true;
      stopSignal?.();
      if (error === undefined) callback.call(stream);
      else callback.call(stream, error);
    }
    function onfinish() {
      writeDone = true;
      if (stream.destroyed) waitForClose = false;
      if (waitForClose && (!stream.writable || readable)) return;
      if (!readable || readDone) done();
    }
    function onend() {
      readDone = true;
      if (stream.destroyed) waitForClose = false;
      if (waitForClose && (!stream.readable || writable)) return;
      if (!writable || writeDone) done();
    }
    function onclosed() {
      done((w?.errored ?? r?.errored) || undefined);
    }
    function onclose() {
      const error = w?.errored ?? r?.errored;
      if (error) return done(error);
      if (
        (readable && !readDone && r && !isReadableFinished(stream, false)) ||
        (writable && !writeDone && !isWritableFinished(stream, false))
      )
        return done(prematureClose());
      done();
    }
    function onlegacyend() {
      writeDone = true;
      onend();
    }
    const listeners = [
      ["end", onend],
      ["finish", onfinish],
      ["close", onclose],
    ];
    if (options.error !== false) listeners.push(["error", done]);
    if (writable && !w)
      listeners.push(["end", onlegacyend], ["close", onlegacyend]);
    for (const [type, listener] of listeners) stream.on(type, listener);
    function cleanup() {
      called = true;
      stopSignal?.();
      for (const [type, listener] of listeners)
        stream.removeListener(type, listener);
    }
    if (stream.closed) nextTick(onclose);
    else if (w?.errorEmitted || r?.errorEmitted) {
      if (!waitForClose) nextTick(onclosed);
    } else if (
      (!readable &&
        (!waitForClose || isReadable(stream)) &&
        (writeDone || isWritable(stream) === false)) ||
      (!writable &&
        (!waitForClose || isWritable(stream)) &&
        (readDone || isReadable(stream) === false))
    )
      nextTick(onclosed);
    const { signal } = options;
    if (signal) {
      const abort = () => {
        if (called) return;
        cleanup();
        callback.call(stream, aborted(signal));
      };
      if (signal.aborted) nextTick(abort);
      else stopSignal = onAbort(signal, abort);
    }
    return cleanup;
  }
  function finished(stream, options, callback) {
    return arguments.length === 2
      ? eos(stream, null, options)
      : eos(stream, options, callback);
  }
  function finishedPromise(stream, options) {
    return new Promise((resolve, reject) => {
      if (options != null) checkObject(options, "options");
      if (
        options?.cleanup !== undefined &&
        typeof options.cleanup !== "boolean"
      )
        throw invalidType("cleanup", "of type boolean", options.cleanup);
      const cleanup = eos(stream, options, (error) => {
        if (options?.cleanup) cleanup();
        if (error) reject(error);
        else resolve();
      });
    });
  }

  function addAbortSignal(signal, stream) {
    if (signal === undefined)
      throw invalidType("signal", "an instance of AbortSignal", signal);
    checkSignal(signal, "signal");
    if (!isNodeStream(stream))
      throw invalidType(
        "stream",
        "an instance of ReadableStream, WritableStream, or Stream",
        stream,
      );
    const abort = () => stream.destroy(aborted(signal));
    if (signal.aborted) abort();
    else {
      const stop = onAbort(signal, abort);
      eos(stream, null, stop);
    }
    return stream;
  }

  // Connect streams, iterables and generator functions into one operation.
  function pipeParts(source, dest, finish, onlyError, end) {
    let ended = false;
    dest.on("close", () => {
      if (!ended) onlyError(prematureClose());
    });
    source.pipe(dest, { end: false });
    if (end) {
      const last = () => {
        ended = true;
        dest.end();
      };
      if (isReadableFinished(source)) nextTick(last);
      else source.once("end", last);
    } else finish();
    eos(source, { readable: true, writable: false }, (error) => {
      const state = source._readableState;
      if (
        error?.code === "ERR_STREAM_PREMATURE_CLOSE" &&
        state?.ended &&
        !state.errored &&
        !state.errorEmitted
      )
        // Buffered data can still arrive after an early close.
        source.once("end", finish).once("error", finish);
      else finish(error);
    });
    return eos(dest, { readable: false, writable: true }, finish);
  }
  async function pump(iterable, dest, finish, end) {
    let error;
    let wake = null;
    const resume = (failed) => {
      if (failed) error = failed;
      const run = wake;
      wake = null;
      run?.();
    };
    const wait = () =>
      new Promise((resolve, reject) => {
        if (error) reject(error);
        else
          wake = () => {
            if (error) reject(error);
            else resolve();
          };
      });
    dest.on("drain", resume);
    const cleanup = eos(dest, { readable: false }, resume);
    try {
      if (dest.writableNeedDrain) await wait();
      for await (const chunk of iterable) if (!dest.write(chunk)) await wait();
      if (end) {
        dest.end();
        await wait();
      }
      finish();
    } catch (failed) {
      finish(error !== failed ? bothErrors(error, failed) : failed);
    } finally {
      cleanup();
      dest.off("drain", resume);
    }
  }
  function pipeline(...streams) {
    const callback = streams.pop();
    if (typeof callback !== "function")
      throw invalidType(
        "streams[stream.length - 1]",
        "of type function",
        callback,
      );
    return runPipeline(streams, callback);
  }
  function runPipeline(streams, callback, options) {
    if (streams.length === 1 && Array.isArray(streams[0])) streams = streams[0];
    if (streams.length < 2)
      throw failure(
        TypeError,
        "ERR_MISSING_ARGS",
        'The "streams" argument must be specified',
      );
    const controller = new AbortController();
    const { signal } = controller;
    const outer = options?.signal;
    checkSignal(outer, "options.signal");
    const destroys = [];
    const lastCleanup = [];
    let error,
      value,
      pending = 0,
      settled = false;
    const finish = (failed) => settle(failed, --pending === 0);
    const onlyError = (failed) => settle(failed, false);
    const abort = () => settle(aborted(outer), false);
    let stopOuter = nop;
    // An early abort must win over data that is about to flow.
    if (outer?.aborted) microtask(abort);
    else if (outer) stopOuter = onAbort(outer, abort);
    function settle(failed, last) {
      // An abort or an early close is often just a result of the real error.
      if (
        failed &&
        (!error ||
          error.code === "ERR_STREAM_PREMATURE_CLOSE" ||
          error.name === "AbortError")
      )
        error = failed;
      if (!error && !last) return;
      for (const stop of destroys.splice(0)) stop(error);
      stopOuter();
      controller.abort();
      if (!last || settled) return;
      settled = true;
      if (!error) for (const cleanup of lastCleanup) cleanup();
      nextTick(callback, error, value);
    }
    function own(stream, reading, writing) {
      let done = false;
      stream.on("close", () => {
        done = true;
      });
      const cleanup = eos(
        stream,
        { readable: reading, writable: writing },
        (failed) => {
          done = !failed;
        },
      );
      destroys.push((failed) => {
        if (done) return;
        done = true;
        destroyer(stream, failed || destroyedError("pipe"));
      });
      return cleanup;
    }
    let current;
    for (let i = 0; i < streams.length; i++) {
      const stream = streams[i];
      const reading = i < streams.length - 1;
      const end = reading || options?.end !== false;
      const node = isNodeStream(stream);
      if (node) {
        const next = streams[i + 1];
        if (next?.closed || next?.destroyed)
          throw failure(
            Error,
            "ERR_STREAM_UNABLE_TO_PIPE",
            "Cannot pipe to a closed or destroyed stream",
          );
        if (end) {
          const cleanup = own(stream, reading, i > 0);
          if (!reading && isReadable(stream)) lastCleanup.push(cleanup);
        }
        // Later errors, such as from a second destroy, belong to the pipeline.
        const onerror = (failed) => {
          if (
            failed &&
            failed.name !== "AbortError" &&
            failed.code !== "ERR_STREAM_PREMATURE_CLOSE"
          )
            onlyError(failed);
        };
        stream.on("error", onerror);
        if (!reading && isReadable(stream))
          lastCleanup.push(() => stream.removeListener("error", onerror));
      }
      if (typeof stream === "function") {
        const result = i ? stream(current, { signal }) : stream({ signal });
        if (reading) {
          if (!isIterable(result, i ? "async" : undefined))
            throw badReturn(
              i ? "AsyncIterable" : "Iterable, AsyncIterable or Stream",
              i ? `transform[${i - 1}]` : "source",
              result,
            );
          current = result;
          continue;
        }
        // The last function's result is the value of the pipeline.
        const output = new PassThrough({ objectMode: true });
        if (typeof result?.then === "function") {
          pending++;
          result.then(
            (last) => {
              value = last;
              if (last != null) output.write(last);
              if (end) output.end();
              nextTick(finish);
            },
            (failed) => {
              output.destroy(failed);
              nextTick(finish, failed);
            },
          );
        } else if (isIterable(result, "async")) {
          pending++;
          pump(result, output, finish, end);
        } else
          throw badReturn("AsyncIterable or Promise", "destination", result);
        current = output;
        lastCleanup.push(own(output, false, true));
      } else if (node) {
        if (i && isReadableNodeStream(current)) {
          pending += 2;
          const cleanup = pipeParts(current, stream, finish, onlyError, end);
          if (!reading && isReadable(stream)) lastCleanup.push(cleanup);
        } else if (i) {
          pending++;
          pump(current, stream, finish, end);
        }
        current = stream;
      } else if (!i && isIterable(stream)) current = stream;
      else if (
        typeof stream?.getReader === "function" ||
        typeof stream?.getWriter === "function" ||
        stream?.readable
      )
        throw unsupported("stream.pipeline() with a web stream");
      else
        throw invalidType(
          `streams[${i}]`,
          "an instance of Stream, Iterable, or AsyncIterable or of type function",
          stream,
        );
    }
    return current;
  }
  function pipelinePromise(...streams) {
    return new Promise((resolve, reject) => {
      let options;
      const last = streams[streams.length - 1];
      if (
        last &&
        typeof last === "object" &&
        !isNodeStream(last) &&
        !isIterable(last) &&
        typeof last.getWriter !== "function"
      )
        options = streams.pop();
      runPipeline(
        streams,
        (error, value) => {
          if (error) reject(error);
          else resolve(value);
        },
        options,
      );
    });
  }

  // Name the missing parts instead of failing on an undefined property.
  function missing(target, prefix, names) {
    for (const name of names)
      Object.defineProperty(target, name, {
        value() {
          throw unsupported(prefix + name + "()");
        },
        configurable: true,
        writable: true,
      });
  }
  missing(Readable.prototype, "Readable.prototype.", [
    "compose",
    "drop",
    "every",
    "filter",
    "find",
    "flatMap",
    "forEach",
    "map",
    "reduce",
    "some",
    "take",
  ]);
  missing(Writable, "Writable.", ["fromWeb", "toWeb"]);
  missing(Duplex, "Duplex.", ["from", "fromWeb", "toWeb"]);
  missing(Stream, "stream.", ["compose"]);

  Object.defineProperty(pipeline, promisify, {
    enumerable: true,
    value: pipelinePromise,
  });
  Object.defineProperty(finished, promisify, {
    enumerable: true,
    value: finishedPromise,
  });
  return Object.assign(Stream, {
    Stream,
    Readable,
    Writable,
    Duplex,
    Transform,
    PassThrough,
    duplexPair,
    pipeline,
    finished,
    addAbortSignal,
    destroy: destroyer,
    isDestroyed,
    isDisturbed,
    isErrored,
    isReadable,
    isWritable,
    getDefaultHighWaterMark: defaultLimit,
    setDefaultHighWaterMark(objectMode, value) {
      checkLimit(value, "value");
      if (objectMode) objectLimit = value;
      else byteLimit = value;
    },
    promises: { finished: finishedPromise, pipeline: pipelinePromise },
  });
}
