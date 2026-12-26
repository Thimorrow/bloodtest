"""URL and URLSearchParams behavior with no host JS engine or external packages."""

if __package__:
    from .test_bloodjs_url import URLCase
else:
    from test_bloodjs_url import URLCase


class URLComponents(URLCase):
    def test_components_relative_resolution_and_static_methods(self):
        self.compare(r"""
            import {URL as U} from "node:url";
            import * as url from "node:url";
            function read(u) {
                return [u.href, u.origin, u.protocol, u.username, u.password, u.host,
                    u.hostname, u.port, u.pathname, u.search, u.hash, u.toString(),
                    String(u), u.toJSON(), "URL " + u, u.constructor === URL];
            }
            function results() {
                const base = new U("https://User:pa:ss@FoO.test:0443/a/b?q=old#h");
                const relative = ["", "?", "#", "?#", "#a b", "?é=💡#new", "../x//y", "./%2e./z",
                    "/../x/.", "//OTHER.test:8080/a", "β 😀/%23/%25?q='hi'", "a\\b", "https:same"];
                const full = ["http://127.1:8080", "https://[2001:0db8:0:1::1]:443/", "https://mañana.例/",
                    "file:///tmp/é", "mailto:me@example.com", "data:text/plain,abc#hash",
                    "blob:https://example.com/id", "custom://Example.test", "ws://foo:80/a", "ftp://foo:21"];
                return [url.URL === U, read(base), relative.map(x => read(new URL(x, base))),
                    full.map(x => read(new url.URL(x))), new URL(base).href,
                    URL.canParse("http://x"), U.canParse("relative"), URL.canParse("?", base),
                    URL.canParse("http://x", "bad"), URL.parse("bad"), U.parse("../link", base).href];
            }
        """)


class SearchParams(URLCase):
    def test_strings_entries_records_and_copies(self):
        self.compare(r"""
            import {URLSearchParams as Params} from "node:url";
            function snapshot(p) {
                return [String(p), p.toString(), p.size, [...p], Array.from(p.entries()),
                    [...p.keys()], [...p.values()], Object.fromEntries(p), p.constructor === Params];
            }
            function results() {
                const a = new URLSearchParams("?x=☃+%20&x=a%2Bb&z&=3&&x=last&empty=&eq=a=b&x=3");
                const b = new Params(a);
                const c = new Params({a: "l'été", "b c": "ü~+&%#", "3": true, "1": 0, missing: undefined,
                    nil: null, tags: ["a", "b"]});
                const d = new Params([[1, 2], ["q", false], ["q", 3], ["q", undefined]]);
                const e = new Params(new Map([["a", "A"], ["b", "B"]]));
                a.set("x", "updated");
                return [Params === URLSearchParams, snapshot(a), snapshot(b), snapshot(c), snapshot(d), snapshot(e),
                    snapshot(new URLSearchParams()), snapshot(new Params(null)), snapshot(new Params("??a=b")),
                    snapshot(new Params([new Set(["s", "v"])])), snapshot(new Params(b.entries())),
                    b.get("x"), b.getAll("x"), b.get("missing"), b.getAll("missing"),
                    b.has("x", "last"), b.has("x", "never"), b.has("x", undefined)];
            }
        """)

    def test_forgiving_percent_decoding_and_utf16_order(self):
        self.compare(r"""
            function results() {
                const malformed = new URLSearchParams("x=%FF&y=%2&z=%ZZ&s=%E0%A0&n=%00&plus=+%2B+&b=%EF%BB%BFt");
                const p = new URLSearchParams([["\uE000", "p"], ["💡", "first"], ["a", "small"],
                    ["💡", "last"], ["Z", "upper"], ["é", "accent"], ["", "empty"], ["𐀀", "a"]]);
                p.sort();
                return [[...malformed], malformed.toString(), [...p], String(p)];
            }
        """)

    def test_query_updates_preserve_aliases_and_fragments(self):
        self.compare("""
            function results() {
                const url = new URL("https://user:pass@foo:8443/path?q=a%20b~&x=&q=two&x=2#part?fragment");
                const p = url.searchParams;
                const start = [url.href, p === url.searchParams, String(p), p.getAll("q")];
                p.delete("x", "");
                const deleted = [url.href, url.search];
                p.set("q", "☃");
                p.append("a", "one two");
                p.append("q", "three");
                p.sort();
                const after = [url.href, url.search, url.hash, [...p], String(url), p === url.searchParams];
                p.delete("q", undefined);
                p.delete("x"); p.delete("a");
                const empty = [p.size, url.href, url.search];
                const bare = new URL("https://a/?#");
                bare.searchParams.delete("none");
                const unusual = new URL("https://a/??x=1");
                return [start, deleted, after, empty, bare.href, [...unusual.searchParams]];
            }
        """)

    def test_live_iteration_and_mutation_inside_callbacks(self):
        self.compare("""
            function results() {
                const p = new URLSearchParams("a=1&b=2&b=3&c=4");
                const events = [];
                const entries = p.entries();
                const first = entries.next();
                p.forEach((value, key, self) => {
                    events.push([value, key, self === p]);
                    if (key === "a") { p.append("d", "5"); p.set("b", "updated"); }
                });
                const middle = entries.next();
                const tail = [...entries];
                const done = entries.next().done;
                p.append("e", "6");
                const added = entries.next();
                const seen = [];
                for (const [k,v] of p) {
                    seen.push(k + v);
                    if (k === "b") { p.delete("c"); p.append("z", "last"); }
                }
                return [first.value, middle.value, tail, done, added.value, events, seen, [...p]];
            }
        """)

    def test_bad_arguments_are_real_exceptions(self):
        self.compare("""
            function code(fn) {
                try { fn(); return "unexpected success"; }
                catch (e) { return [e.name, e.code || ""]; }
            }
            function results() {
                const p = new URLSearchParams();
                return [code(() => new URLSearchParams([["x"]])), code(() => new URLSearchParams(["ab"])),
                    code(() => new URLSearchParams([["1","2","3"]])), code(() => p.append("key")),
                    code(() => p.get()), code(() => p.set("key")), code(() => p.delete()),
                    code(() => p.forEach(null)), code(() => URLSearchParams("x=1")), code(() => new URL())];
            }
        """)



class URLSetters(URLCase):
    def test_components_and_ignored_writes_match_node(self):
        self.compare(r"""
            function steps(input, changes) {
                const u = new URL(input);
                const result = [];
                for (const [name, value] of changes) {
                    u[name] = value;
                    result.push([u.href, u.origin, u.username, u.password, u.host, u.pathname, u.search, u.hash]);
                }
                return result;
            }
            function results() {
                const updates = [["username", "a:b/c@\\# ?"], ["password", "p%&=;#~💡"], ["port", "80"],
                    ["protocol", "HTTP:ignored"], ["host", "OTHER.test:8080"], ["hostname", "[::1]"],
                    ["hostname", "no:999"], ["host", "x:invalid"], ["port", 65536], ["port", "12-extra"],
                    ["host", "bad host"], ["pathname", "a//b/%2e./end? #"], ["search", "?a=#b c'~"],
                    ["hash", "##a b"], ["search", ""], ["port", ""], ["password", ""], ["username", ""]];
                return [steps("https://foo:432/a?q=1#h", updates), steps("file:///path", updates),
                    steps("foo:/opaque", [["pathname", "//x"], ["host", "y"], ["port", "0"]]),
                    steps("mailto:user@example", [["pathname", "x"], ["host", "x"], ["search", "?a"], ["hash", "#"]])];
            }
        """)

    def test_replacing_url_updates_existing_params_and_iterators(self):
        self.compare("""
            function results() {
                const u = new URL("https://foo.test/a?a=1&b=2#x");
                const p = u.searchParams;
                const keys = p.keys();
                const first = keys.next().value;
                u.search = "?a=2&z=2#";
                const second = keys.next().value;
                const afterSearch = [p.getAll("a"), String(p), u.href, p === u.searchParams];
                u.href = "https://other/path?other=✓&a=3#";
                const afterHref = [p.getAll("a"), String(p), u.href, p === u.searchParams];
                p.append("ok", "yes");
                const before = u.href;
                let invalid = "";
                try { u.href = "/bad"; } catch (e) { invalid = e.name; }
                return [first, second, afterSearch, afterHref, before, invalid, u.href, [...p]];
            }
        """)

    def test_live_objects_survive_callback_cleanup(self):
        self.entry.write_text("""
            import {test, expect} from "vitest";
            const u = new URL("https://a/?a=1&b=2");
            const p = u.searchParams;
            let it;
            test("replace", () => {
                u.search = "?x=updated&a=1";
                it = p.entries();
                expect(it.next().value).toEqual(["x", "updated"]);
            });
            test("next", () => {
                p.append("z", "z");
                expect([...it]).toEqual([["a", "1"], ["z", "z"]]);
                expect(u.href).toBe("https://a/?x=updated&a=1&z=z");
                u.href = "https://b/?r=2";
            });
            test("same handle", () => {
                expect(p).toBe(u.searchParams);
                expect(p.get("r")).toBe("2");
                expect(p.get("x")).toBeNull();
                expect(() => { u.origin = "changed"; }).toThrow();
                expect(() => { u.searchParams = new URLSearchParams(); }).toThrow();
                expect(() => { p.size = 3; }).toThrow();
            });
        """)
        for mode in ("--blood", "--hybrid"):
            self.report(mode, 3)



class Serialization(URLCase):
    def test_json_dates_urls_and_error_metadata_coexist(self):
        self.compare(r"""
            import {fileURLToPath} from "node:url";
            function signature(fn) {
                try { fn(); return "unexpected success"; }
                catch (e) { return e.name; }
            }
            function results() {
                const u = new URL("https://x.test/?a=+~");
                const p = u.searchParams;
                const before = JSON.stringify([u, p, new Date(0)]);
                p.set("a", "✅");
                return [before, JSON.stringify(u), JSON.stringify({u, p}),
                    signature(() => JSON.parse("{")),
                    signature(() => new URL("no")),
                    signature(() => fileURLToPath("file:///%FF")),
                    signature(() => new Date(NaN).toISOString())];
            }
        """)
