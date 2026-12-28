// An incremental HTTP/1 parser with the interface of Node's binding, which
// lib/_http_common.js and a few libraries drive. The error codes and reasons
// follow llhttp in its strict mode.
function createHTTPParser(methods, Buffer, { capture, now }) {
  const START = 0, HEADERS = 1, SIZED = 2, UNTIL_END = 3, CHUNK_SIZE = 4, CHUNK = 5,
    CHUNK_END = 6, TRAILERS = 7, CLOSED = 8, FAILED = 9;
  const token = /^[!#$%&'*+.^_`|~\w-]+$/;
  const badValue = /[^\t\x20-\x7e\x80-\xff]/, badRelaxedValue = /[\0\r\n]/;
  // Chunk extensions count towards a separate limit, as in Node.
  const maxExtensions = 16384;

  class HTTPParser {
    initialize(type, resource, maxHeaderSize, lenient = 0, connections) {
      this.type = type;
      this.limit = maxHeaderSize || 16384;
      this.lenient = lenient;
      this.connections = connections;
      this.enter = capture((fn, args) => Reflect.apply(fn, this, args));
      this.released = false;
      this.state = START;
      this.partial = "";
      this.buffer = undefined;
      // A connection that never sends a request has to time out as well.
      this.started = now();
      this.headersCompleted = false;
      connections?.add(this);
    }
    call(kind, ...args) {
      const callback = this[kind];
      if (typeof callback === "function") return this.enter(callback, args);
    }
    fail(code, reason, at) {
      this.state = FAILED;
      this.failure = Object.assign(Error("Parse Error"), { code, reason, bytesParsed: at });
      return this.failure;
    }
    getCurrentBuffer() { return this.buffer; }
    remove() { this.connections?.delete(this); }
    free() { this.released = true; }
    close() { this.free(); }
    pause() {}
    resume() {}
    consume() {}
    unconsume() {}

    begin() {
      this.state = HEADERS;
      this.first = true;
      this.fields = [];
      this.nread = 0;
      this.length = this.coding = this.extensions = 0;
      this.hasLength = this.chunked = false;
      this.connection = "";
      this.upgrade = false;
      this.started = now();
      this.headersCompleted = false;
      this.call(HTTPParser.kOnMessageBegin);
    }
    execute(input) {
      if (this.state === FAILED) return this.failure;
      const buffer = this.buffer = Buffer.from(input.buffer, input.byteOffset, input.byteLength);
      let at = 0;
      while (at < buffer.length && !this.released) {
        const { state } = this;
        if (state === CLOSED) {
          // llhttp ignores line breaks after the last message.
          if (buffer[at] === 13 || buffer[at] === 10) { at++; continue; }
          return this.fail("HPE_CLOSED_CONNECTION", "Data after `Connection: close`", at);
        }
        if (state === START) {
          if (buffer[at] === 13 || buffer[at] === 10) { at++; continue; }
          this.begin();
          continue;
        }
        if (state === SIZED || state === CHUNK || state === UNTIL_END) {
          const end = state === UNTIL_END ? buffer.length : Math.min(buffer.length, at + this.length);
          const part = buffer.subarray(at, end);
          this.length -= part.length;
          at = end;
          this.call(HTTPParser.kOnBody, part);
          if (this.length === 0 && state === SIZED) this.complete();
          if (this.length === 0 && state === CHUNK) this.state = CHUNK_END;
          continue;
        }
        const newline = buffer.indexOf(10, at);
        const end = newline < 0 ? buffer.length : newline;
        const line = this.partial + buffer.latin1Slice(at, end);
        const error = newline < 0 ? this.checkPartial(line, at) : undefined;
        if (error) return error;
        at = end + 1;
        if (newline < 0) {
          this.partial = line;
          return buffer.length;
        }
        this.partial = "";
        if (!line.endsWith("\r"))
          return this.fail(...(state === CHUNK_SIZE ? ["HPE_INVALID_CHUNK_SIZE", "Invalid character in chunk size"]
            : state === CHUNK_END ? ["HPE_STRICT", "Expected LF after chunk data"]
              : state === HEADERS && this.first && this.type === HTTPParser.REQUEST
                ? ["HPE_INVALID_VERSION", "Expected CRLF after version"]
                : ["HPE_CR_EXPECTED", `Missing expected CR after ${this.first ? "response line" : "header value"}`]), end);
        const result = this.line(line.slice(0, -1), end);
        if (result instanceof Error) return result;
        if (result === true) return at; // Upgraded. The rest is not HTTP.
      }
      return buffer.length;
    }
    line(line, at) {
      if (this.state === CHUNK_SIZE) {
        const [, digits, rest] = /^([\da-fA-F]*)(.*)$/s.exec(line);
        if (!digits || (rest && rest[0] !== ";"))
          return this.fail("HPE_INVALID_CHUNK_SIZE", "Invalid character in chunk size", at);
        if (digits.replace(/^0+/, "").length > 13)
          return this.fail("HPE_INVALID_CHUNK_SIZE", "Chunk size overflow", at);
        this.extensions += rest.length;
        if (this.extensions > maxExtensions)
          return this.fail("HPE_CHUNK_EXTENSIONS_OVERFLOW", "Chunk extensions overflow", at);
        this.length = parseInt(digits, 16);
        this.fields = [];
        this.state = this.length ? CHUNK : TRAILERS;
        return;
      }
      if (this.state === CHUNK_END) {
        if (line) return this.fail("HPE_STRICT", "Expected LF after chunk data", at);
        this.state = CHUNK_SIZE;
        return;
      }
      if (this.first) {
        this.first = false;
        return this.type === HTTPParser.REQUEST ? this.requestLine(line, at) : this.statusLine(line, at);
      }
      if (line) return this.field(line, at);
      if (this.state === TRAILERS) {
        if (this.fields.length) this.call(HTTPParser.kOnHeaders, this.fields, this.url ?? "");
        this.fields = [];
        return this.complete();
      }
      return this.headersComplete(at);
    }
    // Reject what can never become a request before its line has ended.
    checkPartial(line, at) {
      if (this.count(0, line.length) || line.length > this.limit + maxExtensions)
        return this.fail("HPE_HEADER_OVERFLOW", "Header overflow", at);
      if (this.state !== HEADERS || !this.first) return;
      if (this.type === HTTPParser.RESPONSE)
        return "HTTP/".startsWith(line.slice(0, 5)) ? undefined
          : this.fail("HPE_INVALID_CONSTANT", "Expected HTTP/, RTSP/ or ICE/", at);
      const space = line.indexOf(" ");
      const known = space < 0 ? methods.some((method) => method.startsWith(line))
        : methods.includes(line.slice(0, space));
      if (!known) return this.fail("HPE_INVALID_METHOD", "Invalid method encountered", at);
    }
    count(length, pending = 0) {
      this.nread += length;
      return this.state !== CHUNK_SIZE && this.nread + pending >= this.limit;
    }
    requestLine(line, at) {
      const space = line.indexOf(" ");
      this.method = methods.indexOf(line.slice(0, space));
      if (space < 1 || this.method < 0)
        return this.fail("HPE_INVALID_METHOD", "Invalid method encountered", at);
      const last = line.indexOf(" ", space + 1);
      this.url = line.slice(space + 1, last < 0 ? undefined : last);
      const connect = methods[this.method] === "CONNECT";
      if (!this.url || (!connect && !/^(?:[/*]|[a-zA-Z]+:\/\/)/.test(this.url)))
        return this.fail("HPE_INVALID_URL", this.url ? "Invalid characters in url" : "Unexpected char in url schema", at);
      if (/[^\x21-\x7e]/.test(this.url))
        return this.fail("HPE_INVALID_URL", "Invalid char in url path", at);
      if (this.count(this.url.length)) return this.fail("HPE_HEADER_OVERFLOW", "Header overflow", at);
      return this.version(last < 0 ? "HTTP/0.9" : line.slice(last + 1), at);
    }
    statusLine(line, at) {
      const [, version, status, , message = ""] = /^([^ ]*) (\d{3})(?=$| )( (.*))?$/s.exec(line) ?? [];
      const error = this.version(version ?? line.split(" ")[0], at);
      if (error) return error;
      if (!status) return this.fail("HPE_INVALID_STATUS", /^[^ ]* \d{4}/.test(line)
        ? "Invalid response status" : "Invalid status code", at);
      this.status = +status;
      this.message = message;
      if (this.count(message.length)) return this.fail("HPE_HEADER_OVERFLOW", "Header overflow", at);
    }
    version(text, at) {
      if (!text.startsWith("HTTP/"))
        return this.fail("HPE_INVALID_CONSTANT", "Expected HTTP/, RTSP/ or ICE/", at);
      const [, major, minor, rest] = /^HTTP\/(\d)\.(\d)(.*)$/s.exec(text) ?? [];
      if (!["1.0", "1.1", "0.9", "2.0"].includes(major + "." + minor))
        return this.fail("HPE_INVALID_VERSION", "Invalid HTTP version", at);
      if (rest) return this.fail("HPE_INVALID_VERSION", "Expected CRLF after version", at);
      this.major = +major;
      this.minor = +minor;
    }
    field(line, at) {
      // An obsolete line continuation is invalid in strict mode.
      if (line[0] === " " || line[0] === "\t")
        return this.fail(...(this.fields.length
          ? ["HPE_INVALID_HEADER_TOKEN", "Unexpected whitespace after header value"]
          : ["HPE_UNEXPECTED_SPACE", "Unexpected space after start line"]), at);
      const colon = line.indexOf(":");
      const name = line.slice(0, Math.max(colon, 0));
      if (colon < 1 || !token.test(name))
        return this.fail("HPE_INVALID_HEADER_TOKEN", "Invalid header token", at);
      const value = line.slice(colon + 1).replace(/^[ \t]+|[ \t]+$/g, "");
      const relaxed = this.lenient & (HTTPParser.kLenientHeaders | HTTPParser.kLenientHeaderValueRelaxed);
      if ((relaxed ? badRelaxedValue : badValue).test(value))
        return this.fail("HPE_INVALID_HEADER_TOKEN", "Invalid header value char", at);
      if (this.count(name.length + value.length))
        return this.fail("HPE_HEADER_OVERFLOW", "Header overflow", at);
      this.fields.push(name, value);
      if (this.state === TRAILERS) return;
      const key = name.toLowerCase();
      if (key === "content-length") {
        if (this.hasLength) return this.fail("HPE_UNEXPECTED_CONTENT_LENGTH", "Duplicate Content-Length", at);
        if (!/^\d+$/.test(value) || !Number.isSafeInteger(+value))
          return this.fail("HPE_INVALID_CONTENT_LENGTH", !value ? "Empty Content-Length"
            : /^\d+$/.test(value) ? "Content-Length overflow" : "Invalid character in Content-Length", at);
        if (this.coding && !(this.lenient & HTTPParser.kLenientChunkedLength))
          return this.fail("HPE_INVALID_CONTENT_LENGTH", "Content-Length can't be present with Transfer-Encoding", at);
        this.hasLength = true;
        this.length = +value;
      } else if (key === "transfer-encoding") {
        if (this.hasLength && !(this.lenient & HTTPParser.kLenientChunkedLength))
          return this.fail("HPE_INVALID_TRANSFER_ENCODING", "Transfer-Encoding can't be present with Content-Length", at);
        if (this.chunked && this.type === HTTPParser.REQUEST)
          return this.fail("HPE_INVALID_TRANSFER_ENCODING", "Invalid `Transfer-Encoding` header value", at);
        if (this.type === HTTPParser.REQUEST && /(?:^|[, \t])chunked[ \t]*,/i.test(value))
          return this.fail("HPE_INVALID_TRANSFER_ENCODING", "Invalid `Transfer-Encoding` header value", at);
        this.coding = 1;
        this.chunked = /(?:^|[, \t])chunked$/i.test(value);
      } else if (key === "connection") this.connection += "," + value.toLowerCase();
      else if (key === "upgrade") this.upgrade = true;
    }
    says(option) {
      return this.connection.split(",").some((part) => part.trim() === option);
    }
    headersComplete(at) {
      const request = this.type === HTTPParser.REQUEST;
      const { status, chunked } = this;
      const connect = request && methods[this.method] === "CONNECT";
      const upgrade = connect || (this.upgrade && this.says("upgrade") && (request || status === 101));
      const bodiless = !request && (status < 200 || status === 204 || status === 304);
      const persistent = this.major > 0 && this.minor > 0 ? !this.says("close") : this.says("keep-alive");
      const unbounded = !request && !bodiless && !chunked && (this.coding > 0 || !this.hasLength);
      this.headersCompleted = true;
      this.keepAlive = persistent && !unbounded;
      const { fields } = this;
      this.fields = [];
      const answer = this.call(HTTPParser.kOnHeadersComplete, this.major, this.minor, fields,
        request ? this.method : undefined, request ? this.url : undefined,
        request ? undefined : status, request ? undefined : this.message, upgrade, this.keepAlive);
      if (this.released) return;
      if (answer === 2) {
        this.complete();
        return true;
      }
      if (request && this.coding && !chunked && !(this.lenient & HTTPParser.kLenientTransferEncoding))
        return this.fail("HPE_INVALID_TRANSFER_ENCODING", "Request has invalid `Transfer-Encoding`", at);
      // Without a body the end of the connection does not end the message.
      if (answer === 1) this.keepAlive = persistent;
      if (answer === 1 || bodiless) return this.complete();
      if (chunked) this.state = CHUNK_SIZE;
      else if (unbounded) {
        this.state = UNTIL_END;
        this.length = Infinity;
      } else if (this.length) this.state = SIZED;
      else return this.complete();
    }
    complete() {
      this.state = this.keepAlive || this.lenient & HTTPParser.kLenientKeepAlive ? START : CLOSED;
      this.started = 0;
      this.call(HTTPParser.kOnMessageComplete);
    }
    finish() {
      if (this.state === UNTIL_END) this.complete();
      else if (this.state === FAILED) return this.failure;
      else if (this.state !== START && this.state !== CLOSED)
        return this.fail("HPE_INVALID_EOF_STATE", "Invalid EOF state", 0);
    }
  }
  Object.assign(HTTPParser, {
    REQUEST: 1, RESPONSE: 2, kOnMessageBegin: 0, kOnHeaders: 1, kOnHeadersComplete: 2, kOnBody: 3,
    kOnMessageComplete: 4, kOnExecute: 5, kOnTimeout: 6, kLenientNone: 0, kLenientHeaders: 1,
    kLenientChunkedLength: 2, kLenientKeepAlive: 4, kLenientTransferEncoding: 8, kLenientVersion: 16,
    kLenientDataAfterClose: 32, kLenientOptionalLFAfterCR: 64, kLenientOptionalCRLFAfterChunk: 128,
    kLenientOptionalCRBeforeLF: 256, kLenientSpacesAfterChunkSize: 512, kLenientHeaderValueRelaxed: 1024,
    kLenientAll: 1023,
  });
  // The parsers of a server's connections. A parser is idle between messages.
  class ConnectionsList {
    #parsers = new Set();
    add(parser) { this.#parsers.add(parser); }
    delete(parser) { this.#parsers.delete(parser); }
    all() { return [...this.#parsers]; }
    idle() { return this.all().filter((parser) => !parser.started); }
    expired(headersTimeout, requestTimeout) {
      const time = now();
      const late = ({ started, headersCompleted }) => started > 0 &&
        ((headersTimeout > 0 && !headersCompleted && time - started > headersTimeout) ||
          (requestTimeout > 0 && time - started > requestTimeout));
      const found = this.all().filter(late);
      for (const parser of found) this.delete(parser);
      return found;
    }
  }
  return { HTTPParser, ConnectionsList };
}
