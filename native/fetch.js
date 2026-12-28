// fetch for the in-memory servers of one test file. It sends real HTTP over
// node:http and follows undici, which implements fetch in Node: the same
// request headers, the same error shapes and causes. Other hosts are refused.
function createFetch(tools) {
  const { http: { STATUS_CODES }, ClientRequest, Agent, zlib, Readable, Buffer, isLocalHost, isIntercepted, offline, channel, web, NodeFormData } = tools;
  const { Request, Headers, DOMException, takeBody, createResponse, sentHeaders } = web;
  // Idle connections close after four seconds, before the default of a server.
  const agent = new Agent({ keepAlive: true, timeout: 4000 });
  let secureAgent;
  const nullBody = new Set([101, 204, 205, 304]), redirects = new Set([301, 302, 303, 307, 308]);
  // https://fetch.spec.whatwg.org/#port-blocking
  const badPorts = new Set((
    "0 1 7 9 11 13 15 17 19 20 21 22 23 25 37 42 43 53 69 77 79 87 95 101 102 103 104 109 110 111 113 115 " +
    "117 119 123 135 137 139 143 161 179 389 427 465 512 513 514 515 526 530 531 532 540 548 554 556 563 587 " +
    "601 636 989 990 993 995 1719 1720 1723 2049 3659 4045 4190 5060 5061 6000 6566 6665 6666 6667 6668 6669 " +
    "6679 6697 10080").split(" "));
  const failed = (cause) => TypeError("fetch failed", { cause });
  const closed = () => Object.assign(Error("other side closed"), { name: "SocketError", code: "UND_ERR_SOCKET" });
  const publish = (name, message) => {
    const target = channel("undici:request:" + name);
    if (target?.hasSubscribers) target.publish(message);
  };

  // A program can route the global fetch through a dispatcher of the undici
  // package, such as MockAgent. The package leaves it under this symbol.
  function dispatcherOf(init) {
    if (init?.dispatcher) return init.dispatcher;
    // Version 8 leaves a wrapper there and its own dispatcher next to it.
    const [chosen, current] = [1, 2].map((version) => globalThis[Symbol.for("undici.globalDispatcher." + version)]);
    const actual = chosen?.constructor?.name === "Dispatcher1Wrapper" ? current : chosen;
    // Importing the package installs a plain agent. It adds nothing here.
    return actual?.constructor?.name === "Agent" ? undefined : chosen;
  }

  function headerList(request, url, method, body) {
    const { headers } = request;
    const list = ["host", headers.get("host") ?? url.host,
      "connection", method === "HEAD" || headers.get("connection") === "close" ? "close" : "keep-alive"];
    for (const [name, value] of sentHeaders(headers))
      if (!["host", "connection", "content-length", "transfer-encoding"].includes(name.toLowerCase())) list.push(name, value);
    const add = (name, value) => { if (!headers.has(name)) list.push(name, value); };
    add("accept", "*/*");
    add("accept-language", "*");
    list.push("sec-fetch-mode", request.mode);
    add("user-agent", "node");
    if (request.cache === "no-store" || request.cache === "reload") {
      add("pragma", "no-cache");
      add("cache-control", "no-cache");
    }
    add("accept-encoding", url.protocol === "https:" ? "br, gzip, deflate" : "gzip, deflate");
    if (body instanceof ReadableStream) list.push("transfer-encoding", "chunked");
    else if (body) list.push("content-length", String(body.length));
    else if (["POST", "PUT", "PATCH"].includes(method)) list.push("content-length", "0");
    return list;
  }

  // Copy a web stream into the request, as fast as the server reads it.
  function upload(stream, write, end, fail) {
    const reader = stream.getReader();
    let stopped = false;
    const next = () => reader.read().then(({ done, value }) => {
      if (stopped) return;
      if (done) return end();
      if (!(value instanceof Uint8Array)) throw TypeError("Received non-Uint8Array chunk");
      if (write(value) === false) return;
      return next();
    }).catch((error) => {
      if (stopped) return;
      stopped = true;
      fail(error);
    });
    next();
    return {
      next,
      stop(reason) {
        if (stopped) return;
        stopped = true;
        reader.cancel(reason).catch(() => {});
      },
    };
  }

  function viaHTTP(url, method, headers, body, handler) {
    const target = url.hostname.replace(/^\[(.*)\]$/, "$1");
    const secure = url.protocol === "https:";
    if (secure) secureAgent ??= new (tools.https().Agent)({ keepAlive: true, timeout: 4000 });
    const request = new ClientRequest({
      agent: secure ? secureAgent : agent, protocol: url.protocol, host: target, port: url.port || (secure ? 443 : 80),
      path: url.pathname + url.search, method, headers,
    });
    const info = {
      origin: url.origin, method, path: url.pathname + url.search, headers, completed: false, aborted: false,
      addHeader(name, value) {
        headers.push(name, value);
        return this;
      },
    };
    publish("create", { request: info });
    let source, response;
    const finish = () => {
      info.completed = true;
      source?.stop();
    };
    request.on("error", (error) => {
      finish();
      if (error.message === "socket hang up") error = closed();
      else if (error.code?.startsWith("HPE_"))
        error = Object.assign(Error(`Response does not match the HTTP/1.1 protocol (${error.reason})`),
          { name: "HTTPParserError", code: undefined, data: error.rawPacket?.toString() });
      publish("error", { request: info, error });
      if (!response) handler.fail(error);
    });
    request.on("response", (message) => {
      response = message;
      publish("headers", { request: info, response: {
        statusCode: message.statusCode, statusText: message.statusMessage, headers: message.rawHeaders,
      } });
      message.on("end", () => {
        // A server may answer without reading the rest of the upload.
        if (!request.writableFinished && !request.writableEnded) request.destroy();
        finish();
        publish("trailers", { request: info, trailers: message.rawTrailers });
      });
      handler.respond(message.statusCode, message.statusMessage, message.rawHeaders, message);
    });
    request.on("upgrade", (message, socket) => {
      socket.destroy();
      handler.fail(Error("bad upgrade"));
    });
    if (body instanceof ReadableStream) {
      request.flushHeaders();
      source = upload(body, (chunk) => request.write(chunk), () => request.end(), (error) => {
        handler.fail(error);
        request.destroy();
      });
      request.on("drain", () => source.next());
    } else request.end(body ?? undefined);
    return (reason) => {
      info.aborted = true;
      source?.stop(reason);
      request.on("error", () => {});
      request.destroy();
      response?.destroy();
    };
  }

  // The handler interface that every release of the undici package accepts.
  function viaDispatcher(dispatcher, url, method, headers, body, handler) {
    let abort, reason, message;
    const kept = [];
    for (let i = 0; i < headers.length; i += 2)
      if (!["host", "connection", "content-length", "transfer-encoding"].includes(headers[i]))
        kept.push(headers[i], headers[i + 1]);
    const stop = (error) => {
      reason = error ?? new DOMException("This operation was aborted", "AbortError");
      abort?.(reason);
      message?.destroy();
    };
    const text = (value) => typeof value === "string" ? value : Buffer.from(value).toString("latin1");
    dispatcher.dispatch({
      path: url.pathname + url.search, origin: url.origin, method, headers: kept,
      body: body instanceof ReadableStream ? Readable.fromWeb(body) : body && Buffer.from(body),
    }, {
      onConnect(cancel) {
        abort = cancel;
        if (reason) cancel(reason);
      },
      onHeaders(status, raw, resume, statusText) {
        if (status < 200) return true;
        message = new Readable({ read: () => resume?.() });
        handler.respond(status, statusText ?? STATUS_CODES[status] ?? "", (raw ?? []).flat().map(text), message);
        return true;
      },
      onData: (chunk) => message.push(chunk),
      onComplete() { message.push(null); },
      onError(error) {
        if (message) message.destroy(error);
        else handler.fail(error);
      },
      onUpgrade(status, raw, socket) {
        socket.destroy();
        handler.fail(Error("bad upgrade"));
      },
    });
    return stop;
  }

  const decoders = {
    gzip: () => zlib.createGunzip({ flush: zlib.constants.Z_SYNC_FLUSH, finishFlush: zlib.constants.Z_SYNC_FLUSH }),
    br: () => zlib.createBrotliDecompress(),
    zstd: () => zlib.createZstdDecompress(),
    deflate() {
      // Servers send both the zlib format and the bare one.
      let inner;
      const outer = new Readable({ read() { inner?.resume(); } });
      return { sink: {
        write(chunk) {
          if (!inner) {
            inner = (chunk[0] & 15) === 8 ? zlib.createInflate() : zlib.createInflateRaw();
            inner.on("data", (part) => { if (!outer.push(part)) inner.pause(); });
            inner.on("end", () => outer.push(null));
            inner.on("error", (error) => outer.destroy(error));
          }
          return inner.write(chunk);
        },
        end() { if (inner) inner.end(); else outer.push(null); },
      }, source: outer };
    },
  };
  decoders["x-gzip"] = decoders.gzip;
  function decode(message, encoding) {
    const codings = encoding.toLowerCase().split(",").map((name) => name.trim()).filter(Boolean);
    if (codings.length > 5) throw Error("too many content-encodings in response: " + codings.length + ", maximum allowed is 5");
    if (!codings.every((name) => Object.hasOwn(decoders, name))) return message;
    return codings.reverse().reduce((input, name) => {
      const codec = decoders[name]();
      const { sink, source } = codec.sink ? codec : { sink: codec, source: codec };
      input.on("data", (chunk) => {
        if (sink.write(chunk) === false && sink.once) {
          input.pause();
          sink.once("drain", () => input.resume());
        }
      });
      input.on("end", () => sink.end());
      input.on("error", (error) => source.destroy(error));
      source.on("close", () => { if (!input.readableEnded) input.destroy(); });
      return source;
    }, message);
  }

  // A byte stream that reads from the connection only on demand. Cancelling it
  // closes the connection, so the server sees that the client is gone.
  function bodyStream(message, cancel) {
    let controller, waiting, settled = false;
    const wake = () => {
      const done = waiting;
      waiting = undefined;
      done?.();
    };
    const stop = (error) => {
      if (settled) return;
      settled = true;
      if (error) controller.error(error);
      else {
        controller.close();
        controller.byobRequest?.respond(0);
      }
      wake();
    };
    message.pause();
    message.on("data", (chunk) => {
      message.pause();
      if (settled || !chunk.length) return void message.resume();
      controller.enqueue(new Uint8Array(chunk));
      wake();
    });
    message.on("end", () => stop());
    message.on("error", (error) => stop(TypeError("terminated", {
      cause: error.code === "ECONNRESET" && error.message === "aborted" ? closed() : error,
    })));
    message.on("close", () => stop(TypeError("terminated", { cause: closed() })));
    const stream = new ReadableStream({
      type: "bytes",
      start(value) { controller = value; },
      pull: () => new Promise((done) => {
        waiting = done;
        message.resume();
      }),
      cancel(reason) {
        settled = true;
        wake();
        cancel(reason);
      },
    }, { highWaterMark: 0 });
    return { stream, error: stop };
  }

  // jsdom replaces these globals. Vitest translates them for Node's fetch.
  function translate(init) {
    const { signal, body } = init ?? {};
    const changes = {};
    const { AbortSignal: Signal, FormData: Form } = globalThis;
    if (signal && Signal !== web.AbortSignal && signal instanceof Signal) {
      const controller = new web.AbortController();
      if (signal.aborted) controller.abort(signal.reason);
      else signal.addEventListener("abort", () => controller.abort(signal.reason), { once: true });
      changes.signal = controller.signal;
    }
    if (body && Form !== NodeFormData && body instanceof Form) {
      const form = changes.body = new NodeFormData();
      for (const [name, value] of body) {
        if (typeof value !== "string") throw TypeError("Files from the DOM environment are unsupported in a fetch body");
        form.append(name, value);
      }
    }
    return Object.keys(changes).length ? { ...init, ...changes } : init;
  }

  return function fetch(input, init) {
    return new Promise((resolve, reject) => {
      if (!arguments.length)
        throw TypeError("fetch: 1 argument required, but only 0 present.");
      let request;
      try {
        request = new Request(input, translate(init));
      } catch (error) {
        if ((typeof input === "string" || input instanceof URL) && !URL.canParse(input)) {
          let cause = error;
          try { new URL(input); } catch (invalid) { cause = invalid; }
          throw TypeError("Failed to parse URL from " + input, { cause });
        }
        throw error;
      }
      const { signal } = request;
      if (signal.aborted) throw signal.reason;
      const dispatcher = dispatcherOf(init);
      let method = request.method, url = new URL(request.url), hops = 0, stopBody;
      let body = takeBody(request), cancel = () => {};
      if (typeof body === "string") body = Buffer.from(body);
      const fromStream = body instanceof ReadableStream;
      // Redirects change the headers, but never those of the caller's request.
      const headers = new Headers(sentHeaders(request.headers));
      const abort = () => {
        cancel(signal.reason);
        reject(signal.reason);
        stopBody?.(signal.reason);
      };
      signal.addEventListener("abort", abort, { once: true });
      const release = () => signal.removeEventListener("abort", abort);
      const fail = (error) => {
        release();
        reject(error);
      };

      function send() {
        // Any other http host is refused below, by the socket. Libraries such as
        // msw intercept connections there.
        if (!dispatcher && url.protocol !== "http:" &&
            !(url.protocol === "https:" && (isIntercepted() || isLocalHost(url.hostname))))
          return fail(offline());
        if (badPorts.has(url.port)) return fail(failed(Error("bad port")));
        const fields = headerList({ headers, mode: request.mode, cache: request.cache }, url, method, body);
        const handler = { respond, fail: (error) => fail(error?.code === "ENETUNREACH" ? offline() : failed(error)) };
        if (dispatcher) cancel = viaDispatcher(dispatcher, url, method, fields, body, handler);
        else cancel = viaHTTP(url, method, fields, body, handler);
      }

      function respond(status, statusText, raw, message) {
        if (signal.aborted) return void message.destroy();
        const received = new Headers();
        for (let i = 0; i < raw.length; i += 2) received.append(raw[i], raw[i + 1]);
        const location = redirects.has(status) ? received.get("location") : null;
        if (location !== null && request.redirect !== "manual") {
          // Read the rest, so that the connection can serve the next request.
          message.on("error", () => {});
          message.resume();
          if (request.redirect === "error") return fail(failed(Error("unexpected redirect")));
          return redirect(status, location);
        }
        const empty = nullBody.has(status) || method === "HEAD";
        let stream = null;
        if (empty) {
          release();
          message.on("error", () => {});
          message.resume();
        } else {
          const encoding = received.get("content-encoding");
          let source;
          try {
            source = encoding ? decode(message, encoding) : message;
          } catch (error) {
            cancel();
            return fail(failed(error));
          }
          source.on("close", release);
          const result = bodyStream(source, (reason) => {
            release();
            cancel(reason);
          });
          stream = result.stream;
          stopBody = result.error;
        }
        try {
          resolve(createResponse(stream, {
            status, statusText, headers: received, url: url.href.split("#")[0], redirected: hops > 0,
          }));
        } catch (error) {
          cancel();
          fail(error);
        }
      }

      function redirect(status, location) {
        const from = url;
        try {
          // Header bytes are UTF-8 if a server did not escape them.
          url = new URL(Buffer.from(location, "latin1").toString(), from);
        } catch (error) {
          return fail(failed(error));
        }
        if (!url.hash) url.hash = from.hash;
        if (!/^https?:$/.test(url.protocol)) return fail(failed(Error("URL scheme must be a HTTP(S) scheme")));
        if (++hops > 20) return fail(failed(Error("redirect count exceeded")));
        if (status !== 303 && fromStream) return fail(failed(undefined));
        if ((status < 303 && method === "POST") || (status === 303 && !["GET", "HEAD"].includes(method))) {
          method = "GET";
          body = null;
          for (const name of ["content-encoding", "content-language", "content-location", "content-type", "content-length"])
            headers.delete(name);
        }
        if (url.origin !== from.origin)
          for (const name of ["authorization", "proxy-authorization", "cookie", "host"]) headers.delete(name);
        send();
      }
      send();
    });
  };
}
