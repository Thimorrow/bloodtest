"""Node metadata and in-memory helpers must work without Node in PATH."""

import json
import subprocess
import unittest

if __package__:
    from . import test_host
else:
    import test_host


PROBE = r"""
import http, {Agent, validateHeaderName, validateHeaderValue} from "node:http";
import https from "https";
import {constants as http2Constants} from "http2";
import {createRequire, isBuiltin, builtinModules} from "node:module";
import {readFileSync} from "node:fs";
import constants from "node:constants";

function probe() {
  const agent = new Agent({keepAlive:true, maxSockets:3});
  const get = createRequire(import.meta.url);
  const names = ["http", "node:http", "test", "node:test", "node:node:path", "unknown", null];
  const result = [
    agent.protocol, agent.defaultPort, agent.maxSockets, agent.keepAlive,
    agent.getName({host:"site",port:91,localAddress:"here",family:4,socketPath:"/x"}),
    new https.Agent().defaultPort, https.globalAgent.protocol,
    http.METHODS.includes("PATCH"), http.STATUS_CODES[206], http.maxHeaderSize, http2Constants.HTTP2_HEADER_PATH,
    get("fs").readFileSync === readFileSync, get("fs") === get("node:fs"),
    createRequire(new URL(import.meta.url)).resolve("node:fs"),
    get("module").Module === get("node:module"),
    Object.isFrozen(constants), constants.O_RDONLY, constants.EACCES, constants.SIGTERM,
    get("constants") === constants,
    names.map(n => [isBuiltin(n), builtinModules.includes(n)]),
  ];
  agent.destroy();
  for (const fn of [
    () => validateHeaderName("x-Header"), () => validateHeaderName("hello bad"),
    () => validateHeaderName(""), () => validateHeaderValue("x", "é\t"),
    () => validateHeaderValue("x", 123), () => validateHeaderValue("x", "a\r\nb"),
    () => validateHeaderValue("x", undefined), () => createRequire("relative.js"),
  ]) {
    try { fn(); result.push(true); } catch (e) { result.push(e.code); }
  }
  return result;
}
"""


class NodeMetadata(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_metadata_matches_node(self):
        ref = self.root / "probe.mjs"
        ref.write_text(PROBE + "\nconsole.log(JSON.stringify(probe()))")
        expected = json.loads(subprocess.check_output(["node", ref], text=True, timeout=15))
        source = PROBE + """
        test("metadata", () => {
          expect(probe()).toEqual(REFERENCE)
          expect(require("http")).toBe(require("node:http"))
          expect(require("module")).toBe(require("node:module"))
          expect(process.argv.slice(2)).toEqual([])
        })
        """.replace("REFERENCE", json.dumps(expected))
        self.check(source, passed=1)
        self.check(source, passed=1, reruns=2)

    def test_unsupported_io_fails(self):
        self.check("""
          import {createRequire} from "module"
          import http from "http"
          import https from "node:https"
          import http2 from "node:http2"
          test("offline", () => {
            const load = createRequire("/")
            expect(() => load("_http_agent")).toThrow("Unsupported import")
            expect(() => load("cluster").fork()).toThrow("unsupported in Bloodtest")
            expect(() => new (load("worker_threads").Worker)("throw Error('must not run')", {eval:true}))
              .toThrow("offline")
            expect(() => load("./side-effect")).toThrow("Cannot find module './side-effect'")
            expect(() => http.createServer()).toThrow("offline")
            expect(() => https.get("https://example.invalid")).toThrow("offline")
            expect(() => http2.connect("https://example.invalid")).toThrow("offline")
          })
        """, passed=1)

    def test_blob_urls_share_a_registry_only_during_the_file(self):
        self.check("""
          import {Blob,resolveObjectURL} from 'node:buffer'
          import {URL} from 'node:url'
          import {ReadableStream} from 'node:stream/web'
          test('blob URL', async () => {
            if (globalThis.previous) expect(resolveObjectURL(globalThis.previous)).toBeUndefined()
            const b = new Blob(['one'], {type:'text/plain'})
            globalThis.previous = URL.createObjectURL(b)
            const id = URL.createObjectURL(b)
            expect(id.startsWith('blob:nodedata:')).toBe(true)
            expect(globalThis.previous).not.toBe(id)
            const data = resolveObjectURL(id+'#preview')
            expect(data).not.toBe(b)
            expect(data.type).toBe('text/plain')
            expect(await data.text()).toBe('one')
            expect(data.stream()).toBeInstanceOf(ReadableStream)
            URL.revokeObjectURL(id)
            expect(resolveObjectURL(id)).toBeUndefined()
            expect(() => URL.createObjectURL('value')).toThrow(TypeError)
          })
        """, passed=1, reruns=2)

    def test_allocation_sizes_and_views(self):
        self.check("""
          import {Buffer} from "node:buffer"
          test("allocators", () => {
            for (const allocate of [Buffer.allocUnsafe, Buffer.allocUnsafeSlow]) {
              const b = allocate(8)
              b.writeUInt32BE(0x02030405,2)
              expect(b.slice(2,6).toString("hex")).toBe("02030405")
              expect(allocate(0).length).toBe(0)
              expect(() => allocate(-1)).toThrow(RangeError)
              expect(() => allocate("1")).toThrow(TypeError)
            }
          })
        """, passed=1)
