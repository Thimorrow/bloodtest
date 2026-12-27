"""Fetch classes without a network. Run python3 tests/test_web.py, no build needed.

SHARED also runs against the classes built into Node, so that its expectations
describe the platform and not only this implementation. Bun 1.3 differs from the
specification in several of them, for example in default content types.
"""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"

HARNESS = """
const cases = [];
const check = (name, fn) => cases.push([name, fn]);
function same(actual, expected) {
  const [a, b] = [actual, expected].map((x) => JSON.stringify(x) ?? String(x));
  if (a !== b) throw Error(`expected ${b}, got ${a}`);
}
// Compare native errors by name, since each engine has its own messages.
function throws(name, fn) {
  try { fn() } catch (error) { return same(error.name, name) }
  throw Error("expected " + name + " from " + fn);
}
async function rejects(name, promise) {
  try { await promise } catch (error) { return same(error.name, name) }
  throw Error("expected a rejection with " + name);
}
const bytes = (...x) => new Uint8Array(x);
const url = "http://demo.test/api";
"""

SHARED = r"""
check("headers", () => {
  const h = new Headers({ "X-B": " 2\t", a: 1 });
  h.append("x-b", "3");
  h.append("Set-Cookie", "a=1");
  h.append("set-cookie", "b=2");
  same([...h], [["a", "1"], ["set-cookie", "a=1"], ["set-cookie", "b=2"], ["x-b", "2, 3"]]);
  same([h.get("X-b"), h.get("no"), h.has("A"), h.getSetCookie()], ["2, 3", null, true, ["a=1", "b=2"]]);
  same([[...h.keys()].length, [...h.values()][0]], [4, "1"]);
  const copy = new Headers(h);
  h.set("X-B", "4");
  h.delete("A");
  same([h.get("x-b"), h.has("a"), copy.get("x-b"), copy.getSetCookie().length], ["4", false, "2, 3", 2]);
  const seen = [];
  new Headers([["q", ""]]).forEach(function (value, name, all) { seen.push(value, name, all instanceof Headers, this.x) }, { x: 1 });
  same(seen, ["", "q", true, 1]);
  same(new Headers({ a: "\xe9" }).get("a"), "\xe9");
});
check("invalid headers", () => {
  for (const init of [{ "a b": "1" }, { "": "1" }, { a: "x\ny" }, { a: "\0" }, { a: "\u0100" }, { "\u00e9": "1" }, [["a"]], [["a", "b", "c"]], 1])
    throws("TypeError", () => new Headers(init));
  throws("TypeError", () => new Headers().append("a"));
  throws("TypeError", () => new Headers().get("a b"));
});
check("response", async () => {
  const r = new Response("h\u00e9", { status: 201, statusText: "Made", headers: { a: "b" } });
  same([r.status, r.statusText, r.ok, r.type, r.url, r.redirected, r.bodyUsed], [201, "Made", true, "default", "", false, false]);
  same([...r.headers], [["a", "b"], ["content-type", "text/plain;charset=UTF-8"]]);
  const text = r.text();
  same(r.bodyUsed, true);
  same(await text, "h\u00e9");
  await rejects("TypeError", r.text());
  await rejects("TypeError", r.json());
  throws("TypeError", () => r.clone());
  same([new Response().status, new Response().body, new Response("", { status: 404 }).ok], [200, null, false]);
  same(Object.prototype.toString.call(r), "[object Response]");
});
check("response json", async () => {
  const r = Response.json({ a: [1, null] }, { status: 401 });
  same([r.status, r.ok, r.headers.get("content-type")], [401, false, "application/json"]);
  same(await r.json(), { a: [1, null] });
  same(Response.json(1, { headers: { "Content-Type": "x/y" } }).headers.get("content-type"), "x/y");
  throws("TypeError", () => Response.json(undefined));
  await rejects("SyntaxError", new Response("").json());
  await rejects("SyntaxError", new Response("<p>").json());
});
check("null bodies", async () => {
  const r = new Response(null, { status: 204 });
  same([await r.text(), await r.text(), r.bodyUsed, (await r.arrayBuffer()).byteLength], ["", "", false, 0]);
  same(r.headers.has("content-type"), false);
});
check("binary bodies", async () => {
  const source = bytes(9, 0x7b, 0x7d, 9);
  const r = new Response(source.subarray(1, 3));
  source.fill(0);
  same(r.headers.has("content-type"), false);
  same(await r.clone().json(), {});
  same([...new Uint8Array(await r.clone().arrayBuffer())], [0x7b, 0x7d]);
  same([...await r.bytes()], [0x7b, 0x7d]);
  same(await new Response(bytes(0x61).buffer).text(), "a");
  same(await new Response(bytes(0xef, 0xbb, 0xbf, 0x61)).text(), "a");
  same([...await new Response("\u20ac\ud83d\ude00").bytes()], [0xe2, 0x82, 0xac, 0xf0, 0x9f, 0x98, 0x80]);
  same([...await new Response("\ud800").bytes()], [0xef, 0xbf, 0xbd]);
  const long = "\u20acuro".repeat(20000);
  same(await new Response(await new Response(long).bytes()).text() === long, true);
});
check("malformed UTF-8", async () => {
  for (const [input, expected] of [
    [[0x61, 0xff, 0x62], "a\ufffdb"],
    [[0xc0, 0x80], "\ufffd\ufffd"],
    [[0xe2, 0x82], "\ufffd"],
    [[0xe2, 0x82, 0x61], "\ufffda"],
    [[0xed, 0xa0, 0x80], "\ufffd\ufffd\ufffd"],
    [[0xf0, 0x9f, 0x98], "\ufffd"],
    [[0xf0, 0x9f, 0x98, 0x80, 0xf0, 0x9f], "\ud83d\ude00\ufffd"],
    [[0xf4, 0x90, 0x80, 0x80], "\ufffd\ufffd\ufffd\ufffd"],
    [[0xe0, 0x80, 0xc3, 0xa9], "\ufffd\ufffd\u00e9"],
  ])
    same(await new Response(bytes(...input)).text(), expected);
});
check("body stream", async () => {
  const r = new Response("abc");
  same([r.body === r.body, r.body.locked, r.bodyUsed], [true, false, false]);
  const copy = r.clone();
  const reader = r.body.getReader();
  await rejects("TypeError", r.text());
  const { value, done } = await reader.read();
  same([[...value], done, r.bodyUsed], [[97, 98, 99], false, true]);
  same((await reader.read()).done, true);
  same(await copy.text(), "abc");
  same(copy.body.locked, true);
  const cancelled = new Response("x");
  await cancelled.body.cancel();
  await rejects("TypeError", cancelled.text());
  const before = new Response("x");
  before.body;
  same([await before.text(), before.body.locked], ["x", true]);
  same((await new Response("").body.getReader().read()).done, true);
});
check("request", async () => {
  const r = new Request("http://demo.test:81/a/%20b?q=1&x[]=2#f", {
    method: "post", body: "{}", headers: { "Content-Type": "application/json" },
    cache: "no-store", redirect: "error", credentials: "omit", unknown: 1,
  });
  same([r.method, r.url, r.cache, r.redirect, r.credentials, r.mode], ["POST", "http://demo.test:81/a/%20b?q=1&x[]=2#f", "no-store", "error", "omit", "cors"]);
  same([...r.headers], [["content-type", "application/json"]]);
  const copy = r.clone();
  same([copy.method, copy.cache, await copy.json(), r.bodyUsed], ["POST", "no-store", {}, false]);
  const next = new Request(r, { method: "PUT", headers: { a: "b" } });
  same([next.method, next.url, next.redirect, r.bodyUsed, next.headers.get("a"), await next.text()], ["PUT", r.url, "error", true, "b", "{}"]);
  throws("TypeError", () => new Request(r));
  const plain = new Request("https://demo.test");
  same([plain.url, plain.method, plain.body, plain.redirect, plain.cache, plain.signal.aborted, [...plain.headers]], ["https://demo.test/", "GET", null, "follow", "default", false, []]);
  same(Object.prototype.toString.call(r), "[object Request]");
});
check("invalid requests", () => {
  throws("TypeError", () => new Request(url, { body: "x" }));
  throws("TypeError", () => new Request(url, { method: "HEAD", body: "" }));
  throws("TypeError", () => new Request(url, { method: "a b" }));
  for (const bad of ["", "http://", "http://a.1/", "http://demo.test:99999/"])
    throws("TypeError", () => new Request(bad));
});
check("abort", async () => {
  const c = new AbortController(), { signal } = c;
  same([signal.aborted, signal.reason, signal.onabort, c.signal === signal], [false, undefined, null, true]);
  signal.throwIfAborted();
  const log = [];
  const twice = () => log.push("listener");
  signal.addEventListener("abort", twice);
  signal.addEventListener("abort", twice);
  signal.onabort = () => log.push("replaced");
  signal.addEventListener("abort", { handleEvent(e) { log.push(e.type, e.target === signal, signal.aborted) } }, { once: true });
  signal.onabort = function () { log.push(this === signal) };
  const gone = () => log.push("removed");
  signal.addEventListener("abort", gone);
  signal.removeEventListener("abort", gone);
  signal.addEventListener("other", gone);
  const remover = new AbortController();
  signal.addEventListener("abort", gone, { signal: remover.signal });
  remover.abort();
  c.abort();
  c.abort("again");
  same(log, ["listener", true, "abort", true, true]);
  same([signal.reason.name, signal.reason.code, signal.reason instanceof DOMException, signal.reason instanceof Error], ["AbortError", 20, true, true]);
  throws("AbortError", () => signal.throwIfAborted());
  const reason = {};
  c.signal.addEventListener("abort", () => log.push("late"));
  same([AbortSignal.abort(reason).reason === reason, AbortSignal.abort(null).reason, log.length], [true, null, 5]);
  throws("TypeError", () => new AbortSignal());
});
check("dependent signals", async () => {
  const a = new AbortController(), b = new AbortController();
  const any = AbortSignal.any([a.signal, b.signal]);
  const nested = AbortSignal.any([any]);
  const request = new Request(url, { signal: nested });
  const copy = request.clone();
  same(request.signal === nested, false);
  const pending = new Promise((_, reject) =>
    copy.signal.addEventListener("abort", () => reject(copy.signal.reason)));
  const order = [];
  b.signal.addEventListener("abort", () => order.push("source", any.aborted));
  any.addEventListener("abort", () => order.push("any"));
  b.abort(new RangeError("stop"));
  a.abort("later");
  same([any.reason.name, request.signal.aborted, order], ["RangeError", true, ["source", true, "any"]]);
  await rejects("RangeError", pending);
  same(new Request(url, { signal: a.signal }).signal.reason, "later");
  same(new Request(request, { signal: null }).signal.aborted, false);
  same(AbortSignal.any([]).aborted, false);
  throws("TypeError", () => new Request(url, { signal: {} }));
});
check("DOMException", () => {
  const e = new DOMException("no", "NotFoundError");
  same([e.message, e.name, e.code, String(e), new DOMException().name], ["no", "NotFoundError", 8, "NotFoundError: no", "Error"]);
});
check("mocked fetch", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (input) => Response.json([input.url, input instanceof Request]);
  same(await (await fetch(new Request(url))).json(), [url, true]);
  globalThis.fetch = original;
  same([fetch === original, typeof original], [true, "function"]);
});
check("response limits", () => {
  for (const status of [0, 101, 199, 600, NaN])
    throws("RangeError", () => new Response(null, { status }));
  for (const status of [204, 205, 304])
    throws("TypeError", () => new Response("", { status }));
  throws("TypeError", () => new Response(null, { statusText: "a\nb" }));
  throws("TypeError", () => Response.json(1, { status: 204 }));
});
check("request limits", () => {
  for (const init of [{ method: "TRACE" }, { cache: "x" }, { redirect: "x" }, { mode: "x" }, { cache: "only-if-cached" }])
    throws("TypeError", () => new Request(url, init));
  throws("TypeError", () => new Request("/relative"));
  throws("TypeError", () => new Request("http://user:secret@demo.test/"));
});
"""

OWN = r"""
check("unsupported input is refused", async () => {
  for (const bad of ["HTTP://demo.test/", "http://demo.test/a/../b", "http://demo.test/%2E", "http://demo.test/a b", "http://demo.test:80/", "http://demo.test:081/", "http://127.1/", "http://0x7f/", "http://xn--a/", "http://demo.test/\u00e9", "ftp://demo.test/", "http://demo.test/?'"])
    throws("TypeError", () => new Request(bad));
  same(new Request("http://127.0.0.1:3000/a").url, "http://127.0.0.1:3000/a");
  throws("TypeError", () => new Request(url, { mode: "no-cors" }));
  throws("TypeError", () => new Request(url, { referrerPolicy: "invalid" }));
  throws("TypeError", () => new Request(url, { referrer: "not a url" }));
  same(new Request(url, { referrer: "http://example.com", referrerPolicy: "origin" }).referrer, "http://example.com/");
  same(new Request(url, { referrer: "no-referrer", referrerPolicy: "no-referrer" }).referrer, "");
  same(new Request(url, { referrerPolicy: "no-referrer" }).referrerPolicy, "no-referrer");
  for (const tag of ["Blob", "FormData", "ReadableStream"])
    throws("Error", () => new Response({ [Symbol.toStringTag]: tag }));
  const empty = new Response("");
  same((await empty.blob()).size, 0);
  await rejects("TypeError", empty.blob());
  await rejects("TypeError", new Response("").formData());
  throws("Error", () => AbortSignal.timeout(1));
  await rejects("Error", fetch(url));
  await fetch(url).catch((e) => same(e.message, "fetch is unsupported: there is no network. Mock it."));
});
check("byte readers", async () => {
  const reader = new Response("abc").body.getReader({ mode: "byob" });
  same([...(await reader.read(new Uint8Array(2))).value], [97, 98]);
  same([...(await reader.read(new Uint8Array(2))).value], [99]);
  same((await reader.read(new Uint8Array(2))).done, true);
  same((await new Response("").body.getReader({ mode: "byob" }).read(new Uint8Array(2))).done, true);
});
"""

LAZY = """
const names = ["AbortController", "AbortSignal", "DOMException", "Headers", "Request", "Response",
  "Blob", "File", "FormData", "btoa", "atob", "structuredClone"];
const own = (key) => Object.getOwnPropertyDescriptor(globalThis, key);
// Apple's jsc shell supplies atob and btoa. Preserve any host definitions.
const existing = new Map(names.filter(key => key in globalThis).map(key => [key, globalThis[key]]));
installWeb();
for (const name of names) {
  if (existing.has(name)) {
    if (existing.get(name) !== globalThis[name]) throw Error("replaced " + name);
  } else if (!own(name)?.get) throw Error("not lazy: " + name);
}
globalThis.Headers = 1;
if (Headers !== 1 || Request !== Request || own("Request").get || !own("Response").get)
  throw Error("wrong replacement");
delete globalThis.Headers;
installWeb();
const { fetch: before } = globalThis;
installWeb();
if (fetch !== before) throw Error("replaced fetch");
"""

RUN = """
(async () => {
  const errors = [];
  for (const [name, fn] of cases)
    try { await fn() } catch (error) { errors.push(name + ": " + error + "\\n" + error?.stack) }
  report(JSON.stringify([cases.length, errors]));
})();
"""


class Web(unittest.TestCase):
    def execute(self, command, source, count):
        with TemporaryDirectory() as root:
            path = Path(root, "case.js")
            path.write_text(source)
            proc = subprocess.run(
                [*command, path], capture_output=True, text=True, timeout=30, check=False
            )
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual(json.loads(proc.stdout), [count, []], proc.stdout)

    def installed(self):
        """The native classes on bare globals, with the embedded stream library."""
        streams = ROOT / "node_modules/web-streams-polyfill/dist/ponyfill.js"
        web = (ROOT / "native/globals.js").read_text()
        web += (ROOT / "native/encoding.js").read_text() + "\ninstallEncoding();\n"
        for name in ["blob", "form-data", "clone", "web"]:
            web += (ROOT / f"native/{name}.js").read_text()
        return (
            f"{web}\n{{\n{LAZY}}}\n"
            "globalThis.ReadableStream = (() => { const module = { exports: {} }, exports = module.exports;\n"
            f"{streams.read_text()}\nreturn module.exports.ReadableStream; }})();\n"
            f"{HARNESS}{SHARED}{OWN}"
        )

    @unittest.skipUnless(Path(JSC).exists(), "needs the JavaScriptCore shell")
    def test_javascriptcore(self):
        source = self.installed()
        self.execute(
            [JSC], f"{source}\nconst report = print;{RUN}", source.count("\ncheck(")
        )

    def test_bare_context(self):
        source = self.installed()
        script = json.dumps(source + RUN)
        self.execute(
            ["node"],
            f'require("node:vm").runInNewContext({script}, {{ report: console.log }})',
            source.count("\ncheck("),
        )

    def test_expectations_match_node(self):
        source = HARNESS + SHARED
        self.execute(
            ["node"], f"{source}\nconst report = console.log;{RUN}", source.count("\ncheck(")
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
