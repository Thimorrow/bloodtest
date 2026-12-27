"""Differential tests vs Node for subclassing built-in wrapper classes."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")


class ExtendsStringWrappersTests(unittest.TestCase):
    def execute(self, binary, code, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.test.mjs"
            path.write_text(code, encoding="utf-8")
            result = subprocess.run(
                [binary, *flags, path.name],
                cwd=tmp,
                text=True,
                capture_output=True,
                env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1"},
                timeout=20,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code, lines=None):
        if not NODE:
            self.skipTest("node is required for differential tests")
        expected = self.execute(NODE, code).stdout
        if lines is not None:
            self.assertEqual(len(expected.splitlines()), lines, expected)
        actual = self.execute(BIN, code).stdout
        self.assertEqual(actual, expected)

    def test_extends_string_core_and_methods(self):
        self.compare("""
            class MyString extends String {
                constructor(val, tag = "default") {
                    super(val);
                    this.tag = tag;
                }
                shout() {
                    return this.toUpperCase() + "!";
                }
            }
            class SubString extends MyString {
                toString() {
                    return "[" + super.toString() + "]";
                }
            }
            class EmptyString extends String {}
            const s = new MyString("  Hello, World!  ", "greet");
            const plain = new MyString("abc");
            const sub = new SubString("hi", "nested");
            const empty = new EmptyString();
            const num = new MyString(42);
            const nil = new MyString(null);
            const undef = new MyString(undefined);
            const emoji = new MyString("😀");

            console.log(
                Object.getPrototypeOf(MyString) === String,
                Object.getPrototypeOf(MyString.prototype) === String.prototype,
                Object.getPrototypeOf(SubString.prototype) === MyString.prototype,
                Object.getPrototypeOf(plain) === MyString.prototype,
                MyString.fromCharCode(65)
            );
            console.log(
                plain instanceof MyString, plain instanceof String,
                sub instanceof SubString, sub instanceof MyString, sub instanceof String,
                "abc" instanceof MyString, "abc" instanceof String,
                typeof plain, plain.constructor === MyString
            );
            console.log(
                plain.length, plain[0], plain[1], plain[2], plain[3],
                plain.tag, empty.length, JSON.stringify(empty.valueOf()),
                num.valueOf(), nil.valueOf(), undef.valueOf(), emoji.length, emoji.codePointAt(0)
            );
            console.log(
                JSON.stringify(Object.keys(plain)),
                JSON.stringify(Object.getOwnPropertyNames(plain)),
                JSON.stringify(Object.getOwnPropertyDescriptor(plain, "0")),
                JSON.stringify(Object.getOwnPropertyDescriptor(plain, "length"))
            );
            console.log(
                s.trim(), s.trimStart(), s.trimEnd(),
                plain.slice(1), plain.slice(-1), plain.substring(0, 2),
                plain.startsWith("ab"), plain.endsWith("bc"), plain.includes("b"),
                plain.indexOf("b"), plain.lastIndexOf("b"),
                plain.toUpperCase(), plain.toLowerCase(),
                plain.charAt(1), plain.charCodeAt(1), plain.at(-1),
                plain.concat("de"), plain.repeat(2),
                plain.padStart(5, "0"), plain.padEnd(5, "."),
                plain.replace("b", "X"), "aba".replace.call(new MyString("aba"), "a", "Z"),
                new MyString("aba").replaceAll("a", "Z"),
                JSON.stringify(new MyString("a,b,c").split(",")),
                JSON.stringify(new MyString("abc123").match(/\\d+/)[0]),
                new MyString("e\\u0301").normalize("NFC").length
            );
            // NOTE: `${sub}` with overridden toString() (without valueOf())
            // requires template interpolation lowering to use hint="string"
            // rather than add_values' hint="default".
            console.log(
                s.shout(), plain.toString(), plain.valueOf(),
                String(plain), `${plain}`, plain + "x",
                String(sub), sub.toString(), sub.valueOf()
            );
            const it = plain[Symbol.iterator]();
            console.log(
                JSON.stringify(it.next()), JSON.stringify(it.next()),
                JSON.stringify(it.next()), JSON.stringify(it.next())
            );
            try { new MyString(Symbol("x")); console.log("unexpected"); }
            catch (e) { console.log(e.name); }
        """, 8)

    def test_extends_string_descriptors_strict_write(self):
        self.compare("""
            class S extends String {}
            const s = new S("hi");
            try { s[0] = "z"; console.log("unexpected"); }
            catch (e) { console.log(e.name); }
            try { s.length = 99; console.log("unexpected"); }
            catch (e) { console.log(e.name); }
            s.custom = "ok";
            console.log(s[0], s.length, s.custom);
        """, 3)

    def test_extends_number(self):
        self.compare("""
            class MyNumber extends Number {
                constructor(val, unit = "px") {
                    super(val);
                    this.unit = unit;
                }
                format() {
                    return this.toFixed(2) + this.unit;
                }
            }
            const n = new MyNumber(3.14159, "em");
            const empty = new MyNumber();
            const parsed = new MyNumber("42");
            console.log(
                Object.getPrototypeOf(MyNumber) === Number,
                Object.getPrototypeOf(MyNumber.prototype) === Number.prototype,
                n instanceof MyNumber, n instanceof Number,
                typeof n, n.constructor === MyNumber, MyNumber.isInteger(5)
            );
            console.log(
                n.valueOf(), n.toFixed(2), parsed.toString(), parsed.toString(16),
                empty.valueOf(), n.unit, n.format(), n + 1, String(parsed)
            );
        """, 2)

    def test_extends_boolean(self):
        self.compare("""
            class MyBool extends Boolean {
                constructor(val, label = "flag") {
                    super(val);
                    this.label = label;
                }
            }
            const t = new MyBool("yes", "on");
            const f = new MyBool(0, "off");
            const e = new MyBool();
            console.log(
                Object.getPrototypeOf(MyBool) === Boolean,
                Object.getPrototypeOf(MyBool.prototype) === Boolean.prototype,
                t instanceof MyBool, t instanceof Boolean,
                typeof t, t.constructor === MyBool
            );
            console.log(
                t.valueOf(), t.toString(), String(t), t.label,
                f.valueOf(), f.toString(), e.valueOf()
            );
        """, 2)

    def test_extends_regexp(self):
        self.compare("""
            class MyRegExp extends RegExp {
                constructor(pattern, flags, label) {
                    super(pattern, flags);
                    this.label = label;
                }
            }
            class CustomExec extends RegExp {
                exec(str) {
                    this.calls = (this.calls || 0) + 1;
                    return super.exec(str);
                }
            }
            const re = new MyRegExp("a(\\\\d+)", "gi", "digits");
            console.log(
                Object.getPrototypeOf(MyRegExp) === RegExp,
                Object.getPrototypeOf(MyRegExp.prototype) === RegExp.prototype,
                re instanceof MyRegExp, re instanceof RegExp,
                typeof re, re.constructor === MyRegExp, re.label
            );
            console.log(
                re.source, re.flags, re.global, re.ignoreCase, re.multiline,
                re.toString(), re.lastIndex
            );
            const m = re.exec("xA12yA34");
            console.log(m[0], m[1], re.lastIndex, re.test("a99"), re.test("zzz"));
            const ce = new CustomExec("foo");
            console.log(ce.test("foobar"), ce.test("bar"), ce.calls);
        """, 4)

    def test_extends_date(self):
        self.compare("""
            class MyDate extends Date {
                constructor(val, note) {
                    super(val);
                    this.note = note;
                }
            }
            const d0 = new MyDate(0, "epoch");
            const d1 = new MyDate("2025-01-02T03:04:05.000Z", "iso");
            console.log(
                Object.getPrototypeOf(MyDate) === Date,
                Object.getPrototypeOf(MyDate.prototype) === Date.prototype,
                d0 instanceof MyDate, d0 instanceof Date,
                typeof d0, d0.constructor === MyDate, d0.note,
                MyDate.UTC(2025, 0, 2)
            );
            // NOTE: JSON.stringify(d0) calls Date.prototype.toJSON once the
            // coordinator wires engine/json_api.blood:544 to also invoke
            // builtin Date.prototype.toJSON (not only method.callable()).
            console.log(
                d0.getTime(), d0.valueOf(), d0.toISOString(), d0.toUTCString(),
                d0.toJSON(), d1.getUTCFullYear(), d1.toISOString()
            );
        """, 2)

    def test_extends_blob(self):
        code = """
            import { test } from "node:test";
            import assert from "node:assert/strict";
            test("blob subclass", async () => {
                class MyBlob extends Blob {
                    constructor(parts, opts, tag) {
                        super(parts, opts);
                        this.tag = tag;
                    }
                }
                const b = new MyBlob(["hello ", "world"], { type: "text/plain" }, "greeting");
                assert.equal(Object.getPrototypeOf(MyBlob), Blob);
                assert.equal(Object.getPrototypeOf(MyBlob.prototype), Blob.prototype);
                assert.equal(b instanceof MyBlob, true);
                assert.equal(b instanceof Blob, true);
                assert.equal(typeof b, "object");
                assert.equal(b.constructor, MyBlob);
                assert.equal(b.tag, "greeting");
                assert.equal(b.size, 11);
                assert.equal(b.type, "text/plain");
                assert.equal(b.toString(), "[object Blob]");
                assert.equal(await b.text(), "hello world");
                assert.equal(await b.slice(0, 5).text(), "hello");
                const ab = await b.arrayBuffer();
                assert.equal(ab.byteLength, 11);
                const bytes = await b.bytes();
                assert.equal(bytes.length, 11);
                assert.equal(bytes[0], 104);
            });
        """
        if NODE:
            self.execute(NODE, code, "--test")
        report = json.loads(self.execute(BIN, code, "--test", "--json").stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 1, 0), report)

    def test_extends_url_search_params(self):
        self.compare("""
            class MyParams extends URLSearchParams {
                constructor(init, label) {
                    super(init);
                    this.label = label;
                }
            }
            const p = new MyParams("b=2&a=1&a=3", "query");
            console.log(
                Object.getPrototypeOf(MyParams) === URLSearchParams,
                Object.getPrototypeOf(MyParams.prototype) === URLSearchParams.prototype,
                p instanceof MyParams, p instanceof URLSearchParams,
                typeof p, p.constructor === MyParams, p.label
            );
            console.log(
                p.size, p.get("a"), JSON.stringify(p.getAll("a")),
                p.has("b"), p.has("c"), p.toString(), String(p)
            );
            p.append("c", "4");
            p.set("b", "20");
            p.delete("a", "1");
            p.sort();
            const seen = [];
            p.forEach((v, k) => seen.push(k + "=" + v));
            console.log(p.size, p.toString(), JSON.stringify(seen));
        """, 3)

    def test_failure_propagation(self):
        code = """
            import { test } from "node:test";
            import assert from "node:assert/strict";
            test("detects wrong string subclass result", () => {
                class Label extends String {}
                assert.equal(new Label("abc").toUpperCase(), "WRONG", "label mismatch");
            });
        """
        report = json.loads(self.execute(BIN, code, "--test", "--json", status=1).stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1), report)
        self.assertIn("label mismatch", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
