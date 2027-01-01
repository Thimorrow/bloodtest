"""RegExp prototype properties, receiver checks and the shared matcher."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TOOLS = ("bloodjs", "bloodrun")


class RegExpPrototype(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.root, env=self.env,
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, body, expected):
        entry = self.root / "case.mjs"
        entry.write_text("const proto = RegExp.prototype;\n" + body, encoding="utf-8")
        for tool in TOOLS:
            self.assertEqual(self.cli(tool, entry).stdout, expected)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
            bundle = self.root / "bundle.mjs"
            self.cli("bloodpack", entry, "-o", bundle)
            self.assertEqual(self.cli(NODE, bundle).stdout, expected)

    def test_direct_test_and_own_property_calls_observe_changes(self):
        entry = self.root / "case.cjs"
        entry.write_text(r"""
            const root = Object.prototype, own = root.hasOwnProperty, out = [];
            const has = (o, k) => { try { return o.hasOwnProperty(k); } catch (e) { return e.constructor.name; } };
            class Base { constructor() { this.a = 1; } }
            class Named extends Base { hasOwnProperty(k) { return "own " + k; } }
            const s = Symbol("s");
            for (const o of [{ a: 1 }, new Base(), new Named(), Object.create(null), Object.create({ a: 1 }), Object.create(Object.create(null)), { hasOwnProperty: () => "field" }, { [s]: 1, 1: 2 }])
              out.push([has(o, "a"), has(o, s), has(o, 1), has(o, { toString() { return "a"; } })].join());
            root.hasOwnProperty = () => "changed"; out.push(has({ a: 1 }, "a"));
            root.hasOwnProperty = own; out.push(has({ a: 1 }, "a"));
            delete root.hasOwnProperty; out.push(has({ a: 1 }, "a")); root.hasOwnProperty = own;
            const re = /b/, sticky = /b/g, { exec, test } = RegExp.prototype, run = (r, v) => { try { return r.test(v); } catch (e) { return e.constructor.name; } };
            out.push([run(re, "abc"), run(re, "x"), run(re, { toString: () => "b" }), run(re, null), run(re, Symbol()), run(sticky, "ab"), sticky.lastIndex, run(sticky, "ab"), sticky.lastIndex, RegExp.lastMatch]);
            out.push(re.test((RegExp.prototype.exec = () => ({}), "zzz"))); RegExp.prototype.exec = exec;
            RegExp.prototype.test = () => "changed"; out.push(run(re, "b")); RegExp.prototype.test = test;
            re.exec = () => null; out.push(run(re, "b")); delete re.exec; out.push(run(re, "b"));
            out.push(run(class extends RegExp { exec() { return null; } } && new (class extends RegExp { exec() { return null; } })("b"), "b"));
            const t = "a\u00e9\ud83d\ude00z"; out.push([0, 1, 2, 3, 4, 5, -1, 0.5, NaN].map(i => { const c = t[i]; return c === undefined ? "none" : c.charCodeAt(0); }));
            console.log(JSON.stringify(out));
        """, encoding="utf-8")
        for tool in TOOLS + ((NODE,) if NODE else ()):
            self.assertEqual(self.cli(tool, entry).stdout, r'''["true,false,false,true","true,false,false,true","own a,TypeError,own 1,own a","TypeError,TypeError,TypeError,TypeError","false,false,false,false","TypeError,TypeError,TypeError,TypeError","field,field,field,field","false,true,true,false","changed",true,"TypeError",[true,false,true,false,"TypeError",true,2,false,0,"b"],true,"changed",false,true,false,[97,233,55357,56832,122,"none","none","none","none"]]
''')

    def test_prototype_identity_and_descriptors(self):
        self.compare("""
            const r = /x/g;
            const other = new RegExp("y", "i");
            console.log(typeof proto, proto.constructor === RegExp, r.constructor === RegExp,
                        Object.getPrototypeOf(proto) === Object.prototype);
            console.log(Object.getPrototypeOf(r) === proto, Object.getPrototypeOf(other) === proto,
                        r.__proto__ === proto, proto.isPrototypeOf(r), proto instanceof RegExp);
            console.log(r instanceof RegExp, Object.create(proto) instanceof RegExp,
                        r.exec === other.exec, r.test === proto.test, "test" in r, "source" in r);
            const p = Object.getOwnPropertyDescriptor(RegExp, "prototype");
            const e = Object.getOwnPropertyDescriptor(proto, "exec");
            console.log(p.value === proto, p.writable, p.configurable, p.enumerable);
            console.log(e.value === r.exec, e.writable, e.configurable, e.enumerable, e.value.name, e.value.length);
            r.lastIndex = 2;
            const idx = Object.getOwnPropertyDescriptor(r, "lastIndex");
            console.log(Object.keys(proto).length, Object.getOwnPropertyNames(r).join(","),
                        Object.hasOwn(r, "exec"), Object.hasOwn(r, "lastIndex"), idx.value,
                        idx.writable, idx.configurable, idx.enumerable);
        """, "object true true true\ntrue true true true false\ntrue true true true true true\n"
             "true false false false\ntrue true true false exec 1\n0 lastIndex false true 2 true false false\n")

    def test_accessors_and_generic_flags(self):
        self.compare(r"""
            const r = new RegExp("a/b", "ysumig");
            const d = Object.getOwnPropertyDescriptor(proto, "source");
            console.log(d.get.name, d.get.length, d.set, d.enumerable, d.configurable, d.get.call(r));
            console.log(r.global, r.ignoreCase, r.multiline, r.dotAll, r.unicode, r.sticky, r.flags, r.toString());
            console.log(proto.source, proto.global, proto.flags.length, proto.lastIndex, String(proto));
            const order = [];
            const value = {};
            Object.defineProperty(value, "global", {get() { order.push("g"); return true; }});
            Object.defineProperty(value, "ignoreCase", {get() { order.push("i"); return 0; }});
            Object.defineProperty(value, "sticky", {get() { order.push("y"); return "yes"; }});
            const flags = Object.getOwnPropertyDescriptor(proto, "flags").get;
            console.log(flags.call(value), order.join(""), proto.toString.call({source: "raw", flags: "ig"}));
            Object.defineProperty(r, "global", {value:false});
            console.log(r.flags, Object.getOwnPropertyDescriptor(proto, "global").get.call(r));
        """, "get source 0 undefined false true a\\/b\ntrue true true true true true gimsuy /a\\/b/gimsuy\n"
             "(?:) undefined 0 undefined /(?:)/\ngy giy /raw/ig\nimsuy true\n")

    def test_borrowed_methods_share_last_index(self):
        self.compare(r"""
            const r = /(?<word>a+)(b)?/gu;
            const exec = proto.exec;
            const test = proto.test;
            const text = "😀aab-a";
            const hit = exec.call(r, text);
            console.log(hit[0], hit.index, hit.groups.word, hit[2], hit.input === text, r.lastIndex);
            console.log(test.apply(r, [text]), r.lastIndex, r.exec(text), r.lastIndex);
            const bound = test.bind(r, text);
            console.log(bound.name, bound.length, bound(), r.lastIndex, bound(), r.lastIndex);
            const sticky = /aa/y;
            sticky.lastIndex = 2;
            console.log(exec.apply(sticky, {0:"__aa", length:1}).index, sticky.lastIndex,
                        test.call(sticky, "__aa"), sticky.lastIndex);
            console.log(["yes", "no", "yay"].filter(test, /^y/).join(","),
                        ["abc", "C"].filter(test.bind(/C/)).join(","));
        """, "aab 2 aa b true 5\ntrue 7 null 0\nbound test 0 true 5 true 7\n2 4 false 0\nyes,yay C\n")

    def test_custom_exec_and_subject_coercion(self):
        self.compare("""
            const log = [];
            const subject = { toString() { log.push("subject"); return "ok"; } };
            const custom = {};
            Object.defineProperty(custom, "exec", {
                get() {
                    log.push("lookup");
                    return function(s) { log.push(this === custom); return s === "ok" ? {} : null; };
                }
            });
            console.log(proto.test.call(custom, subject), proto.test.call(custom, 7), log.join(","));
            const r = /x/;
            r.exec = () => null;
            console.log(r.test("x"), proto.exec.call(r, "x")[0], /undefined/.test(), /123/.test(123));
            const original = proto.exec;
            proto.exec = function(s) { return original.call(this, s + "!"); };
            console.log(/!/.test("x"), /!/["exec"]("x").index);
        """, "true false subject,lookup,true,lookup,true\nfalse x true true\ntrue 1\n")

    def test_receiver_errors_are_catchable(self):
        self.compare("""
            const source = Object.getOwnPropertyDescriptor(proto, "source").get;
            const bare = proto.test;
            function check(f) {
                try { f(); return false; } catch (e) { return e instanceof TypeError; }
            }
            for (const bad of [undefined, null, 1, "x", [], {}, Object.create(proto)]) {
                console.log(check(() => proto.exec.call(bad, "x")), check(() => proto.test.call(bad, "x")),
                            check(() => source.call(bad)));
            }
            console.log(check(() => bare("x")), check(() => proto.exec("x")), check(() => proto.test("x")),
                        check(() => proto.test.call({exec(){ return true; }}, "x")));
            const r = /x/;
            console.log(check(() => { r.global = true; }), check(() => proto.toString.call(null)),
                        check(() => proto.exec.call(r, Symbol("x"))));
        """, "true true true\n" * 7 + "true true true true\ntrue true true\n")

    def test_symbol_methods(self):
        self.compare("""
            const r = /(a+)/g;
            console.log(proto[Symbol.match].call(r, "abaaa").join(","), r.lastIndex);
            r.lastIndex = 1;
            console.log(proto[Symbol.search].call(r, "baa"), r.lastIndex);
            console.log(proto[Symbol.replace].call(r, "baa", "x$1"), r.lastIndex);
            console.log(proto[Symbol.split].call(r, "baaab", 2).join(","), r.lastIndex);
            console.log(r[Symbol.replace]("baba", s => s + "!"));
            const it = proto[Symbol.matchAll].call(r, "baaba");
            console.log(it.next().value[1], it.next().value.index, it.next().done);
            const one = proto[Symbol.matchAll].call(/a/, "aba");
            console.log(one.next().value.index, one.next().done);
        """, "a,aaa 0\n1 1\nbxaa 0\nb,aaa 0\nba!ba!\naa 4 true\n0 true\n")

    def test_limits_remain_fatal_inside_try(self):
        for expression, reason in (
            ('RegExp.prototype.exec.call(/(a*)*b/, "a".repeat(20000))', "limit"),
            ('RegExp.prototype.test.call(/(a*)*b/, "a".repeat(20000))', "limit"),
            ('RegExp.prototype.test.apply(/a/, {length: 1e15})', "limit"),
            ('RegExp.prototype[Symbol.match].call(/(?:)/g, "a".repeat(300000))', "limit"),
            ('const r = /x/; r.exec = RegExp.prototype.test; r.test("x")', "Maximum call stack size exceeded"),
        ):
            for tool in TOOLS:
                with self.subTest(tool=tool, expression=expression):
                    # Only the recursion error may be caught.
                    handler = "if (e instanceof RangeError) throw e;" if "call stack" in reason else 'console.log("caught");'
                    code = "try { " + expression + "; } catch (e) { " + handler + " }"
                    result = self.cli(tool, "-e", code, status=1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(reason, result.stderr)

    def test_failure_and_repair(self):
        case = self.root / "case.test.mjs"
        for text in ("abc", "123", "abc"):
            case.write_text("""
                import {test} from "node:test";
                import assert from "node:assert/strict";
                const testWord = RegExp.prototype.test.bind(/^[a-z]+$/);
                test("borrowed word check", () => assert.equal(testWord("VALUE"), true));
                test("prototype identity", () => assert.equal(/x/.exec, RegExp.prototype.exec));
            """.replace("VALUE", text), encoding="utf-8")
            failed = int(text == "123")
            for tool in TOOLS:
                data = json.loads(self.cli(tool, "--test", "--json", case, status=failed).stdout)
                self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 2 - failed, failed, 0], data)
                self.assertEqual(len(data["errors"]), failed)
                if failed:
                    self.assertIn("borrowed word check", data["errors"][0])
            if NODE:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", case, status=failed).stdout
                self.assertIn(f"# pass {2 - failed}", tap)
                self.assertIn(f"# fail {failed}", tap)


if __name__ == "__main__":
    unittest.main()
