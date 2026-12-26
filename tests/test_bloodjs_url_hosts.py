"""Host normalization and Node's WHATWG URL adapters."""

if __package__:
    from .test_bloodjs_url import URLCase
else:
    from test_bloodjs_url import URLCase


class InternationalNames(URLCase):
    def test_domain_conversion_and_non_strict_ascii(self):
        self.compare(r"""
            import {domainToASCII, domainToUnicode} from "node:url";
            import * as url from "url";
            function results() {
                const domains = ["example.test", "Ü.example", "XN--BCHER-KVA.Example", "faß.de", "例え.テスト",
                    "a。b", "127.1", "0xFF", "[::1]", "[::1]:90", "a%2eb", "a%2Fb", "a/b", "a?x#hash",
                    "foo:80", "user@host", "/host", "bad host", "x\tY", "a..b", "xn--a", "xn--", "xn--ab-j1t",
                    "xn--x.xn--bcher-kva", "xn--ab-j1t.é", "", null, undefined, 1234];
                return [url.domainToUnicode === domainToUnicode,
                    domains.map(name => [domainToASCII(name), domainToUnicode(name)])];
            }
        """)

    def test_join_controls_and_direction_apply_only_to_the_host(self):
        self.compare(r"""
            import {domainToASCII, domainToUnicode} from "node:url";
            function results() {
                const domains = ["a\u200cb", "a\u200db", "a\u094d\u200cb", "a\u094d\u200db", "\u200d.com",
                    "نامه\u200cای.com", "त्\u200dर.example", "ت\u200cت", "لٰ\u200cۭۯ", "a%EF%BC%8Eb", "%E2%80%8D.net",
                    "aאb", "א1", "א-", "أ٠1", "א.abc", "לשון.example"];
                return [domains.map(name => {
                    const value = "https://" + name + "/path";
                    const u = new URL("https://initial.test/unchanged");
                    u.hostname = name;
                    return [domainToASCII(name), domainToUnicode(name), URL.canParse(value),
                            URL.parse(value)?.hostname ?? null, u.hostname, URL.canParse("child", value)];
                }), new URL("https://x.test/a\u200cb?q=א1").href,
                    new URL("https://a\u200cb@x.test/").hostname];
            }
        """)


    def test_right_joining_predecessor_cannot_be_skipped(self):
        # RFC 5892 A.1 skips transparent marks only. U+06C0 is right-joining.
        # Node 24 accepts this label, whereas JavaScriptCore rejects it.
        self.entry.write_text(r"""
            import {test, expect} from "vitest";
            test("immediate context", () => {
                expect(URL.canParse("https://نامۀ\u200cای.com")).toBe(false);
                expect(URL.canParse("https://نامه\u200cای.com")).toBe(true);
                expect(URL.canParse("https://ت\u0650\u200c\u0650ت")).toBe(true);
                expect(URL.canParse("https://ت\u200dت")).toBe(false);
            });
        """)
        self.report("--blood", 1)


class NodeURL(URLCase):
    def test_format_omits_requested_fields_without_mutation(self):
        self.compare("""
            import url, {format} from "node:url";
            function results() {
                const u = new URL("https://u:pa%20ss@bücher.example:8443/path?q=1#h");
                return [format(u), format(u, {unicode: true, auth: false}),
                    url.format(u, {search: false, fragment: false}), format(u, {fragment: false}),
                    format(u, {auth: false, search: false, fragment: false, unicode: true}),
                    format(new URL("http://x/?#")), format(new URL("mailto:a@b?subject=x#end"), {search: false}),
                    format(new URL("file:///tmp/file.txt")), u.href];
            }
        """)

    def test_null_prototype_is_observable(self):
        self.entry.write_text("""
            import {urlToHttpOptions} from "node:url";
            import assert from "node:assert/strict";
            import test from "node:test";
            test("dictionary", () => {
                const u = new URL("https://x/");
                const options = urlToHttpOptions(u);
                assert.notDeepStrictEqual(options, {...options});
                assert.deepStrictEqual(options, urlToHttpOptions(u));
                assert.equal("toString" in options, false);
                const groups = /(?<key>a)/.exec("a").groups;
                assert.equal("key" in groups, true);
                assert.equal("toString" in groups, false);
            });
        """)
        self.report("--blood", 1)

    def test_http_options_preserve_path_parameters_and_decoded_auth(self):
        self.compare("""
            import {urlToHttpOptions} from "node:url";
            function results() {
                const inputs = ["http://a", "https://[::1]:8080/a?b#c", "http://x:0",
                    "https://user%20a@x", "https://:p%23@é.test/?#", "file:///x", "mailto:me"];
                return inputs.map(text => {
                    const u = new URL(text);
                    const options = urlToHttpOptions(u);
                    return [Object.entries(options), "toString" in options, u.href];
                });
            }
        """)
