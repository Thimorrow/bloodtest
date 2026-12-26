"""URL method calls must preserve this, argument order, and live edits."""

if __package__:
    from .test_bloodjs_url import URLCase
else:
    from test_bloodjs_url import URLCase


class URLReceivers(URLCase):
    def test_computed_method_and_argument_order(self):
        self.compare("""
          function results() {
            const url = new URL("https://x.test/path?a=one&a=two");
            const params = url.searchParams;
            const seen = [];
            function property(name) { seen.push(name); return name; }
            function argument(value) { seen.push(value); return value; }
            params[property("append")](argument("b"), argument("three"));
            const old = params[property("getAll")](argument("a"));
            params["set"]("a","new");
            const method = "toString";
            return [seen, old, params["get"]("b"), params["has"]("a","new"),
                    params[method](), url[method](), url["toJSON"]()];
          }
        """)

    def test_foreach_binds_only_ordinary_callbacks(self):
        self.compare("""
          function results() {
            const url = new URL("https://x.test/?x=1&x=2&x=3");
            const receiver = {name:"receiver", calls:[]};
            const p = url.searchParams;
            p.forEach(function(value, name, same) {
              this.calls.push([this.name, name, value, same === p]);
              if (value === "1") url.search = "?a=2&b=3&c=4";
            }, receiver);
            const obj = {
              name: "outer",
              visit() {
                p["forEach"]((value, key) => receiver.calls.push([this.name,key,value]), receiver);
              }
            };
            obj.visit();
            return [receiver.calls, url.href];
          }
        """)

    def test_computed_assertion_fault_and_repair_never_fall_back(self):
        source = """
          import {test, expect} from "vitest";
          test("query result", () => {
            const params = new URLSearchParams("tag=one&tag=two");
            expect(params["get"]("tag")).toBe("EXPECTED");
          });
        """
        for expected, failures in [("one",0), ("two",1), ("one",0)]:
            self.entry.write_text(source.replace("EXPECTED", expected))
            for mode in ("--blood", "--hybrid"):
                self.report(mode, 1 - failures, failures)


if __name__ == "__main__":
    import unittest

    unittest.main(verbosity=2)
