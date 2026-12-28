"""Offline loopback endpoints for configured native Vitest files."""

import json
import socket
import subprocess
import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


ROUND_TRIP = """
import http from "node:http"
import net from "node:net"
import {once} from "node:events"
const host = "127.0.0.1"
async function listen(server) {
  server.listen(0, host)
  await once(server, "listening")
  return server.address().port
}
async function close(server) {
  await new Promise((resolve, reject) => server.close(err => err ? reject(err) : resolve()))
}
async function probe() {
  const values = []
  const tcp = net.createServer(peer => {
    peer.on("data", bytes => peer.write(bytes))
  })
  const port = await listen(tcp)
  const client = net.createConnection(port, host)
  const received = []
  client.on("data", data => received.push(...data))
  client.write(Buffer.from([0, 3]))
  client.end(Buffer.from([255]))
  await once(client, "close")
  values.push(received)
  await close(tcp)

  const web = http.createServer((request, response) => {
    const body = []
    request.on("data", bytes => body.push(...bytes))
    request.on("end", () => {
      values.push([request.method, request.url, request.headers["x-name"], body])
      response.writeHead(201, {"X-Reply":"received"})
      response.write("one")
      response.end("two")
    })
  })
  const webPort = await listen(web)
  const req = http.request({host, port:webPort, path:"/sample?q=2", method:"POST",
    headers:{"X-Name":"test"}, agent:false})
  const reply = once(req, "response")
  req.write("ab")
  req.end("c")
  const [res] = await reply
  const chunks = []
  for await (const chunk of res) chunks.push(chunk)
  values.push([res.statusCode, res.statusMessage, res.headers["x-reply"],
    Buffer.concat(chunks).toString()])
  await close(web)
  values.push(web.listening, web.address())
  for (const [method, status] of [["HEAD", 200], ["GET", 204], ["GET", 304], ["GET", 200]]) {
    const server = http.createServer((request, response) => {
      response.setHeader("X-Reply", "present")
      if (status === 204) response.statusCode = status
      else response.writeHead(status)
      response.write("one")
      response.end("two")
    })
    const port = await listen(server)
    const request = http.request({host, port, method, agent:false})
    const response = once(request, "response")
    request.end()
    const [message] = await response
    const parts = []
    for await (const chunk of message) parts.push(chunk)
    values.push([method, message.statusCode, message.headers["x-reply"],
      message.complete, Buffer.concat(parts).toString()])
    await close(server)
  }
  return values
}
"""


class VitestLoopback(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")

    def test_native_streams_match_node(self):
        ref = self.write("ref.mjs", ROUND_TRIP + "\nconsole.log(JSON.stringify(await probe()))")
        expected = subprocess.check_output(["node", ref], cwd=self.root, text=True, timeout=15)
        self.write("round.test.ts", ROUND_TRIP + """
          test("TCP and HTTP bodies", async () => {
            expect(await probe()).toEqual(REFERENCE)
          })
        """.replace("REFERENCE", json.dumps(json.loads(expected))))
        self.cli()
        self.cli(stdin=True)

    def test_resolver_refusal_and_dropped_tls_connection(self):
        self.write("connect.test.ts", """
          import {createServer} from "node:net"
          import tls from "node:tls"
          import {once} from "node:events"
          test("only approved addresses can reach the listener", async () => {
            let hits = 0, handshakes = 0, lookups = 0
            const server = createServer(socket => { hits++; socket.destroy() })
            server.listen(0, "127.0.0.1")
            await once(server, "listening")
            const port = server.address().port
            function attempt(host, lookup) {
              const socket = tls.connect({host,port,lookup}, () => handshakes++)
              return new Promise(resolve => socket.once("error", resolve))
            }
            const refusal = Error("blocked")
            const deny = (host, opts, cb) => { lookups++; cb(refusal) }
            expect(await attempt("example.invalid", deny)).toBe(refusal)
            expect(hits).toBe(0)
            expect((await attempt("example.invalid", (host, opts, cb) => {
              lookups++; cb(null, "127.0.0.1", 4)
            })).code).toBe("ECONNRESET")
            expect((await attempt("127.0.0.1", deny)).code).toBe("ECONNRESET")
            expect([hits, lookups, handshakes]).toEqual([2, 2, 0])
            await new Promise(resolve => server.close(resolve))
            expect((await attempt("127.0.0.1")).code).toBe("ECONNREFUSED")
            const plain = createServer(socket => {
              socket.on("data", () => { throw Error("wrote plaintext") })
            })
            plain.listen(port, "127.0.0.1")
            await once(plain, "listening")
            expect((await attempt("127.0.0.1")).code).toBe("EPROTONOSUPPORT")
            expect(handshakes).toBe(0)
            await new Promise(resolve => plain.close(resolve))
          })
        """)
        self.cli()

    def test_host_network_stays_offline(self):
        self.write("offline.test.ts", """
          import net from "node:net"
          import http from "node:http"
          import https from "node:https"
          import {once} from "node:events"
          test("no OS listeners or outbound requests", async () => {
            const server = net.createServer()
            server.listen(8080, "0.0.0.0")
            await once(server, "listening")
            expect(server.address()).toEqual({address:"0.0.0.0", family:"IPv4", port:8080})
            await new Promise(resolve => server.close(resolve))
            server.listen(8080, "192.0.2.1")
            expect((await once(server, "error"))[0].code).toBe("EADDRNOTAVAIL")
            expect(() => https.get("https://example.invalid")).toThrow("offline")
            const listener = net.createServer(() => { throw Error("outside connection") })
            listener.listen(8181, "127.0.0.1")
            await once(listener, "listening")
            const conflict = http.createServer(() => {})
            conflict.listen(8181, "127.0.0.1")
            expect((await once(conflict, "error"))[0].code).toBe("EADDRINUSE")
            const attempts = [
              net.connect(8181, "192.0.2.1"),
              net.connect({port:8181, host:"example.invalid", lookup:(host,o,cb)=>cb(null,"192.0.2.1",4)}),
              http.get("http://example.invalid:8181/"),
            ]
            const failures = await Promise.all(attempts.map(socket => once(socket, "error")))
            for (const [error] of failures) expect(error.code).toBe("ENETUNREACH")
            await new Promise(resolve => listener.close(resolve))
          })
        """)
        self.cli()

    def test_host_port_is_neither_contacted_nor_reserved(self):
        with socket.socket() as host:
            host.bind(("127.0.0.1", 0))
            host.listen()
            self.write("isolation.test.ts", """
              import net from "node:net"
              import {once} from "node:events"
              test("same port in different namespaces", async () => {
                const port = HOST_PORT
                const [error] = await once(net.connect(port, "127.0.0.1"), "error")
                expect(error.code).toBe("ECONNREFUSED")
                const server = net.createServer()
                server.listen(port, "127.0.0.1")
                await once(server, "listening")
                await new Promise(resolve => server.close(resolve))
              })
            """.replace("HOST_PORT", str(host.getsockname()[1])))
            self.cli()
            host.setblocking(False)
            with self.assertRaises(BlockingIOError):
                host.accept()

    def test_listeners_and_home_are_private_to_each_file(self):
        (self.home / "private").write_text("host sentinel")
        for name in ("a", "b"):
            self.write(name + ".test.ts", """
              import {homedir} from "node:os"
              import {createServer} from "node:net"
              import {once} from "node:events"
              import fs from "node:fs"
              test("fresh", async () => {
                const home = homedir()
                expect(fs.existsSync(home + "/private")).toBe(false)
                fs.writeFileSync(home + "/private", "virtual")
                expect(fs.readFileSync(homedir() + "/private", "utf8")).toBe("virtual")
                const server = createServer()
                server.listen(8182, "127.0.0.1")
                await once(server, "listening")
              })
            """)
        self.cli(passed=2)
        self.cli(passed=2, stdin=True)
        self.assertEqual((self.home / "private").read_text(), "host sentinel")

    def test_aborted_upload_can_be_followed_by_cleanup(self):
        self.write("abort.test.ts", """
          import http from "node:http"
          import {once} from "node:events"
          test("abort and delete", async () => {
            const methods = []
            let aborted
            const noticed = new Promise(resolve => { aborted = resolve })
            const controller = new AbortController()
            const server = http.createServer((request, response) => {
              methods.push(request.method)
              if (request.method === "DELETE") {
                response.writeHead(204).end()
                return
              }
              request.on("aborted", () => aborted(true))
              request.on("data", () => controller.abort())
            })
            server.listen(0, "127.0.0.1")
            await once(server, "listening")
            const target = {host:"127.0.0.1", port:server.address().port, path:"/staging"}
            const put = http.request({...target, method:"PUT", signal:controller.signal})
            const failed = once(put, "error")
            put.write(Buffer.from([0,1]))
            expect((await failed)[0].name).toBe("AbortError")
            // As in Node, the server learns of it after the client.
            expect(await noticed).toBe(true)
            const remove = http.request({...target, method:"DELETE"})
            const received = once(remove, "response")
            remove.end()
            expect((await received)[0].statusCode).toBe(204)
            expect(methods).toEqual(["PUT","DELETE"])
            await new Promise(resolve => server.close(resolve))
          })
        """)
        self.cli()

    def test_listener_exceptions_fail_even_when_client_handles_errors(self):
        self.write("fail.test.ts", """
          import http from "node:http"
          test("server failure", async () => {
            const server = http.createServer(() => { throw Error("handler failed") })
            await new Promise(resolve => server.listen(0,"127.0.0.1",resolve))
            await new Promise(resolve => {
              http.get({host:"127.0.0.1", port:server.address().port})
                .on("error", resolve)
            })
          })
        """)
        self.assertIn("handler failed", self.cli(passed=0, failed=1)["errors"][0])
