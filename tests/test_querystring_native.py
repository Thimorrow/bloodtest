"""Legacy Node query strings in the native VM, including malformed bytes."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class QueryString(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def compare(self, body):
        source = """
          const qs = require("node:querystring");
          function results() {
        """ + body + "\n}\n"
        ref = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("query strings", () => expect(results()).toEqual('
            + json.dumps(json.loads(ref)) + "));",
            passed=1,
        )

    def test_import_identity_and_undici_style_queries(self):
        self.check(
            """
            import query, {stringify, parse} from "querystring";
            import prefixed from "node:querystring";
            import {createRequire} from "node:module";
            test("all spellings share one module", () => {
              expect(prefixed).toBe(query);
              expect(require("querystring")).toBe(prefixed);
              expect(createRequire(import.meta.url)("node:querystring")).toBe(prefixed);
              expect(query.decode).toBe(parse);
              expect(query.encode).toBe(stringify);
              expect(stringify({q:"a b", tag:["+","β"], n:2, flag:false, extra:null}))
                .toBe("q=a%20b&tag=%2B&tag=%CE%B2&n=2&flag=false&extra=");
            });
            """,
            passed=1,
        )

    def test_escape_and_unescape_buffers(self):
        self.compare(r"""
          const samples = ["nothing", "%", "%a", "a%%", "%2g", "%FF", "ä%80€",
            "%C3%A9", "%ED%A0%80", "%EF%BB%BF", "a+b%20c", "%FF+%", "\0", "💡"];
          return samples.map(s => {
            const b = qs.unescapeBuffer(s, true);
            return [qs.escape(s), qs.unescape(s), qs.unescape(s,true), Buffer.isBuffer(b),
                    b.toString("hex"), qs.unescapeBuffer(s).toString("hex")];
          });
        """)

    def test_empty_values_duplicates_and_separator_precedence(self):
        self.compare(r"""
          return [
            ["flag&empty=&v=1&v=2&v=3&=anon", "&", "="],
            ["a==1::a==2::b==::", "::", "=="],
            ["a::b::c", "::", "::"], ["a::b:c", "::", ":"],
            ["?foo=bar+baz&&x=%FF&y=%2G", "&", "="],
            ["a+b=c+d?&a+b=%2B%20b", "&", "="],
            ["a=1&b=2", "", ""], ["%ab|", "aa", "&&"],
            ["%20%20=é%", "&", "="], ["foo", null, []], [123], [null],
          ].map(args => Object.entries(qs.parse(...args)));
        """)

    def test_primitives_custom_codecs_and_fallback(self):
        self.compare(r"""
          const obj = {items:["a,b", 3, true, -0, 765n, 1e21, Infinity, NaN, undefined],
                       skip:[], empty:{}, flag:null, "x y":"?!'()~"};
          const encoded = [], decoded = [];
          const stringify = qs.stringify(obj, "::", "=>", {encodeURIComponent(s) {
            encoded.push([s, typeof s]); return "[" + s + "]";
          }});
          const parsed = qs.parse("a+b=%FF&%2B=x+y&flag&&b=&=ok", null, null, {
            decodeURIComponent(s) {
              decoded.push(s);
              if (s.startsWith("%")) throw Error("malformed");
              return "[" + s + "]";
            }
          });
          return [qs.stringify(obj), qs.stringify([1, false]), qs.stringify("text"),
                  stringify, encoded, Object.entries(parsed), decoded];
        """)

    def test_limits_prototype_and_error_propagation(self):
        self.check(
            r"""
            const q = require("querystring");
            test("user names cannot collide with object internals", () => {
              const values = q.parse("__proto__=x&constructor=y&__proto__=z&hasOwnProperty=ok");
              expect(Object.getPrototypeOf(values)).toBe(null);
              expect(values.__proto__).toEqual(["x","z"]);
              expect(values.constructor).toBe("y");
              expect(values.hasOwnProperty).toBe("ok");
              const many = Array.from({length:1050}, (_,i) => "x="+i).join("&");
              expect(q.parse(many).x.length).toBe(1000);
              expect(q.parse(many, "&", "=", {maxKeys:0}).x.length).toBe(1050);
              expect(q.parse("&&a=b", "&", "=", {maxKeys:2}).a).toBeUndefined();
            });
            test("explicit codecs and malformed surrogates", () => {
              try { q.stringify({a:"\ud800"}); throw Error("missing"); }
              catch (e) { expect(e.code).toBe("ERR_INVALID_URI"); }
              expect(() => q.escape(Symbol())).toThrow(TypeError);
              expect(() => q.stringify({x:1}, null, null, {
                encodeURIComponent() { throw Error("bad encoder"); }
              })).toThrow("bad encoder");
              const original = q.unescape;
              try {
                q.unescape = s => "!" + s;
                expect(q.parse("a=b+c")["!a"]).toBe("!b%20c");
              } finally { q.unescape = original; }
            });
            """,
            passed=2,
        )

    def test_a_real_mismatch_still_fails(self):
        errors = self.check(
            """
            import {stringify} from "node:querystring";
            test("space mismatch", () => expect(stringify({q:"hello world"})).toBe("q=hello+world"));
            """,
            failed=1,
        )
        self.assertIn("space mismatch", errors[0])
        self.assertIn("hello%20world", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
