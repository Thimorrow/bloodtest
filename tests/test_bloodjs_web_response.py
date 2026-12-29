"""Standalone in-memory Headers and Response comparisons against Node."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class WebResponse(unittest.TestCase):
    def execute(self, binary, code, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "response.test.mjs"
            path.write_text(code)
            result = subprocess.run(
                [binary, *flags, path.name], cwd=tmp, text=True, capture_output=True,
                env={"PATH": "", "HOME": tmp}, timeout=15,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code, lines):
        reference = self.execute(NODE, code)
        self.assertEqual(len(reference.stdout.splitlines()), lines, reference)
        self.assertEqual(self.execute(BIN, code).stdout, reference.stdout)

    def test_blob_file_and_slices_preserve_the_body_and_type(self):
        self.compare("""
            const file = new File(["0ABC1"], "a.txt", {type:"TEXT/PLAIN"});
            const body = file.slice(1,4, "TEXT/CSV");
            const response = new Response(body);
            const request = new Request("https://example.test/", {method:"POST", body:file});
            console.log(response.headers.get("content-type"), request.headers.get("content-type"));
            console.log(new Response(new Blob()).headers.has("content-type"));
            console.log(new Response(body, {headers:{"content-type":"other/type"}}).headers.get("content-type"));
            response.text().then(text => console.log(text));
        """, 4)

    def test_header_lists_and_copies(self):
        self.compare(r"""
            const h = new Headers([["Z", " \tend\r\n"], ["a", 1], ["A", 2],
                ["Set-Cookie", "a=1; Expires=Wed, 01 Jan 2031 00:00:00 GMT"],
                ["set-cookie", "b=2"], ["Cookie", "a=1"], ["COOKIE", "b=2"]]);
            console.log(globalThis.Headers === Headers, h instanceof Headers,
                        h.entries === h[Symbol.iterator], h.get("missing"), h.has("Z"));
            console.log(JSON.stringify([...h]));
            console.log(JSON.stringify(Array.from(h.keys())), JSON.stringify([...h.values()]));
            console.log(h.get("SET-cookie"), JSON.stringify(h.getSetCookie()));
            const copy = new Headers(h);
            h.set("SET-COOKIE", "c=3");
            h.delete("A");
            h.set("Z", "");
            console.log(JSON.stringify(Object.fromEntries(h)), h.has("z"));
            console.log(JSON.stringify(Array.from(copy)));
            const collected = [];
            copy.forEach(function (value, key, src) {
                this.push([key, value, src === copy]);
            }, collected);
            console.log(JSON.stringify(collected));
            const fields = new Headers({Accept: "text/plain", "x-test": null});
            for (const [key, value] of fields) console.log(key, value);
        """, 9)

    def test_live_iteration(self):
        self.compare("""
            const h = new Headers({b:"two", a:"one"});
            const it = h.entries();
            console.log(JSON.stringify(it.next()));
            h.set("B", "changed");
            console.log(JSON.stringify(it.next()), it.next().done);
            h.append("C", 3);
            console.log(JSON.stringify(it.next()));
            const seen = [];
            h.forEach((v, k) => {
                seen.push(k + v);
                if (k === "a") h.delete("b");
                if (k === "c") h.append("d", 4);
            });
            console.log(JSON.stringify(seen));
        """, 4)

    def test_metadata_and_json(self):
        self.compare("""
            const data = {n: [true, null, "hé"], then: 42};
            const h = new Headers({"X-A": "old"});
            const r = Response.json(data, {status:201, statusText:"Created", headers:h});
            h.set("x-a", "new");
            data.n[0] = false;
            const c = r.clone();
            c.headers.set("X-A", "copy");
            console.log(globalThis.Response === Response, r instanceof Response, r.type,
                        r.status, r.statusText, r.ok, r.url, r.redirected, r.bodyUsed);
            console.log(r.headers === r.headers, r.headers.get("x-a"), c.headers.get("x-a"),
                        c.headers.get("Content-Type"), "body" in c, "missing" in c);
            const other = new Response("hi", r);
            console.log(other.status, other.headers.get("X-A"), other.headers.get("content-type"));
            console.log(Response.json(false, {headers:{"Content-Type":"custom"}}).headers.get("content-type"));
            const err = Response.error();
            console.log(err.type, err.status, err.ok, err.body === null, err.bodyUsed);
            c.text().then(x => console.log(x));
            r.json().then(x => console.log(JSON.stringify(x)));
            console.log(r.bodyUsed, c.bodyUsed, other.bodyUsed);
        """, 8)

    def test_read_order_and_rejections(self):
        self.compare("""
            const r = new Response("abc");
            const pending = r.text();
            console.log(r.bodyUsed, r.headers.get("content-type"));
            pending.then(x => console.log(x));
            r.json().catch(e => console.log(e.name, e.message));
            try { r.clone(); } catch (e) { console.log(e.name, e.message); }
            const empty = new Response(null, {status: 204});
            empty.text().then(x => console.log("empty", x.length, empty.bodyUsed));
            empty.json().catch(e => console.log("null", e.name, empty.bodyUsed));
            const bad = new Response("{");
            bad.json().catch(e => console.log(e.name, bad.bodyUsed));
            Promise.resolve().then(() => console.log(1)).then(() => console.log(2)).then(() => console.log(3));
        """, 10)

    def test_empty_string_is_disturbed_and_methods_require_receivers(self):
        self.compare("""
            const h = new Headers(new Map([["X", "y"], ["A", "b"]]));
            console.log(JSON.stringify([...h[Symbol.iterator]()]));
            const r = new Response("", {headers: h});
            const get = h.get;
            const read = r.text;
            const clone = r.clone;
            try { get("x"); } catch (e) { console.log(e.name, e.code); }
            try { clone(); } catch (e) { console.log(e.name, e.code); }
            read().catch(e => console.log(e.name, e.code));
            try { r.bodyUsed = true; } catch (e) { console.log(e.name); }
            console.log(r.bodyUsed);
            const first = r.text();
            console.log(first instanceof Promise, r.bodyUsed);
            first.then(text => console.log(text.length));
            r.text().catch(e => console.log(e.name));
        """, 9)

    def test_binary_views_decoding_and_params(self):
        self.compare("""
            const a = new Uint8Array([0, 239, 187, 191, 97, 255, 0]);
            const r = new Response(new DataView(a.buffer, 1, 5));
            a[4] = 98;
            const copy = r.clone();
            const raw = r.clone();
            console.log(r.headers.get("content-type"), r.bodyUsed);
            r.text().then(x => {
                console.log(JSON.stringify(x));
                return copy.bytes();
            }).then(bytes => {
                console.log(JSON.stringify([...bytes]));
                bytes[3] = 0;
                return raw.arrayBuffer();
            }).then(buf => {
                console.log(JSON.stringify([...new Uint8Array(buf)]));
                return form.text();
            }).then(x => new Response(x).text()).then(x => console.log(x));
            const params = new URLSearchParams("a=b+c&d=3");
            const form = new Response(params);
            params.set("d", "new");
            console.log(form.headers.get("content-type"));
        """, 6)

    def test_invalid_inputs_throw(self):
        calls = [
            'Headers()', 'Response()', 'new Headers(null)', 'new Headers([["one"]])',
            'new Headers([["x", "y", "z"]])', 'new Headers(["ab"])',
            'h.get("")', 'h.delete("a b")', 'h.has("bad:")', 'h.append("x")', 'h.get()',
            'h.set("x", "a\\nb")', 'h.append("x", "\\0")', 'h.set("x", "☃")', 'h.forEach(1)',
            'new Response("", {status: 204})', 'new Response(0, {status: 205})',
            'Response.json(null, {status: 304})', 'new Response(null, {status: 199})',
            'new Response(null, {status: 600})', 'new Response(null, {statusText: "a\\rb"})',
            'new Response(null, {headers: {"bad name": 1}})', 'Response.json()',
            'Response.json(undefined)', 'Response.json({n:BigInt(1)})', 'Response.json(circular)',
            'Response.error().clone().headers.set("test", 1)',
        ]
        self.compare("""
            const h = new Headers();
            const circular = {};
            circular.self = circular;
            function check(f) {
                try { f(); } catch (e) { console.log(e.name); return; }
                throw new Error("expected exception");
            }
        """ + "\n".join(f"check(() => {call});" for call in calls), len(calls))

    def test_async_failure_and_repair(self):
        for body, error in [("{", "SyntaxError"), ('{"n":0}', "wrong response"), ('{"n":1}', "")]:
            code = """
                import test from "node:test";
                import assert from "node:assert/strict";
                test("read response", async () => {
                    const r = new Response(BODY);
                    const copy = r.clone();
                    const pending = r.json();
                    assert.equal(r.bodyUsed, true);
                    assert.equal(copy.bodyUsed, false);
                    const data = await pending;
                    assert.equal(data.n, 1, "wrong response");
                    const text = await copy.text();
                    assert.equal(text, BODY);
                });
            """.replace("BODY", json.dumps(body))
            status = int(bool(error))
            node = self.execute(NODE, code, "--test", status=status)
            actual = self.execute(BIN, code, "--test", "--json", status=status)
            report = json.loads(actual.stdout)
            self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                             ["bloodjs", 1 - status, status, 0])
            if error:
                self.assertIn(error, node.stdout + node.stderr)
                self.assertIn(error, actual.stdout)

    def test_recursive_host_calls_hit_the_vm_limit(self):
        for code in [
            'const h = new Headers({x:1}); function visit() { h.forEach(visit); } visit();',
            'const body = {toString() { return new Response(body); }}; new Response(body);',
            'const init = {get x() { return new Headers(init); }}; new Headers(init);',
        ]:
            result = self.execute(BIN, code, status=1)
            self.assertIn("BloodJS recursion limit exceeded", result.stderr)

    def test_unhandled_rejection_and_streaming_clone(self):
        result = self.execute(BIN, 'new Response("{").json();', status=1)
        self.assertIn("SyntaxError", result.stderr)
        result = self.execute(BIN, """
            const r = new Response(new ReadableStream({
                start(c) { c.enqueue(new TextEncoder().encode("hi")); c.close(); }
            }));
            const c = r.clone();
            Promise.all([r.text(), c.text()]).then(([a, b]) => console.log(a + ":" + b));
        """)
        self.assertEqual(result.stdout.strip(), "hi:hi")


if __name__ == "__main__":
    unittest.main()
