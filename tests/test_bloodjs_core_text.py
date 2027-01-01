"""Strings in functions that run as register code, compared with Node."""

import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"

# Each case is the body of a function that is called four times.
PRELUDE = r"""
const texts = ["", "a", "abc", "p".repeat(23), "p".repeat(24), "pq".repeat(200), "é", "aé€z",
    "x\u{1f600}y", "p".repeat(30) + "\u{1f600}é", "p".repeat(300) + "é\u{1f600}z", "é".repeat(300) + "end",
    "\ud800", "a\ude00b", "p".repeat(40) + "\ud83d", "p".repeat(300) + "\ud800q\ude00", "\ufdd0" + "k".repeat(30)];
const at = [0, 1, 2, 22, 23, 24, 29, 30, 31, 32, 299, 300, 301, 302, 303, 399, 400, 1e9, 2 ** 32, 2 ** 53,
    -1, -2, -400, -0, 0.5, 1.9, -0.5, NaN, Infinity, -Infinity, undefined];
const odd = [null, true, "1", "x", "length", { valueOf() { return 1; } }, [2]];
const show = v => typeof v === "string" ? v.length + ":" + Array.from({ length: v.length }, (_, i) => v.charCodeAt(i)).join()
    : Object.is(v, -0) ? "-0" : String(v);
let sum = 0, lines = 0;
const log = (...values) => { for (const v of values) { const s = show(v); lines++; for (let i = 0; i < s.length; i++) sum = (sum * 31 + s.charCodeAt(i)) % 1000000007; } };
"""

CASES = {
    "parts of an outer string": r"""
        for (const s of texts) { let outer = s; const keep = () => outer;
            for (const i of at) log(outer[i], outer.charCodeAt(i), outer.codePointAt(i), outer.charAt(i), outer.at(i), outer.length);
            for (const i of at) for (const j of [0, 1, 24, 30, 301, -1, undefined]) log(outer.slice(i, j), outer.substring(i, j));
            keep(); }""",
    "parts of a local string": r"""
        for (const s of texts) for (const i of at)
            log(s[i], s.charCodeAt(i), s.codePointAt(i), s.charAt(i), s.at(i), s.slice(i), s.substring(i), s.length);""",
    "parts of a property": r"""
        for (const s of texts) { const o = { s, pos: 0 };
            for (const i of at) log(o.s[i], o.s.charCodeAt(i), o.s.charAt(i), o.s.slice(i, 31), o.s.length);
            while (o.pos < o.s.length && o.pos < 40) log(o.s[o.pos], o.s.charCodeAt(o.pos++)); }""",
    "searches": r"""
        for (const s of texts) for (const t of ["", "p", "pp", "é", "q", "\u{1f600}", "end"])
            for (const i of [0, 1, 29, 31, 300, 301, 1e9, -3, NaN, undefined]) log(s.startsWith(t, i), s.indexOf(t, i), s.startsWith(t), s.indexOf(t));""",
    "arguments that need a conversion": r"""
        for (const s of texts) for (const i of odd) log(s[i], s.charCodeAt(i), s.charAt(i), s.slice(i), s.substring(0, i), s.startsWith("p", i), s.indexOf(i));
        log("x".charCodeAt(), "x".charAt(), "x".at(), "x".slice(), "undefined".indexOf());""",
    "append to a local": r"""
        for (const part of [...texts, 1, -0, 1.5, null, undefined, true, 12n, [1, 2], { toString() { return "obj"; } }]) {
            let s = "", n = 1; const before = s; s += part; s += s; const t = s; s += "x"; s += part;
            n += 1; n += 0.5; n *= 3; n -= 1; log(before, t, s, n, s.length, t.length, s.charCodeAt(s.length - 1)); }
        let s = "p".repeat(40); const t = s; log(s += "é", t, s, (s += 1) + s); s -= 1; log(s);""",
    "append to an outer variable and a property": r"""
        let out = "start of a longer string", copy; const get = () => out; const o = { out, other: 1 }, heir = Object.create(o);
        for (const part of [...texts, 7, null, { valueOf() { return "v" + out.length; } }]) {
            copy = out; out += part; o.out += part; heir.out += part; log(copy, out, get(), o.out, heir.out, out.length, o.out.length); }
        heir.out += "z"; log(heir.out, o.out);""",
    "the right side changes the target": r"""
        let out = "a string with more than 24 bytes"; const o = { s: out };
        const set = v => { out = v; o.s = v; return "!"; };
        out += set("b".repeat(40)); log(out); o.s += set("c".repeat(40)); log(o.s);
        out += (out = "d".repeat(40), "?"); log(out); out += (out += "e"); log(out);
        o.s += (o.s = "f".repeat(40)); log(o.s); o.s += delete o.s; log(o.s);
        o.s = out; o.s += Object.assign(o, { s: "g".repeat(40) }).s; log(o.s);
        log(out[set("h".repeat(50)).length], out.charCodeAt((set("i".repeat(50)), 1)), out.slice(0, { valueOf() { set("j".repeat(50)); return 3; } }), out);
        let s = "k".repeat(40); s += (s = "l", "m"); log(s); s = "n".repeat(40); log(s.slice(0, (s = "other", 2)), s);
        log(o.s.slice(1, (o.s = "q".repeat(44), 5)), o.s[(o.s = "r".repeat(44), 1)]);""",
    "errors keep the old value": r"""
        let s = "an outer string of 30 characters"; const o = { s }; const boom = () => { throw new Error("boom"); }; const keep = () => s;
        let l = s; const fixed = s; const same = () => fixed;
        for (const f of [() => { s += boom(); }, () => { o.s += boom(); }, () => { s += Symbol(); }, () => { fixed += "x"; }, () => { s.slice(boom()); }, () => { s[boom()]; },
            () => { Object.freeze(o).s += "x"; }]) { try { f(); } catch (e) { log(e.name); } log(s, o.s, fixed); }
        try { l += boom(); } catch (e) { log(l); } try { s += boom(); } catch (e) { log(s); } try { s += { toString: boom }; } catch (e) { log(s); }
        try { o.s += "x"; } catch (e) { log(e.name, o.s); } try { fixed += "x"; } catch (e) { log(e.name, same()); } s += "fine"; log(s, keep());
        try { late += "x"; } catch (e) { log(e.name); } let late = "late".repeat(10); const hold = () => late; late += "r"; log(hold());""",
    "aliases": r"""
        let s = "p".repeat(300); const o = { s }, list = [s]; let t = s; log(s.length, t.charCodeAt(299)); s += "é"; log(s.length, s[300], t.length, t[300], s === t);
        t += "é"; log(s === t, t[300], o.s.length); o.s += "\ud83d"; const u = o.s; o.s += "\ude00"; log(o.s.length, u.length, o.s.codePointAt(300), u.codePointAt(300), list[0].length);""",
    "accessors and prototypes": r"""
        let calls = 0; const o = { get s() { calls++; return "p".repeat(30) + calls; }, set s(v) { log(v); } }; o.s += "x"; log(o.s[30], o.s.charAt(30), o.s.length, calls);
        class A { constructor() { this.buf = ""; } put(s) { this.buf += s; return this; } last() { return this.buf[this.buf.length - 1]; } }
        const a = new A(); for (let i = 0; i < 50; i++) a.put("ab").put(i); log(a.buf, a.last());""",
    "comparisons": r"""
        const long = "a literal with more than 24 bytes"; const keep = () => long;
        for (const v of [...texts, long, long + "", 0, 1, NaN, null, undefined, true, 5n, Symbol.iterator, log, [], {}, ["abc"], new String("abc"), /x/, class {}]) {
            let hit = 0; switch (v) { case "abc": hit = 1; break; case "": hit = 2; break; case "é": hit = 3; break; case 1: hit = 4; break; case "a literal with more than 24 bytes": hit = 5; break; case true: hit = 6; }
            log(hit, v === "abc", v !== "abc", typeof v, typeof v === "string", typeof v !== "object", typeof v == "function", v === "a literal with more than 24 bytes");
            if (typeof v === "symbol") continue; log(v == "abc", v != "abc", v == "1"); if (v == "") hit++; if (v === "é" || v != "a") hit += 10; log(hit, !(v === "abc") ? 1 : 2); }
        log(typeof missing === "undefined", typeof missing, long === "a literal with more than 24 bytes", typeof long === "string", "abc" === "abc"); if (long) log("truthy"); if (!long) log("falsy");""",
}

REPLACED = r"""
const texts = ["p".repeat(40), "abc"];
function read(s, o) { let keep = s; const get = () => keep; return [s.charCodeAt(1), keep.charCodeAt(1), o.s.charCodeAt(1), keep.slice(1, 3), s.length, keep[1]].join(); }
for (let k = 0; k < 4; k++) for (const s of texts) console.log(read(s, { s }));
const old = String.prototype.charCodeAt; String.prototype.charCodeAt = function (i) { return "mine" + i + this.length; };
for (const s of texts) console.log(read(s, { s }));
String.prototype.charCodeAt = old; delete String.prototype.slice; String.prototype.slice = () => "gone";
for (const s of texts) console.log(read(s, { s }));
"""


@unittest.skipUnless(shutil.which("node"), "Node is required")
class CoreText(unittest.TestCase):
    def compare(self, source):
        with TemporaryDirectory() as home:
            script = Path(home, "case.js")
            script.write_text('"use strict";\n' + source)
            outputs = []
            for command in ([shutil.which("node")], [BLOODJS, "--large"]):
                result = subprocess.run([*command, script], cwd=home, env={"HOME": home, "PATH": ""}, text=True, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result)
                outputs.append(result.stdout)
        self.assertEqual(outputs[1], outputs[0])

    def test_matches_node(self):
        for name, body in CASES.items():
            with self.subTest(name):
                self.compare(PRELUDE + "function run() {\n" + body + "\n}\nfor (let k = 0; k < 4; k++) { run(); console.log(sum, lines); }")

    def test_replaced_methods(self):
        self.compare(REPLACED)

    def test_eval_invalidates_lent_outer_bindings(self):
        with TemporaryDirectory() as home:
            script = Path(home, "case.js")
            script.write_text(r"""
                let x = "outer_string_longer_than_24_bytes";
                function* gen() {
                    function read(cb) {
                        if (cb) cb();
                        return [x.length, x.slice(0, 5), x[0], typeof x === "string", x ? 1 : 0].join("|");
                    }
                    function append(cb) {
                        if (cb) cb();
                        x += "!";
                    }
                    for (let i = 0; i < 3; i++) { read(null); append(null); }
                    yield [read, append];
                    eval('var x = "eval_string_longer_than_24_bytes";');
                    yield () => x;
                }
                const g = gen();
                const [read, append] = g.next().value;
                let getEvalX;
                console.log(read(() => { getEvalX = g.next().value; }));
                append(null);
                console.log(x, getEvalX());
            """)
            outputs = []
            for command in ([shutil.which("node")], [BLOODJS, "--large"]):
                result = subprocess.run([*command, script], cwd=home, env={"HOME": home, "PATH": ""}, text=True, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result)
                outputs.append(result.stdout)
        self.assertEqual(outputs[1], outputs[0])

    def test_growing_and_scanning_do_not_copy(self):
        # Copying the text in each round would move over a terabyte.
        self.compare("""
            let out = ""; const o = { out: "" };
            function grow() { for (let i = 0; i < 100000; i++) { out += "0123456789"; o.out += "0123456789"; } let s = ""; for (let i = 0; i < 100000; i++) s += "0123456789"; return s; }
            for (let k = 0; k < 4; k++) console.log(grow().length, out.length, o.out.length);
            function scan(s) { let n = 0; for (let i = 0; i < 100000; i++) { n += s.charCodeAt(i) + out.charCodeAt(i) + o.out.charCodeAt(i); if (out[i] === "1" && o.out.slice(i, i + 2) === "12") n++; if (i < 100 && out.startsWith("9", i)) n++; } return n; }
            console.log(scan(out));
        """)


if __name__ == "__main__":
    unittest.main()
