"""Identical self-contained scripts under Node 24 and both standalone interpreters."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class GroupingAndUnicode(unittest.TestCase):
    def compare(self, body):
        with TemporaryDirectory() as tmp:
            src = Path(tmp, "case.mjs")
            src.write_text("""
                function show(...items) { console.log(JSON.stringify(items)); }
                function kind(f) { try { f(); } catch (e) { return e.name; } throw Error("missing throw"); }
            """ + body, encoding="utf-8")
            for binary in (NODE, ROOT / "bloodjs", ROOT / "bloodrun"):
                with self.subTest(engine=binary):
                    result = subprocess.run([binary, src], cwd=tmp, capture_output=True,
                                            env={"PATH": "", "HOME": tmp}, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result)
                    if binary == NODE:
                        expected = result.stdout
                        self.assertTrue(expected)
                    else:
                        self.assertEqual(result.stdout, expected)

    def test_code_units(self):
        self.compare(r"""
            for (const make of [String.fromCodePoint, String.fromCharCode]) {
                const s = make(0xd800, 65, 0xdc00, 0xd83d, 0xde00, 0xfdd0, 0xe000);
                show(s, s.length, s[3], s[4], s[5], s[6], s[7]);
                show(Object.values(s), Object.entries(s), Object.assign({}, s));
                show(s.split(""), s.split("", 4), s.replaceAll("", ":"));
                show(String.raw({raw:s}, "", "", "", "|"));
                show(JSON.parse(JSON.stringify(s)) === s);
            }
            show(String.fromCodePoint(0xd83d,0xde00) === "😀", String.fromCodePoint(0x10ffff).length);
            show(kind(() => String.fromCodePoint(-1)), kind(() => String.fromCodePoint(0x110000)));
        """)

    def test_uri_encoding_preserves_the_internal_escape_character(self):
        self.compare(r"""
            const raw = String.fromCharCode(0xfdd0, 0xe000);
            show(raw.length, encodeURI(raw), encodeURIComponent(raw));
            show(decodeURI("%ef%b7%90%EE%80%80") === raw, decodeURIComponent(encodeURI(raw)) === raw);
            show(kind(() => encodeURI("\ud800")), kind(() => encodeURIComponent("\udfff")));
        """)

    def test_existing_typed_array_getters_survive_extra_keys(self):
        self.compare("""
            const p = Object.getPrototypeOf(Int16Array).prototype;
            Object.defineProperty(p, "3", {get() { throw Error("not an element"); }});
            const buffer = new ArrayBuffer(4, {maxByteLength: 8});
            const values = new Int16Array(buffer);
            show(values.buffer === buffer, values.byteLength, values.length, values[3] === undefined);
            buffer.resize(8);
            show(values.buffer === buffer, values.byteLength, values.length, values[3]);
        """)

    def test_escape(self):
        self.compare(r"""
            const escape = RegExp.escape;
            show(escape.name, escape.length, Object.getOwnPropertyDescriptor(RegExp, "escape").enumerable);
            for (const s of ["", "abc", "0-x", "a+$[z]()/\\.^|*?", "#%,;!@~'\"",
                             "\n\f\r\t\v\u00a0\u2028\u2029\ufeff", "😄", "\ud800", "\udfff"]) {
                show(s, escape(s), escape.call(null, s));
            }
            show(kind(() => escape(1)), kind(() => escape({toString(){throw Error("coerced");}})));
        """)

    def test_group_by(self):
        self.compare("""
            const tag = Symbol("tag");
            const obj = Object.groupBy([1, 2, 3, 4], (v, i) => i % 2 ? tag : "__proto__");
            show(Object.getPrototypeOf(obj) === null, obj.__proto__, obj[tag], Object.keys(obj));
            show(Object.groupBy("x😀x", (value, index) => index % 2));
            const id = {};
            const m = Map.groupBy([-0, +0, NaN, NaN, id, id], value => value);
            show(m.size, m.get(0).length, m.get(NaN).length, m.get(id)[0] === id,
                 Object.is(m.keys().next().value, 0), Map.groupBy.name, Map.groupBy.length);
            show(kind(() => Map.groupBy({}, null)), kind(() => Object.groupBy(null, x => x)));
        """)

    def test_iterator_close_and_abrupt_conversion(self):
        self.compare("""
            for (const group of [Object.groupBy, Map.groupBy]) {
                const events = [];
                function* items() { try { yield 11; yield 12; } finally { events.push("closed"); } }
                try {
                    group(items(), (v, i) => { events.push(v, i); throw "callback"; });
                } catch (e) { events.push(e); }
                show(events);
            }
            let closed = false;
            function* gen() { try { yield 42; } finally { closed = true; } }
            try { Object.groupBy(gen(), () => ({[Symbol.toPrimitive]() { throw 17; }})); }
            catch (e) { show(e, closed); }
        """)
