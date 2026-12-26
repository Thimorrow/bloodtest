"""Special URL parsing in the embedded JavaScriptCore runtime."""

import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeSpecialURL(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def compare(self, body):
        script = "function results() {\n" + body + "\n}\n"
        expected = subprocess.check_output(
            ["node", "-e", script + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=12,
        ).strip()
        self.check(
            script + f'test("URL components", () => expect(results()).toEqual({expected}));',
            passed=1,
        )

    def test_slashes_before_authority_and_in_path(self):
        self.compare(
            r"""
            const base = "https://base.test/a/b?inherited#old";
            const inputs = [
              "https:////site.test", "https:/site.test/a", "https:site.test",
              "https:", "https:?new", "https:#other", "HTTPS:site.test/x", "http:dir/x",
              "///site.test//a/../b", "/child", "//", "///?x", "https:////#fragment",
              String.raw`https:\\\\example.test\a\\b?q=\#z\\`.slice(0, -1),
              "http:\\\\example.test\\a\\b?c=\\d#\\f",
              "file:////server/dir", "file:dir/leaf", "file:/dir", "file://D:/..",
            ];
            return [undefined, base, "file:///C:/test/index"].map(origin =>
              inputs.map(raw => [
                URL.canParse(raw, origin), URL.parse(raw, origin)?.href ?? null,
              ]));
            """
        )

    def test_authority_cannot_consume_query_or_fragment(self):
        self.check(
            r"""
            test("require a host and preserve the rest", () => {
              expect(new URL("https:////site.test").href).toBe("https://site.test/");
              expect(new URL("HTTPS:../x", "https://base.test/a/b").href)
                .toBe("https://base.test/x");
              expect(new URL("https:////site.test//p///x?//?#///").href)
                .toBe("https://site.test//p///x?//?#///");
              for (const raw of ["https:///", "http:////#host", "https:////?host"])
                expect(() => new URL(raw)).toThrow(TypeError);
            });
            """,
            passed=1,
        )

    def test_origins_hosts_and_opaque_paths(self):
        self.compare(
            r"""
            const sources = [
              "data:,hi", "ftp://x", "http://127.1/", "http://user:pass@x", "http://[::1]",
              "https://hello@there:multi:pass@EXAMPLE:00443/a?arg#hash",
              "http://:@x:/", "ftp://ftp.test:21/", "wss://x:443/",
              "ws://%45xample.test:80/", "http://0x7f.01/", "http://0177.1.",
              "http://0xffffffff/", "https://[a:0:0:1:0:0:f:1]:8443/",
              "https://[::ffff:192.0.2.1]/", "file://[::1]/share",
              "blob:http://EXAMPLE:88/id", "blob:blob:https://EXAMPLE/id",
              "blob:ftp://EXAMPLE/path", "data:text/plain,x y  ?z#end",
              "custom://hOst:9", "custom://ß/a", "custom:/a/..//b", "foo:////a",
            ];
            return sources.map(input => {
              const u = new URL(input);
              return [u.href, u.origin, u.protocol, u.username, u.password, u.host,
                      u.hostname, u.port, u.pathname, u.search, u.hash, u.toJSON()];
            });
            """
        )

    def test_invalid_addresses_and_opaque_bases(self):
        self.compare(
            r"""
            const bad = [
              "http://%00/", "http://%23x/", "http://%c0%af/", "http://%/",
              "http://bad.123", "http://4294967296", "http://08", "http://1..2",
              "http://1.2.3.4.5", "http://1.2.65536", "http://[::1:2::]",
              "https://[1::2:3:4:5:6:7:8]", "ws://[::ffff:010.0.0.1]",
              "file://user@localhost/path", "ftp://[::1]:65536/", "custom://:8",
            ];
            return [
              bad.map(raw => [URL.canParse(raw), URL.parse(raw)]),
              ["", "?q", "#frag", "path", "/abs", "//host", "x:opaque"].map(raw =>
                URL.parse(raw, "data:hello?a#b")?.href ?? null),
              ["", "x", "/x", "//h", "#hi"].map(raw => new URL(raw, "custom://HOST").href),
            ];
            """
        )

    def test_property_updates_and_stable_query_identity(self):
        self.compare(
            r"""
            const url = new URL("https://foo:123/a?b=1&b=2#old");
            const saved = url.searchParams;
            const iter = saved.entries();
            const outputs = [];
            for (const [k,v] of [
              ["protocol","http"], ["protocol","private:"], ["hostname","EXAMPLE:9"],
              ["host","Other:invalid"], ["host","[::1]:080"], ["port","8443abc"],
              ["port","99999"], ["username","us:@e/r ü"], ["password","?foo#bar"],
              ["pathname","a/../x//y\\z?#"], ["hash","#has h#"], ["search","?z=1&z=2#x"],
            ]) {
              url[k] = v;
              outputs.push([url.href, url.origin, url.host, saved === url.searchParams]);
            }
            outputs.push(iter.next().value);
            url.href = "ftp://test/?x=1&y=2#";
            outputs.push(iter.next().value, saved === url.searchParams);
            saved.set("x", "+ ~");
            outputs.push(url.href);
            url.href = "custom:opaque?#";
            url.pathname = "/unchanged";
            url.host = "not-allowed";
            url.username = "user";
            outputs.push(url.href, saved === url.searchParams, saved.size);
            saved.sort();
            outputs.push(url.href);
            return outputs;
            """
        )

    def test_failures_preserve_state_and_conversion_errors(self):
        self.check(
            r"""
            test("invalid assignment does not damage the old URL", () => {
              const u = new URL("https://example.test/a?x=1");
              const p = u.searchParams;
              expect(() => { u.href = "bad"; }).toThrow(TypeError);
              expect(u.href).toBe("https://example.test/a?x=1");
              expect(u.searchParams).toBe(p);
              expect(p.get("x")).toBe("1");
              expect(() => new URL()).toThrow(TypeError);
              const calls = [];
              const input = {toString() { calls.push("input"); return "/path"; }};
              const base = {toString() { calls.push("base"); return "bad"; }};
              try { new URL(input, base); throw Error("accepted"); } catch (e) {
                expect(e.code).toBe("ERR_INVALID_URL");
                expect(e.input).toBe("/path");
                expect(e.base).toBe("bad");
              }
              expect(calls).toEqual(["input", "base"]);
              const fail = {toString() { throw new TypeError("conversion failed"); }};
              expect(() => URL.canParse(fail)).toThrow("conversion failed");
              expect(() => URL.parse("good", fail)).toThrow("conversion failed");
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
