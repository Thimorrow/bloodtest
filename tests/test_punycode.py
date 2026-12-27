"""Node's raw Punycode codec and domain helpers in JavaScriptCore."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativePunycode(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_node_control(self):
        source = r"""
          import p, {encode, decode, ucs2} from "node:punycode";
          import bare from "punycode";
          function results() {
            const labels = ["", "ABC", "a-", "Bücher", "例え", "a🙂β🙂", "\ud800"];
            const domains = ["BÜCHER。例え｡", "é@a．Faß.DE", "a..b", "e\u0301.test",
                             "xn--BCHER-KVA", "XN--bcher-kva", "xn--abc-", "xn--"];
            return [
              p === bare, p.version,
              labels.map(s => [encode(s), decode(encode(s)), ucs2.decode(s),
                               ucs2.encode(ucs2.decode(s))]),
              decode("BCHER-KVA"),
              domains.map(s => [p.toASCII(s), p.toUnicode(s)]),
              ["-", "é-a", "!", "999999999", "x"].map(s => {
                try { return decode(s); } catch (e) { return [e.name, e.message]; }
              }),
            ];
          }
        """
        expected = subprocess.check_output(
            ["node", "--no-deprecation", "--input-type=module", "-e",
             source + "console.log(JSON.stringify(results()))"],
            text=True, timeout=12,
        )
        self.check(
            source + 'test("Node compatibility", () => expect(results()).toEqual('
            + json.dumps(json.loads(expected)) + "));",
            passed=1,
        )

    def test_commonjs_and_failure_reporting(self):
        errors = self.check(
            """
            const p = require("punycode");
            test("raw label", () => {
              expect(p).toBe(require("node:punycode"));
              expect(p.decode("bcher-kva")).toBe("bücher");
            });
            test("wrong label", () => expect(p.encode("bücher")).toBe("wrong"));
            """,
            passed=1, failed=1,
        )
        self.assertIn("bcher-kva", str(errors))


if __name__ == "__main__":
    unittest.main()
