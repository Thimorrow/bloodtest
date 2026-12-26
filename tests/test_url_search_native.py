"""Live URLSearchParams iteration and Web IDL record conversion."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeSearchParams(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_scalar_keys_and_records_match_node(self):
        script = r"""
          function results() {
            const record = {"\ud800x": "old", other: 2, "\udfffz": "keep", "\ud801x": "new"};
            const fn = Object.assign(function() {}, {key:42});
            const values = [null,undefined,false,42,fn,record,new Map([["lang","β"]])];
            const out = values.map(value => [...new URLSearchParams(value)]);
            const p = new URLSearchParams("a=1&b=2");
            const i = p.entries();
            out.push(p.entries === p[Symbol.iterator], i[Symbol.iterator]() === i,
                     Object.prototype.toString.call(i), [...i], i.next().done);
            p.append("x", "3");
            out.push(i.next().value);
            const first = p.entries().next().value;
            first[1] = "changed";
            out.push(p.get("a"));
            const url = new URL("https://x.test/?first=1&second=2&third=3");
            const saved = url.searchParams;
            const visited = [];
            saved.forEach(function(value, name, params) {
              visited.push([name,value,this.id,params === saved]);
              if (value === "1") url.search = "?a=2&b=3&c=4";
            }, {id:"ctx"});
            out.push(visited);
            return out;
          }
        """
        ref = subprocess.check_output(
            ["node", "-e", script + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            script + 'test("search parameter parity", () => expect(results()).toEqual('
            + json.dumps(json.loads(ref)) + "));",
            passed=1,
        )

    def test_custom_source_and_iterators(self):
        self.check(
            """
            test("iterate objects and preserve aliasing on edits", () => {
              const source = new URLSearchParams("old=value");
              source[Symbol.iterator] = function*() { yield ["key", "from iterator"]; };
              const params = new URLSearchParams(source);
              expect(params.get("key")).toBe("from iterator");
              expect(params.get("old")).toBe(null);
              expect([...params.keys()]).toEqual(["key"]);
              expect(typeof params.entries().return).toBe("undefined");
              expect(() => new URLSearchParams({[Symbol("key")]: 1})).toThrow(TypeError);
              expect(() => URLSearchParams.prototype.entries.call({})).toThrow(TypeError);
              expect(() => new URLSearchParams(["ab"])).toThrow(TypeError);
              expect(() => new URLSearchParams([[1, 2, 3]])).toThrow(TypeError);
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
