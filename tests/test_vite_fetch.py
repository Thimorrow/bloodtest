"""fetch and node:http between a server and its client in one Vitest file.

Every probe runs in Node first. The native result has to be the same.
"""

import json
import socket
import subprocess
import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


HELPERS = """
import http from "node:http"
import net from "node:net"
import zlib from "node:zlib"
import {once} from "node:events"
const wait = ms => new Promise(done => setTimeout(done, ms))
async function until(check) { while (!check()) await wait(1) }
async function serve(handler, host = "127.0.0.1", options = {}) {
  const server = http.createServer(options, handler)
  server.listen(0, host)
  await once(server, "listening")
  const {port} = server.address()
  return {server, port, url: "http://127.0.0.1:" + port,
    stop: () => new Promise(done => { server.close(done); server.closeAllConnections() })}
}
async function body(stream) {
  const chunks = []
  for await (const chunk of stream) chunks.push(chunk)
  return Buffer.concat(chunks).toString()
}
const failure = promise => promise.then(() => "no error", e => [e.name, e.message, e.cause?.code, e.cause?.message])
function thrown(run) { try { run(); return "no error" } catch (e) { return [e.name, e.code, e.message] } }
// Ports differ between two runs.
const settle = value => JSON.parse(JSON.stringify(value ?? null).replace(/127\\.0\\.0\\.1:\\d+/g, "HOST"))
"""

FETCH = HELPERS + """
async function probe() {
  const out = {}
  const bytes = text => new TextEncoder().encode(text)
  const stream = (...parts) => new ReadableStream({start(c) { parts.forEach(p => c.enqueue(bytes(p))); c.close() }})
  const {url, port, server, stop} = await serve(async (req, res) => {
    const text = await body(req)
    const [, code, target] = /^\\/(\\d+)(.*)/.exec(req.url) ?? []
    if (code) {
      if (target) res.setHeader("Location", target)
      res.statusCode = +code
      return res.end("moved")
    }
    if (req.url === "/drop") return req.socket.destroy()
    if (req.url === "/half") { res.write("part"); return void setTimeout(() => res.destroy(), 5) }
    res.setHeader("Set-Cookie", ["a=1; Path=/", "b=2"])
    res.setHeader("X-List", ["1", "2"])
    res.end(JSON.stringify([req.method, req.url, req.rawHeaders, text]))
  })
  const show = async res => [res.status, res.statusText, res.ok, res.type, res.redirected, res.url,
    res.headers.getSetCookie(), res.headers.get("x-list"), await res.text(), res.bodyUsed]

  out.get = await show(await fetch(url + "/a?b=1#hash"))
  const form = new URLSearchParams({k: "v w"})
  for (const [name, init] of Object.entries({
    text: {body: "h\\u00e9"}, form: {body: form}, bytes: {body: new Uint8Array([65])}, none: {},
    blob: {body: new Blob(["b"], {type: "a/b"})}, stream: {body: stream("one", "two"), duplex: "half"},
    headers: {body: "x", headers: [["X-A", " 1 "], ["x-a", "2"], ["User-Agent", "me"], ["Cookie", "c=1"]]},
  })) out[name] = await show(await fetch(url, {method: "POST", ...init}))
  out.request = await show(await fetch(new Request(url, {method: "PUT", body: "r"})))
  for (const [method, code] of [["GET", 204], ["GET", 304], ["HEAD", 200], ["GET", 404], ["DELETE", 200]]) {
    const res = await fetch(url + "/" + code, {method})
    out[method + code] = [res.status, res.statusText, res.body === null, await res.text()]
  }

  const post = {method: "POST", body: "x", headers: {authorization: "secret"}}
  for (const code of [301, 302, 303, 307, 308]) out["follow" + code] = await show(await fetch(url + "/" + code + "/end", post))
  const other = await serve((req, res) => res.end(JSON.stringify(req.headers.authorization ?? null)))
  out.cross = await (await fetch(url + "/307" + other.url, post)).text()
  await other.stop()
  out.manual = await show(await fetch(url + "/302/end", {redirect: "manual"}))
  out.refuse = await failure(fetch(url + "/302/end", {redirect: "error"}))
  const spin = await serve((req, res) => res.writeHead(302, {location: "/"}).end())
  out.loop = await failure(fetch(spin.url))
  await spin.stop()

  out.dropped = await failure(fetch(url + "/drop"))
  out.cut = await failure((await fetch(url + "/half")).text())
  out.badPort = await failure(fetch("http://127.0.0.1:1/"))
  out.badURL = await failure(fetch("/relative"))
  out.badBody = await failure(fetch(url, {method: "POST", duplex: "half",
    body: new ReadableStream({pull(c) { c.error(Error("boom")) }})}))
  out.immutable = thrown(() => { throw Error("reference") })
  const res = await fetch(url)
  out.immutable = thrown(() => res.headers.set("a", "b"))
  const copy = res.clone()
  out.clone = [copy.url === res.url, copy.type, await copy.text() === await res.text()]
  await stop()
  await wait(10) // Node notices the closed connection with the next events.
  out.refused = await failure(fetch(url))
  const error = await fetch(url).catch(e => e.cause)
  out.fields = [error.syscall, error.address, error.port === port]
  out.localhost = (await fetch("http://localhost:" + port).catch(e => e.cause)).code
  return settle(out)
}
"""

STREAMS = HELPERS + """
async function probe() {
  const out = {}, text = "hello ".repeat(3000)
  const encode = {gzip: zlib.gzipSync, "x-gzip": zlib.gzipSync, br: zlib.brotliCompressSync, zstd: zlib.zstdCompressSync,
    deflate: zlib.deflateSync, raw: zlib.deflateRawSync, "gzip, br": x => zlib.brotliCompressSync(zlib.gzipSync(x)),
    unknown: x => x, broken: () => "not gzip"}
  const events = []
  const {url, stop} = await serve((req, res) => {
    const name = decodeURIComponent(req.url.slice(1))
    if (encode[name]) {
      res.setHeader("Content-Encoding", {raw: "deflate", broken: "gzip"}[name] ?? name)
      return res.end(encode[name](text))
    }
    if (name === "echo") return void req.pipe(res)
    if (name === "steps") {
      const gzip = zlib.createGzip()
      res.setHeader("Content-Encoding", "gzip")
      gzip.pipe(res)
      gzip.write("one")
      gzip.flush()
      return void setTimeout(() => gzip.end("two"), 10)
    }
    req.on("aborted", () => events.push("aborted"))
    req.on("close", () => events.push("request closed " + req.destroyed))
    res.on("close", () => events.push("response closed " + res.writableFinished))
    if (name === "sse") {
      res.writeHead(200, {"Content-Type": "text/event-stream"})
      res.write("data: 1\\n\\n")
    }
  })
  for (const name of Object.keys(encode)) {
    const res = await fetch(url + "/" + encodeURIComponent(name))
    const result = await res.text().catch(e => [e.name, e.message, e.cause.code])
    out[name] = [res.headers.get("content-encoding"), result === text || result]
  }
  const pieces = []
  for await (const part of (await fetch(url + "/steps")).body) pieces.push(Buffer.from(part).toString())
  out.steps = pieces

  let control
  const upload = new ReadableStream({start(c) { control = c }})
  const pending = fetch(url + "/echo", {method: "POST", duplex: "half", body: upload})
  control.enqueue(Buffer.from("a"))
  const reader = (await pending).body.getReader()
  const read = async () => { const {done, value} = await reader.read(); return done || Buffer.from(value).toString() }
  out.duplex = [await read()]
  control.enqueue(Buffer.from("b"))
  out.duplex.push(await read())
  control.close()
  out.duplex.push(await read())

  out.early = (await fetch(url + "/hang", {signal: AbortSignal.abort()}).catch(e => e)).name
  const reason = Error("mine")
  out.reason = await fetch(url, {signal: AbortSignal.abort(reason)}).catch(e => e === reason)
  out.timeout = (await fetch(url + "/hang", {signal: AbortSignal.timeout(20)}).catch(e => e)).name
  await until(() => events.length === 3)
  out.timeoutEvents = events.splice(0).sort()
  const abort = new AbortController()
  const sse = (await fetch(url + "/sse", {signal: abort.signal})).body.getReader()
  out.sse = Buffer.from((await sse.read()).value).toString()
  abort.abort()
  out.aborted = (await sse.read().catch(e => e)).name
  await until(() => events.length === 3)
  out.abortEvents = events.splice(0).sort()
  await (await fetch(url + "/sse")).body.cancel()
  await until(() => events.length === 3)
  out.cancelEvents = events.splice(0).sort()
  const byob = (await fetch(url + "/unknown")).body.getReader({mode: "byob"})
  out.byob = Buffer.from((await byob.read(new Uint8Array(3))).value).toString()
  await byob.cancel()
  await stop()
  return settle(out)
}
"""

SURFACE = HELPERS + """
async function probe() {
  const out = {}
  const raw = (port, text) => new Promise(done => {
    const socket = net.connect(port, "127.0.0.1")
    let data = ""
    socket.on("data", part => data += part).on("error", () => {}).on("close", () => done(data.replace(/Date: .*\\r\\n/g, "")))
    socket.write(text)
  })
  const send = (port, options = {}, data) => new Promise((done, fail) => {
    const req = http.request({port, host: "127.0.0.1", agent: false, ...options}, async res => done([res, await body(res)]))
    req.on("error", fail).end(data)
  })
  class Incoming extends http.IncomingMessage {}
  const {server, port, stop} = await serve((req, res) => {
    if (req.url === "/info") {
      const {socket} = req
      out.info = [req.rawHeaders.map(x => x.replace(/:\\d+$/, "")), req.headersDistinct.a, req.headers.a, req.httpVersion, req.httpVersionMajor,
        req.complete, req.trailers, req.rawTrailers, req.aborted, req.statusCode, req instanceof Incoming,
        socket === req.connection, socket.encrypted ?? null, socket.remoteAddress, socket.localPort === port,
        socket.remoteFamily, typeof socket.remotePort, socket.destroyed, socket.readyState, res.req === req]
      out.errors = [() => res.setHeader("a b", 1), () => res.setHeader("a", undefined), () => res.setHeader("a", "\\n"),
        () => res.writeHead(1), () => res.write(1)].map(thrown)
      res.setHeader("A", "1").appendHeader("a", "2")
      res.setHeaders(new Map([["B", "3"]]))
      out.headers = [res.getHeaderNames(), res.getRawHeaderNames(), {...res.getHeaders()}, res.hasHeader("b"), res.headersSent]
      res.flushHeaders()
      out.sent = [res.headersSent, thrown(() => res.setHeader("c", 1)), thrown(() => res.writeHead(200))]
      return res.end()
    }
    if (req.url === "/array") return res.writeHead(201, "Fine", ["X-A", "1", "x-a", "2"]).end("body")
    if (req.url === "/parts") {
      res.write("a"); res.write("b")
      return void setTimeout(() => { res.cork(); res.write("c"); res.write("d"); res.uncork(); res.end() }, 5)
    }
    if (req.url === "/hints") {
      res.writeEarlyHints({link: "</a.css>; rel=preload"})
      res.writeProcessing()
      return res.end("hinted")
    }
    if (req.url === "/slow") return res.setTimeout(10, () => res.end("late"))
    if (req.url === "/hang") return
    req.resume().on("end", () => {
      res.writeHead(200, {Trailer: "X-End"})
      res.write(JSON.stringify([req.trailers, req.rawTrailers, req.complete]))
      res.addTrailers({"X-End": "yes"})
      res.end()
    })
  }, "127.0.0.1", {IncomingMessage: Incoming, keepAliveTimeout: 3000})

  await send(port, {path: "/info", headers: {A: ["x", "y"], Cookie: ["c=1", "d=2"]}})
  const get = path => raw(port, "GET " + path + " HTTP/1.1\\r\\nHost: h\\r\\nConnection: close\\r\\n\\r\\n")
  out.wire = [await get("/array"), await get("/parts"), await get("/hints"), await get("/")]
  out.kept = (await send(port, {headers: {connection: "keep-alive"}}))[0].headers["keep-alive"]
  const upload = http.request({port, method: "POST", headers: {Trailer: "x-t"}})
  upload.write("data")
  upload.addTrailers({"X-T": "1"})
  upload.end()
  const [reply] = await once(upload, "response")
  out.trailers = [JSON.parse(await body(reply)), reply.trailers, reply.rawTrailers]
  out.bad = []
  for (const text of ["NOPE / HTTP/1.1\\r\\n\\r\\n", "GET / HTTP/1.1\\r\\n\\r\\n", "GET / HTTP/1.1\\r\\nA: " + "x".repeat(20000) + "\\r\\n\\r\\n",
    "GET / HTTP/1.1\\r\\nHost: h\\r\\nBad Name: 1\\r\\n\\r\\n", "POST / HTTP/1.1\\r\\nHost: h\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\nzz\\r\\n"])
    out.bad.push(await raw(port, text))
  server.once("clientError", (error, socket) => {
    out.clientError = [error.code, error.message, Buffer.isBuffer(error.rawPacket)]
    socket.end("HTTP/1.1 499 Mine\\r\\n\\r\\n")
  })
  out.bad.push(await raw(port, "NOPE / HTTP/1.1\\r\\n\\r\\n"))
  out.late = (await send(port, {path: "/slow"}))[1]

  const events = []
  const expecting = http.request({port, method: "POST", headers: {Expect: "100-continue"}, path: "/hints"})
  expecting.on("information", info => events.push([info.statusCode, info.headers.link ?? null]))
  expecting.on("continue", () => { events.push("continue"); expecting.end() })
  expecting.flushHeaders()
  const [hinted] = await once(expecting, "response")
  await body(hinted)
  out.information = events
  server.on("upgrade", (req, socket) => {
    socket.write("HTTP/1.1 101 Switching Protocols\\r\\nConnection: Upgrade\\r\\nUpgrade: echo\\r\\n\\r\\n")
    socket.pipe(socket)
  })
  const upgrade = http.request({port, headers: {Connection: "Upgrade", Upgrade: "echo"}})
  upgrade.end()
  const [switched, socket] = await once(upgrade, "upgrade")
  socket.write("ping")
  out.upgrade = [switched.statusCode, String((await once(socket, "data"))[0])]
  socket.destroy()

  const agent = new http.Agent({keepAlive: true, maxSockets: 1})
  out.reuse = (await Promise.all([1, 2, 3].map(() => send(port, {agent})))).map(([res]) => res.statusCode)
  await until(() => Object.keys(agent.freeSockets).length)
  let closed = false
  const hanging = send(port, {path: "/hang"}).catch(e => [e.code, e.message])
  await once(server, "request")
  server.close(() => { closed = true })
  await wait(20)
  out.closing = [closed, server.listening, Object.keys(agent.freeSockets).length]
  server.closeAllConnections()
  out.hanging = await hanging
  await until(() => closed)
  out.stopped = await new Promise(done => server.close(e => done([e.code, e.message])))

  const fresh = http.createServer()
  out.defaults = [fresh.keepAliveTimeout, fresh.headersTimeout, fresh.requestTimeout, fresh.timeout, fresh.listening, fresh.address()]
  out.listen = [thrown(() => fresh.listen(70000)), thrown(() => fresh.listen({}))]
  for (const args of [[], [0], ["0"], [{port: 0}], [{port: 0, host: "127.0.0.1"}], [0, "127.0.0.1", 10], [0, "0.0.0.0"], [0, "::1"]]) {
    const other = http.createServer({}, (req, res) => res.end(req.socket.remoteAddress))
    await new Promise(done => other.listen(...args, done))
    const {address, family} = other.address()
    const [, seen] = await send(other.address().port, {host: address === "::1" ? "::1" : "127.0.0.1"})
    out.listen.push([address, family, seen])
    await new Promise(done => other.close(done))
  }
  out.options = [{path: "/a b"}, {method: "A B"}, {protocol: "ftp:"}].map(options => thrown(() => http.request(options)))
  await stop()
  return settle(out)
}
"""

CONTEXT = HELPERS + """
import {AsyncLocalStorage} from "node:async_hooks"
import dc from "node:diagnostics_channel"
async function probe() {
  const store = new AsyncLocalStorage(), out = {}, seen = []
  const names = ["http.server.request.start", "http.server.response.finish", "undici:request:create", "undici:request:headers"]
  for (const name of names) dc.subscribe(name, ({request}) => seen.push([name, request.method, store.getStore()]))
  const server = http.createServer((req, res) => {
    const at = [store.getStore()]
    req.on("data", () => at.push(store.getStore()))
    req.on("end", () => { at.push(store.getStore()); setTimeout(() => res.end(JSON.stringify([...at, store.getStore()])), 1) })
  })
  store.run("listen", () => server.listen(0, "127.0.0.1"))
  await once(server, "listening")
  const url = "http://127.0.0.1:" + server.address().port
  await store.run("client", async () => {
    const res = await fetch(url, {method: "POST", body: "x"})
    out.fetched = store.getStore()
    out.server = await res.json()
    out.read = store.getStore()
  })
  const agent = new http.Agent({keepAlive: true})
  out.http = []
  for (const name of ["first", "second"]) await store.run(name, () => new Promise(done => {
    http.get(url, {agent}, res => {
      out.http.push(store.getStore())
      res.on("data", () => out.http.push(store.getStore())).on("end", done)
    })
  }))
  agent.destroy()
  await new Promise(done => { server.close(done); server.closeAllConnections() })
  out.channels = seen.sort((a, b) => String(a) < String(b) ? -1 : 1)
  return out
}
"""


class VitestFetch(ViteProject, unittest.TestCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")

    def compare(self, source):
        ref = self.write("ref.mjs", source + "\nconsole.log(JSON.stringify(await probe()))")
        expected = json.loads(subprocess.check_output(["node", ref], cwd=self.root, text=True, timeout=30))
        self.write("probe.test.ts", source + """
          test("matches Node", async () => {
            const actual = await probe(), expected = REFERENCE
            for (const key of Object.keys(expected)) expect([key, actual[key]]).toEqual([key, expected[key]])
            expect(actual).toEqual(expected)
          })
        """.replace("REFERENCE", json.dumps(expected)))
        self.cli()

    def test_fetch_matches_node(self):
        self.compare(FETCH)

    def test_streams_and_cancellation_match_node(self):
        self.compare(STREAMS)

    def test_http_surface_matches_node(self):
        self.compare(SURFACE)

    def test_async_context_and_diagnostics_match_node(self):
        self.compare(CONTEXT)

    def test_a_running_test_waits_for_unreferenced_timers(self):
        # A Vitest worker outlives its timers. Earlier this ended the file with
        # "Promise did not settle. No pending timers."
        self.write("unref.test.ts", HELPERS + """
          test("unref", async () => {
            const {server, url, stop} = await serve((req, res) => res.write("x"))
            server.unref()
            await new Promise(done => setTimeout(done, 5).unref())
            const reader = (await fetch(url)).body.getReader()
            await reader.read()
            await new Promise(done => setTimeout(done, 5).unref())
            await stop()
          })
          test("a forgotten server does not keep the file alive", async () => {
            const {url} = await serve((req, res) => { res.write("x"); setInterval(() => res.write("y"), 1) })
            await fetch(url)
          })
        """)
        self.cli(passed=2)
        self.cli(passed=2, stdin=True)

    def test_a_request_without_an_answer_still_fails(self):
        self.write("hang.test.ts", HELPERS + """
          test("never answered", async () => {
            const {url} = await serve(() => {})
            await fetch(url)
          }, 50)
        """)
        self.assertIn("callback limit", self.cli(passed=0, failed=1)["errors"][0])

    def test_bodies_above_64_mib(self):
        self.write("large.test.ts", HELPERS + """
          import {createHash} from "node:crypto"
          test("the server answers 413", async () => {
            const limit = 64 * 1024 * 1024
            const {url, stop} = await serve((req, res) => {
              let size = 0
              const source = req.headers["content-encoding"] ? req.pipe(zlib.createGunzip()) : req
              source.on("data", part => {
                size += part.length
                if (size > limit && !res.headersSent) res.writeHead(413, {Connection: "close"}).end("too large")
              })
              source.on("end", () => { if (!res.headersSent) res.end(String(size)) })
            })
            const data = Buffer.alloc(limit + 1)
            const packed = {body: zlib.gzipSync(data), headers: {"content-encoding": "gzip"}}
            for (const init of [{body: data}, packed]) {
              const res = await fetch(url, {method: "POST", ...init})
              expect([res.status, await res.text()]).toEqual([413, "too large"])
            }
            expect(await (await fetch(url, {method: "POST", body: data.subarray(1)})).text()).toBe(String(limit))
            expect(createHash("sha1").update(data).digest("hex")).toBe("SHA1")
            await stop()
          })
        """.replace("SHA1", __import__("hashlib").sha1(bytes(64 * 1024 * 1024 + 1)).hexdigest()))
        self.cli()

    def test_other_hosts_and_host_ports_stay_unreachable(self):
        with socket.socket() as host:
            host.bind(("127.0.0.1", 0))
            host.listen()
            self.write("offline.test.ts", HELPERS + """
              test("no network", async () => {
                const {port, stop} = await serve((req, res) => res.writeHead(302, {location: "http://192.0.2.1/"}).end())
                for (const url of ["http://example.invalid", "https://example.invalid/a", "http://192.0.2.1:" + port,
                                   "http://127.0.0.1:" + port, "ftp://127.0.0.1", "data:text/plain,x"])
                  await expect(fetch(url)).rejects.toThrow("fetch is unsupported: there is no network. Mock it.")
                const error = await fetch("http://127.0.0.1:HOST").catch(e => e)
                expect([error.message, error.cause.code]).toEqual(["fetch failed", "ECONNREFUSED"])
                await expect(fetch("https://127.0.0.1:" + port)).rejects.toThrow("fetch failed")
                await stop()
              })
              test("stubs win", async () => {
                vi.stubGlobal("fetch", async () => new Response("stub"))
                expect(await (await fetch("http://example.invalid")).text()).toBe("stub")
                vi.unstubAllGlobals()
                await expect(fetch("http://example.invalid")).rejects.toThrow("no network")
              })
            """.replace("HOST", str(host.getsockname()[1])))
            self.cli(passed=2)
            host.setblocking(False)
            with self.assertRaises(BlockingIOError):
                host.accept()

    def test_wrong_expectations_and_handler_errors_fail(self):
        self.write("wrong.test.ts", HELPERS + """
          test("wrong body", async () => {
            const {url} = await serve((req, res) => res.end("actual"))
            expect(await (await fetch(url)).text()).toBe("expected")
          })
          test("right body", async () => {
            const {url} = await serve((req, res) => res.end("actual"))
            expect(await (await fetch(url)).text()).toBe("actual")
          })
        """)
        self.assertIn("wrong body", self.cli(passed=1, failed=1)["errors"][0])
        self.write("wrong.test.ts", HELPERS + """
          test("handler", async () => {
            const {url} = await serve(() => { throw Error("handler failed") })
            await fetch(url).catch(() => {})
          })
        """)
        self.assertIn("handler failed", self.cli(passed=0, failed=1)["errors"][0])

    def test_a_server_is_private_to_its_file(self):
        self.write("a.test.ts", HELPERS + """
          test("listen", async () => {
            const server = http.createServer((req, res) => res.end("a")).listen(8183)
            await once(server, "listening")
            expect(await (await fetch("http://localhost:8183")).text()).toBe("a")
          })
        """)
        self.write("b.test.ts", """
          test("refused", async () => {
            const error = await fetch("http://localhost:8183").catch(e => e)
            expect(error.cause.code).toBe("ECONNREFUSED")
          })
        """)
        self.cli("--serial", passed=2)
        self.cli(passed=2)

    def test_connections_can_be_intercepted(self):
        # Libraries such as msw replace this method and answer over the socket.
        self.write("intercept.test.ts", """
          import net from "node:net"
          import {HTTPParser} from "_http_common"
          test("a replaced connect sees every client", async () => {
            const {connect} = net.Socket.prototype, targets = []
            net.Socket.prototype.connect = function (...args) {
              const [options] = Array.isArray(args[0]) ? args[0] : args
              targets.push(options.host)
              return connect.apply(this, args)
            }
            try { await fetch("http://api.example.invalid/").catch(() => {}) }
            finally { net.Socket.prototype.connect = connect }
            expect(targets).toEqual(["api.example.invalid"])
            const parser = new HTTPParser(), seen = []
            parser.initialize(HTTPParser.REQUEST, {})
            parser[HTTPParser.kOnHeadersComplete] = (major, minor, headers, method, url) => { seen.push(url, headers) }
            parser.execute(Buffer.from("GET /x HTTP/1.1\\r\\nA: b\\r\\n\\r\\n"))
            expect(seen).toEqual(["/x", ["A", "b"]])
          })
          test("process looks like Node to libraries", () => {
            expect(Object.prototype.toString.call(process)).toBe("[object process]")
          })
        """)
        self.cli(passed=2)


if __name__ == "__main__":
    unittest.main()
