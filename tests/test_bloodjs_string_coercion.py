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

    def test_annex_html_and_aliases(self):
        self.compare(r"""
            const proto = String.prototype;
            for (const key of ["anchor", "big", "blink", "bold", "fixed", "fontcolor",
                               "fontsize", "italics", "link", "small", "strike", "sub", "sup"]) {
                const d = Object.getOwnPropertyDescriptor(proto, key);
                if (!d.writable || d.enumerable || !d.configurable || d.value !== proto[key])
                    throw Error(key);
            }
            console.log(proto.trimLeft === "".trimStart, new String().trimRight === proto.trimEnd);
            const arg = { [Symbol.toPrimitive](hint) { console.log("attr", hint); return '"&"'; } };
            const receiver = { toString() { console.log("body"); return "<x>"; } };
            console.log(proto.anchor.call(receiver, arg), "ok".bold(arg));
            try { "x".link({ [Symbol.toPrimitive]() { return Symbol(); } }); }
            catch (e) { console.log(e.name); }
        """, 'true true\nbody\nattr string\n<a name="&quot;&&quot;"><x></a> <b>ok</b>\nTypeError\n')

    def test_full_case_mapping(self):
        self.compare(r"""
            console.log("A.Σ ΣΣΣ AΣ.Β \u0345Σ AΣ\u0345".toLowerCase("ignored"));
            console.log("\u{1D4A2}\u{1D242}Σ".toLocaleLowerCase("en"));
            console.log("İ".toLowerCase(), "ßﬃ".toUpperCase(), "iΣß".toLocaleUpperCase("tr"));
            console.log("I\u0307Σ".toLocaleLowerCase("az"), "AΣ\ud800A".toLowerCase().charCodeAt(1));
        """, "a.ς σσς aσ.β \u0345σ aς\u0345\n𝒢\U0001d242ς\ni\u0307 SSFFI İΣSS\niς 962\n")

    def test_padding_and_split(self):
        self.compare(r"""
            const n = { valueOf() { console.log("length"); return 2; } };
            const fill = { toString() { console.log("fill"); return "😀"; } };
            console.log("x".padEnd(n, fill).charCodeAt(1), "ab".padStart(1, Symbol()));
            try { "a".padStart(2, Symbol()); } catch (e) { console.log(e.name); }
            console.log("\ude00".padStart(2, "😀") === "😀");
            console.log("a,b,c".split(",", n).join("-"));
            console.log("abc".split(undefined, { valueOf() { return 0; } }).length);
        """, "length\nfill\n55357 ab\nTypeError\ntrue\nlength\na-b\n0\n")

    def test_iterator_and_array_conversion(self):
        self.compare("""
            const iter = String.prototype[Symbol.iterator];
            console.log(iter.name, iter.length);
            try { new iter(); } catch (e) { console.log(e.name); }
            const a = [1];
            a[Symbol.toPrimitive] = hint => hint;
            console.log(String(a), new String(a).valueOf());
            Array.prototype.toString = () => "custom";
            console.log(String([]), "a".link([]));
        """, '[Symbol.iterator] 0\nTypeError\nstring string\ncustom <a href="custom">a</a>\n')

    def test_string_protocols(self):
        self.compare(r"""
            const obj = { get [Symbol.match]() { throw Error("match read"); } };
            try { "s".startsWith(obj); } catch (e) { console.log(e.message); }
            const value = /x/;
            value.toString = () => { console.log("replace"); return "y"; };
            console.log("a".replace("b", value));
            const arr = [1];
            arr.toString = () => "array";
            console.log(String(arr), new String(arr).valueOf());
            RegExp.prototype[Symbol.search] = function(s) { return this.source + s; };
            console.log("abc".search("x"));
        """, "match read\nreplace\na\narray array\nxabc\n")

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
