"""Offline Request and data URL controls for both standalone CLI entry points."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
IMPORTS = """
import test from "node:test";
import assert from "node:assert/strict";
"""


class WebRequest(unittest.TestCase):
    def execute(self, binary, code, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "request.test.mjs"
            path.write_text(code)
            result = subprocess.run(
                [binary, *flags, path.name], cwd=tmp, text=True, capture_output=True,
                env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1"}, timeout=15,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code, lines):
        reference = self.execute(NODE, code)
        self.assertEqual(len(reference.stdout.splitlines()), lines, reference)
        self.assertEqual(self.execute(ROOT / "bloodjs", code).stdout, reference.stdout)

    def suite(self, code, error="", node=True):
        status = int(bool(error))
        if node:
            reference = self.execute(NODE, IMPORTS + code, "--test", status=status)
            if error:
                self.assertIn(error, reference.stdout + reference.stderr)
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, error=error):
                actual = self.execute(ROOT / binary, IMPORTS + code, mode, "--json", status=status)
                report = json.loads(actual.stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 1 - status, status, 0], actual)
                if error:
                    self.assertIn(error, actual.stdout)

    def test_metadata_headers_and_transfer(self):
        self.compare("""
            const u = new URL("HTTPS://EXAMPLE.invalid:443/hi/../p?q=1#part");
            const headers = new Headers([["x-flag","one"],["X-FLAG","two"]]);
            const r = new Request(u, {method:"pOsT", headers, body:'{"ok":true}',
                credentials:"omit", cache:"no-store", redirect:"manual", keepalive:true});
            headers.delete("x-flag");
            u.pathname = "/changed";
            console.log(globalThis.Request === Request, r instanceof Request, r.method, r.url,
                        r.mode, r.cache, r.credentials, r.redirect, r.keepalive, r.duplex);
            console.log(r.referrer, r.referrerPolicy, r.integrity, r.destination,
                        r.headers instanceof Headers, JSON.stringify([...r.headers]));
            const clone = r.clone();
            clone.headers.set("X-Flag","clone");
            const copy = new Request(r, {method:"put", headers:{"X-Flag":"copy"}});
            console.log(copy.method, copy.cache, copy.redirect, copy.url, copy.bodyUsed,
                        r.bodyUsed, clone.bodyUsed, JSON.stringify([...copy.headers]));
            console.log(r.headers.get("x-flag"), clone.headers.get("x-flag"), copy.headers.get("x-flag"));
            try { new Request(r); } catch (e) { console.log(e.name, e.message); }
            try { r.clone(); } catch (e) { console.log(e.name, e.message); }
            const replaced = new Request(r,{body:"new"});
            console.log(replaced.method, replaced.bodyUsed, replaced.headers.get("x-flag"));
            clone.json().then(data => {
                console.log(data.ok, clone.bodyUsed);
                return copy.text();
            }).then(text => {
                console.log(text, copy.bodyUsed);
                return replaced.text();
            }).then(text => console.log(text));
        """, 10)

    def test_null_empty_and_overrides(self):
        self.compare("""
            const url = "https://example.invalid";
            const plain = new Request(url);
            const other = new Request(plain);
            console.log(plain.method, plain.url, plain.body === null, plain.bodyUsed, other.bodyUsed);
            const old = new Request(url, {method:"POST", body:"abc"});
            const replacement = new Request(old, {body:""});
            console.log(old.bodyUsed, replacement.headers.get("Content-Type"));
            try { new Request(old, {method:"head"}); } catch (e) { console.log(e.name, old.bodyUsed); }
            const transfer = new Request(old, {body:null});
            console.log(old.bodyUsed, transfer.bodyUsed);
            const pending = replacement.text();
            console.log(replacement.bodyUsed, pending instanceof Promise);
            pending.then(x => console.log(x.length));
            replacement.json().catch(e => console.log(e.name, e.message));
            other.text().then(x => console.log(x.length, other.bodyUsed));
        """, 8)

    def test_options_are_read_once_and_transfer_is_atomic(self):
        self.compare("""
            const log = [];
            const original = new Request("data:,", {method:"POST", body:"old"});
            const opts = {
                get method() { log.push("method"); return "put"; },
                get body() { log.push("body"); return {toString() { log.push("text"); return "new"; }}; },
                get headers() { log.push("headers"); return {"x-test": 1}; },
                get signal() { log.push("signal"); return null; }
            };
            const next = new Request(original, opts);
            console.log(JSON.stringify(log), original.bodyUsed, next.method);
            try { new Request(original, {get headers() { throw new Error("blocked"); }}); }
            catch (e) { console.log(e.message, original.bodyUsed); }
            try { new Request(original, {get method() { original.text(); return "post"; }}); }
            catch (e) { console.log(e.name, original.bodyUsed); }
            next.text().then(x => console.log(x));
        """, 4)

    def test_request_validation(self):
        calls = [
            'Request(url)', 'new Request()', 'new Request("relative")', 'new Request("http://")',
            'new Request("https://a:b@example.invalid/")', 'new Request(url, 5)',
            'new Request(url, {method:"trace"})', 'new Request(url, {method:"CONNECT"})',
            'new Request(url, {method:"a b"})', 'new Request(url, {method:"HEAD", body:""})',
            'new Request(url, {body:0})', 'new Request(url, {mode:"navigate"})',
            'new Request(url, {mode:"no-cors", method:"PUT"})', 'new Request(url, {credentials:"wrong"})',
            'new Request(url, {cache:"only-if-cached"})', 'new Request(url, {redirect:"later"})',
            'new Request(url, {headers:null})', 'new Request(url, {signal:{}})',
            'new Request(url, {duplex:"full"})', 'new Request(url, {referrer:"relative"})',
            'r.method = "POST"', 'r.headers = null', 'r.bodyUsed = true', 'r.signal = null',
        ]
        self.compare("""
            const url = "https://example.invalid/";
            const r = new Request(url);
            function check(run) {
                try { run(); } catch (e) { console.log(e.name); return; }
                throw new Error("expected exception");
            }
        """ + "\n".join(f"check(() => {{ {call}; }});" for call in calls), len(calls))

    def test_abort_signal_follows_request_clones(self):
        self.compare("""
            const c = new AbortController();
            const r = new Request("data:,hi", {signal:c.signal});
            const clone = r.clone();
            const copy = new Request(r);
            const detached = new Request(copy, {signal:null});
            const reason = {why:"stop"};
            const log = [];
            console.log(r.signal !== c.signal, clone.signal !== r.signal, copy.signal !== r.signal);
            clone.signal.addEventListener("abort", e => log.push(e.target === clone.signal));
            r.signal.onabort = () => log.push(r.signal.reason === reason);
            copy.signal.onabort = () => log.push(copy.signal.aborted);
            c.abort(reason);
            console.log(JSON.stringify(log), clone.signal.reason === reason, detached.signal.aborted);
            try { copy.signal.throwIfAborted(); } catch (e) { console.log(e === reason); }
            const late = new Request(r);
            console.log(late.signal.reason === reason);
            fetch(late).catch(e => console.log(e === reason));
        """, 5)

    def test_data_url_bytes_and_mime(self):
        for url in [
            "data:,hello%20world+%23%ZZ?x#ignored", "data:;charset=utf-8,hé",
            "data:Text/PLAIN; Charset=UTF-8,a,b", "data:bad,a", "data:,",
            "data:;base64,SGVsbG8", "data:application/octet-stream;BASE64,%2FwAB",
            "data:text/plain;base64,QQ%3D%3D", "data:application/octet-stream,%FF%00%01",
        ]:
            with self.subTest(url=url):
                self.compare("""
                    const req = new Request(URL_VALUE);
                    fetch(req).then(r => {
                        console.log(r instanceof Response, r.status, r.statusText, r.type,
                                    r.ok, r.redirected, r.url, r.headers.get("content-type"));
                        try { r.headers.set("x","1"); } catch (e) { console.log(e.name); }
                        return r.bytes();
                    }).then(data => console.log(JSON.stringify([...data])));
                """.replace("URL_VALUE", json.dumps(url, ensure_ascii=False)), 3)

    def test_malformed_data_rejects_and_abort_wins(self):
        for url in ["data:no-comma", "data:;base64,A", "data:;base64,AA=", "data:;base64,!bad"]:
            with self.subTest(url=url):
                self.compare("""
                    const p = fetch(URL_VALUE);
                    console.log(p instanceof Promise);
                    p.catch(e => console.log(e.name, e.message));
                """.replace("URL_VALUE", json.dumps(url)), 2)
        self.compare("""
            const c = new AbortController();
            const reason = {code:"cancelled"};
            const pending = fetch("data:,hello", {signal:c.signal});
            c.abort(reason);
            pending.catch(e => console.log(e === reason));
        """, 1)

    def test_pending_fetch_observes_abort_in_microtask(self):
        self.compare("""
            const c = new AbortController();
            const p = fetch("data:,hello", {signal:c.signal});
            Promise.resolve().then(() => c.abort("stopped"));
            p.then(r => console.log(r.status), e => console.log(e));
        """, 1)

    def test_both_clis_body_interchange_and_repair(self):
        for body, error in [("{", "SyntaxError"), ('{"n":0}', "wrong count"), ('{"n":2}', "")]:
            self.suite("""
                test("round trip", async () => {
                    const req = new Request("https://example.invalid/items", {
                        method:"POST", body:BODY, headers:{"content-type":"application/json","x-test":"a"}
                    });
                    const clone = req.clone();
                    const transfer = new Request(req);
                    assert.equal(req.bodyUsed, true);
                    assert.equal(clone.bodyUsed, false);
                    const payload = await transfer.json();
                    assert.equal(payload.n, 2, "wrong count");
                    const res = Response.json(payload, {status:201, headers:transfer.headers});
                    res.headers.set("x-test","b");
                    assert.equal(transfer.headers.get("X-Test"), "a");
                    const bytes = await res.bytes();
                    const next = new Request(req, {body:bytes, headers:res.headers});
                    bytes[0] = 0;
                    const text = await next.text();
                    const original = await clone.text();
                    assert.equal(text, original);
                    assert.equal(next.headers.get("x-test"), "b");
                    assert.equal(next.bodyUsed, true);
                });
            """.replace("BODY", json.dumps(body)), error)

    def test_both_clis_data_fetch_and_repair(self):
        for url, error in [("data:;base64,!", "fetch failed"), ("data:application/json,%7B%22n%22:3%7D", "")]:
            self.suite("""
                test("data", async () => {
                    const r = new Request(URL_VALUE, {method:"POST", body:"unused"});
                    const pending = fetch(r);
                    assert.equal(r.bodyUsed, true);
                    const response = await pending;
                    const clone = response.clone();
                    const item = await response.json();
                    assert.equal(item.n, 3);
                    const text = await clone.text();
                    assert.equal(text, '{"n":3}');
                    const head = await fetch(URL_VALUE, {method:"HEAD"});
                    assert.equal(head.body, null);
                    assert.equal(head.bodyUsed, false);
                });
            """.replace("URL_VALUE", json.dumps(url)), error)

    def test_no_external_fetch_or_stream_fallback(self):
        for call, error in [
            ('fetch("https://example.invalid/")', 'only in-memory data: URLs'),
            ('fetch(new Request("file:///nonexistent"))', 'only in-memory data: URLs'),
            ('fetch("data:,x",{integrity:"sha256-bad"})', 'integrity verification is unsupported'),
            ('fetch("data:" + "a".repeat(8193) + ",x")', 'metadata limit exceeded'),
            ('fetch("data:," + "a".repeat(1048576))', 'data URL limit exceeded'),
            ('new Request("data:,x", {method:"POST",body:new ReadableStream()}).clone()', 'Cloning a streaming Request body is unsupported'),
        ]:
            self.suite('test("fatal", async () => { try { await ' + call + '; } catch (e) {} });',
                       error, node=False)


if __name__ == "__main__":
    unittest.main()
