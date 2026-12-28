// node:http over the in-memory sockets, ported from Node.js lib/_http_*.js.
// Proxies, trace events and performance entries are left out. Sockets always
// deliver their bytes as data events, so parsers never consume a handle.
function createNodeHTTP(tools) {
  const { net, stream, events, Buffer, internals, METHODS, STATUS_CODES, maxHeaderSize, HTTPParser, ConnectionsList,
    dc, nextTick, capture, timer, clear, now, AbortController, urlToHttpOptions, isStale, resetContext } = tools;
  const { Readable, finished, addAbortSignal, getDefaultHighWaterMark } = stream;
  const Stream = stream;
  const { EventEmitter, kRejection } = events;
  const { assignFunctionName, validateString, validateNumber, validateInteger, validateBoolean, validateFunction,
    validateObject, validateOneOf, codes } = internals;
  const { ERR_HTTP_BODY_NOT_ALLOWED, ERR_HTTP_CONTENT_LENGTH_MISMATCH, ERR_HTTP_HEADERS_SENT,
    ERR_HTTP_INVALID_HEADER_VALUE, ERR_HTTP_INVALID_STATUS_CODE, ERR_HTTP_REQUEST_TIMEOUT,
    ERR_HTTP_SOCKET_ASSIGNED, ERR_HTTP_SOCKET_ENCODING, ERR_HTTP_TRAILER_INVALID, ERR_INVALID_ARG_TYPE,
    ERR_INVALID_ARG_VALUE, ERR_INVALID_CHAR, ERR_INVALID_HTTP_TOKEN, ERR_INVALID_PROTOCOL,
    ERR_METHOD_NOT_IMPLEMENTED, ERR_OUT_OF_RANGE, ERR_STREAM_ALREADY_FINISHED, ERR_STREAM_CANNOT_PIPE,
    ERR_STREAM_DESTROYED, ERR_STREAM_NULL_VALUES, ERR_STREAM_WRITE_AFTER_END, ERR_UNESCAPED_CHARACTERS,
    ERR_UNKNOWN_ENCODING } = codes;
  // The defaults of both protocols, replaceable through the public modules.
  const agents = { http: null };
  const kOutHeaders = Symbol('kOutHeaders');
  const kNeedDrain = Symbol('kNeedDrain');
  const utcDate = () => new Date(now()).toUTCString();

  function assert(value) {
    if (!value) throw Object.assign(Error('Unexpected HTTP state'), { code: 'ERR_INTERNAL_ASSERTION' });
  }
  function once(fn) {
    let called = false;
    return (...args) => {
      if (called) return;
      called = true;
      return Reflect.apply(fn, undefined, args);
    };
  }
  const connReset = (message) => Object.assign(Error(message), { code: 'ECONNRESET' });
  function getTimerDuration(ms, name) {
    validateNumber(ms, name);
    if (ms < 0 || !Number.isFinite(ms)) throw new ERR_OUT_OF_RANGE(name, 'a non-negative finite number', ms);
    return Math.min(ms, 2147483647);
  }
  const isURL = (value) => Boolean(value?.href && value.protocol && value.auth === undefined && value.path === undefined);
  const linkValue = /^(?:<[^>\r\n]*>)(?:\s*;\s*[^;"\s]+(?:=(")?[^;"\s]*\1)?)*$/;
  function validateLinkHeaderValue(hints) {
    const list = [hints].flat();
    if (!list.every((link) => typeof link === 'string' && linkValue.test(link)))
      throw new ERR_INVALID_ARG_VALUE('hints', hints, 'must be an array or string of format "</styles.css>; rel=preload; as=style"');
    return list.join(', ');
  }

  // lib/_http_incoming.js
  const kHeaders = Symbol('kHeaders');
  const kHeadersDistinct = Symbol('kHeadersDistinct');
  const kHeadersCount = Symbol('kHeadersCount');
  const kTrailers = Symbol('kTrailers');
  const kTrailersDistinct = Symbol('kTrailersDistinct');
  const kTrailersCount = Symbol('kTrailersCount');
  const kAbortController = Symbol('kAbortController');
  const kAbortSignalSocket = Symbol('kAbortSignalSocket');
  const kAbortSignalListener = Symbol('kAbortSignalListener');
  const kAbortSignalDetached = Symbol('kAbortSignalDetached');
  const kAttachAbortSignal = Symbol('kAttachAbortSignal');
  const kDetachAbortSignal = Symbol('kDetachAbortSignal');

  function readStart(socket) {
    if (socket && !socket._paused && socket.readable)
      socket.resume();
  }

  function readStop(socket) {
    if (socket)
      socket.pause();
  }

  /* Abstract base class for ServerRequest and ClientResponse. */
  function IncomingMessage(socket) {
    let streamOptions;

    if (socket) {
      streamOptions = {
        highWaterMark: socket.readableHighWaterMark,
      };
    }

    Readable.call(this, streamOptions);

    this._readableState.readingMore = true;

    this.socket = socket;

    this.httpVersionMajor = null;
    this.httpVersionMinor = null;
    this.httpVersion = null;
    this.complete = false;
    this[kHeaders] = null;
    this[kHeadersCount] = 0;
    this.rawHeaders = [];
    this[kTrailers] = null;
    this[kTrailersCount] = 0;
    this.rawTrailers = [];
    this.joinDuplicateHeaders = false;
    this.aborted = false;

    this.upgrade = null;

    // request (server) only
    this.url = '';
    this.method = null;

    // response (client) only
    this.statusCode = null;
    this.statusMessage = null;
    this.client = socket;

    this._consuming = false;
    // Flag for when we decide that this message cannot possibly be
    // read by the user, so there's no point continuing to handle it.
    this._dumped = false;
    this[kAbortController] = null;
    this[kAbortSignalSocket] = null;
    this[kAbortSignalListener] = null;
    this[kAbortSignalDetached] = false;
  }
  Object.setPrototypeOf(IncomingMessage.prototype, Readable.prototype);
  Object.setPrototypeOf(IncomingMessage, Readable);

  Object.defineProperty(IncomingMessage.prototype, 'connection', {
    __proto__: null,
    get: function() {
      return this.socket;
    },
    set: function(val) {
      this.socket = val;
    },
  });

  Object.defineProperty(IncomingMessage.prototype, 'headers', {
    __proto__: null,
    get: function() {
      if (!this[kHeaders]) {
        this[kHeaders] = {};

        const src = this.rawHeaders;
        const dst = this[kHeaders];

        for (let n = 0; n < this[kHeadersCount]; n += 2) {
          this._addHeaderLine(src[n + 0], src[n + 1], dst);
        }
      }
      return this[kHeaders];
    },
    set: function(val) {
      this[kHeaders] = val;
    },
  });

  Object.defineProperty(IncomingMessage.prototype, 'headersDistinct', {
    __proto__: null,
    get: function() {
      if (!this[kHeadersDistinct]) {
        this[kHeadersDistinct] = { __proto__: null };

        const src = this.rawHeaders;
        const dst = this[kHeadersDistinct];

        for (let n = 0; n < this[kHeadersCount]; n += 2) {
          this._addHeaderLineDistinct(src[n + 0], src[n + 1], dst);
        }
      }
      return this[kHeadersDistinct];
    },
    set: function(val) {
      this[kHeadersDistinct] = val;
    },
  });

  Object.defineProperty(IncomingMessage.prototype, 'trailers', {
    __proto__: null,
    get: function() {
      if (!this[kTrailers]) {
        this[kTrailers] = {};

        const src = this.rawTrailers;
        const dst = this[kTrailers];

        for (let n = 0; n < this[kTrailersCount]; n += 2) {
          this._addHeaderLine(src[n + 0], src[n + 1], dst);
        }
      }
      return this[kTrailers];
    },
    set: function(val) {
      this[kTrailers] = val;
    },
  });

  Object.defineProperty(IncomingMessage.prototype, 'trailersDistinct', {
    __proto__: null,
    get: function() {
      if (!this[kTrailersDistinct]) {
        this[kTrailersDistinct] = { __proto__: null };

        const src = this.rawTrailers;
        const dst = this[kTrailersDistinct];

        for (let n = 0; n < this[kTrailersCount]; n += 2) {
          this._addHeaderLineDistinct(src[n + 0], src[n + 1], dst);
        }
      }
      return this[kTrailersDistinct];
    },
    set: function(val) {
      this[kTrailersDistinct] = val;
    },
  });

  Object.defineProperty(IncomingMessage.prototype, 'signal', {
    __proto__: null,
    configurable: true,
    get: function() {
      if (this[kAbortController] === null) {
        const ac = new AbortController();
        this[kAbortController] = ac;
        if (this.destroyed && (!this.readableEnded || !this.complete)) {
          ac.abort();
        } else {
          this[kAttachAbortSignal]();
        }
      }
      return this[kAbortController].signal;
    },
  });

  IncomingMessage.prototype[kAttachAbortSignal] = function() {
    if (this[kAbortController].signal.aborted ||
        this[kAbortSignalDetached] ||
        this[kAbortSignalListener] !== null) {
      return;
    }

    const socket = this.socket;
    if (!socket) {
      return;
    }

    if (socket.destroyed) {
      abortSignal(this);
      return;
    }

    this[kAbortSignalSocket] = socket;
    this[kAbortSignalListener] = () => {
      abortSignal(this);
    };
    socket.once('close', this[kAbortSignalListener]);
  };

  IncomingMessage.prototype[kDetachAbortSignal] = function() {
    const socket = this[kAbortSignalSocket];
    const listener = this[kAbortSignalListener];
    this[kAbortSignalDetached] = true;
    this[kAbortSignalSocket] = null;
    this[kAbortSignalListener] = null;
    if (socket !== null && listener !== null) {
      socket.removeListener('close', listener);
    }
  };

  IncomingMessage.prototype.setTimeout = function setTimeout(msecs, callback) {
    if (callback)
      this.on('timeout', callback);
    this.socket.setTimeout(msecs);
    return this;
  };

  IncomingMessage.prototype._read = function _read() {
    if (!this._consuming) {
      this._readableState.readingMore = false;
      this._consuming = true;
    }

    // We actually do almost nothing here, because the parserOnBody
    // function fills up our internal buffer directly.  However, we
    // do need to unpause the underlying socket so that it flows.
    if (this.socket.readable)
      readStart(this.socket);
  };

  // It's possible that the socket will be destroyed, and removed from
  // any messages, before ever calling this.  In that case, just skip
  // it, since something else is destroying this connection anyway.
  IncomingMessage.prototype._destroy = function _destroy(err, cb) {
    if (!this.readableEnded || !this.complete) {
      this.aborted = true;
      this.emit('aborted');
      abortSignal(this);
    }

    // If aborted and the underlying socket is not already destroyed,
    // destroy it.
    // We have to check if the socket is already destroyed because finished
    // does not call the callback when this method is invoked from `_http_client`
    // in `test/parallel/test-http-client-spurious-aborted.js`
    if (this.socket && !this.socket.destroyed && this.aborted) {
      this.socket.destroy(err);
      const cleanup = finished(this.socket, (e) => {
        if (e?.code === 'ERR_STREAM_PREMATURE_CLOSE') {
          e = null;
        }
        cleanup();
        nextTick(onError, this, e || err, cb);
      });
    } else if (err == null && !this.aborted) {
      // The message was received completely and is being destroyed cleanly:
      // complete the destroy synchronously. 'close' is still emitted on a
      // later tick by the stream machinery. The deferral below only exists
      // so that 'error' listeners attached right after destroy(err) still
      // receive the error, which cannot matter when there is no error.
      cb();
    } else {
      nextTick(onError, this, err, cb);
    }
  };

  function abortSignal(self) {
    self[kDetachAbortSignal]();
    if (self[kAbortController] !== null) {
      self[kAbortController].abort();
    }
  }

  IncomingMessage.prototype._addHeaderLines = _addHeaderLines;
  function _addHeaderLines(headers, n) {
    if (headers?.length) {
      let dest;
      if (this.complete) {
        this.rawTrailers = headers;
        this[kTrailersCount] = n;
        dest = this[kTrailers];
      } else {
        this.rawHeaders = headers;
        this[kHeadersCount] = n;
        dest = this[kHeaders];
      }

      if (dest) {
        for (let i = 0; i < n; i += 2) {
          this._addHeaderLine(headers[i], headers[i + 1], dest);
        }
      }
    }
  }

  // Only the first value of these fields counts. Others are joined.
  const singleFields = new Set(['age', 'authorization', 'content-length', 'content-type', 'etag',
                                'expires', 'from', 'host', 'if-modified-since', 'if-unmodified-since',
                                'last-modified', 'location', 'max-forwards', 'proxy-authorization',
                                'referer', 'retry-after', 'server', 'user-agent']);
  IncomingMessage.prototype._addHeaderLine = _addHeaderLine;
  function _addHeaderLine(field, value, dest) {
    field = field.toLowerCase();
    if (field === 'set-cookie') {
      if (dest[field] !== undefined) dest[field].push(value);
      else dest[field] = [value];
    } else if (dest[field] === undefined || (!singleFields.has(field) && typeof dest[field] !== 'string')) {
      dest[field] = value;
    } else if (!singleFields.has(field) || this.joinDuplicateHeaders) {
      dest[field] += (field === 'cookie' ? '; ' : ', ') + value;
    }
  }

  IncomingMessage.prototype._addHeaderLineDistinct = _addHeaderLineDistinct;
  function _addHeaderLineDistinct(field, value, dest) {
    field = field.toLowerCase();
    if (!dest[field]) {
      dest[field] = [value];
    } else {
      dest[field].push(value);
    }
  }

  IncomingMessage.prototype._dumpAndCloseReadable = function _dumpAndCloseReadable() {
    this._dumped = true;
    this._readableState.ended = true;
    this._readableState.endEmitted = true;
    this._readableState.destroyed = true;
    this._readableState.closed = true;
    this._readableState.closeEmitted = true;
  };

  // Call this instead of resume() if we want to just
  // dump all the data to /dev/null
  IncomingMessage.prototype._dump = function _dump() {
    if (!this._dumped) {
      this._dumped = true;
      // If there is buffered data, it may trigger 'data' events.
      // Remove 'data' event listeners explicitly.
      this.removeAllListeners('data');
      if (this.complete && !this.destroyed && this.readableLength === 0) {
        // The message was fully received and never read: there is nothing to
        // pull off the wire. Go straight to the 'end' emission instead of
        // paying for the resume() and flow() scheduling machinery.
        this.read(0);
      } else {
        this.resume();
      }
    }
  };

  function onError(self, error, cb) {
    // This is to keep backward compatible behavior.
    // An error is emitted only if there are listeners attached to the event.
    if (self.listenerCount('error') === 0) {
      cb();
    } else {
      cb(error);
    }
  }

  // lib/_http_common.js
  const kIncomingMessage = Symbol('IncomingMessage');
  const kSkipPendingData = Symbol('SkipPendingData');
  const { kOnMessageBegin, kOnHeaders, kOnHeadersComplete, kOnBody, kOnMessageComplete, kOnExecute, kOnTimeout } = HTTPParser;

  const MAX_HEADER_PAIRS = 2000;

  // Only called in the slow case where slow means
  // that the request headers were either fragmented
  // across multiple TCP packets or too large to be
  // processed in a single run. This method is also
  // called to process trailing HTTP headers.
  function parserOnHeaders(headers, url) {
    // Once we exceeded headers limit - stop collecting them
    const capacity = this.maxHeaderPairs - this._headers.length;
    if (this.maxHeaderPairs <= 0 || capacity >= headers.length) {
      this._headers.push(...headers);
    } else if (capacity > 0) {
      this._headers.push(...headers.slice(0, capacity));
    }
    this._url += url;
  }

  const HTTP_VERSION_1_1 = '1.1';

  // `headers` and `url` are set only if .onHeaders() has not been called for
  // this request.
  // `url` is not set for response parsers but that's not applicable here since
  // all our parsers are request parsers.
  function parserOnHeadersComplete(versionMajor, versionMinor, headers, method,
                                   url, statusCode, statusMessage, upgrade,
                                   shouldKeepAlive) {
    const parser = this;
    const { socket } = parser;

    if (headers === undefined) {
      headers = parser._headers;
      parser._headers = [];
    }

    if (url === undefined) {
      url = parser._url;
      parser._url = '';
    }

    // Parser is also used by http client
    const ParserIncomingMessage = (socket?.server?.[kIncomingMessage]) ||
                                   IncomingMessage;

    const incoming = parser.incoming = new ParserIncomingMessage(socket);
    incoming.httpVersionMajor = versionMajor;
    incoming.httpVersionMinor = versionMinor;
    incoming.httpVersion = versionMajor === 1 && versionMinor === 1 ?
      HTTP_VERSION_1_1 :
      `${versionMajor}.${versionMinor}`;
    incoming.joinDuplicateHeaders = socket?.server?.joinDuplicateHeaders ||
                                    parser.joinDuplicateHeaders;
    incoming.url = url;
    incoming.upgrade = upgrade;

    let n = headers.length;

    // If parser.maxHeaderPairs <= 0 assume that there's no limit.
    if (parser.maxHeaderPairs > 0)
      n = Math.min(n, parser.maxHeaderPairs);

    incoming._addHeaderLines(headers, n);

    if (typeof method === 'number') {
      // server only
      incoming.method = METHODS[method];
    } else {
      // client only
      incoming.statusCode = statusCode;
      incoming.statusMessage = statusMessage;
    }

    return parser.onIncoming(incoming, shouldKeepAlive);
  }

  function parserOnBody(b) {
    const stream = this.incoming;

    // If the stream has already been removed, then drop it.
    if (stream === null || stream[kSkipPendingData])
      return;

    // Pretend this was the result of a stream._read call.
    if (!stream._dumped) {
      const ret = stream.push(b);
      if (!ret)
        readStop(this.socket);
    }
  }

  function parserOnMessageComplete() {
    const parser = this;
    const stream = parser.incoming;

    if (stream !== null && !stream[kSkipPendingData]) {
      stream.complete = true;
      // Emit any trailing headers.
      const headers = parser._headers;
      if (headers.length) {
        stream._addHeaderLines(headers, headers.length);
        parser._headers = [];
        parser._url = '';
      }

      // For emit end event
      stream.push(null);
    }

    // Force to read the next incoming message
    readStart(parser.socket);
  }

  const parsers = {
    max: 1000,
    alloc() {
      const parser = new HTTPParser();
      cleanParser(parser);
      parser[kOnHeaders] = parserOnHeaders;
      parser[kOnHeadersComplete] = parserOnHeadersComplete;
      parser[kOnBody] = parserOnBody;
      parser[kOnMessageComplete] = parserOnMessageComplete;
      return parser;
    },
  };

  // Break the links between the parser and the message.
  function freeParser(parser, req, socket) {
    if (parser) {
      parser.remove();
      cleanParser(parser);
      parser.free();
    }
    if (req) {
      req.parser = null;
    }
    if (socket) {
      socket.parser = null;
    }
  }

  const checkIsHttpToken = (value) => /^[\^_`a-zA-Z\-0-9!#$%&'*+.|~]+$/.test(value);

  // Strict header value regex per RFC 7230 (original/default behavior):
  // field-value = *( field-content / obs-fold )
  // field-content = field-vchar [ 1*( SP / HTAB ) field-vchar ]
  // field-vchar = VCHAR / obs-text
  // This rejects control characters (0x00-0x1f except HTAB) and DEL (0x7f).
  const strictHeaderCharRegex = /[^\t\x20-\x7e\x80-\xff]/;

  // Lenient header value regex per Fetch spec (https://fetch.spec.whatwg.org/#header-value):
  // - Must contain no 0x00 (NUL) or HTTP newline bytes (0x0a LF, 0x0d CR)
  // - Must be byte sequences (0x00-0xff), not arbitrary unicode
  // This allows most control characters except NUL, CR, and LF.
  const lenientHeaderCharRegex = /[\x00\x0a\x0d]|[^\x00-\xff]/;

  function checkInvalidHeaderChar(val, lenient = false) {
    const regex = lenient ? lenientHeaderCharRegex : strictHeaderCharRegex;
    return regex.test(val);
  }

  function cleanParser(parser) {
    parser._headers = [];
    parser._url = '';
    parser.socket = null;
    parser.incoming = null;
    parser.outgoing = null;
    parser.maxHeaderPairs = MAX_HEADER_PAIRS;
    parser[kOnMessageBegin] = null;
    parser[kOnExecute] = null;
    parser[kOnTimeout] = null;
    parser.onIncoming = null;
    parser.joinDuplicateHeaders = null;
  }

  function prepareError(err, parser, rawPacket) {
    err.rawPacket = rawPacket || parser.getCurrentBuffer();
    if (typeof err.reason === 'string')
      err.message = `Parse Error: ${err.reason}`;
  }

  const isLenient = () => false;

  function calculateLenientFlags(httpValidation, insecureHTTPParserOption) {
    if (httpValidation === 'strict') {
      return HTTPParser.kLenientNone;
    } else if (httpValidation === 'relaxed') {
      return HTTPParser.kLenientHeaderValueRelaxed;
    } else if (httpValidation === 'insecure') {
      return HTTPParser.kLenientAll;
    }
    const lenient = insecureHTTPParserOption === undefined ?
      isLenient() : insecureHTTPParserOption;
    return lenient ? HTTPParser.kLenientAll : HTTPParser.kLenientNone;
  }

  // lib/_http_outgoing.js
  const kCorked = Symbol('corked');
  const kSocket = Symbol('kSocket');
  const kChunkedBuffer = Symbol('kChunkedBuffer');
  const kChunkedLength = Symbol('kChunkedLength');
  const kUniqueHeaders = Symbol('kUniqueHeaders');
  const kBytesWritten = Symbol('kBytesWritten');
  const kErrored = Symbol('errored');
  const kWritableFinished = Symbol('kWritableFinished');
  const kEndCallbacks = Symbol('kEndCallbacks');
  const kFlushError = Symbol('kFlushError');
  const kHighWaterMark = Symbol('kHighWaterMark');
  const kRejectNonStandardBodyWrites = Symbol('kRejectNonStandardBodyWrites');

  const nop = () => {};

  const RE_TE_CHUNKED = /(?:^|\W)chunked(?:$|\W)/i;
  const RE_CONTINUE = /(?:^|\W)100-continue(?:$|\W)/i;
  const RE_CONN_CLOSE = /(?:^|\W)close(?:$|\W)/i;

  // isCookieField performs a case-insensitive comparison of a provided string
  // against the word "cookie." As of V8 6.6 this is faster than handrolling or
  // using a case-insensitive RegExp.
  function isCookieField(s) {
    return s.length === 6 && s.toLowerCase() === 'cookie';
  }

  function isContentDispositionField(s) {
    return s.length === 19 && s.toLowerCase() === 'content-disposition';
  }

  function OutgoingMessage(options) {
    Stream.call(this);

    // Queue that holds all currently pending data, until the response will be
    // assigned to the socket (until it will its turn in the HTTP pipeline).
    this.outputData = [];

    // `outputSize` is an approximate measure of how much data is queued on this
    // response. `_onPendingData` will be invoked to update similar global
    // per-connection counter. That counter will be used to pause/unpause the
    // TCP socket and HTTP Parser and thus handle the backpressure.
    this.outputSize = 0;

    this.writable = true;
    this.destroyed = false;

    this._last = false;
    this.chunkedEncoding = false;
    this.shouldKeepAlive = true;
    this.maxRequestsOnConnectionReached = false;
    this._defaultKeepAlive = true;
    this.useChunkedEncodingByDefault = true;
    this.sendDate = false;
    this._removedConnection = false;
    this._removedContLen = false;
    this._removedTE = false;

    this.strictContentLength = false;
    this[kBytesWritten] = 0;
    this._contentLength = null;
    this._hasBody = true;
    this._trailer = '';
    this[kNeedDrain] = false;

    this.finished = false;
    this._headerSent = false;
    this[kCorked] = 0;
    this[kChunkedBuffer] = [];
    this[kChunkedLength] = 0;
    this._closed = false;

    this[kSocket] = null;
    this._header = null;
    this[kOutHeaders] = null;

    this._keepAliveTimeout = 0;

    this._onPendingData = nop;

    this[kErrored] = null;
    this[kWritableFinished] = false;
    this[kEndCallbacks] = null;
    this[kFlushError] = null;
    this[kHighWaterMark] = options?.highWaterMark ?? getDefaultHighWaterMark();
    this[kRejectNonStandardBodyWrites] = options?.rejectNonStandardBodyWrites ?? false;
  }
  Object.setPrototypeOf(OutgoingMessage.prototype, Stream.prototype);
  Object.setPrototypeOf(OutgoingMessage, Stream);

  // Check if lenient header validation should be used.
  // For ClientRequest: checks this.httpValidation or this.insecureHTTPParser
  // For ServerResponse: checks the server's httpValidation or insecureHTTPParser
  // Falls back to global --insecure-http-parser flag.
  OutgoingMessage.prototype._isLenientHeaderValidation = function() {
    // New httpValidation option takes priority (ClientRequest case)
    if (this.httpValidation !== undefined) {
      return this.httpValidation !== 'strict';
    }
    // ServerResponse: check server's httpValidation option
    const serverHttpValidation = this.req?.socket?.server?.httpValidation;
    if (serverHttpValidation !== undefined) {
      return serverHttpValidation !== 'strict';
    }
    // Legacy insecureHTTPParser - ClientRequest has it directly
    if (typeof this.insecureHTTPParser === 'boolean') {
      return this.insecureHTTPParser;
    }
    // ServerResponse can access via req.socket.server
    const serverOption = this.req?.socket?.server?.insecureHTTPParser;
    if (typeof serverOption === 'boolean') {
      return serverOption;
    }
    // Fall back to global option
    return isLenient();
  };

  Object.defineProperty(OutgoingMessage.prototype, 'errored', {
    __proto__: null,
    get() {
      return this[kErrored];
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'closed', {
    __proto__: null,
    get() {
      return this._closed;
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'writableFinished', {
    __proto__: null,
    get() {
      return this[kWritableFinished];
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'writableObjectMode', {
    __proto__: null,
    get() {
      return false;
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'writableLength', {
    __proto__: null,
    get() {
      let bufferedLength = this[kChunkedLength];
      if (bufferedLength !== 0) {
        bufferedLength += bufferedLength.toString(16).length + 4 +
          (!this._headerSent && this._header !== null ? this._header.length : 0);
      }
      return this.outputSize + bufferedLength + (this[kSocket] ? this[kSocket].writableLength : 0);
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'writableHighWaterMark', {
    __proto__: null,
    get() {
      return this[kSocket] ? this[kSocket].writableHighWaterMark : this[kHighWaterMark];
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'writableCorked', {
    __proto__: null,
    get() {
      return this[kCorked];
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'connection', {
    __proto__: null,
    get: function() {
      return this[kSocket];
    },
    set: function(val) {
      this.socket = val;
    },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'socket', {
    __proto__: null,
    get: function() {
      return this[kSocket];
    },
    set: function(val) {
      for (let n = 0; n < this[kCorked]; n++) {
        val?.cork();
        this[kSocket]?.uncork();
      }
      this[kSocket] = val;
    },
  });

  OutgoingMessage.prototype._renderHeaders = function _renderHeaders() {
    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('render');
    }

    const headersMap = this[kOutHeaders];
    const headers = {};

    if (headersMap !== null) {
      const keys = Object.keys(headersMap);
      // Retain for(;;) loop for performance reasons
      // Refs: https://github.com/nodejs/node/pull/30958
      for (let i = 0, l = keys.length; i < l; i++) {
        const key = keys[i];
        headers[headersMap[key][0]] = headersMap[key][1];
      }
    }
    return headers;
  };

  OutgoingMessage.prototype.cork = function cork() {
    this[kCorked]++;
    if (this[kSocket]) {
      this[kSocket].cork();
    }
  };

  OutgoingMessage.prototype.uncork = function uncork() {
    this[kCorked]--;
    const socket = this[kSocket];
    try {
      if (this[kCorked] || this[kChunkedBuffer].length === 0) {
        return;
      }

      const len = this[kChunkedLength];
      const buf = this[kChunkedBuffer];
      if (this.destroyed || socket?.destroyed) {
        const error = this[kErrored] || socket?._writableState?.errored || new ERR_STREAM_DESTROYED('write');
        for (let n = 2; n < buf.length; n += 3) {
          if (buf[n] !== nop) {
            nextTick(buf[n], error);
          }
        }
        buf.length = 0;
        this[kChunkedLength] = 0;
        return;
      }
      assert(this.chunkedEncoding);

      const callbacks = [];
      this._send(len.toString(16), 'latin1', null);
      this._send(crlf_buf, null, null);
      for (let n = 0; n < buf.length; n += 3) {
        this._send(buf[n + 0], buf[n + 1], null);
        callbacks.push(buf[n + 2]);
      }
      this._send(crlf_buf, null, (err) => {
        for (const callback of callbacks) {
          callback(err);
        }
      });

      this[kChunkedBuffer].length = 0;
      this[kChunkedLength] = 0;
    } finally {
      socket?.uncork();
    }

    // If we had a pending drain and flushed all data, emit the drain event.
    if (this[kNeedDrain] && this.writableLength === 0) {
      this[kNeedDrain] = false;
      this.emit('drain');
    }
  };

  OutgoingMessage.prototype.setTimeout = function setTimeout(msecs, callback) {

    if (callback) {
      this.on('timeout', callback);
    }

    if (!this[kSocket]) {
      this.once('socket', function socketSetTimeoutOnConnect(socket) {
        socket.setTimeout(msecs);
      });
    } else {
      this[kSocket].setTimeout(msecs);
    }
    return this;
  };

  // It's possible that the socket will be destroyed, and removed from
  // any messages, before ever calling this.  In that case, just skip
  // it, since something else is destroying this connection anyway.
  OutgoingMessage.prototype.destroy = function destroy(error) {
    if (this.destroyed) {
      return this;
    }
    this.destroyed = true;

    this[kErrored] = error;
    if (this[kChunkedBuffer].length !== 0) {
      this[kCorked] = 1;
      this.uncork();
    }

    if (this[kSocket]) {
      this[kSocket].destroy(error);
    } else {
      nextTick(emitDestroyNT, this);
    }

    return this;
  };

  function emitDestroyNT(self) {
    if (!self._closed) {
      self._closed = true;
      self.emit('close');
    }
  }

  // This abstract either writing directly to the socket or buffering it.
  OutgoingMessage.prototype._send = function _send(data, encoding, callback, byteLength) {
    // This is a shameful hack to get the headers and first body chunk onto
    // the same packet. Future versions of Node are going to take care of
    // this at a lower level and in a more general way.
    if (!this._headerSent && this._header !== null) {
      // `this._header` can be null if OutgoingMessage is used without a proper Socket
      // See: /test/parallel/test-http-outgoing-message-inheritance.js
      if (typeof data === 'string' &&
          (encoding === 'utf8' || encoding === 'latin1' || !encoding)) {
        data = this._header + data;
      } else {
        const header = this._header;
        this.outputData.unshift({
          data: header,
          encoding: 'latin1',
          callback: null,
        });
        this.outputSize += header.length;
        this._onPendingData(header.length);
      }
      this._headerSent = true;
    }
    return this._writeRaw(data, encoding, callback, byteLength);
  };

  OutgoingMessage.prototype._writeRaw = _writeRaw;
  function _writeRaw(data, encoding, callback, size) {
    const conn = this[kSocket];
    if (conn?.destroyed) {
      // The socket was destroyed. If we're still trying to write to it,
      // then we haven't gotten the 'close' event yet.
      return false;
    }

    if (typeof encoding === 'function') {
      callback = encoding;
      encoding = null;
    }

    if (conn && conn._httpMessage === this && conn.writable) {
      // There might be pending data in the this.output buffer.
      if (this.outputData.length) {
        this._flushOutput(conn);
      }
      // Directly write to socket.
      return conn.write(data, encoding, callback);
    }
    // Buffer, as long as we're not destroyed.
    this.outputData.push({ data, encoding, callback });
    this.outputSize += data.length;
    this._onPendingData(data.length);
    return this.outputSize < this[kHighWaterMark];
  }

  OutgoingMessage.prototype._storeHeader = _storeHeader;
  function _storeHeader(firstLine, headers) {
    // firstLine in the case of request is: 'GET /index.html HTTP/1.1\r\n'
    // in the case of response it is: 'HTTP/1.1 200 OK\r\n'
    const state = {
      connection: false,
      contLen: false,
      te: false,
      date: false,
      expect: false,
      trailer: false,
      header: firstLine,
    };
    const lenient = this._isLenientHeaderValidation();

    if (headers) {
      if (headers === this[kOutHeaders]) {
        for (const key in headers) {
          const entry = headers[key];
          processHeader(this, state, entry[0], entry[1], false, lenient);
        }
      } else if (Array.isArray(headers)) {
        if (headers.length && Array.isArray(headers[0])) {
          for (let i = 0; i < headers.length; i++) {
            const entry = headers[i];
            processHeader(this, state, entry[0], entry[1], true, lenient);
          }
        } else {
          if (headers.length % 2 !== 0) {
            throw new ERR_INVALID_ARG_VALUE('headers', headers);
          }

          for (let n = 0; n < headers.length; n += 2) {
            processHeader(this, state, headers[n + 0], headers[n + 1], true, lenient);
          }
        }
      } else {
        for (const key in headers) {
          if (Object.hasOwn(headers, key)) {
            processHeader(this, state, key, headers[key], true, lenient);
          }
        }
      }
    }

    let { header } = state;

    // Date header
    if (this.sendDate && !state.date) {
      header += 'Date: ' + utcDate() + '\r\n';
    }

    // Force the connection to close when the response is a 204 No Content or
    // a 304 Not Modified and the user has set a "Transfer-Encoding: chunked"
    // header.
    //
    // RFC 2616 mandates that 204 and 304 responses MUST NOT have a body but
    // node.js used to send out a zero chunk anyway to accommodate clients
    // that don't have special handling for those responses.
    //
    // It was pointed out that this might confuse reverse proxies to the point
    // of creating security liabilities, so suppress the zero chunk and force
    // the connection to close.
    if (this.chunkedEncoding && (this.statusCode === 204 ||
                                 this.statusCode === 304)) {
      this.chunkedEncoding = false;
      this.shouldKeepAlive = false;
    }

    // keep-alive logic
    if (this._removedConnection) {
      // shouldKeepAlive is generally true for HTTP/1.1. In that common case,
      // even if the connection header isn't sent, we still persist by default.
      this._last = !this.shouldKeepAlive;
    } else if (!state.connection) {
      const shouldSendKeepAlive = this.shouldKeepAlive &&
          (state.contLen || this.useChunkedEncodingByDefault || this.agent);
      if (shouldSendKeepAlive && this.maxRequestsOnConnectionReached) {
        header += 'Connection: close\r\n';
      } else if (shouldSendKeepAlive) {
        header += 'Connection: keep-alive\r\n';
        if (this._keepAliveTimeout && this._defaultKeepAlive) {
          const timeoutSeconds = Math.floor(this._keepAliveTimeout / 1000);
          let max = '';
          if (~~this._maxRequestsPerSocket > 0) {
            max = `, max=${this._maxRequestsPerSocket}`;
          }
          header += `Keep-Alive: timeout=${timeoutSeconds}${max}\r\n`;
        }
      } else {
        this._last = true;
        header += 'Connection: close\r\n';
      }
    }

    if (!state.contLen && !state.te) {
      if (!this._hasBody) {
        // Make sure we don't end the 0\r\n\r\n at the end of the message.
        this.chunkedEncoding = false;
      } else if (!this.useChunkedEncodingByDefault) {
        this._last = true;
      } else if (!state.trailer &&
                 !this._removedContLen &&
                 typeof this._contentLength === 'number') {
        header += 'Content-Length: ' + this._contentLength + '\r\n';
      } else if (!this._removedTE) {
        header += 'Transfer-Encoding: chunked\r\n';
        this.chunkedEncoding = true;
      } else {
        // We should only be able to get here if both Content-Length and
        // Transfer-Encoding are removed by the user.
        // See: test/parallel/test-http-remove-header-stays-removed.js

        // We can't keep alive in this case, because with no header info the body
        // is defined as all data until the connection is closed.
        this._last = true;
      }
    }

    // Test non-chunked message does not have trailer header set,
    // message will be terminated by the first empty line after the
    // header fields, regardless of the header fields present in the
    // message, and thus cannot contain a message body or 'trailers'.
    if (this.chunkedEncoding !== true && state.trailer) {
      throw new ERR_HTTP_TRAILER_INVALID();
    }

    this._header = header + '\r\n';
    this._headerSent = false;

    // Wait until the first body chunk, or close(), is sent to flush,
    // UNLESS we're sending Expect: 100-continue.
    if (state.expect) this._send('');
  }

  function processHeader(self, state, key, value, validate, lenient) {
    if (validate)
      validateHeaderName(key);

    // If key is content-disposition and there is content-length
    // encode the value in latin1
    // https://www.rfc-editor.org/rfc/rfc6266#section-4.3
    // Refs: https://github.com/nodejs/node/pull/46528
    if (isContentDispositionField(key) && self._contentLength) {
      // The value could be an array here
      if (Array.isArray(value)) {
        for (let i = 0; i < value.length; i++) {
          value[i] = Buffer.from(value[i], 'latin1');
        }
      } else {
        value = Buffer.from(value, 'latin1');
      }
    }

    if (Array.isArray(value)) {
      if (
        (value.length < 2 || !isCookieField(key)) &&
        (!self[kUniqueHeaders] || !self[kUniqueHeaders].has(key.toLowerCase()))
      ) {
        // Retain for(;;) loop for performance reasons
        // Refs: https://github.com/nodejs/node/pull/30958
        for (let i = 0; i < value.length; i++)
          storeHeader(self, state, key, value[i], validate, lenient);
        return;
      }
      value = value.join('; ');
    }
    storeHeader(self, state, key, value, validate, lenient);
  }

  function storeHeader(self, state, key, value, validate, lenient) {
    if (validate)
      validateHeaderValue(key, value, lenient);
    state.header += key + ': ' + value + '\r\n';
    matchHeader(self, state, key, value);
  }

  function matchHeader(self, state, field, value) {
    if (field.length < 4 || field.length > 17)
      return;
    field = field.toLowerCase();
    switch (field) {
      case 'connection':
        state.connection = true;
        self._removedConnection = false;
        if (RE_CONN_CLOSE.test(value))
          self._last = true;
        else
          self.shouldKeepAlive = true;
        break;
      case 'transfer-encoding':
        state.te = true;
        self._removedTE = false;
        if (RE_TE_CHUNKED.test(value))
          self.chunkedEncoding = true;
        break;
      case 'content-length':
        state.contLen = true;
        self._contentLength = +value;
        self._removedContLen = false;
        break;
      case 'date':
      case 'expect':
      case 'trailer':
        state[field] = true;
        break;
      case 'keep-alive':
        self._defaultKeepAlive = false;
        break;
    }
  }

  const validateHeaderName = assignFunctionName('validateHeaderName', (name, label) => {
    if (typeof name !== 'string' || !name || !checkIsHttpToken(name)) {
      throw new ERR_INVALID_HTTP_TOKEN(label || 'Header name', name);
    }
  });

  const validateHeaderValue = assignFunctionName('validateHeaderValue', (name, value, lenient) => {
    if (value === undefined) {
      throw new ERR_HTTP_INVALID_HEADER_VALUE(value, name);
    }
    if (checkInvalidHeaderChar(value, lenient)) {
      throw new ERR_INVALID_CHAR('header content', name);
    }
  });

  function parseUniqueHeadersOption(headers) {
    if (!Array.isArray(headers)) {
      return null;
    }

    const unique = new Set();
    const l = headers.length;
    for (let i = 0; i < l; i++) {
      unique.add(headers[i].toLowerCase());
    }

    return unique;
  }

  OutgoingMessage.prototype.setHeader = function setHeader(name, value) {
    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('set');
    }
    validateHeaderName(name);
    if (value === undefined) {
      throw new ERR_HTTP_INVALID_HEADER_VALUE(value, name);
    }
    if (checkInvalidHeaderChar(value, this._isLenientHeaderValidation())) {
      throw new ERR_INVALID_CHAR('header content', name);
    }

    let headers = this[kOutHeaders];
    if (headers === null)
      this[kOutHeaders] = headers = { __proto__: null };

    headers[name.toLowerCase()] = [name, value];
    return this;
  };

  OutgoingMessage.prototype.setHeaders = function setHeaders(headers) {
    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('set');
    }

    if (
      !headers ||
      Array.isArray(headers) ||
      typeof headers.keys !== 'function' ||
      typeof headers.get !== 'function'
    ) {
      throw new ERR_INVALID_ARG_TYPE('headers', ['Headers', 'Map'], headers);
    }

    // Headers object joins multiple cookies with a comma when using
    // the getter to retrieve the value,
    // unless iterating over the headers directly.
    // We also cannot safely split by comma.
    // To avoid setHeader overwriting the previous value we push
    // set-cookie values in array and set them all at once.
    let cookies = null;

    for (const { 0: key, 1: value } of headers) {
      if (key === 'set-cookie') {
        if (Array.isArray(value)) {
          cookies ??= [];
          cookies.push(...value);
        } else {
          cookies ??= [];
          cookies.push(value);
        }
        continue;
      }
      this.setHeader(key, value);
    }
    if (cookies != null) {
      this.setHeader('set-cookie', cookies);
    }

    return this;
  };

  OutgoingMessage.prototype.appendHeader = function appendHeader(name, value) {
    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('append');
    }
    validateHeaderName(name);
    if (value === undefined) {
      throw new ERR_HTTP_INVALID_HEADER_VALUE(value, name);
    }
    if (checkInvalidHeaderChar(value, this._isLenientHeaderValidation())) {
      throw new ERR_INVALID_CHAR('header content', name);
    }

    const field = name.toLowerCase();
    const headers = this[kOutHeaders];
    if (headers === null || !headers[field]) {
      return this.setHeader(name, value);
    }

    // Prepare the field for appending, if required
    if (!Array.isArray(headers[field][1])) {
      headers[field][1] = [headers[field][1]];
    }

    const existingValues = headers[field][1];
    if (Array.isArray(value)) {
      for (let i = 0, length = value.length; i < length; i++) {
        existingValues.push(value[i]);
      }
    } else {
      existingValues.push(value);
    }

    return this;
  };

  OutgoingMessage.prototype.getHeader = function getHeader(name) {
    validateString(name, 'name');

    const headers = this[kOutHeaders];
    if (headers === null)
      return;

    const entry = headers[name.toLowerCase()];
    return entry?.[1];
  };

  // Returns an array of the names of the current outgoing headers.
  OutgoingMessage.prototype.getHeaderNames = function getHeaderNames() {
    return this[kOutHeaders] !== null ? Object.keys(this[kOutHeaders]) : [];
  };

  // Returns an array of the names of the current outgoing raw headers.
  OutgoingMessage.prototype.getRawHeaderNames = function getRawHeaderNames() {
    const headersMap = this[kOutHeaders];
    if (headersMap === null) return [];

    const values = Object.values(headersMap);
    const headers = new Array(values.length);
    // Retain for(;;) loop for performance reasons
    // Refs: https://github.com/nodejs/node/pull/30958
    for (let i = 0, l = values.length; i < l; i++) {
      headers[i] = values[i][0];
    }

    return headers;
  };

  // Returns a shallow copy of the current outgoing headers.
  OutgoingMessage.prototype.getHeaders = function getHeaders() {
    const headers = this[kOutHeaders];
    const ret = { __proto__: null };
    if (headers) {
      const keys = Object.keys(headers);
      // Retain for(;;) loop for performance reasons
      // Refs: https://github.com/nodejs/node/pull/30958
      for (let i = 0; i < keys.length; ++i) {
        const key = keys[i];
        const val = headers[key][1];
        ret[key] = val;
      }
    }
    return ret;
  };

  OutgoingMessage.prototype.hasHeader = function hasHeader(name) {
    validateString(name, 'name');
    return this[kOutHeaders] !== null &&
      !!this[kOutHeaders][name.toLowerCase()];
  };

  OutgoingMessage.prototype.removeHeader = function removeHeader(name) {
    validateString(name, 'name');

    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('remove');
    }

    const key = name.toLowerCase();

    switch (key) {
      case 'connection':
        this._removedConnection = true;
        break;
      case 'content-length':
        this._removedContLen = true;
        break;
      case 'transfer-encoding':
        this._removedTE = true;
        break;
      case 'date':
        this.sendDate = false;
        break;
    }

    if (this[kOutHeaders] !== null) {
      delete this[kOutHeaders][key];
    }
  };

  OutgoingMessage.prototype._implicitHeader = function _implicitHeader() {
    throw new ERR_METHOD_NOT_IMPLEMENTED('_implicitHeader()');
  };

  Object.defineProperty(OutgoingMessage.prototype, 'headersSent', {
    __proto__: null,
    configurable: true,
    enumerable: true,
    get: function() { return !!this._header; },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'writableEnded', {
    __proto__: null,
    get: function() { return this.finished; },
  });

  Object.defineProperty(OutgoingMessage.prototype, 'writableNeedDrain', {
    __proto__: null,
    get: function() {
      return !this.destroyed && !this.finished && this[kNeedDrain];
    },
  });

  const crlf_buf = Buffer.from('\r\n');
  OutgoingMessage.prototype.write = function write(chunk, encoding, callback) {
    if (typeof encoding === 'function') {
      callback = encoding;
      encoding = null;
    }

    const ret = write_(this, chunk, encoding, callback, false);
    if (!ret)
      this[kNeedDrain] = true;
    return ret;
  };

  function onWriteError(msg, err, callback) {
    if (msg.destroyed) {
      return;
    }

    nextTick(emitErrorNt, msg, err, callback);
  }

  function emitErrorNt(msg, err, callback) {
    callback(err);
    if (typeof msg.emit === 'function' && !msg.destroyed) {
      msg.emit('error', err);
    }
  }

  function strictContentLength(msg) {
    return (
      msg.strictContentLength &&
      msg._contentLength != null &&
      msg._hasBody &&
      !msg._removedContLen &&
      !msg.chunkedEncoding &&
      !msg.hasHeader('transfer-encoding')
    );
  }

  function write_(msg, chunk, encoding, callback, fromEnd) {
    if (typeof callback !== 'function')
      callback = nop;

    if (chunk === null) {
      throw new ERR_STREAM_NULL_VALUES();
    } else if (typeof chunk !== 'string' && !(chunk instanceof Uint8Array)) {
      throw new ERR_INVALID_ARG_TYPE(
        'chunk', ['string', 'Buffer', 'Uint8Array'], chunk);
    }

    let err;
    if (msg.finished) {
      err = new ERR_STREAM_WRITE_AFTER_END();
    } else if (msg.destroyed) {
      err = new ERR_STREAM_DESTROYED('write');
    }

    if (err) {
      if (!msg.destroyed) {
        onWriteError(msg, err, callback);
      } else {
        nextTick(callback, err);
      }
      return false;
    }

    let len;

    if (msg.strictContentLength) {
      len ??= typeof chunk === 'string' ? Buffer.byteLength(chunk, encoding) : chunk.byteLength;

      if (
        strictContentLength(msg) &&
        (fromEnd ? msg[kBytesWritten] + len !== msg._contentLength : msg[kBytesWritten] + len > msg._contentLength)
      ) {
        throw new ERR_HTTP_CONTENT_LENGTH_MISMATCH(len + msg[kBytesWritten], msg._contentLength);
      }

      msg[kBytesWritten] += len;
    }

    if (!msg._header) {
      if (fromEnd) {
        len ??= typeof chunk === 'string' ? Buffer.byteLength(chunk, encoding) : chunk.byteLength;
        msg._contentLength = len;
      }
      msg._implicitHeader();
    }

    if (!msg._hasBody) {
      if (msg[kRejectNonStandardBodyWrites]) {
        throw new ERR_HTTP_BODY_NOT_ALLOWED();
      } else {
        nextTick(callback);
        return true;
      }
    }

    if (msg.chunkedEncoding && typeof chunk === 'string' && encoding && !Buffer.isEncoding(encoding)) {
      throw new ERR_UNKNOWN_ENCODING(encoding);
    }

    if (!fromEnd && msg.socket && !msg.socket.writableCorked) {
      msg.cork();
      nextTick(connectionCorkNT, msg);
    }

    let ret;
    if (msg.chunkedEncoding && chunk.length !== 0) {
      len ??= typeof chunk === 'string' ? Buffer.byteLength(chunk, encoding) : chunk.byteLength;
      if (msg[kCorked]) {
        if (typeof chunk !== 'string' && !(chunk instanceof Buffer)) {
          chunk = Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
        }
        msg[kChunkedBuffer].push(chunk, encoding, callback);
        msg[kChunkedLength] += len;
        ret = msg.writableLength < msg.writableHighWaterMark;
      } else {
        msg._send(len.toString(16), 'latin1', null);
        msg._send(crlf_buf, null, null);
        msg._send(chunk, encoding, null, len);
        ret = msg._send(crlf_buf, null, callback);
      }
    } else if (msg.chunkedEncoding && msg[kCorked] && msg[kChunkedBuffer].length !== 0) {
      msg[kChunkedBuffer].push(chunk, encoding, callback);
      ret = msg.writableLength < msg.writableHighWaterMark;
    } else {
      ret = msg._send(chunk, encoding, callback, len);
    }

    return ret;
  }

  // If this last write can be delivered immediately as the final chunk, this
  // prepares to do so, and then returns true. If not, it returns false and
  // a separate _send call and tick will be required to finish up.
  function maybePrepareFinalChunk(msg, chunk, encoding) {
    if (typeof chunk !== 'string' && !(chunk instanceof Uint8Array))
      return false;

    if (msg.destroyed || msg.strictContentLength)
      return false;

    if (!msg._header) {
      msg._contentLength = typeof chunk === 'string' ?
        Buffer.byteLength(chunk, encoding) : chunk.byteLength;
      msg._implicitHeader();
    }

    return !!msg._header && msg._hasBody && !msg.chunkedEncoding;
  }

  function connectionCorkNT(msg) {
    if (msg[kCorked]) {
      msg.uncork();
    }
  }

  OutgoingMessage.prototype.addTrailers = function addTrailers(headers) {
    this._trailer = '';
    const keys = Object.keys(headers);
    const isArray = Array.isArray(headers);
    // Retain for(;;) loop for performance reasons
    // Refs: https://github.com/nodejs/node/pull/30958
    for (let i = 0, l = keys.length; i < l; i++) {
      let field, value;
      const key = keys[i];
      if (isArray) {
        field = headers[key][0];
        value = headers[key][1];
      } else {
        field = key;
        value = headers[key];
      }
      validateHeaderName(field, 'Trailer name');

      // Check if the field must be sent several times
      const isArrayValue = Array.isArray(value);
      const lenient = this._isLenientHeaderValidation();
      if (
        isArrayValue && value.length > 1 &&
        (!this[kUniqueHeaders] || !this[kUniqueHeaders].has(field.toLowerCase()))
      ) {
        for (let j = 0, l = value.length; j < l; j++) {
          if (checkInvalidHeaderChar(value[j], lenient)) {
            throw new ERR_INVALID_CHAR('trailer content', field);
          }
          this._trailer += field + ': ' + value[j] + '\r\n';
        }
      } else {
        if (isArrayValue) {
          value = value.join('; ');
        }

        if (checkInvalidHeaderChar(value, lenient)) {
          throw new ERR_INVALID_CHAR('trailer content', field);
        }
        this._trailer += field + ': ' + value + '\r\n';
      }
    }
  };

  // Deliver end() callbacks, mirroring Writable: null on successful finish,
  // otherwise the error that prevented all data from being flushed.
  function flushEndCallbacks(msg, err) {
    const callbacks = msg[kEndCallbacks];
    if (callbacks === null)
      return;
    msg[kEndCallbacks] = null;
    for (let i = 0; i < callbacks.length; i++)
      callbacks[i](err);
  }

  function getEndCallbackError(msg) {
    return msg[kErrored] ??
      msg[kSocket]?.errored ??
      new ERR_STREAM_DESTROYED('end');
  }

  function queueEndCallback(msg, callback) {
    if (msg[kWritableFinished]) {
      callback(new ERR_STREAM_ALREADY_FINISHED('end'));
      return;
    }
    if (msg[kFlushError] !== null) {
      nextTick(callback, msg[kFlushError]);
      return;
    }
    msg[kEndCallbacks] ??= [];
    msg[kEndCallbacks].push(callback);
  }

  function onFinish(outmsg, err) {
    if (err ||
        outmsg[kErrored] ||
        outmsg[kSocket]?.errored ||
        outmsg[kSocket]?._hadError) {
      outmsg[kFlushError] = err ?? getEndCallbackError(outmsg);
      flushEndCallbacks(outmsg, outmsg[kFlushError]);
      return;
    }

    outmsg[kWritableFinished] = true;
    flushEndCallbacks(outmsg, null);
    outmsg.emit('finish');
  }

  OutgoingMessage.prototype.end = function end(chunk, encoding, callback) {
    if (typeof chunk === 'function') {
      callback = chunk;
      chunk = null;
      encoding = null;
    } else if (typeof encoding === 'function') {
      callback = encoding;
      encoding = null;
    }

    let finishCallback = null;

    if (chunk) {
      if (this.finished) {
        onWriteError(this,
                new ERR_STREAM_WRITE_AFTER_END(),
                typeof callback !== 'function' ? nop : callback);
        return this;
      }

      if (this[kSocket]) {
        this[kSocket].cork();
      }

      if (maybePrepareFinalChunk(this, chunk, encoding)) {
        // If just one final write is required, with nothing to follow, we
        // attach finish to the write to avoid a separate send() & tick step
        // later on - this is purely a performance optimization.
        if (typeof callback === 'function') {
          queueEndCallback(this, callback);
          callback = undefined;
        }
        finishCallback = onFinish.bind(undefined, this);
      }

      write_(this, chunk, encoding, finishCallback, true);
    } else if (this.finished) {
      if (typeof callback === 'function') {
        queueEndCallback(this, callback);
      }
      return this;
    } else if (!this._header) {
      if (this[kSocket]) {
        this[kSocket].cork();
      }

      this._contentLength = 0;
      this._implicitHeader();
    }

    if (typeof callback === 'function')
      queueEndCallback(this, callback);

    if (strictContentLength(this) && this[kBytesWritten] !== this._contentLength) {
      throw new ERR_HTTP_CONTENT_LENGTH_MISMATCH(this[kBytesWritten], this._contentLength);
    }

    // Flush buffered chunks before terminating the response.
    if (this[kChunkedBuffer].length !== 0) {
      this[kSocket]?.cork();
      this[kCorked] = 1;
      this.uncork();
    }

    if (finishCallback === null) {
      // If we didn't early finish, send the last data and schedule 'finish' now:
      finishCallback = onFinish.bind(undefined, this);

      if (this._hasBody && this.chunkedEncoding) {
        this._send('0\r\n' + this._trailer + '\r\n', 'latin1', finishCallback);
      } else if (!this._headerSent || this.writableLength || chunk) {
        this._send('', 'latin1', finishCallback);
      } else {
        nextTick(finishCallback);
      }
    }

    if (this[kSocket]) {
      // Fully uncork connection on end().
      this[kSocket]._writableState.corked = 1;
      this[kSocket].uncork();
    }
    this[kCorked] = 1;
    this.uncork();

    this.finished = true;

    // There is the first message on the outgoing queue, and we've sent
    // everything to the socket.
    if (this.outputData.length === 0 &&
        this[kSocket] &&
        this[kSocket]._httpMessage === this) {
      this._finish();
    }

    return this;
  };

  // This function is called once all user data are flushed to the socket.
  // Note that it has a chance that the socket is not drained.
  OutgoingMessage.prototype._finish = function _finish() {
    assert(this[kSocket]);
    this.emit('prefinish');
  };

  // This logic is probably a bit confusing. Let me explain a bit:
  //
  // In both HTTP servers and clients it is possible to queue up several
  // outgoing messages. This is easiest to imagine in the case of a client.
  // Take the following situation:
  //
  //    req1 = client.request('GET', '/');
  //    req2 = client.request('POST', '/');
  //
  // When the user does
  //
  //   req2.write('hello world\n');
  //
  // it's possible that the first request has not been completely flushed to
  // the socket yet. Thus the outgoing messages need to be prepared to queue
  // up data internally before sending it on further to the socket's queue.
  //
  // This function, _flush(), is called by both the Server and Client
  // to attempt to flush any pending messages out to the socket.
  OutgoingMessage.prototype._flush = function _flush() {
    const socket = this[kSocket];

    if (socket?.writable) {
      // There might be remaining data in this.output; write it out
      const ret = this._flushOutput(socket);

      if (this.finished) {
        // This is a queue to the server or client to bring in the next this.
        this._finish();
      } else if (this[kNeedDrain] && ret !== false) {
        // Socket accepted all data without backpressure - it won't emit
        // drain, so we emit it since the OM buffer is now clear.
        this[kNeedDrain] = false;
        this.emit('drain');
      }
    }
  };

  OutgoingMessage.prototype._flushOutput = function _flushOutput(socket) {
    const outputLength = this.outputData.length;
    if (outputLength <= 0)
      return undefined;

    const outputData = this.outputData;
    socket.cork();
    let ret;
    // Retain for(;;) loop for performance reasons
    // Refs: https://github.com/nodejs/node/pull/30958
    for (let i = 0; i < outputLength; i++) {
      const { data, encoding, callback } = outputData[i];
      // Avoid any potential ref to Buffer in new generation from old generation
      outputData[i].data = null;
      ret = socket.write(data, encoding, callback);
    }
    socket.uncork();

    this.outputData = [];
    this._onPendingData(-this.outputSize);
    this.outputSize = 0;

    return ret;
  };

  OutgoingMessage.prototype.flushHeaders = function flushHeaders() {
    if (!this._header) {
      this._implicitHeader();
    }

    // Force-flush the headers.
    this._send('');
  };

  OutgoingMessage.prototype.pipe = function pipe() {
    // OutgoingMessage should be write-only. Piping from it is disabled.
    this.emit('error', new ERR_STREAM_CANNOT_PIPE());
  };

  OutgoingMessage.prototype[kRejection] =
  function(err, event) {
    this.destroy(err);
  };

  // lib/_http_agent.js
  const kOnKeylog = Symbol('onkeylog');
  const kRequestOptions = Symbol('requestOptions');
  const kRequestAsyncResource = Symbol('requestAsyncResource');

  // New Agent code.

  // The largest departure from the previous implementation is that
  // an Agent instance holds connections for a variable number of host:ports.
  // Surprisingly, this is still API compatible as far as third parties are
  // concerned. The only code that really notices the difference is the
  // request object.

  // Another departure is that all code related to HTTP parsing is in
  // ClientRequest.onSocket(). The Agent is now *strictly*
  // concerned with managing a connection pool.

  function freeSocketErrorListener(err) {
    const socket = this;
    socket.destroy();
    socket.emit('agentRemove');
  }

  // Data on an idle connection belongs to no request. Drop the connection.
  function onFreeSocketData() {
    this.destroy();
  }

  function Agent(options) {
    if (!(this instanceof Agent))
      return new Agent(options);

    EventEmitter.call(this);

    this.options = { __proto__: null, ...options };

    this.defaultPort = this.options.defaultPort || 80;
    this.protocol = this.options.protocol || 'http:';

    if (this.options.noDelay === undefined)
      this.options.noDelay = true;

    // Don't confuse net and make it think that we're connecting to a pipe
    this.options.path = null;
    this.requests = { __proto__: null };
    this.sockets = { __proto__: null };
    this.freeSockets = { __proto__: null };
    this.keepAliveMsecs = this.options.keepAliveMsecs || 1000;
    this.keepAlive = this.options.keepAlive || false;
    this.maxSockets = this.options.maxSockets || Agent.defaultMaxSockets;
    this.maxFreeSockets = this.options.maxFreeSockets || 256;
    this.scheduling = this.options.scheduling || 'lifo';
    this.maxTotalSockets = this.options.maxTotalSockets;
    this.totalSocketCount = 0;

    this.agentKeepAliveTimeoutBuffer =
      typeof this.options.agentKeepAliveTimeoutBuffer === 'number' &&
      this.options.agentKeepAliveTimeoutBuffer >= 0 &&
      Number.isFinite(this.options.agentKeepAliveTimeoutBuffer) ?
        this.options.agentKeepAliveTimeoutBuffer :
        1000;

    validateOneOf(this.scheduling, 'scheduling', ['fifo', 'lifo']);

    if (this.maxTotalSockets !== undefined) {
      validateNumber(this.maxTotalSockets, 'maxTotalSockets', 1);
    } else {
      this.maxTotalSockets = Infinity;
    }

    this.on('free', (socket, options) => {
      const name = this.getName(options);

      // TODO(ronag): socket.destroy(err) might have been called
      // before coming here and have an 'error' scheduled. In the
      // case of socket.destroy() below this 'error' has no handler
      // and could cause unhandled exception.

      if (!socket.writable) {
        socket.destroy();
        return;
      }

      const requests = this.requests[name];
      if (requests?.length) {
        if (isStale(socket)) {
          // onClose() will create a new socket for the pending request.
          socket.destroy();
          return;
        }
        const req = requests.shift();
        resetContext(socket);
        req[kRequestAsyncResource](() => setRequestSocket(this, req, socket));
        req[kRequestAsyncResource] = null;
        if (requests.length === 0) {
          delete this.requests[name];
        }
        return;
      }

      // If there are no pending requests, then put it in
      // the freeSockets pool, but only if we're allowed to do so.
      const req = socket._httpMessage;
      if (!req || !req.shouldKeepAlive || !this.keepAlive) {
        socket.destroy();
        return;
      }

      const freeSockets = this.freeSockets[name] || [];
      const freeLen = freeSockets.length;
      let count = freeLen;
      if (this.sockets[name])
        count += this.sockets[name].length;

      if (this.totalSocketCount > this.maxTotalSockets ||
          count > this.maxSockets ||
          freeLen >= this.maxFreeSockets ||
          !this.keepSocketAlive(socket)) {
        socket.destroy();
        return;
      }

      this.freeSockets[name] = freeSockets;
      socket._httpMessage = null;
      this.removeSocket(socket, options);

      socket.once('error', freeSocketErrorListener);
      socket.on('data', onFreeSocketData);
      freeSockets.push(socket);
    });

    // Don't emit keylog events unless there is a listener for them.
    this.on('newListener', maybeEnableKeylog);
  }
  Object.setPrototypeOf(Agent.prototype, EventEmitter.prototype);
  Object.setPrototypeOf(Agent, EventEmitter);

  function maybeEnableKeylog(eventName) {
    if (eventName === 'keylog') {
      this.removeListener('newListener', maybeEnableKeylog);
      // Future sockets will listen on keylog at creation.
      const agent = this;
      this[kOnKeylog] = function onkeylog(keylog) {
        agent.emit('keylog', keylog, this);
      };
      // Existing sockets will start listening on keylog now. Both maps hold
      // arrays of sockets keyed by name, so each bucket has to be walked.
      const sets = [this.freeSockets, this.sockets];
      for (let s = 0; s < sets.length; s++) {
        const buckets = Object.values(sets[s]);
        for (let b = 0; b < buckets.length; b++) {
          const sockets = buckets[b];
          for (let n = 0; n < sockets.length; n++) {
            sockets[n].on('keylog', this[kOnKeylog]);
          }
        }
      }
    }
  }

  Agent.defaultMaxSockets = Infinity;

  Agent.prototype.createConnection = (...args) => net.createConnection(...args);

  // Get the key for a given set of request options
  Agent.prototype.getName = function getName(options = {}) {
    let name = options.host || 'localhost';

    name += ':';
    if (options.port)
      name += options.port;

    name += ':';
    if (options.localAddress)
      name += options.localAddress;

    // Pacify parallel/test-http-agent-getname by only appending
    // the ':' when options.family is set.
    if (options.family === 4 || options.family === 6)
      name += `:${options.family}`;

    if (options.socketPath)
      name += `:${options.socketPath}`;

    return name;
  };

  Agent.prototype.addRequest = function addRequest(req, options, port/* legacy */,
                                                   localAddress/* legacy */) {
    // Legacy API: addRequest(req, host, port, localAddress)
    if (typeof options === 'string') {
      options = {
        __proto__: null,
        host: options,
        port,
        localAddress,
      };
    }

    // Here the agent options will override per-request options.
    options = { __proto__: null, ...options, ...this.options };
    if (options.socketPath)
      options.path = options.socketPath;

    normalizeServerName(options, req);

    const name = this.getName(options);
    this.sockets[name] ||= [];

    const freeSockets = this.freeSockets[name];
    let socket;
    if (freeSockets) {
      while (freeSockets.length && freeSockets[0].destroyed) {
        freeSockets.shift();
      }
      socket = this.scheduling === 'fifo' ?
        freeSockets.shift() :
        freeSockets.pop();
      while (socket && isStale(socket)) {
        socket.destroy();
        socket = this.scheduling === 'fifo' ? freeSockets.shift() : freeSockets.pop();
      }
      if (!freeSockets.length)
        delete this.freeSockets[name];
    }

    const freeLen = freeSockets ? freeSockets.length : 0;
    const sockLen = freeLen + this.sockets[name].length;

    // Reusing a socket from the pool.
    // If the caller specified a highWaterMark that differs from the pooled
    // socket's writableHighWaterMark, sync the socket's HWM so that
    // backpressure semantics match what the caller requested.
    if (socket && options.highWaterMark != null &&
        socket.writableHighWaterMark !== options.highWaterMark) {
      socket._writableState.highWaterMark = options.highWaterMark;
    }

    if (socket) {
      resetContext(socket);
      this.reuseSocket(socket, req);
      setRequestSocket(this, req, socket);
      this.sockets[name].push(socket);
    } else if (sockLen < this.maxSockets &&
               this.totalSocketCount < this.maxTotalSockets) {
      // If we are under maxSockets create a new one.
      this.createSocket(req, options, (err, socket) => {
        if (err) {
          req.onSocket(socket, err);
          return;
        }

        setRequestSocket(this, req, socket);
      });
    } else {
      // We are over limit so we'll add it to the queue.
      this.requests[name] ||= [];

      // Used to create sockets for pending requests from different origin
      req[kRequestOptions] = options;
      // Used to capture the original async context.
      req[kRequestAsyncResource] = capture((fn) => fn());

      this.requests[name].push(req);
    }
  };

  Agent.prototype.createSocket = function createSocket(req, options, cb) {
    // Here the agent options will override per-request options.
    options = { __proto__: null, ...options, ...this.options };
    if (options.socketPath)
      options.path = options.socketPath;

    normalizeServerName(options, req);

    // Make sure per-request timeout is respected.
    const timeout = req.timeout || this.options.timeout || undefined;
    if (timeout) {
      options.timeout = timeout;
    }

    const name = this.getName(options);
    options._agentKey = name;

    options.encoding = null;

    const oncreate = once((err, s) => {
      if (err)
        return cb(err);
      this.sockets[name] ||= [];
      this.sockets[name].push(s);
      this.totalSocketCount++;
      installListeners(this, s, options);
      cb(null, s);
    });
    // When keepAlive is true, pass the related options to createConnection
    if (this.keepAlive) {
      options.keepAlive = this.keepAlive;
      options.keepAliveInitialDelay = this.keepAliveMsecs;
    }

    const newSocket = this.createConnection(options, oncreate);
    // In the case where we are proxying through a tunnel for HTTPS, only add
    // the socket to the pool and install/invoke the listeners after
    // the tunnel is successfully established, so that actual operations
    // on the socket all go through the tunnel. Errors emitted during
    // tunnel establishment will be handled in the createConnection method
    // in lib/https.js.
    if (newSocket)
      oncreate(null, newSocket);
  };

  function normalizeServerName(options, req) {
    if (!options.servername && options.servername !== '')
      options.servername = calculateServerName(options, req);
  }

  function calculateServerName(options, req) {
    let servername = options.host;
    const hostHeader = req.getHeader('host');
    if (hostHeader) {
      validateString(hostHeader, 'options.headers.host');

      // abc => abc
      // abc:123 => abc
      // [::1] => ::1
      // [::1]:123 => ::1
      if (hostHeader[0] === '[') {
        const index = hostHeader.indexOf(']');
        if (index === -1) {
          // Leading '[', but no ']'. Need to do something...
          servername = hostHeader;
        } else {
          servername = hostHeader.substring(1, index);
        }
      } else {
        servername = hostHeader.split(':', 1)[0];
      }
    }
    // Don't implicitly set invalid (IP) servernames.
    if (net.isIP(servername))
      servername = '';
    return servername;
  }

  function installListeners(agent, s, options) {
    function onFree() {
      agent.emit('free', s, options);
    }
    s.on('free', onFree);

    function onClose(err) {
      // This is the only place where sockets get removed from the Agent.
      // If you want to remove a socket from the pool, just close it.
      // All socket errors end in a close event anyway.
      agent.totalSocketCount--;
      agent.removeSocket(s, options);
    }
    s.on('close', onClose);

    function onTimeout() {

      // Destroy if in free list.
      // TODO(ronag): Always destroy, even if not in free list.
      const sockets = agent.freeSockets;
      if (Object.keys(sockets).some((name) => sockets[name].includes(s))) {
        return s.destroy();
      }
    }
    s.on('timeout', onTimeout);

    function onRemove() {
      // We need this function for cases like HTTP 'upgrade'
      // (defined by WebSockets) where we need to remove a socket from the
      // pool because it'll be locked up indefinitely
      agent.totalSocketCount--;
      agent.removeSocket(s, options);
      s.removeListener('close', onClose);
      s.removeListener('free', onFree);
      s.removeListener('timeout', onTimeout);
      s.removeListener('agentRemove', onRemove);
    }
    s.on('agentRemove', onRemove);

    if (agent[kOnKeylog]) {
      s.on('keylog', agent[kOnKeylog]);
    }
  }

  Agent.prototype.removeSocket = function removeSocket(s, options) {
    const name = this.getName(options);
    const sets = [this.sockets];

    // If the socket was destroyed, remove it from the free buffers too.
    if (!s.writable)
      sets.push(this.freeSockets);

    for (let sk = 0; sk < sets.length; sk++) {
      const sockets = sets[sk];

      if (sockets[name]) {
        const index = sockets[name].indexOf(s);
        if (index !== -1) {
          sockets[name].splice(index, 1);
          // Don't leak
          if (sockets[name].length === 0)
            delete sockets[name];
        }
      }
    }

    let req;
    if (this.requests[name]?.length) {
      req = this.requests[name][0];
    } else {
      // TODO(rickyes): this logic will not be FIFO across origins.
      // There might be older requests in a different origin, but
      // if the origin which releases the socket has pending requests
      // that will be prioritized.
      const keys = Object.keys(this.requests);
      for (let i = 0; i < keys.length; i++) {
        const prop = keys[i];
        // Check whether this specific origin is already at maxSockets
        if (this.sockets[prop]?.length) break;
        req = this.requests[prop][0];
        options = req[kRequestOptions];
        break;
      }
    }

    if (req && options) {
      req[kRequestOptions] = undefined;
      // If we have pending requests and a socket gets closed make a new one
      this.createSocket(req, options, (err, socket) => {
        if (err) {
          req.onSocket(null, err);
          return;
        }

        socket.emit('free');
      });
    }

  };

  Agent.prototype.keepSocketAlive = function keepSocketAlive(socket) {
    socket.setKeepAlive(true, this.keepAliveMsecs);
    socket.unref();

    let agentTimeout = this.options.timeout || 0;
    let canKeepSocketAlive = true;

    if (socket._httpMessage?.res) {
      const keepAliveHint = socket._httpMessage.res.headers['keep-alive'];

      if (keepAliveHint) {
        const hint = /^timeout=(\d+)/.exec(keepAliveHint)?.[1];

        if (hint) {
          // Let the timer expire before the announced timeout to reduce
          // the likelihood of ECONNRESET errors
          let serverHintTimeout = (parseInt(hint) * 1000) - this.agentKeepAliveTimeoutBuffer;
          serverHintTimeout = serverHintTimeout > 0 ? serverHintTimeout : 0;
          if (serverHintTimeout === 0) {
            // Cannot safely reuse the socket because the server timeout is
            // too short
            canKeepSocketAlive = false;
          } else if (serverHintTimeout < agentTimeout) {
            agentTimeout = serverHintTimeout;
          }
        }
      }
    }

    if (socket.timeout !== agentTimeout) {
      socket.setTimeout(agentTimeout);
    }

    return canKeepSocketAlive;
  };

  Agent.prototype.reuseSocket = function reuseSocket(socket, req) {
    socket.removeListener('error', freeSocketErrorListener);
    socket.removeListener('data', onFreeSocketData);
    req.reusedSocket = true;
    socket.ref();
  };

  Agent.prototype.destroy = function destroy() {
    const sets = [this.freeSockets, this.sockets];
    for (let s = 0; s < sets.length; s++) {
      const set = sets[s];
      const keys = Object.keys(set);
      for (let v = 0; v < keys.length; v++) {
        const setName = set[keys[v]];
        for (let n = 0; n < setName.length; n++) {
          setName[n].destroy();
        }
      }
    }
  };

  function setRequestSocket(agent, req, socket) {
    req.onSocket(socket);
    const agentTimeout = agent.options.timeout || 0;
    if (req.timeout === undefined || req.timeout === agentTimeout) {
      return;
    }
    socket.setTimeout(req.timeout);
  }

  // lib/_http_client.js
  const onClientRequestCreatedChannel = dc.channel('http.client.request.created');
  const onClientRequestStartChannel = dc.channel('http.client.request.start');
  const onClientRequestErrorChannel = dc.channel('http.client.request.error');
  const onClientResponseFinishChannel = dc.channel('http.client.response.finish');

  function emitErrorEvent(request, error) {
    if (onClientRequestErrorChannel.hasSubscribers) {
      onClientRequestErrorChannel.publish({
        request,
        error,
      });
    }
    request.emit('error', error);
  }

  const INVALID_PATH_REGEX = /[^\u0021-\u00ff]/;
  const kError = Symbol('kError');
  const kPath = Symbol('kPath');

  function validateHost(host, name) {
    if (host !== null && host !== undefined && typeof host !== 'string') {
      throw new ERR_INVALID_ARG_TYPE(`options.${name}`,
                                     ['string', 'undefined', 'null'],
                                     host);
    }
    return host;
  }

  function ClientRequest(input, options, cb) {
    OutgoingMessage.call(this);

    if (typeof input === 'string') {
      const urlStr = input;
      input = urlToHttpOptions(new URL(urlStr));
    } else if (isURL(input)) {
      // url.URL instance
      input = urlToHttpOptions(input);
    } else {
      cb = options;
      options = input;
      input = null;
    }

    if (typeof options === 'function') {
      cb = options;
      options = input || {};
    } else {
      options = Object.assign({ __proto__: null }, input, options);
    }

    // Propagate the user's highWaterMark to OutgoingMessage so that
    // _writeRaw() uses the correct threshold for writes buffered before
    // the socket connects (Path B).  Without this, the OutgoingMessage
    // defaults to 64 KB regardless of what the caller requested.
    if (options.highWaterMark != null) {
      this[kHighWaterMark] = options.highWaterMark;
    }

    let agent = options.agent;
    const defaultAgent = options._defaultAgent || agents.http;
    if (agent === false) {
      agent = new defaultAgent.constructor();
    } else if (agent === null || agent === undefined) {
      if (typeof options.createConnection !== 'function') {
        agent = defaultAgent;
      }
      // Explicitly pass through this statement as agent will not be used
      // when createConnection is provided.
    } else if (typeof agent.addRequest !== 'function') {
      throw new ERR_INVALID_ARG_TYPE('options.agent',
                                     ['Agent-like Object', 'undefined', 'false'],
                                     agent);
    }
    this.agent = agent;

    const protocol = options.protocol || defaultAgent.protocol;
    let expectedProtocol = defaultAgent.protocol;
    if (this.agent?.protocol)
      expectedProtocol = this.agent.protocol;

    if (options.path) {
      const path = String(options.path);
      if (INVALID_PATH_REGEX.test(path)) {
        throw new ERR_UNESCAPED_CHARACTERS('Request path');
      }
    }

    if (protocol !== expectedProtocol) {
      throw new ERR_INVALID_PROTOCOL(protocol, expectedProtocol);
    }

    const defaultPort = options.defaultPort ||
                      (this.agent?.defaultPort);

    const optsWithoutSignal = { __proto__: null, ...options };

    const port = optsWithoutSignal.port = options.port || defaultPort || 80;
    const host = optsWithoutSignal.host = validateHost(options.hostname, 'hostname') ||
                                          validateHost(options.host, 'host') || 'localhost';

    const setHost = options.setHost !== undefined ?
      Boolean(options.setHost) :
      options.setDefaultHeaders !== false;

    this._removedConnection = options.setDefaultHeaders === false;
    this._removedContLen = options.setDefaultHeaders === false;
    this._removedTE = options.setDefaultHeaders === false;

    this.socketPath = options.socketPath;

    if (options.timeout !== undefined)
      this.timeout = getTimerDuration(options.timeout, 'timeout');

    const signal = options.signal;
    if (signal) {
      addAbortSignal(signal, this);
      delete optsWithoutSignal.signal;
    }
    let method = options.method;
    if (method != null) {
      validateString(method, 'options.method');
    }

    if (method) {
      if (!checkIsHttpToken(method)) {
        throw new ERR_INVALID_HTTP_TOKEN('Method', method);
      }
      method = this.method = method.toUpperCase();
    } else {
      method = this.method = 'GET';
    }

    const maxHeaderSize = options.maxHeaderSize;
    if (maxHeaderSize !== undefined)
      validateInteger(maxHeaderSize, 'maxHeaderSize', 0);
    this.maxHeaderSize = maxHeaderSize;

    const insecureHTTPParser = options.insecureHTTPParser;
    if (insecureHTTPParser !== undefined) {
      validateBoolean(insecureHTTPParser, 'options.insecureHTTPParser');
    }

    this.insecureHTTPParser = insecureHTTPParser;

    const httpValidation = options.httpValidation;
    if (httpValidation !== undefined) {
      validateOneOf(httpValidation, 'options.httpValidation',
                    ['strict', 'relaxed', 'insecure']);
      if (insecureHTTPParser !== undefined) {
        throw new ERR_INVALID_ARG_VALUE(
          'options.httpValidation',
          httpValidation,
          'cannot be used together with options.insecureHTTPParser',
        );
      }
    }

    this.httpValidation = httpValidation;

    if (options.joinDuplicateHeaders !== undefined) {
      validateBoolean(options.joinDuplicateHeaders, 'options.joinDuplicateHeaders');
    }

    this.joinDuplicateHeaders = options.joinDuplicateHeaders;

    this[kPath] = options.path || '/';
    if (cb) {
      this.once('response', cb);
    }

    if (method === 'GET' ||
        method === 'HEAD' ||
        method === 'DELETE' ||
        method === 'OPTIONS' ||
        method === 'TRACE' ||
        method === 'CONNECT') {
      this.useChunkedEncodingByDefault = false;
    } else {
      this.useChunkedEncodingByDefault = true;
    }

    this._ended = false;
    this.res = null;
    this.aborted = false;
    this.timeoutCb = null;
    this.upgradeOrConnect = false;
    this.parser = null;
    this.maxHeadersCount = null;
    this.reusedSocket = false;
    this.host = host;
    this.protocol = protocol;

    if (this.agent) {
      // If there is an agent we should default to Connection:keep-alive,
      // but only if the Agent will actually reuse the connection!
      // If it's not a keepAlive agent, and the maxSockets==Infinity, then
      // there's never a case where this socket will actually be reused
      if (!this.agent.keepAlive && !Number.isFinite(this.agent.maxSockets)) {
        this._last = true;
        this.shouldKeepAlive = false;
      } else {
        this._last = false;
        this.shouldKeepAlive = true;
      }
    }

    let hostHeaderFromOptions = host;
    // For the Host header, ensure that IPv6 addresses are enclosed
    // in square brackets, as defined by URI formatting
    // https://tools.ietf.org/html/rfc3986#section-3.2.2
    const posColon = hostHeaderFromOptions.indexOf(':');
    if (posColon !== -1 &&
        hostHeaderFromOptions.includes(':', posColon + 1) &&
        hostHeaderFromOptions.charCodeAt(0) !== 91/* '[' */) {
      hostHeaderFromOptions = `[${hostHeaderFromOptions}]`;
    }
    if (port && +port !== defaultPort) {
      hostHeaderFromOptions += ':' + port;
    }
    const headersArray = Array.isArray(options.headers);
    if (!headersArray) {
      if (options.headers) {
        const keys = Object.keys(options.headers);
        // Retain for(;;) loop for performance reasons
        // Refs: https://github.com/nodejs/node/pull/30958
        for (let i = 0; i < keys.length; i++) {
          const key = keys[i];
          this.setHeader(key, options.headers[key]);
        }
      }

      if (host && !this.getHeader('host') && setHost) {
        this.setHeader('Host', hostHeaderFromOptions);
      }

      if (options.auth && !this.getHeader('Authorization')) {
        this.setHeader('Authorization', 'Basic ' +
                       Buffer.from(options.auth).toString('base64'));
      }

      if (this.getHeader('expect')) {
        if (this._header) {
          throw new ERR_HTTP_HEADERS_SENT('render');
        }

        this._storeHeader(this.method + ' ' + this.path + ' HTTP/1.1\r\n',
                          this[kOutHeaders]);
      } else {
      }
    } else {
      this._storeHeader(this.method + ' ' + this.path + ' HTTP/1.1\r\n',
                        options.headers);
    }

    this[kUniqueHeaders] = parseUniqueHeadersOption(options.uniqueHeaders);

    // initiate connection
    if (this.agent) {
      this.agent.addRequest(this, optsWithoutSignal);
    } else {
      // No agent, default to Connection:close.
      this._last = true;
      this.shouldKeepAlive = false;
      let opts = optsWithoutSignal;
      if (opts.path || opts.socketPath) {
        opts = { ...optsWithoutSignal };
        if (opts.socketPath) {
          opts.path = opts.socketPath;
        } else {
          opts.path &&= undefined;
        }
      }
      if (typeof opts.createConnection === 'function') {
        const oncreate = once((err, socket) => {
          if (err) {
            nextTick(() => emitErrorEvent(this, err));
          } else {
            this.onSocket(socket);
          }
        });

        try {
          const newSocket = opts.createConnection(opts, oncreate);
          if (newSocket) {
            oncreate(null, newSocket);
          }
        } catch (err) {
          oncreate(err);
        }
      } else {
        this.onSocket(net.createConnection(opts));
      }
    }
    if (onClientRequestCreatedChannel.hasSubscribers) {
      onClientRequestCreatedChannel.publish({
        request: this,
      });
    }
  }
  Object.setPrototypeOf(ClientRequest.prototype, OutgoingMessage.prototype);
  Object.setPrototypeOf(ClientRequest, OutgoingMessage);

  Object.defineProperty(ClientRequest.prototype, 'path', {
    __proto__: null,
    get() {
      return this[kPath];
    },
    set(value) {
      const path = String(value);
      if (INVALID_PATH_REGEX.test(path)) {
        throw new ERR_UNESCAPED_CHARACTERS('Request path');
      }
      this[kPath] = path;
    },
    configurable: true,
    enumerable: true,
  });

  ClientRequest.prototype._finish = function _finish() {
    OutgoingMessage.prototype._finish.call(this);
    if (onClientRequestStartChannel.hasSubscribers) {
      onClientRequestStartChannel.publish({
        request: this,
      });
    }
  };

  ClientRequest.prototype._implicitHeader = function _implicitHeader() {
    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('render');
    }
    this._storeHeader(this.method + ' ' + this.path + ' HTTP/1.1\r\n',
                      this[kOutHeaders]);
  };

  ClientRequest.prototype.abort = function abort() {
    if (this.aborted) {
      return;
    }
    this.aborted = true;
    nextTick(emitAbortNT, this);
    this.destroy();
  };

  ClientRequest.prototype.destroy = function destroy(err) {
    if (this.destroyed) {
      return this;
    }
    this.destroyed = true;

    // If we're aborting, we don't care about any more response data.
    if (this.res) {
      this.res._dump();
    }

    // Nothing left to cancel: the request was fully sent and the response was
    // fully received. Destroying the socket here would emit an error on a
    // socket that is already being released to the agent, at which point
    // socketErrorListener has been removed and nothing would handle it.
    if (this.writableFinished && this.res?.complete) {
      return this;
    }

    this[kError] = err;
    this.socket?.destroy(err);

    return this;
  };

  function emitAbortNT(req) {
    req.emit('abort');
  }

  function ondrain() {
    const msg = this._httpMessage;
    if (msg && !msg.finished && msg[kNeedDrain]) {
      msg[kNeedDrain] = false;
      msg.emit('drain');
    }
  }

  function socketCloseListener() {
    const socket = this;
    const req = socket._httpMessage;

    // NOTE: It's important to get parser here, because it could be freed by
    // the `responseOnData`.
    const parser = socket.parser;
    const res = req.res;

    req.destroyed = true;
    if (res) {
      // Socket closed before we emitted 'end' below.
      if (!res.complete) {
        res.destroy(connReset('aborted'));
      }
      req._closed = true;
      req.emit('close');
      if (!res.aborted && res.readable) {
        res.push(null);
      }
    } else {
      if (!req.socket._hadError) {
        // This socket error fired before we started to
        // receive a response. The error needs to
        // fire on the request.
        req.socket._hadError = true;
        emitErrorEvent(req, connReset('socket hang up'));
      }
      req._closed = true;
      req.emit('close');
    }

    // Too bad.  That output wasn't getting written.
    // This is pretty terrible that it doesn't raise an error.
    // Fixed better in v0.10
    if (req.outputData)
      req.outputData.length = 0;

    if (parser) {
      parser.finish();
      freeParser(parser, req, socket);
    }
  }

  function socketErrorListener(err) {
    const socket = this;
    const req = socket._httpMessage;

    if (req) {
      // For Safety. Some additional errors might fire later on
      // and we need to make sure we don't double-fire the error event.
      socket._hadError = true;
      emitErrorEvent(req, err);
    }

    const parser = socket.parser;
    if (parser) {
      parser.finish();
      freeParser(parser, req, socket);
    }

    // Ensure that no further data will come out of the socket
    socket.removeListener('data', responseOnData);
    socket.removeListener('end', responseOnSocketEnd);
    socket.destroy();
  }

  function responseOnSocketEnd() {
    const socket = this;
    const req = this._httpMessage;
    const parser = this.parser;

    if (!req.res && !req.socket._hadError) {
      // If we don't have a response then we know that the socket
      // ended prematurely and we need to emit an error on the request.
      req.socket._hadError = true;
      emitErrorEvent(req, connReset('socket hang up'));
    }
    if (parser) {
      parser.finish();
      freeParser(parser, req, socket);
    }
    socket.destroy();
  }

  function responseOnData(d) {
    const socket = this;
    const req = this._httpMessage;
    const parser = this.parser;

    assert(parser && parser.socket === socket);

    const ret = parser.execute(d);
    if (ret instanceof Error) {
      prepareError(ret, parser, d);
      freeParser(parser, req, socket);
      socket.removeListener('data', responseOnData);
      socket.removeListener('end', responseOnSocketEnd);
      socket.destroy();
      req.socket._hadError = true;
      emitErrorEvent(req, ret);
    } else if (parser.incoming?.upgrade) {
      // Upgrade (if status code 101) or CONNECT
      const bytesParsed = ret;
      const res = parser.incoming;
      req.res = res;

      socket.removeListener('data', responseOnData);
      socket.removeListener('end', responseOnSocketEnd);
      socket.removeListener('drain', ondrain);

      if (req.timeoutCb) socket.removeListener('timeout', req.timeoutCb);
      socket.removeListener('timeout', responseOnTimeout);

      parser.finish();
      freeParser(parser, req, socket);

      const bodyHead = d.slice(bytesParsed, d.length);

      const eventName = req.method === 'CONNECT' ? 'connect' : 'upgrade';
      if (req.listenerCount(eventName) > 0) {
        req.upgradeOrConnect = true;

        // detach the socket
        socket.emit('agentRemove');
        socket.removeListener('close', socketCloseListener);
        socket.removeListener('error', socketErrorListener);

        socket._httpMessage = null;
        socket.readableFlowing = null;

        req.emit(eventName, res, socket, bodyHead);
        req.destroyed = true;
        req._closed = true;
        req.emit('close');
      } else {
        // Requested Upgrade or used CONNECT method, but have no handler.
        socket.destroy();
      }
    } else if (parser.incoming?.complete &&
               // When the status code is informational (100, 102-199),
               // the server will send a final response after this client
               // sends a request body, so we must not free the parser.
               // 101 (Switching Protocols) and all other status codes
               // should be processed normally.
               !statusIsInformational(parser.incoming.statusCode)) {
      socket.removeListener('data', responseOnData);
      socket.removeListener('end', responseOnSocketEnd);
      socket.removeListener('drain', ondrain);
      freeParser(parser, req, socket);
    }
  }

  function statusIsInformational(status) {
    // 100 (Continue)    RFC7231 Section 6.2.1
    // 102 (Processing)  RFC2518
    // 103 (Early Hints) RFC8297
    // 104-199 (Unassigned)
    return (status < 200 && status >= 100 && status !== 101);
  }

  // client
  function parserOnIncomingClient(res, shouldKeepAlive) {
    const socket = this.socket;
    const req = socket._httpMessage;

    if (req.res) {
      // We already have a response object, this means the server
      // sent a double response.
      socket.destroy();
      if (socket.parser) {
        // https://github.com/nodejs/node/issues/60025
        // Now, parser.incoming is pointed to the new IncomingMessage,
        // we need to rewrite it to the first one and skip all the pending IncomingMessage
        socket.parser.incoming = req.res;
        socket.parser.incoming[kSkipPendingData] = true;
      }
      return 0;
    }
    req.res = res;

    // Skip body and treat as Upgrade.
    if (res.upgrade)
      return 2;

    // Responses to CONNECT request is handled as Upgrade.
    const method = req.method;
    if (method === 'CONNECT') {
      res.upgrade = true;
      return 2;  // Skip body and treat as Upgrade.
    }

    if (statusIsInformational(res.statusCode)) {
      // Restart the parser, as this is a 1xx informational message.
      req.res = null; // Clear res so that we don't hit double-responses.
      // Maintain compatibility by sending 100-specific events
      if (res.statusCode === 100) {
        req.emit('continue');
      }
      // Send information events to all 1xx responses except 101 Upgrade.
      req.emit('information', {
        statusCode: res.statusCode,
        statusMessage: res.statusMessage,
        httpVersion: res.httpVersion,
        httpVersionMajor: res.httpVersionMajor,
        httpVersionMinor: res.httpVersionMinor,
        headers: res.headers,
        rawHeaders: res.rawHeaders,
      });

      return 1;  // Skip body but don't treat as Upgrade.
    }

    if (req.shouldKeepAlive && !shouldKeepAlive && !req.upgradeOrConnect) {
      // Server MUST respond with Connection:keep-alive for us to enable it.
      // If we've been upgraded (via WebSockets) we also shouldn't try to
      // keep the connection open.
      req.shouldKeepAlive = false;
    }

    if (onClientResponseFinishChannel.hasSubscribers) {
      onClientResponseFinishChannel.publish({
        request: req,
        response: res,
      });
    }
    req.res = res;
    res.req = req;

    // Add our listener first, so that we guarantee socket cleanup
    res.on('end', responseOnEnd);
    req.on('finish', requestOnFinish);
    socket.on('timeout', responseOnTimeout);

    // If the user did not listen for the 'response' event, then they
    // can't possibly read the data, so we ._dump() it into the void
    // so that the socket doesn't hang there in a paused state.
    if (req.aborted || !req.emit('response', res))
      res._dump();

    if (method === 'HEAD')
      return 1;  // Skip body but don't treat as Upgrade.

    if (res.statusCode === 304) {
      res.complete = true;
      return 1; // Skip body as there won't be any
    }

    return 0;  // No special treatment.
  }

  // client
  function responseKeepAlive(req) {
    const socket = req.socket;

    if (req.timeoutCb) {
      socket.setTimeout(0, req.timeoutCb);
      req.timeoutCb = null;
    }
    socket.removeListener('close', socketCloseListener);
    socket.removeListener('error', socketErrorListener);
    socket.removeListener('data', responseOnData);
    socket.removeListener('end', responseOnSocketEnd);

    // TODO(ronag): Between here and emitFreeNT the socket
    // has no 'error' handler.

    // Mark this socket as available, AFTER user-added end
    // handlers have a chance to run.
    nextTick(emitFreeNT, req);

    req.destroyed = true;
    if (req.res) {
      // Detach socket from IncomingMessage to avoid destroying the freed
      // socket in IncomingMessage.destroy().
      req.res.socket = null;
    }
  }

  function responseOnEnd() {
    const req = this.req;
    const socket = req.socket;

    this[kDetachAbortSignal]();

    if (socket) {
      if (req.timeoutCb) socket.removeListener('timeout', emitRequestTimeout);
      socket.removeListener('timeout', responseOnTimeout);
    }

    req._ended = true;

    if (!req.shouldKeepAlive) {
      if (socket.writable) {
        if (typeof socket.destroySoon === 'function')
          socket.destroySoon();
        else
          socket.end();
      }
      assert(!socket.writable);
    } else if (req.writableFinished && !this.aborted) {
      assert(req.finished);
      // We can assume `req.finished` means all data has been written since:
      // - `'responseOnEnd'` means we have been assigned a socket.
      // - when we have a socket we write directly to it without buffering.
      // - `req.finished` means `end()` has been called and no further data.
      //   can be written
      // In addition, `req.writableFinished` means all data written has been
      // accepted by the kernel. (i.e. the `req.socket` is drained).Without
      // this constraint, we may assign a non drained socket to a request.
      responseKeepAlive(req);
    }
  }

  function responseOnTimeout() {
    const req = this._httpMessage;
    if (!req) return;
    const res = req.res;
    if (!res) return;
    res.emit('timeout');
  }

  // This function is necessary in the case where we receive the entire response
  // from the server before we finish sending out the request.
  function requestOnFinish() {
    const req = this;

    // If the response ends before this request finishes writing, `responseOnEnd()`
    // already released the socket. When `finish` fires later, that socket may
    // belong to a different request, so only call `responseKeepAlive()` when the
    // original request is still alive (`!req.destroyed`).
    if (req.shouldKeepAlive && req._ended && !req.destroyed)
      responseKeepAlive(req);
  }

  function emitFreeNT(req) {
    req._closed = true;
    req.emit('close');
    if (req.socket) {
      req.socket.emit('free');
    }
  }

  function tickOnSocket(req, socket) {
    const parser = parsers.alloc();
    req.socket = socket;
    const lenientFlags = calculateLenientFlags(req.httpValidation, req.insecureHTTPParser);
    parser.initialize(HTTPParser.RESPONSE, undefined, req.maxHeaderSize || 0, lenientFlags);
    parser.socket = socket;
    parser.outgoing = req;
    req.parser = parser;

    socket.parser = parser;
    socket._httpMessage = req;

    // Propagate headers limit from request object to parser
    if (typeof req.maxHeadersCount === 'number') {
      parser.maxHeaderPairs = req.maxHeadersCount << 1;
    }

    parser.joinDuplicateHeaders = req.joinDuplicateHeaders;

    parser.onIncoming = parserOnIncomingClient;
    socket.on('data', responseOnData);
    socket.on('end', responseOnSocketEnd);
    socket.on('close', socketCloseListener);
    socket.on('drain', ondrain);

    if (
      req.timeout !== undefined ||
      (req.agent?.options?.timeout)
    ) {
      listenSocketTimeout(req);
    }
    req.emit('socket', socket);
  }

  function emitRequestTimeout() {
    const req = this._httpMessage;
    if (req) {
      req.emit('timeout');
    }
  }

  function listenSocketTimeout(req) {
    if (req.timeoutCb) {
      return;
    }
    // Set timeoutCb so it will get cleaned up on request end.
    req.timeoutCb = emitRequestTimeout;
    // Delegate socket timeout event.
    if (req.socket) {
      req.socket.once('timeout', emitRequestTimeout);
    } else {
      req.on('socket', (socket) => {
        socket.once('timeout', emitRequestTimeout);
      });
    }
  }

  ClientRequest.prototype.onSocket = function onSocket(socket, err) {
    // Attach the error listener synchronously so that any errors emitted on
    // the socket before onSocketNT runs (e.g. from a blocklist check or other
    // next-tick error) are forwarded to the request and can be caught by the
    // user's error handler. socketErrorListener requires socket._httpMessage
    // to be set so we set it here too.
    if (socket && !err) {
      socket._httpMessage = this;
      socket.on('error', socketErrorListener);
    }
    nextTick(onSocketNT, this, socket, err);
  };

  function onSocketNT(req, socket, err) {
    if (req.destroyed || err) {
      req.destroyed = true;

      function _destroy(req, err) {
        if (!req.aborted && !err) {
          err = connReset('socket hang up');
        }
        // Skip if the error was already emitted by the early socketErrorListener.
        if (err && !socket?._hadError) {
          emitErrorEvent(req, err);
        }
        req._closed = true;
        req.emit('close');
      }

      if (socket) {
        if (!err && req.agent && !socket.destroyed) {
          socket.emit('free');
          socket.removeListener('error', socketErrorListener);
        } else {
          finished(socket.destroy(err || req[kError]), (er) => {
            if (er?.code === 'ERR_STREAM_PREMATURE_CLOSE') {
              er = null;
            }
            _destroy(req, er || err);
          });
          return;
        }
      }

      _destroy(req, err || req[kError]);
    } else {
      tickOnSocket(req, socket);
      req._flush();
    }
  }

  ClientRequest.prototype._deferToConnect = _deferToConnect;
  function _deferToConnect(method, arguments_) {
    // This function is for calls that need to happen once the socket is
    // assigned to this request and writable. It's an important promisy
    // thing for all the socket calls that happen either now
    // (when a socket is assigned) or in the future (when a socket gets
    // assigned out of the pool and is eventually writable).

    const callSocketMethod = () => {
      if (method)
        Reflect.apply(this.socket[method], this.socket, arguments_);
    };

    const onSocket = () => {
      if (this.socket.writable) {
        callSocketMethod();
      } else {
        this.socket.once('connect', callSocketMethod);
      }
    };

    if (!this.socket) {
      this.once('socket', onSocket);
    } else {
      onSocket();
    }
  }

  ClientRequest.prototype.setTimeout = function setTimeout(msecs, callback) {
    if (this._ended) {
      return this;
    }

    listenSocketTimeout(this);
    msecs = getTimerDuration(msecs, 'msecs');
    if (callback) this.once('timeout', callback);

    if (this.socket) {
      setSocketTimeout(this.socket, msecs);
    } else {
      this.once('socket', (sock) => setSocketTimeout(sock, msecs));
    }

    return this;
  };

  function setSocketTimeout(sock, msecs) {
    if (sock.connecting) {
      sock.once('connect', function() {
        sock.setTimeout(msecs);
      });
    } else {
      sock.setTimeout(msecs);
    }
  }

  ClientRequest.prototype.setNoDelay = function setNoDelay(noDelay) {
    this._deferToConnect('setNoDelay', [noDelay]);
  };

  ClientRequest.prototype.setSocketKeepAlive =
      function setSocketKeepAlive(enable, initialDelay) {
        this._deferToConnect('setKeepAlive', [enable, initialDelay]);
      };

  ClientRequest.prototype.clearTimeout = function clearTimeout(cb) {
    this.setTimeout(0, cb);
  };

  // lib/_http_server.js
  const onRequestStartChannel = dc.channel('http.server.request.start');
  const onResponseCreatedChannel = dc.channel('http.server.response.created');
  const onResponseFinishChannel = dc.channel('http.server.response.finish');

  const kServerResponse = Symbol('ServerResponse');

  const kOptimizeEmptyRequests = Symbol('OptimizeEmptyRequestsOption');

  const kConnections = Symbol('http.server.connections');
  const kConnectionsCheckingInterval = Symbol('http.server.connectionsCheckingInterval');

  function ServerResponse(req, options) {
    OutgoingMessage.call(this, options);

    if (req.method === 'HEAD') this._hasBody = false;

    this.req = req;
    this.sendDate = true;
    this._sent100 = false;
    this._expect_continue = false;

    if (req.httpVersionMajor < 1 || req.httpVersionMinor < 1) {
      this.useChunkedEncodingByDefault = RE_TE_CHUNKED.test(req.headers.te);
      this.shouldKeepAlive = false;
    }

    if (onResponseCreatedChannel.hasSubscribers) {
      onResponseCreatedChannel.publish({
        request: req,
        response: this,
      });
    }
  }
  Object.setPrototypeOf(ServerResponse.prototype, OutgoingMessage.prototype);
  Object.setPrototypeOf(ServerResponse, OutgoingMessage);

  ServerResponse.prototype.statusCode = 200;
  ServerResponse.prototype.statusMessage = undefined;

  function onServerResponseClose() {
    // A 'close' listener may already have detached this socket.
    if (this._httpMessage) {
      emitCloseNT(this._httpMessage);
    }
  }

  ServerResponse.prototype.assignSocket = function assignSocket(socket) {
    if (socket._httpMessage) {
      throw new ERR_HTTP_SOCKET_ASSIGNED();
    }
    socket._httpMessage = this;
    socket.on('close', onServerResponseClose);
    this.socket = socket;
    this.emit('socket', socket);
    this._flush();
  };

  ServerResponse.prototype.detachSocket = function detachSocket(socket) {
    assert(socket._httpMessage === this);
    socket.removeListener('close', onServerResponseClose);
    socket._httpMessage = null;
    this.socket = null;
  };

  ServerResponse.prototype.writeInformation = function writeInformation(
    statusCode, headers, cb) {
    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('write');
    }

    validateInteger(statusCode, 'statusCode', 100, 199);
    if (statusCode === 101) {
      throw new ERR_HTTP_INVALID_STATUS_CODE(statusCode);
    }

    const statusMessage = STATUS_CODES[statusCode] || 'unknown';
    let head = `HTTP/1.1 ${statusCode} ${statusMessage}\r\n`;

    const lenient = this._isLenientHeaderValidation();
    if (headers !== undefined && headers !== null) {
      if (Array.isArray(headers)) {
        if (headers.length && Array.isArray(headers[0])) {
          for (let i = 0; i < headers.length; i++) {
            const entry = headers[i];
            head += processInformationHeader(entry[0], entry[1], lenient);
          }
        } else {
          if (headers.length % 2 !== 0) {
            throw new ERR_INVALID_ARG_VALUE('headers', headers);
          }
          for (let i = 0; i < headers.length; i += 2) {
            head += processInformationHeader(headers[i], headers[i + 1], lenient);
          }
        }
      } else {
        validateObject(headers, 'headers');
        const keys = Object.keys(headers);
        for (let i = 0; i < keys.length; i++) {
          const key = keys[i];
          head += processInformationHeader(key, headers[key], lenient);
        }
      }
    }

    head += '\r\n';

    return this._writeRaw(head, 'ascii', cb);
  };

  function processInformationHeader(name, value, lenient) {
    validateHeaderName(name);
    validateHeaderValue(name, value, lenient);
    return `${name}: ${value}\r\n`;
  }

  ServerResponse.prototype.writeContinue = function writeContinue(cb) {
    this.writeInformation(100, null, cb);
    this._sent100 = true;
  };

  ServerResponse.prototype.writeProcessing = function writeProcessing(cb) {
    this.writeInformation(102, null, cb);
  };

  ServerResponse.prototype.writeEarlyHints = function writeEarlyHints(hints, cb) {
    validateObject(hints, 'hints');

    if (hints.link === null || hints.link === undefined) {
      return;
    }

    const link = validateLinkHeaderValue(hints.link);

    if (link.length === 0) {
      return;
    }

    if (checkInvalidHeaderChar(link)) {
      throw new ERR_INVALID_CHAR('header content', 'Link');
    }

    const headers = { __proto__: null, Link: link };
    const keys = Object.keys(hints);
    for (let i = 0; i < keys.length; i++) {
      const key = keys[i];
      if (key !== 'link') {
        headers[key] = hints[key];
      }
    }

    this.writeInformation(103, headers, cb);
  };

  ServerResponse.prototype._implicitHeader = function _implicitHeader() {
    this.writeHead(this.statusCode);
  };

  ServerResponse.prototype.writeHead = writeHead;
  function writeHead(statusCode, reason, obj) {

    if (this._header) {
      throw new ERR_HTTP_HEADERS_SENT('write');
    }

    const originalStatusCode = statusCode;

    statusCode |= 0;
    if (statusCode < 100 || statusCode > 999) {
      throw new ERR_HTTP_INVALID_STATUS_CODE(originalStatusCode);
    }

    if (typeof reason === 'string') {
      // writeHead(statusCode, reasonPhrase[, headers])
      this.statusMessage = reason;
    } else {
      // writeHead(statusCode[, headers])
      this.statusMessage ||= STATUS_CODES[statusCode] || 'unknown';
      obj ??= reason;
    }
    this.statusCode = statusCode;

    let headers;
    if (this[kOutHeaders]) {
      // Slow-case: when progressive API and header fields are passed.
      let k;
      if (Array.isArray(obj)) {
        if (obj.length % 2 !== 0) {
          throw new ERR_INVALID_ARG_VALUE('headers', obj);
        }

        // Headers in obj should override previous headers but still
        // allow explicit duplicates. To do so, we first remove any
        // existing conflicts, then use appendHeader.

        for (let n = 0; n < obj.length; n += 2) {
          k = obj[n + 0];
          this.removeHeader(k);
        }

        for (let n = 0; n < obj.length; n += 2) {
          k = obj[n + 0];
          if (k) this.appendHeader(k, obj[n + 1]);
        }
      } else if (obj) {
        const keys = Object.keys(obj);
        // Retain for(;;) loop for performance reasons
        // Refs: https://github.com/nodejs/node/pull/30958
        for (let i = 0; i < keys.length; i++) {
          k = keys[i];
          if (k) this.setHeader(k, obj[k]);
        }
      }
      // Only progressive api is used
      headers = this[kOutHeaders];
    } else {
      // Only writeHead() called
      headers = obj;
    }

    if (checkInvalidHeaderChar(this.statusMessage))
      throw new ERR_INVALID_CHAR('statusMessage');

    const statusLine = `HTTP/1.1 ${statusCode} ${this.statusMessage}\r\n`;

    if (statusCode === 204 || statusCode === 304 ||
        (statusCode >= 100 && statusCode <= 199)) {
      // RFC 2616, 10.2.5:
      // The 204 response MUST NOT include a message-body, and thus is always
      // terminated by the first empty line after the header fields.
      // RFC 2616, 10.3.5:
      // The 304 response MUST NOT contain a message-body, and thus is always
      // terminated by the first empty line after the header fields.
      // RFC 2616, 10.1 Informational 1xx:
      // This class of status code indicates a provisional response,
      // consisting only of the Status-Line and optional headers, and is
      // terminated by an empty line.
      this._hasBody = false;
    }

    // Don't keep alive connections where the client expects 100 Continue
    // but we sent a final status; they may put extra bytes on the wire.
    if (this._expect_continue && !this._sent100) {
      this.shouldKeepAlive = false;
    }

    this._storeHeader(statusLine, headers);

    return this;
  }

  // Docs-only deprecated: DEP0063
  ServerResponse.prototype.writeHeader = ServerResponse.prototype.writeHead;

  function storeHTTPOptions(options) {
    this[kIncomingMessage] = options.IncomingMessage || IncomingMessage;
    this[kServerResponse] = options.ServerResponse || ServerResponse;

    const maxHeaderSize = options.maxHeaderSize;
    if (maxHeaderSize !== undefined)
      validateInteger(maxHeaderSize, 'maxHeaderSize', 0);
    this.maxHeaderSize = maxHeaderSize;

    const optimizeEmptyRequests = options.optimizeEmptyRequests;
    if (optimizeEmptyRequests !== undefined)
      validateBoolean(optimizeEmptyRequests, 'options.optimizeEmptyRequests');
    this[kOptimizeEmptyRequests] = optimizeEmptyRequests || false;

    const insecureHTTPParser = options.insecureHTTPParser;
    if (insecureHTTPParser !== undefined)
      validateBoolean(insecureHTTPParser, 'options.insecureHTTPParser');
    this.insecureHTTPParser = insecureHTTPParser;

    const httpValidation = options.httpValidation;
    if (httpValidation !== undefined) {
      validateOneOf(httpValidation, 'options.httpValidation',
                    ['strict', 'relaxed', 'insecure']);
      if (insecureHTTPParser !== undefined) {
        throw new ERR_INVALID_ARG_VALUE(
          'options.httpValidation',
          httpValidation,
          'cannot be used together with options.insecureHTTPParser',
        );
      }
    }
    this.httpValidation = httpValidation;

    const requestTimeout = options.requestTimeout;
    if (requestTimeout !== undefined) {
      validateInteger(requestTimeout, 'requestTimeout', 0);
      this.requestTimeout = requestTimeout;
    } else {
      this.requestTimeout = 300_000; // 5 minutes
    }

    const headersTimeout = options.headersTimeout;
    if (headersTimeout !== undefined) {
      validateInteger(headersTimeout, 'headersTimeout', 0);
      this.headersTimeout = headersTimeout;
    } else {
      this.headersTimeout = Math.min(60_000, this.requestTimeout); // Minimum between 60 seconds or requestTimeout
    }

    if (this.requestTimeout > 0 && this.headersTimeout > 0 && this.headersTimeout > this.requestTimeout) {
      throw new ERR_OUT_OF_RANGE('headersTimeout', '<= requestTimeout', headersTimeout);
    }

    const keepAliveTimeout = options.keepAliveTimeout;
    if (keepAliveTimeout !== undefined) {
      validateInteger(keepAliveTimeout, 'keepAliveTimeout', 0);
      this.keepAliveTimeout = keepAliveTimeout;
    } else {
      this.keepAliveTimeout = 5_000; // 5 seconds;
    }

    const keepAliveTimeoutBuffer = options.keepAliveTimeoutBuffer;
    if (keepAliveTimeoutBuffer !== undefined) {
      validateInteger(keepAliveTimeoutBuffer, 'keepAliveTimeoutBuffer', 0);
      this.keepAliveTimeoutBuffer = keepAliveTimeoutBuffer;
    } else {
      this.keepAliveTimeoutBuffer = 1000;
    }

    const connectionsCheckingInterval = options.connectionsCheckingInterval;
    if (connectionsCheckingInterval !== undefined) {
      validateInteger(connectionsCheckingInterval, 'connectionsCheckingInterval', 0);
      this.connectionsCheckingInterval = connectionsCheckingInterval;
    } else {
      this.connectionsCheckingInterval = 30_000; // 30 seconds
    }

    const requireHostHeader = options.requireHostHeader;
    if (requireHostHeader !== undefined) {
      validateBoolean(requireHostHeader, 'options.requireHostHeader');
      this.requireHostHeader = requireHostHeader;
    } else {
      this.requireHostHeader = true;
    }

    const joinDuplicateHeaders = options.joinDuplicateHeaders;
    if (joinDuplicateHeaders !== undefined) {
      validateBoolean(joinDuplicateHeaders, 'options.joinDuplicateHeaders');
    }
    this.joinDuplicateHeaders = joinDuplicateHeaders;

    const rejectNonStandardBodyWrites = options.rejectNonStandardBodyWrites;
    if (rejectNonStandardBodyWrites !== undefined) {
      validateBoolean(rejectNonStandardBodyWrites, 'options.rejectNonStandardBodyWrites');
      this.rejectNonStandardBodyWrites = rejectNonStandardBodyWrites;
    } else {
      this.rejectNonStandardBodyWrites = false;
    }

    const shouldUpgradeCallback = options.shouldUpgradeCallback;
    if (shouldUpgradeCallback !== undefined) {
      validateFunction(shouldUpgradeCallback, 'options.shouldUpgradeCallback');
      this.shouldUpgradeCallback = shouldUpgradeCallback;
    } else {
      this.shouldUpgradeCallback = function() {
        return this.listenerCount('upgrade') > 0;
      };
    }
  }

  function setupConnectionsTracking() {
    // Start connection handling
    this[kConnections] ||= new ConnectionsList();

    if (this[kConnectionsCheckingInterval]) {
      clear(this[kConnectionsCheckingInterval]);
    }
    // This checker is started without checking whether any headersTimeout or requestTimeout is non zero
    // otherwise it would not be started if such timeouts are modified after createServer.
    this[kConnectionsCheckingInterval] =
      timer(checkConnections.bind(this), this.connectionsCheckingInterval, true);
  }

  function httpServerPreClose(server) {
    server.closeIdleConnections();
    clear(server[kConnectionsCheckingInterval]);
  }

  function Server(options, requestListener) {
    if (!(this instanceof Server)) return new Server(options, requestListener);

    if (typeof options === 'function') {
      requestListener = options;
      options = {};
    } else if (options == null) {
      options = {};
    } else {
      validateObject(options, 'options');
    }

    storeHTTPOptions.call(this, options);

    net.Server.call(
      this,
      { allowHalfOpen: true, noDelay: options.noDelay ?? true,
        keepAlive: options.keepAlive,
        keepAliveInitialDelay: options.keepAliveInitialDelay,
        highWaterMark: options.highWaterMark });

    if (requestListener) {
      this.on('request', requestListener);
    }

    // Similar option to this. Too lazy to write my own docs.
    // http://www.squid-cache.org/Doc/config/half_closed_clients/
    // https://wiki.squid-cache.org/SquidFaq/InnerWorkings#What_is_a_half-closed_filedescriptor.3F
    this.httpAllowHalfOpen = false;

    this.on('connection', connectionListener);
    this.on('listening', setupConnectionsTracking);

    this.timeout = 0;
    this.maxHeadersCount = null;
    this.maxRequestsPerSocket = 0;

    this[kUniqueHeaders] = parseUniqueHeadersOption(options.uniqueHeaders);
  }
  Object.setPrototypeOf(Server.prototype, net.Server.prototype);
  Object.setPrototypeOf(Server, net.Server);

  Server.prototype.close = function close() {
    httpServerPreClose(this);
    Reflect.apply(net.Server.prototype.close, this, arguments);
    return this;
  };

  Server.prototype[Symbol.asyncDispose] = assignFunctionName(Symbol.asyncDispose, function() {
    return new Promise((done, fail) => this.close((error) => error ? fail(error) : done()));
  });

  Server.prototype.closeAllConnections = function closeAllConnections() {
    if (!this[kConnections]) {
      return;
    }

    const connections = this[kConnections].all();

    for (let i = 0, l = connections.length; i < l; i++) {
      connections[i].socket.destroy();
    }
  };

  Server.prototype.closeIdleConnections = function closeIdleConnections() {
    if (!this[kConnections]) {
      return;
    }

    const connections = this[kConnections].idle();

    for (let i = 0, l = connections.length; i < l; i++) {
      if (connections[i].socket._httpMessage && !connections[i].socket._httpMessage.finished) {
        continue;
      }

      connections[i].socket.destroy();
    }
  };

  Server.prototype.setTimeout = function setTimeout(msecs, callback) {
    this.timeout = msecs;
    if (callback)
      this.on('timeout', callback);
    return this;
  };

  Server.prototype[kRejection] =
  assignFunctionName(kRejection, function(err, event, ...args) {
    switch (event) {
      case 'request': {
        const { 1: res } = args;
        if (!res.headersSent && !res.writableEnded) {
          // Don't leak headers.
          const names = res.getHeaderNames();
          for (let i = 0; i < names.length; i++) {
            res.removeHeader(names[i]);
          }
          res.statusCode = 500;
          res.end(STATUS_CODES[500]);
        } else {
          res.destroy();
        }
        break;
      }
      default:
        net.Server.prototype[Symbol.for('nodejs.rejection')]
          .apply(this, arguments);
    }
  });

  function checkConnections() {
    const headersTimeout =
      Number.isFinite(this.headersTimeout) && this.headersTimeout >= 0 ?
        this.headersTimeout : 0;
    const requestTimeout =
      Number.isFinite(this.requestTimeout) && this.requestTimeout >= 0 ?
        this.requestTimeout : 0;

    if (headersTimeout === 0 && requestTimeout === 0) {
      return;
    }

    const expired = this[kConnections].expired(headersTimeout, requestTimeout);

    for (let i = 0; i < expired.length; i++) {
      const socket = expired[i].socket;

      if (socket) {
        onRequestTimeout(socket);
      }
    }
  }

  function connectionListener(socket) {
    const server = this;

    // Ensure that the server property of the socket is correctly set.
    // See https://github.com/nodejs/node/issues/13435
    socket.server = server;

    // If the user has added a listener to the server,
    // request, or response, then it's their responsibility.
    // otherwise, destroy on timeout by default
    if (server.timeout && typeof socket.setTimeout === 'function')
      socket.setTimeout(server.timeout);
    socket.on('timeout', socketOnTimeout);

    const parser = parsers.alloc();

    const lenientFlags = calculateLenientFlags(server.httpValidation, server.insecureHTTPParser);

    parser.initialize(HTTPParser.REQUEST, undefined, server.maxHeaderSize || 0, lenientFlags,
                      server[kConnections]);
    parser.socket = socket;
    socket.parser = parser;

    // Propagate headers limit from server instance to parser
    if (typeof server.maxHeadersCount === 'number') {
      parser.maxHeaderPairs = server.maxHeadersCount << 1;
    }

    const state = {
      onData: null,
      onEnd: null,
      onClose: null,
      onDrain: null,
      outgoing: [],
      incoming: [],
      // `outgoingData` is an approximate amount of bytes queued through all
      // inactive responses. If more data than the high watermark is queued - we
      // need to pause TCP socket/HTTP parser, and wait until the data will be
      // sent to the client.
      outgoingData: 0,
      requestsCount: 0,
      keepAliveTimeoutSet: false,
    };
    state.onData = socketOnData.bind(undefined,
                                     server, socket, parser, state);
    state.onEnd = socketOnEnd.bind(undefined,
                                   server, socket, parser, state);
    state.onClose = socketOnClose.bind(undefined,
                                       socket, state);
    state.onDrain = socketOnDrain.bind(undefined,
                                       socket, state);
    socket.on('data', state.onData);
    socket.on('error', socketOnError);
    socket.on('end', state.onEnd);
    socket.on('close', state.onClose);
    socket.on('drain', state.onDrain);
    parser.onIncoming = parserOnIncoming.bind(undefined,
                                              server, socket, state);

    socket.setEncoding = socketSetEncoding;

    socket._paused = false;
  }

  function socketSetEncoding() {
    throw new ERR_HTTP_SOCKET_ENCODING();
  }

  function updateOutgoingData(socket, state, delta) {
    state.outgoingData += delta;
    socketOnDrain(socket, state);
  }

  function socketOnDrain(socket, state) {
    const needPause = state.outgoingData > socket.writableHighWaterMark;

    // If we previously paused, then start reading again.
    if (socket._paused && !needPause) {
      socket._paused = false;
      if (socket.parser)
        socket.parser.resume();
      socket.resume();
    }

    const msg = socket._httpMessage;
    // Only emit 'drain' once the message has no data pending anywhere, so that
    // msg.writableLength === 0 when the event fires. socketOnDrain is called
    // synchronously from updateOutgoingData during _flushOutput, at which point
    // the bytes we just handed to the socket (or the stale outputSize) mean
    // the message is not actually drained yet - we wait for the socket's
    // own 'drain' event instead.
    if (msg && !msg.finished && msg[kNeedDrain] && msg.writableLength === 0) {
      msg[kNeedDrain] = false;
      msg.emit('drain');
    }
  }

  function socketOnTimeout() {
    const req = this.parser?.incoming;
    const reqTimeout = req && !req.complete && req.emit('timeout', this);
    const res = this._httpMessage;
    const resTimeout = res && res.emit('timeout', this);
    const serverTimeout = this.server.emit('timeout', this);

    if (!reqTimeout && !resTimeout && !serverTimeout)
      this.destroy();
  }

  function socketOnClose(socket, state) {
    freeParser(socket.parser, null, socket);
    abortIncoming(state.incoming);
    abortOutgoing(state.outgoing);
  }

  function abortIncoming(incoming) {
    while (incoming.length) {
      const req = incoming.shift();
      req.destroy(connReset('aborted'));
    }
  }

  function abortOutgoing(outgoing) {
    while (outgoing.length) {
      const req = outgoing.shift();
      req.destroy(connReset('aborted'));
    }
  }

  function socketOnEnd(server, socket, parser, state) {
    const ret = parser.finish();

    if (ret instanceof Error) {
      // socketOnError has additional logic and will call socket.destroy(err).
      socketOnError.call(socket, ret);
    } else if (!server.httpAllowHalfOpen) {
      socket.end();
    } else if (state.outgoing.length) {
      state.outgoing[state.outgoing.length - 1]._last = true;
    } else if (socket._httpMessage) {
      socket._httpMessage._last = true;
    } else {
      socket.end();
    }
  }

  function socketOnData(server, socket, parser, state, d) {
    assert(!socket._paused);

    const ret = parser.execute(d);
    onParserExecuteCommon(server, socket, parser, state, ret, d);
  }

  function onRequestTimeout(socket) {
    // socketOnError has additional logic and will call socket.destroy(err).
    socketOnError.call(socket, new ERR_HTTP_REQUEST_TIMEOUT());
  }

  const badRequestResponse = Buffer.from(
    `HTTP/1.1 400 ${STATUS_CODES[400]}\r\n` +
    'Connection: close\r\n\r\n', 'ascii',
  );
  const requestTimeoutResponse = Buffer.from(
    `HTTP/1.1 408 ${STATUS_CODES[408]}\r\n` +
    'Connection: close\r\n\r\n', 'ascii',
  );
  const requestHeaderFieldsTooLargeResponse = Buffer.from(
    `HTTP/1.1 431 ${STATUS_CODES[431]}\r\n` +
    'Connection: close\r\n\r\n', 'ascii',
  );

  const requestChunkExtensionsTooLargeResponse = Buffer.from(
    `HTTP/1.1 413 ${STATUS_CODES[413]}\r\n` +
    'Connection: close\r\n\r\n', 'ascii',
  );

  function socketOnError(e) {
    // Ignore further errors
    this.removeListener('error', socketOnError);

    if (this.listenerCount('error', nop) === 0) {
      this.on('error', nop);
    }

    if (!this.server.emit('clientError', e, this)) {
      // Caution must be taken to avoid corrupting the remote peer.
      // Reply an error segment if there is no in-flight `ServerResponse`,
      // or no data of the in-flight one has been written yet to this socket.
      if (this.writable &&
          (!this._httpMessage || !this._httpMessage._headerSent)) {
        let response;

        switch (e.code) {
          case 'HPE_HEADER_OVERFLOW':
            response = requestHeaderFieldsTooLargeResponse;
            break;
          case 'HPE_CHUNK_EXTENSIONS_OVERFLOW':
            response = requestChunkExtensionsTooLargeResponse;
            break;
          case 'ERR_HTTP_REQUEST_TIMEOUT':
            response = requestTimeoutResponse;
            break;
          default:
            response = badRequestResponse;
            break;
        }

        this.write(response);
      }
      this.destroy(e);
    }
  }

  function onParserExecuteCommon(server, socket, parser, state, ret, d) {
    if (ret instanceof Error) {
      prepareError(ret, parser, d);
      socketOnError.call(socket, ret);
    } else if (parser.incoming?.upgrade) {
      // Upgrade or CONNECT
      const req = parser.incoming;

      socket.removeListener('data', state.onData);
      socket.removeListener('end', state.onEnd);
      socket.removeListener('close', state.onClose);
      socket.removeListener('drain', state.onDrain);
      socket.removeListener('error', socketOnError);
      socket.removeListener('timeout', socketOnTimeout);
      parser.finish();
      freeParser(parser, req, socket);
      parser = null;

      const eventName = req.method === 'CONNECT' ? 'connect' : 'upgrade';
      if (server.listenerCount(eventName) > 0) {
        const bodyHead = d.slice(ret, d.length);

        socket.readableFlowing = null;

        server.emit(eventName, req, socket, bodyHead);
      } else {
        // Got upgrade or CONNECT method, but have no handler.
        socket.destroy();
      }
    } else if (parser.incoming && parser.incoming.method === 'PRI') {
      socket.destroy();
    }

    if (socket._paused && socket.parser) {
      // onIncoming paused the socket, we should pause the parser as well
      socket.parser.pause();
    }
  }

  function clearIncoming(req) {
    req ||= this;
    const parser = req.socket?.parser;
    // Reset the .incoming property so that the request object can be gc'ed.
    if (parser && parser.incoming === req) {
      if (req.readableEnded) {
        parser.incoming = null;
      } else {
        req.on('end', clearIncoming);
      }
    }
  }

  function resOnFinish(req, res, socket, state, server) {
    if (onResponseFinishChannel.hasSubscribers) {
      onResponseFinishChannel.publish({
        request: req,
        response: res,
        socket,
        server,
      });
    }

    // Usually the first incoming element should be our request.  it may
    // be that in the case abortIncoming() was called that the incoming
    // array will be empty.
    assert(state.incoming.length === 0 || state.incoming[0] === req);

    req[kDetachAbortSignal]();
    state.incoming.shift();

    // If the user never called req.read(), and didn't pipe() or
    // .resume() or .on('data'), then we call req._dump() so that the
    // bytes will be pulled off the wire.
    if (!req._consuming && !req._readableState.resumeScheduled)
      req._dump();

    res.detachSocket(socket);
    clearIncoming(req);
    nextTick(emitCloseNT, res);

    if (res._last) {
      if (typeof socket.destroySoon === 'function') {
        socket.destroySoon();
      } else {
        socket.end();
      }
    } else if (state.outgoing.length === 0) {
      const keepAliveTimeout = Number.isFinite(server.keepAliveTimeout) && server.keepAliveTimeout >= 0 ?
        server.keepAliveTimeout : 0;
      const keepAliveTimeoutBuffer = Number.isFinite(server.keepAliveTimeoutBuffer) && server.keepAliveTimeoutBuffer >= 0 ?
        server.keepAliveTimeoutBuffer : 1e3;

      if (keepAliveTimeout && typeof socket.setTimeout === 'function') {
        // Extend the internal timeout by the configured buffer to reduce
        // the likelihood of ECONNRESET errors.
        // This allows fine-tuning beyond the advertised keepAliveTimeout.
        socket.setTimeout(keepAliveTimeout + keepAliveTimeoutBuffer);
        state.keepAliveTimeoutSet = true;
      }
    } else {
      // Start sending the next message
      const m = state.outgoing.shift();
      if (m) {
        m.assignSocket(socket);
      }
    }
  }

  function emitCloseNT(self) {
    if (!self._closed) {
      self.destroyed = true;
      self._closed = true;
      self.emit('close');
    }
  }

  function hasBodyHeaders(headers) {
    return ('content-length' in headers) || ('transfer-encoding' in headers);
  }

  // The following callback is issued after the headers have been read on a
  // new message. In this callback we setup the response object and pass it
  // to the user.
  function parserOnIncoming(server, socket, state, req, keepAlive) {
    resetSocketTimeout(server, socket, state);

    if (req.upgrade) {
      req.upgrade = req.method === 'CONNECT' ||
                    !!server.shouldUpgradeCallback(req);
      if (req.upgrade)
        return 2;
    }

    state.incoming.push(req);

    // If the writable end isn't consuming, then stop reading
    // so that we don't become overwhelmed by a flood of
    // pipelined requests that may never be resolved.
    if (!socket._paused) {
      const ws = socket._writableState;
      if (ws.needDrain || state.outgoingData >= socket.writableHighWaterMark) {
        socket._paused = true;
        // We also need to pause the parser, but don't do that until after
        // the call to execute, because we may still be processing the last
        // chunk.
        socket.pause();
      }
    }

    const res = new server[kServerResponse](req,
                                            {
                                              highWaterMark: socket.writableHighWaterMark,
                                              rejectNonStandardBodyWrites: server.rejectNonStandardBodyWrites,
                                            });
    res._keepAliveTimeout = server.keepAliveTimeout;
    res._maxRequestsPerSocket = server.maxRequestsPerSocket;
    res._onPendingData = updateOutgoingData.bind(undefined,
                                                 socket, state);

    res.shouldKeepAlive = keepAlive;
    res[kUniqueHeaders] = server[kUniqueHeaders];

    if (onRequestStartChannel.hasSubscribers) {
      onRequestStartChannel.publish({
        request: req,
        response: res,
        socket,
        server,
      });
    }

    // Check if we should optimize empty requests (those without Content-Length or Transfer-Encoding headers)
    const shouldOptimize = server[kOptimizeEmptyRequests] === true && !hasBodyHeaders(req.headers);

    if (shouldOptimize) {
      // Fast processing where emitting 'data', 'end' and 'close' events is
      // skipped and data is dumped.
      // This avoids a lot of unnecessary overhead otherwise introduced by
      // stream.Readable life cycle rules. The downside is that this will
      // break some servers that read bodies for methods that don't have body headers.
      req._dumpAndCloseReadable();
      req._read();
    }

    if (socket._httpMessage) {
      // There are already pending outgoing res, append.
      state.outgoing.push(res);
    } else {
      res.assignSocket(socket);
    }

    // When we're finished writing the response, check if this is the last
    // response, if so destroy the socket.
    res.on('finish',
           resOnFinish.bind(undefined,
                            req, res, socket, state, server));

    let handled = false;

    if (req.httpVersionMajor === 1 && req.httpVersionMinor === 1) {

      // From RFC 7230 5.4 https://datatracker.ietf.org/doc/html/rfc7230#section-5.4
      // A server MUST respond with a 400 (Bad Request) status code to any
      // HTTP/1.1 request message that lacks a Host header field
      if (server.requireHostHeader && req.headers.host === undefined) {
        res.writeHead(400, ['Connection', 'close']);
        res.end();
        return 0;
      }

      const isRequestsLimitSet = (
        typeof server.maxRequestsPerSocket === 'number' &&
        server.maxRequestsPerSocket > 0
      );

      if (isRequestsLimitSet) {
        state.requestsCount++;
        res.maxRequestsOnConnectionReached = (
          server.maxRequestsPerSocket <= state.requestsCount);
      }

      if (isRequestsLimitSet &&
        (server.maxRequestsPerSocket < state.requestsCount)) {
        handled = true;
        server.emit('dropRequest', req, socket);
        res.writeHead(503);
        res.end();
      } else if (req.headers.expect !== undefined) {
        handled = true;

        if (RE_CONTINUE.test(req.headers.expect)) {
          res._expect_continue = true;
          if (server.listenerCount('checkContinue') > 0) {
            server.emit('checkContinue', req, res);
          } else {
            res.writeContinue();
            server.emit('request', req, res);
          }
        } else if (server.listenerCount('checkExpectation') > 0) {
          server.emit('checkExpectation', req, res);
        } else {
          res.writeHead(417);
          res.end();
        }
      }
    }

    if (!handled) {
      server.emit('request', req, res);
    }

    return 0;  // No special treatment.
  }

  function resetSocketTimeout(server, socket, state) {
    if (!state.keepAliveTimeoutSet)
      return;

    socket.setTimeout(server.timeout || 0);
    state.keepAliveTimeoutSet = false;
  }

  agents.http = new Agent({ keepAlive: true, scheduling: 'lifo', timeout: 5000 });
  const request = (url, options, callback) => new ClientRequest(url, options, callback);
  const http = {
    _connectionListener: connectionListener, METHODS, STATUS_CODES, Agent, ClientRequest, IncomingMessage, OutgoingMessage,
    Server, ServerResponse, maxHeaderSize, validateHeaderName, validateHeaderValue, request,
    createServer: (options, listener) => new Server(options, listener),
    get(url, options, callback) {
      const message = request(url, options, callback);
      message.end();
      return message;
    },
  };
  Object.defineProperty(http, 'globalAgent', {
    configurable: true, enumerable: true, get: () => agents.http, set(value) { agents.http = value; },
  });
  return {
    // Unaffected by a library that replaces the members of node:http.
    http, ClientRequest, Agent,
    common: {
      _checkInvalidHeaderChar: checkInvalidHeaderChar, _checkIsHttpToken: checkIsHttpToken,
      chunkExpression: RE_TE_CHUNKED, continueExpression: RE_CONTINUE, CRLF: '\r\n', freeParser, methods: METHODS,
      parsers, kIncomingMessage, HTTPParser, isLenient, calculateLenientFlags, prepareError, kSkipPendingData,
    },
  };
}
