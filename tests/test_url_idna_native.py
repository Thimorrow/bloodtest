"""International domains and Node's URL adapters in JavaScriptCore."""

import json
import subprocess
import unittest
from pathlib import Path

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeURLHosts(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def compare(self, body):
        source = """
          import {domainToASCII, domainToUnicode, format, urlToHttpOptions} from "node:url";
          function results() {
        """ + body + "\n}\n"
        output = subprocess.check_output(
            ["node", "--input-type=module", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=12,
        )
        self.check(
            source + 'test("URL adapters", () => expect(results()).toEqual('
            + json.dumps(json.loads(output)) + "));",
            passed=1,
        )

    def test_domains_in_urls_and_node_helpers(self):
        self.compare(r"""
          const samples = [
            "é.test", "Ü.Example", "BU\u0308CHER.DE", "例え.テスト", "faß.de", "straße.test",
            "x\u00ady", "a。b", "？", "a%2fb", "a/b", "%C3%A9", "foo:80", "user@x",
            "[::1]", "[::1]:80", "127.1", "０Ｘｃ０.０２５０.１", "a..b", "xn--", "xn--8i7caa",
            "xn--a", "XN--BCHER-KVA.Example", "xn--x.xn--bcher-kva", "xn--x.é", ">\u0338",
            "\u0300a", "\ud800", "ا1", "aאb", "א1", "א-", "أ٠1", "نامه\u200cای",
            "a\u200cb", "a\u200db", "a\u094d\u200db", "ت\u0650\u200c\u0650ت",
          ];
          return samples.map(input => {
            const url = new URL("https://old.test:123/a");
            url.hostname = input;
            return [domainToASCII(input), domainToUnicode(input), url.href,
                    URL.parse("https://" + input + "/")?.href ?? null];
          });
        """)

    def test_node_format_and_request_objects(self):
        self.compare("""
          const urls = [
            "https://u:pa%20ss@bücher.example:8443/path?q=1#h", "http://host/?#",
            "http://a:0/", "http://[::1]:8080/a?b#c", "ftp://:pass@EXAMPLE",
            "file:///dir/x", "mailto:me", "custom://xn--bcher-kva/ü",
          ];
          return urls.map(raw => {
            const u = new URL(raw);
            u.other = 3;
            const options = urlToHttpOptions(u);
            return [Object.entries(options), Object.getPrototypeOf(options) === null,
                    format(u), format(u, {unicode:true, auth:false}),
                    format(u, {fragment:false, search:false}), u.href];
          });
        """)

    def test_validation_and_roundtrip_without_a_dns_length_limit(self):
        self.check(
            r"""
            import {domainToASCII, domainToUnicode, urlToHttpOptions, format} from "node:url";
            test("validate mapped labels and preserve literal ASCII labels", () => {
              expect(URL.canParse("https://نامۀ\u200cای.com")).toBe(false);
              expect(URL.canParse("https://نامه\u200cای.com")).toBe(true);
              expect(new URL("http://xn--8i7caa/").hostname).toBe("xn--8i7caa");
              expect(URL.canParse("http://xn--8i7caa.é/")).toBe(false);
              expect(new URL("file://loＣＡＬhost/path").hostname).toBe("");
              expect(new URL("https://a\u200db@valid.test/a\u200db").hostname).toBe("valid.test");
              const host = "aé日🙂β".repeat(3000) + ".example";
              const encoded = domainToASCII(host);
              expect(encoded.startsWith("xn--")).toBe(true);
              expect(domainToUnicode(encoded)).toBe(host);
            });
            test("bad inputs stay observable", () => {
              expect(() => domainToASCII()).toThrow(TypeError);
              expect(() => domainToUnicode(Symbol())).toThrow(TypeError);
              expect(() => format(new URL("http://x"), 3)).toThrow(TypeError);
              expect(() => urlToHttpOptions(new URL("http://bad:%xx@host"))).toThrow(URIError);
            });
            """,
            passed=2,
        )

    def test_plain_urls_never_call_the_unicode_loader(self):
        root = Path(__file__).resolve().parents[1]
        subprocess.run(
            ["node", "-e", r"""
              const fs = require("node:fs");
              const assert = require("node:assert/strict");
              const load = name => fs.readFileSync("native/" + name + ".js", "utf8");
              const factory = Function(load("url") + "\nreturn createURLModule;")();
              let calls = 0;
              const api = factory(() => {
                calls++;
                return Function(load("url-idna-data") + load("url-idna") + "\nreturn createIDNA();")();
              });
              new api.URL("https://user:ß@example.test/表?q=♥").searchParams.sort();
              new api.URL("http://xn--bcher-kva/");
              api.pathToFileURL("/a/é");
              assert.equal(api.domainToASCII("ABC.example"), "abc.example");
              assert.equal(calls, 0);
              assert.equal(api.domainToASCII("bücher.example"), "xn--bcher-kva.example");
              assert.equal(api.domainToUnicode("xn--bcher-kva.example"), "bücher.example");
              assert.equal(calls, 1);
            """],
            cwd=root,
            check=True,
            timeout=12,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
