"""Compare observable String method conversions with Node."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class StringCoercion(unittest.TestCase):
    def compare(self, source, expected, failure=False):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "strings.js")
            path.write_text(source)
            for binary in [NODE, ROOT / "bloodjs"]:
                with self.subTest(binary=binary):
                    result = subprocess.run(
                        [binary, path], cwd=tmp, env={**os.environ, "PATH": ""},
                        capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(result.stdout, expected, result)
                    if failure:
                        self.assertNotEqual(result.returncode, 0, result)
                        self.assertIn("position failed", result.stderr)
                    else:
                        self.assertEqual(result.returncode, 0, result)

    def test_positions(self):
        self.compare(r"""
            const log = [];
            function arg(label, value) {
                return { [Symbol.toPrimitive](hint) { log.push(label + hint); return value; } };
            }
            const receiver = arg("r", "abcabc");
            const needle = arg("s", "b");
            const pos = arg("p", 2.8);
            console.log(String.prototype.indexOf.call(receiver, needle, pos));
            console.log("abcabc".lastIndexOf(needle, pos));
            console.log(String.prototype.substring.call(receiver, pos, arg("e", 1), needle));
            console.log(log.join(","));
            const boxed = new String("old");
            boxed.toString = () => "new";
            console.log(boxed.slice({valueOf() { return 1; }}), boxed.valueOf());
            console.log("\ud800a".charCodeAt(arg("u", 1)) === 97, "ab".at(arg("n", -1)));
        """, "4\n1\nb\nrstring,sstring,pnumber,sstring,pnumber,rstring,pnumber,enumber\new old\ntrue b\n")

    def test_protocol_before_conversion(self):
        self.compare("""
            const raw = { toString() { throw Error("early conversion"); } };
            const hook = {
                [Symbol.search](arg) { return arg === raw; },
                [Symbol.replace](arg, replacement) { return arg === raw && replacement === raw; }
            };
            console.log(String.prototype.search.call(raw, hook));
            console.log(String.prototype.replaceAll.call(raw, hook, raw));
            console.log("abc".search({toString() { return "b"; }}));
            try { String.prototype.replaceAll.call(raw, /a/, raw); }
            catch (e) { console.log(e.name); }
        """, "true\ntrue\n1\nTypeError\n")

    def test_abrupt_completion(self):
        self.compare("""
            const poison = { valueOf() { console.log("position"); throw Error("position failed"); } };
            try { "abc".indexOf({toString() { return Symbol(); }}, poison); }
            catch (e) { console.log(e.name); }
            try { "abc".substring(poison, { valueOf() { console.log("end"); return 1; } }); }
            catch (e) { console.log(e.message); }
        """, "TypeError\nposition\nposition failed\n")

    def test_uncaught_error_fails_process(self):
        self.compare("""
            "abc".substring({ valueOf() { throw Error("position failed"); } });
        """, "", failure=True)


if __name__ == "__main__":
    unittest.main()
