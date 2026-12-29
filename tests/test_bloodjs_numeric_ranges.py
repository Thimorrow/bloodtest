"""Dense numeric appends and indexed string matching in standard BloodJS."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


JS = Path(__file__).resolve().parents[1] / "bloodjs"


class NumericRanges(unittest.TestCase):
    def run_script(self, source, status=0):
        with TemporaryDirectory() as directory:
            script = Path(directory) / "ranges.js"
            script.write_text(source)
            result = subprocess.run([JS, script], cwd=directory, text=True, capture_output=True,
                                    timeout=10, env={"PATH": "", "HOME": directory})
            self.assertEqual(result.returncode, status, result)
            return result.stderr if status else result.stdout.strip()

    def test_large_intervals_failure_and_repair(self):
        source = r"""
            function sequence(first, end) {
                let out = "", buffer = [], n = 0;
                for (let value = first; value < end; value++) {
                    buffer[n++] = value;
                    if (n === 8192) {
                        out += String.fromCodePoint.apply(null, buffer);
                        n = 0;
                        buffer.length = 0;
                    }
                }
                out += String.fromCodePoint.apply(null, buffer);
                return out;
            }
            const text = sequence(0x10000, 0x90000);
            if (!/^\P{ASCII}+$/u.test(text)) throw Error("unexpected ASCII");
            if (!/^\P{PROPERTY}+$/u.test(text)) throw Error("interior match");
            console.log(text.length, text.codePointAt(0), text.codePointAt(text.length - 2));
        """
        for prop, status in [("Cc", 0), ("Script=Deseret", 1), ("Cc", 0)]:
            with self.subTest(prop=prop):
                out = self.run_script(source.replace("PROPERTY", prop), status)
                if status:
                    self.assertIn("interior match", out)
                else:
                    self.assertEqual(out, "1048576 65536 589823")

    def test_class_boundaries_and_match_snapshot(self):
        self.assertEqual(self.run_script(r"""
            function run() {
                let out = "", points = [], n = 0;
                for (let cp = 0x10000; cp < 0x14000; cp++) { points[n++] = cp; }
                out += String.fromCodePoint.apply(null, points);
                console.log(/^\P{Script=Deseret}+$/u.test(out), /\w/.test(out));
                console.log(/^\D+$/.test(out), RegExp.lastMatch === out);
                RegExp.input = "different";
                console.log(/^\P{ASCII}+$/u.test(out), RegExp.input === out);
                const previous = out;
                points = [0x30];
                out += String.fromCodePoint.apply(null, points);
                console.log(/^\D+$/u.test(out), /^\D+$/u.test(previous), /\d/u.test(out));
                const sticky = /^\D+$/uy;
                sticky.lastIndex = 1;
                console.log(sticky.test(previous), sticky.lastIndex);
                sticky.lastIndex = 2;
                console.log(sticky.test(previous), sticky.lastIndex);
            }
            run();
        """), "false false\ntrue true\ntrue true\nfalse true true\ntrue 32768\nfalse 0")

    def test_observable_boundaries_and_stale_copies(self):
        self.assertEqual(self.run_script(r"""
            function check() {
                let text = "", n = 0, a = [], boundary = 33;
                for (let i = 65; i <= 160; i++) {
                    a[n++] = i;
                    if (n === boundary) {
                        text += String.fromCharCode.apply(null, a);
                        a.length = n = 0;
                        boundary = 63;
                    }
                }
                console.log(n, text.length, /^\p{ASCII}+$/u.test(text), /\d/.test(text));
                const old = text;
                a = [48, 49];
                text += String.fromCodePoint.apply(null, a);
                console.log(/\d/.test(old), /\d/.test(text), /^\D+$/.test(text));
                console.log(/^\p{Any}+$/u.test(text), RegExp.lastMatch === text);
                RegExp.input = "changed";
                console.log(/^\p{Any}+$/u.test(text), RegExp.input === text);
            }
            check();
        """), "0 96 false false\nfalse true false\ntrue true\ntrue true")

    def test_observable_array_writes_and_conversion(self):
        self.assertEqual(self.run_script(r"""
            function run() {
                let a = [], n = 0, seen = 0, out = "";
                Object.defineProperty(a, 3, {
                    set(v) { seen = v; }, get() { return 65; }
                });
                for (let k = 66; k < 82; k++) { a[n++] = k; }
                out += String.fromCharCode.apply(null, a);
                console.log(seen, out.charAt(3), n);
                a = [0xD800];
                out += String.fromCodePoint.apply(null, a);
                a = [0xDC00, 0xFDD0];
                out += String.fromCodePoint.apply(null, a);
                console.log(out.codePointAt(16), out.charCodeAt(18));
                a = [0x110000];
                try { out += String.fromCodePoint.apply(null, a); }
                catch (e) { console.log(e instanceof RangeError, out.length); }
                const custom = {fromCodePoint() { return "custom"; }};
                out = "";
                a = [65];
                out += custom.fromCodePoint.apply(null, a);
                console.log(out);
            }
            run();
        """), "69 A 16\n65536 64976\ntrue 19\ncustom")

    def test_utf16_cache_and_interval_cache_have_distinct_generations(self):
        self.assertEqual(self.run_script(r"""
            function run() {
                const other = "a".repeat(8192);
                let text = "", points = [], n = 0;
                for (let cp = 0x10000; cp < 0x10800; cp++) { points[n++] = cp; }
                text += String.fromCodePoint.apply(null, points);
                console.log(other.charCodeAt(0), other.length, /^\p{ASCII}+$/u.test(other));
                console.log(text.charCodeAt(0), text.length, /^\p{ASCII}+$/u.test(text));
            }
            run();
        """), "97 8192 true\n55296 4096 false")

    def test_guard_break_and_budget(self):
        self.assertEqual(self.run_script("""
            function f() {
                const a = [];
                let n = 0;
                for (let i = -10; i < 80; i++) {
                    a[n++] = i;
                    if (n === 20) break;
                }
                console.log(n, a.length, a[0], a[19]);
            }
            f();
        """), "20 20 -10 9")
        self.assertIn("execution limit exceeded", self.run_script("""
            function f() {
                let n = 0, a = [];
                for (let i = 0; i < 3000000; i++) {
                    a[n++] = i;
                    if (n === 4096) { n = 0; a.length = 0; }
                }
            }
            f();
        """, 1))


if __name__ == "__main__":
    unittest.main()
