"""Bodies and files with the types that Bun gives them, checked against Bun 1.3.13."""

import unittest

if __package__:
    from . import test_bloodjs_bun
else:
    import test_bloodjs_bun

HEADER = 'import { test, expect } from "bun:test";\n'


class BunBodies(unittest.TestCase):
    setUp = test_bloodjs_bun.BloodBunMocks.setUp
    check = test_bloodjs_bun.BloodBunMocks.check

    def test_content_type_of_a_response(self):
        self.check("""
            const type = response => response.headers.get("content-type");
            test("headers", () => {
                expect([new Response("a"), new Response(""), new Response(null), new Response(), new Response(new Uint8Array(1)),
                    new Response("a", {headers: {x: "1"}}), new Response(new ReadableStream()), new Response("a").clone()].map(type))
                    .toEqual(Array(8).fill(null));
                expect(type(Response.json({a: 1}))).toBe("application/json;charset=utf-8");
                expect(type(Response.json({a: 1}, {headers: {"content-type": "q"}}))).toBe("q");
                expect(type(new Response(new Blob(["a"], {type: "image/png"})))).toBe("image/png");
                expect(type(new Response(new URLSearchParams("a=1")))).toBe("application/x-www-form-urlencoded;charset=UTF-8");
                expect(type(new Response("a", {headers: {"Content-Type": "foo"}}))).toBe("foo");
            });
            test("blob", async () => {
                const type = async response => (await response.blob()).type;
                expect(await type(new Response("a"))).toBe("text/plain;charset=utf-8");
                expect(await type(new Response(null))).toBe("");
                expect(await type(new Response("a", {headers: {"content-type": "foo/bar"}}))).toBe("foo/bar");
            });
        """, 2, header=HEADER)

    def test_types_of_blobs_and_files(self):
        (self.root / "package.json").write_text('{"packageManager":"bun@1.3.13"}')
        (self.root / "a.txt").write_text("content")
        self.check("""
            test("types", () => {
                expect(new Blob(["a"], {type: "text/plain"}).type).toBe("text/plain;charset=utf-8");
                expect(new Blob(["a"], {type: "TEXT/Plain"}).type).toBe("text/plain");
                expect(new Blob(["a"], {type: "image/png"}).type).toBe("image/png");
                expect(["a.png", "a.PNG", "a.html", "a.svg", "a.pdf", "a.zzz", "a"].map(name => Bun.file(name).type)).toEqual(
                    ["image/png", "application/octet-stream", "text/html;charset=utf-8", "image/svg+xml", "application/pdf",
                     "application/octet-stream", "application/octet-stream"]);
            });
            test("file body", async () => {
                const response = new Response(Bun.file(import.meta.dir + "/a.txt"));
                expect(response.headers.get("content-type")).toBe("text/plain;charset=utf-8");
                expect(await response.text()).toBe("content");
            });
        """, 2, header=HEADER)

    def test_stream_of_a_blob(self):
        self.check("""
            test("stream", async () => {
                const blob = new Blob(["abc", "def"]);
                expect(blob.stream()).toBeInstanceOf(ReadableStream);
                const chunks = [];
                for await (const chunk of blob.stream()) chunks.push(...chunk);
                expect(new TextDecoder().decode(new Uint8Array(chunks))).toBe("abcdef");
                const packed = blob.stream().pipeThrough(new CompressionStream("gzip"));
                expect(await new Response(packed.pipeThrough(new DecompressionStream("gzip"))).text()).toBe("abcdef");
            });
        """, 1, header=HEADER)

    def test_globals_of_the_host(self):
        self.check("""
            test("storage", () => {
                expect([typeof localStorage, typeof sessionStorage, "localStorage" in globalThis]).toEqual(["undefined", "undefined", false]);
            });
            test("channel", async () => {
                const a = new BroadcastChannel("x"), b = new BroadcastChannel("x"), heard = [];
                b.onmessage = event => heard.push(event.data);
                expect(Object.prototype.toString.call(a)).toBe("[object BroadcastChannel]");
                a.postMessage({n: 1});
                await Bun.sleep(5);
                expect(heard).toEqual([{n: 1}]);
                a.close(); b.close();
                expect(() => a.postMessage(1)).toThrow("This BroadcastChannel is closed");
            });
        """, 2, header=HEADER)


if __name__ == "__main__":
    unittest.main()
