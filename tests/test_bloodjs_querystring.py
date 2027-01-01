"""Standalone node:querystring, with an independent Node reference when available."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TOOLS = [ROOT / "bloodjs", ROOT / "bloodrun"]


class QueryString(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"PATH": "", "HOME": tmp.name}

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([tool, *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def compare(self, source, expected, name="entry.mjs"):
        entry = self.write(name, source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        for tool in TOOLS:
            with self.subTest(tool=tool.name):
                self.assertEqual(self.cli(tool, entry).stdout, expected)

    def test_imports_namespaces_and_aliases(self):
        self.write("ns.mjs", 'import * as ns from "querystring"; export {ns};')
        self.compare("""
            import q, {parse, decode, stringify, encode, escape, unescape} from "node:querystring";
            import * as api from "node:querystring";
            import {ns} from "./ns.mjs";
            console.log(typeof q, typeof ns, ns === api, ns.default === q, Object.getPrototypeOf(ns) === null);
            console.log(Object.keys(api).join(","), Object.keys(q).join(","));
            console.log(encode === stringify, decode === parse, api["decode"] === q.parse,
                        q.escape === escape, q.unescape === unescape);
            console.log(escape.name, parse.length, decode.name, unescape.length);
            const {stringify: send} = api;
            console.log(send(q.parse("q=hello+world&tag=a&tag=b")));
        """, "object object true true true\n"
             "decode,default,encode,escape,parse,stringify,unescape,unescapeBuffer "
             "unescapeBuffer,unescape,escape,stringify,encode,parse,decode\n"
             "true true true true true\nqsEscape 4 parse 2\nq=hello%20world&tag=a&tag=b\n")

    def test_commonjs_and_create_require_share_default(self):
        self.write("read.cjs", """
            const qs = require("querystring");
            const {decode} = require("node:querystring");
            module.exports = {qs, decode};
        """)
        self.compare("""
            const lib = require("./read.cjs");
            const qs = require("node:querystring");
            console.log(lib.qs === qs, lib.decode === qs.parse, lib.decode("a=1&a=2").a.join(","));
        """, "true true 1,2\n", "entry.cjs")
        self.compare("""
            import qs from "querystring";
            import lib from "./read.cjs";
            import {createRequire} from "node:module";
            const load = createRequire(import.meta.url);
            console.log(lib.qs === qs, load("node:querystring") === qs, load("querystring") === qs);
        """, "true true true\n")

    def test_script_and_eval_require_leave_esm_isolated(self):
        source = 'const q = require("node:querystring"); console.log(q.stringify(q.parse("x=1&x=2")));'
        self.compare(source, "x=1&x=2\n", "script.js")
        for tool in TOOLS:
            self.assertEqual(self.cli(tool, "-e", source).stdout, "x=1&x=2\n")
        self.write("package.json", '{"type":"module"}')
        for name in ("script.js", "script.mjs"):
            self.compare('if (false) require("querystring"); console.log(typeof require);', "undefined\n", name)

    def test_null_prototype_repeated_keys_and_reserved_names(self):
        self.compare(r"""
            import q from "querystring";
            const obj = q.parse("a+b=one+two&a%20b=%26%3D%20&a+b=3&x&__proto__=y&constructor=c&toString=t&=a&=");
            console.log(Object.getPrototypeOf(obj) === null, obj instanceof Object, obj.hasOwnProperty === undefined);
            console.log(Object.hasOwn(obj,"__proto__"), obj.__proto__, obj.constructor, obj.toString);
            console.log(JSON.stringify(obj));
            obj["a b"].push("d");
            console.log(q.encode(obj));
            obj.__proto__ = "updated";
            console.log(obj.__proto__, Object.getPrototypeOf(obj) === null);
            const zero = q.decode("%00@0=s&%00@0=t&%00=v");
            console.log(zero["\0@0"].join("/"), zero["\0"], q.encode(zero));
            for (const v of [null, false, 1, {}, [], undefined, ""]) {
                const blank = q.parse(v);
                if (Object.getPrototypeOf(blank) !== null || Object.keys(blank).length) throw "wrong empty result";
            }
        """, 'true false true\ntrue y c t\n'
             '{"a b":["one two","&= ","3"],"x":"","__proto__":"y","constructor":"c","toString":"t","":["a",""]}\n'
             'a%20b=one%20two&a%20b=%26%3D%20&a%20b=3&a%20b=d&x=&__proto__=y&constructor=c&toString=t&=a&=\n'
             'updated true\ns/t v %00%400=s&%00%400=t&%00=v\n')

    def test_custom_delimiters_and_max_keys(self):
        self.compare("""
            import {parse, stringify} from "node:querystring";
            const a = parse("a=>1;;b=>2=>3;;b=>4;;;;x+z=>5",";;","=>");
            console.log(stringify(a, ";;", "=>"));
            console.log(JSON.stringify(parse("k她v妳a她b","妳","她")));
            console.log(JSON.stringify(parse("flag&a=b&=z&&f==g&", "", "")));
            for (const maxKeys of [1, 2, 3, 0, -1, 1.5, NaN, "1"]) {
                console.log(stringify(parse("a=1&&b=2&a=3", null, null, {maxKeys})));
            }
            const input = "x=1&".repeat(1001);
            console.log(parse(input).x.length, parse(input, null, null, {maxKeys:0}).x.length);
        """, 'a=>1;;b=>2%3D%3E3;;b=>4;;x%20z=>5\n{"k":"v","a":"b"}\n'
             '{"flag":"","a":"b","":"z","f":"=g"}\na=1\na=1\na=1&b=2\n'
             + "a=1&a=3&b=2\n" * 5 + "1000 1001\n")

    def test_malformed_escapes_and_byte_decoder(self):
        self.compare("""
            import q from "node:querystring";
            import {Buffer} from "node:buffer";
            for (const s of ["%","%GG","%2","%4Z%41","%FF%20%2B","%E2%82","é%ZZ","é%20%ZZ","%C3%A9","a+b%","a+b","🍵%"]) {
                const bytes = q.unescapeBuffer(s,true);
                if (!Buffer.isBuffer(bytes)) throw "expected Buffer";
                console.log(JSON.stringify([q.parse("a="+s).a, q.unescape(s), q.unescape(s,true), bytes.toString("hex")]));
            }
            console.log(q.parse("%61%62=é%").ab, q.parse("%61=é%").a);
            console.log(q.parse("+x%EE", "x y", "+=")["+x�"] === "");
        """, """["%","%","%","25"]
["%GG","%GG","%GG","254747"]
["%2","%2","%2","2532"]
["%4ZA","%4ZA","%4ZA","25345a41"]
["� +","� +","� +","ff202b"]
["�","�","�","e282"]
["é%ZZ","�%ZZ","�%ZZ","e9255a5a"]
["� %ZZ","� %ZZ","� %ZZ","e920255a5a"]
["é","é","é","c3a9"]
["a b%","a+b%","a b%","61206225"]
["a b","a+b","a+b","612062"]
["🍵%","<u%","<u%","3c7525"]
�% é%
true
""")

    def test_primitive_conversion_and_arrays(self):
        self.compare("""
            import q from "querystring";
            console.log(q.escape("!~*-_.'() /+?&=é"), q.escape(["a","b"]), q.escape(null));
            const odd = new Array(3); odd[2] = "+";
            const obj = {z:[false,true,0,2.25,1e21,1e-7,BigInt(88),null,undefined,Infinity,NaN,[],{},Symbol("x")],
                         10:"ten",2:"two",empty:[],odd,"":"space x","a/b":"🌊"};
            obj[Symbol("x")] = "ignored";
            console.log(q.encode(obj));
            console.log(q.stringify(["a",["x","y"]]), q.stringify("abc")==="", q.stringify() === "");
            try { q.escape(Symbol("bad")); } catch(e) { console.log(e.name); }
        """, "!~*-_.'()%20%2F%2B%3F%26%3D%C3%A9 a%2Cb null\n"
             "2=two&10=ten&z=false&z=true&z=0&z=2.25&z=1e%2B21&z=1e-7&z=88&z=&z=&z=&z=&z=&z=&z=&"
             "odd=&odd=&odd=%2B&=space%20x&a%2Fb=%F0%9F%8C%8A\n0=a&1=x&1=y true true\nTypeError\n")

    def test_callbacks_getters_and_exceptions(self):
        self.compare("""
            import q from "querystring";
            const events = [];
            const obj = {get a(){events.push("a");return [0, null, ""];}, b: [], z: true};
            const opts = { get encodeURIComponent() {
                events.push("encoder"); return s=>{events.push(s);return "[" + s + "]";};
            }};
            console.log(q.stringify(obj, ";","->",opts));
            console.log(JSON.stringify(events));
            const log=[];
            console.log(JSON.stringify(q.parse("a+b=X+y&a+b=z&bad=%E2%82&=empty&flag",null,null,{
                decodeURIComponent(s){log.push(s);if(s[0]==="%") throw new Error("oops");return s.toUpperCase();}
            })));
            console.log(log.join(","));
            try { q.encode({x:"y"},null,null,{encodeURIComponent(){throw "stopped";}}); }
            catch (e) { console.log(e); }
        """, '[a]->[0];[a]->[];[a]->[];[z]->[true]\n["encoder","encoder","a","a","0","","","b","z","true"]\n'
             '{"A%20B":["X%20Y","Z"],"BAD":"�","":"EMPTY","FLAG":""}\na%20b,X%20y,a%20b,z,bad,%E2%82,empty,flag\nstopped\n')

    def test_custom_decoder_result_types(self):
        self.compare("""
            import q from "querystring";
            const shared = ["first"];
            const out = q.parse("key=a&key=b&key=c", null, null, {
                decodeURIComponent(s){return s === "a" ? shared : s;}
            });
            console.log(out.key === shared, shared.join(","));
            try {
                q.parse("key=a&key=b", null, null, {decodeURIComponent(s){return s === "a" ? null : s;}});
            } catch (e) { console.log(e.name); }
            console.log(q.parse("x=%AA%FF", null, null, {decodeURIComponent}).x);
        """, "true first,b,c\nTypeError\n��\n")

    def test_failure_and_repair(self):
        for expected in ("js,ts", "ts", "js,ts"):
            entry = self.write("filter.test.mjs", """
                import test from "node:test";
                import assert from "node:assert/strict";
                import * as q from "node:querystring";
                const tags = q.parse("tag=js&sort=desc&tag=ts");
                test("filter", () => assert.equal(tags.tag.join(","), "EXPECTED"));
                test("control", () => assert.equal(q.stringify(tags), "tag=js&tag=ts&sort=desc"));
            """.replace("EXPECTED", expected))
            failed = int(expected == "ts")
            if NODE:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", entry, status=failed).stdout
                self.assertIn(f"# pass {2 - failed}", tap)
                self.assertIn(f"# fail {failed}", tap)
            data = json.loads(self.cli(TOOLS[0], "--test", "--json", entry, status=failed).stdout)
            self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 1, 2 - failed, failed, 0], data)
            self.assertEqual(len(data["errors"]), failed)
            if failed:
                self.assertIn("filter", data["errors"][0])

    def test_limits_and_rejected_imports_are_final(self):
        for source, error in [
            ('import {missing} from "querystring"; console.log("ran")', "unsupported import"),
            ('import q from "querystring"; try { q.parse("v=1", null, null, '
             '{decodeURIComponent(){return new Intl.Collator();}}); } catch(e) {}', "Collator"),
            ('import q from "querystring"; function f(){return q.stringify({x:"1"},null,null,{encodeURIComponent:f});} '
             'try { f(); } catch (e) { if (e instanceof RangeError) throw e; }', "Maximum call stack size exceeded"),
            ('import q from "node:querystring"; const data = {x:new Array(5000).fill("a")}; '
             'try { q.stringify(data, "-".repeat(5000)); } catch(e) {}', "allocation limit"),
        ]:
            entry = self.write("bad.mjs", source)
            for tool in TOOLS:
                with self.subTest(source=source, tool=tool.name):
                    proc = self.cli(tool, entry, status=1)
                    self.assertEqual(proc.stdout, "")
                    self.assertIn(error, proc.stderr)


if __name__ == "__main__":
    unittest.main()
