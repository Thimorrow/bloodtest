"""Real loopback servers and clients of node:http, node:net and fetch.

The reference runs use the installed Node, which binds the same sockets.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
PRELUDE = """
import { test } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import net from "node:net";
const listen = server => new Promise(resolve => server.listen(0, "127.0.0.1", () => resolve(server.address().port)));
const close = server => new Promise(resolve => server.close(resolve));
"""


class LocalServer(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "server.test.mjs"
        self.env = {**os.environ, "HOME": tmp.name, "PATH": ""}

    def cli(self, *args, status=0):
        result = subprocess.run(args, cwd=self.root, env=self.env, text=True, capture_output=True,
                                timeout=30, check=False)
        self.assertEqual(result.returncode, status, result)
        return result.stdout

    def blood(self, source, status=0):
        self.path.write_text(PRELUDE + source)
        return json.loads(self.cli(ROOT / "bloodtest", "--blood", "--json", self.path, status=status))

    def parity(self, source):
        report = self.blood(source)
        self.assertGreater(report["passed"], 0)
        if NODE:
            self.assertIn(f"# pass {report['passed']}\n", self.cli(NODE, "--test", "--test-reporter=tap", self.path))

    def test_requests_reach_the_server(self):
        self.parity("""
            test("http", async () => {
                const server = http.createServer(async (request, response) => {
                    let body = "";
                    for await (const chunk of request) body += chunk;
                    if (request.url === "/chunks") { response.write("one,"); setTimeout(() => response.end("two"), 2); return; }
                    response.writeHead(201, "Made", { "X-Method": request.method });
                    response.end(body.toUpperCase());
                });
                const port = await listen(server);
                assert.deepEqual(server.address(), { address: "127.0.0.1", family: "IPv4", port });
                const answer = await new Promise((resolve, reject) => {
                    const request = http.request({ host: "127.0.0.1", port, method: "PUT" }, response => {
                        let text = "";
                        response.setEncoding("utf8");
                        response.on("data", chunk => { text += chunk; });
                        response.on("end", () => resolve([response.statusCode, response.statusMessage, response.headers["x-method"], text]));
                    });
                    request.on("error", reject);
                    request.end("h\\u00e4l");
                });
                assert.deepEqual(answer, [201, "Made", "PUT", "H\\u00c4L"]);
                const fetched = await fetch(`http://localhost:${port}/chunks`);
                assert.equal(fetched.headers.get("transfer-encoding"), "chunked");
                assert.equal(await fetched.text(), "one,two");
                server.closeAllConnections();
                await close(server);
                assert.equal(server.listening, false);
            });
        """)

    def test_sockets_pipe_and_report_errors(self):
        self.parity("""
            test("echo", async () => {
                const server = net.createServer(socket => socket.pipe(socket));
                const port = await listen(server);
                const client = net.connect(port, "127.0.0.1");
                let got = "";
                client.on("data", chunk => { got += chunk; if (got.length === 200000) client.end(); });
                client.write("x".repeat(200000));
                await new Promise(resolve => client.on("close", resolve));
                assert.equal(got.length, 200000);
                const busy = await new Promise(resolve => net.createServer().on("error", resolve).listen(port, "127.0.0.1"));
                assert.equal(busy.code, "EADDRINUSE");
                await close(server);
                const refused = await new Promise(resolve => net.connect(port, "127.0.0.1").on("error", resolve));
                assert.deepEqual([refused.code, refused.syscall, refused.port], ["ECONNREFUSED", "connect", port]);
                await assert.rejects(fetch(`http://127.0.0.1:${port}/`), error => error.cause.code === "ECONNREFUSED");
            });
        """)

    def test_only_loopback_is_reachable(self):
        report = self.blood("""
            test("bind", () => { http.createServer().listen(0, "192.0.2.1"); });
            test("connect", () => { net.connect(80, "192.0.2.1"); });
            test("name", () => { http.get("http://example.invalid/"); });
            test("fetch", async () => { await fetch("http://192.0.2.1/"); });
        """, status=1)
        self.assertEqual((report["passed"], report["failed"]), (0, 4), report)

    def test_unspecified_host_binds_to_loopback(self):
        report = self.blood("""
            test("hosts", async () => {
                for (const host of [undefined, "0.0.0.0", "::", "localhost"]) {
                    const server = net.createServer();
                    await new Promise(resolve => server.listen(0, host, resolve));
                    assert.equal(server.address().address, "127.0.0.1");
                    await close(server);
                }
            });
        """)
        self.assertEqual(report["passed"], 1, report)

    def test_file_end_closes_an_open_server(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        source = f"""
            test("left open", async () => {{
                await new Promise(resolve => http.createServer(() => {{}}).listen({port}, "127.0.0.1", resolve));
                http.get("http://127.0.0.1:{port}/").on("error", () => {{}});
            }});
        """
        started = time.monotonic()
        self.assertEqual(self.blood(source)["passed"], 1)
        self.assertLess(time.monotonic() - started, 10)
        with self.assertRaises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", port), 1)
        # Nothing keeps the port for the next file either.
        self.assertEqual(self.blood(source)["passed"], 1)

    def test_limits_fail_visibly(self):
        report = self.blood("""
            test("headers", async () => {
                const server = http.createServer((request, response) => response.end("reached"));
                const port = await listen(server);
                const client = net.connect(port, "127.0.0.1");
                let got = "";
                client.on("data", chunk => { got += chunk; });
                client.write("GET / HTTP/1.1\\r\\nHost: x\\r\\nX-Big: " + "y".repeat(20000) + "\\r\\n\\r\\n");
                await new Promise(resolve => client.on("close", resolve));
                assert.match(got, /^HTTP\\/1.1 431 /);
                await close(server);
            });
            test("sockets", async () => {
                const codes = [];
                const server = net.createServer().on("error", error => codes.push(error.code));
                const port = await listen(server);
                for (let i = 0; i < 300; i++) net.connect(port, "127.0.0.1").on("error", error => codes.push(error.code));
                await new Promise(resolve => setTimeout(resolve, 50));
                assert.ok(codes.includes("EMFILE"), codes.join());
            });
        """)
        self.assertEqual((report["passed"], report["failed"]), (2, 0), report)

    def test_child_processes_and_sockets_share_the_event_loop(self):
        client = ("import sys, urllib.request as u; "
                  "print(u.build_opener(u.ProxyHandler({})).open(sys.argv[1]).read().decode())")
        report = self.blood(f"""
            import {{ execFile, spawnSync }} from "node:child_process";
            const run = (...args) => new Promise((resolve, reject) =>
                execFile({json.dumps(sys.executable)}, args, (error, out) => error ? reject(error) : resolve(out.trim())));
            test("a child asks the server of its parent", async () => {{
                const server = http.createServer((request, response) => setTimeout(() => response.end("got " + request.url), 20));
                const port = await listen(server);
                const answers = await Promise.all(["/a", "/b"].map(path => run("-c", {json.dumps(client)}, `http://127.0.0.1:${{port}}${{path}}`)));
                assert.deepEqual(answers, ["got /a", "got /b"]);
                let accepted = 0;
                server.on("connection", () => accepted++);
                net.connect(port, "127.0.0.1").unref();
                assert.equal(spawnSync({json.dumps(sys.executable)}, ["-c", ""]).status, 0);
                assert.equal(accepted, 0);
                await run("-c", "import time; time.sleep(0.05)");
                assert.equal(accepted, 1);
                server.closeAllConnections();
                await close(server);
            }});
        """)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_other_programs_can_talk_to_the_server(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        answers = []

        def client():
            for _ in range(200):
                try:
                    with socket.create_connection(("127.0.0.1", port), 2) as peer:
                        peer.sendall(b"GET /hi HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
                        data = b""
                        while chunk := peer.recv(4096):
                            data += chunk
                        answers.append(data)
                        return
                except ConnectionRefusedError:
                    time.sleep(0.02)

        thread = threading.Thread(target=client)
        thread.start()
        self.addCleanup(thread.join)
        self.assertEqual(self.blood(f"""
            test("outside client", async () => {{
                await new Promise(resolve => {{
                    const server = http.createServer((request, response) => {{
                        response.end("path " + request.url);
                        server.close(resolve);
                    }});
                    server.listen({port}, "127.0.0.1");
                }});
            }});
        """)["passed"], 1)
        thread.join()
        self.assertTrue(answers and answers[0].startswith(b"HTTP/1.1 200 OK\r\n"), answers)
        self.assertTrue(answers[0].endswith(b"path /hi"), answers)


if __name__ == "__main__":
    unittest.main()
