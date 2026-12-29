"""Legacy RegExp constructor accessors in the standalone BloodJS machine."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
KEYS = ["input", "$_", "lastMatch", "$&", "lastParen", "$+", "leftContext",
        "$`", "rightContext", "$'"] + [f"${i}" for i in range(1, 10)]


class RegExpStatics(unittest.TestCase):
    def compare(self, body):
        source = "const keys = " + json.dumps(KEYS) + r""";
            const rows = [];
            function snapshot() { rows.push(keys.map(k => RegExp[k])); }
        """ + body + "\nconsole.log(JSON.stringify(rows));"
        outputs = []
        for tool in ("node", BLOODJS):
            run = subprocess.run([tool, "-e", source], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run)
            outputs.append(json.loads(run.stdout))
        self.assertEqual(outputs[1], outputs[0])
        return outputs[1]

    def test_success_failure_and_reset(self):
        rows = self.compare(r"""
            snapshot();
            const r = /(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)(k)/g;
            const m = r.exec("😀abcdefghijk!");
            m[1] = "changed";
            snapshot();
            r.test("no"); snapshot();
            /(x)(y)?/.test("αxβ"); snapshot();
            /plain/.test("一plain!"); snapshot();
            /[a-z]+/i.test("!!Foo?"); snapshot();
            /(?=a)/.exec("za"); snapshot();
        """)
        self.assertEqual(rows[0], [""] * len(KEYS))
        self.assertEqual(rows[1], rows[2])
        self.assertEqual(rows[1][-9:], list("abcdefghi"))
        self.assertEqual(rows[1][4], "k")

    def test_utf16_and_missing_aliases(self):
        self.compare(r"""
            /./.test("😀!");
            rows.push([RegExp.lastMatch.charCodeAt(0), RegExp.rightContext.charCodeAt(0)]);
            /(.)(.)/u.test("😀β!");
            snapshot();
            for (const k of ["$0", "$10", "$*"]) {
                rows.push([RegExp[k] === undefined, Object.hasOwn(RegExp, k), k in RegExp]);
            }
        """)

    def test_input_and_setters(self):
        self.compare(r"""
            /(a)/.test("xay");
            RegExp.input = {toString() { return "new"; }};
            snapshot();
            rows.push([Reflect.set(RegExp, "$_", 42), Reflect.get(RegExp, "input")]);
            RegExp.$_ = 42;
            for (const k of keys.slice(2)) RegExp[k] = {toString() { throw 9; }};
            snapshot();
            try { RegExp.input = Symbol(); } catch (e) { rows.push(e instanceof TypeError); }
            /z/.test("no"); snapshot();
            RegExp.input = {toString() { /(b)/.test("abc"); return "override"; }};
            snapshot();
            /z/.test("zz"); snapshot();
        """)

    def test_descriptors_and_redefinition(self):
        self.compare(r"""
            /(a)/.test("xay");
            const all = Object.getOwnPropertyDescriptors(RegExp);
            for (const k of keys) {
                const d = Object.getOwnPropertyDescriptor(RegExp, k);
                rows.push([k in RegExp, Object.hasOwn(RegExp, k), d.enumerable, d.configurable,
                    "value" in d, "writable" in d, d.get === all[k].get, d.set === all[k].set,
                    d.get.name, d.get.length, d.set.name, d.set.length, d.get.call({}),
                    d.set.call(null, "set"), RegExp[k]]);
            }
            const species = Object.getOwnPropertyDescriptor(RegExp, Symbol.species);
            rows.push([species.get.name, species.get.length, species.get.call(RegExp) === RegExp,
                       species.set === undefined, species.enumerable, species.configurable]);
            const getter = all.$1.get;
            rows.push([delete RegExp.$1, "$1" in RegExp, RegExp.$1, getter.call(RegExp)]);
            Object.defineProperty(RegExp, "$1", {value: 7, configurable: true});
            /(b)/.test("abc");
            rows.push([RegExp.$1, getter.call(RegExp), RegExp.lastParen]);
            Object.defineProperty(RegExp, "$1", all.$1);
            snapshot();
        """)

    def test_string_operations_and_callbacks(self):
        self.compare(r"""
            "1a2b3".match(/([a-z])/g); snapshot();
            "ab-c".search(/(b)/); snapshot();
            "abac".replace(/a/g, "_"); snapshot();
            "1a2b3".replace(/([a-z])/g, "$1!"); snapshot();
            "axbxc".split(/x/); snapshot();
            "a1b2c".split(/(\d)/, 2); snapshot();
            "x1y2".replaceAll(/(\d)/g, m => {
                snapshot(); if (m === "1") /(nested)/.test("nested"); return m;
            });
            snapshot();
            "".split(/(?:)/); snapshot();
        """)

    def test_match_all_has_a_distinct_iterator_prototype(self):
        self.compare("""
            const it = "ab".matchAll(/(.)/g);
            const proto = Object.getPrototypeOf(it);
            const next = Object.getOwnPropertyDescriptor(proto, "next");
            const tag = Object.getOwnPropertyDescriptor(proto, Symbol.toStringTag);
            rows.push([Object.getPrototypeOf(proto) === Iterator.prototype,
                       proto !== Object.getPrototypeOf([].values()), proto.next === it.next,
                       next.value.name, next.value.length, next.writable, next.enumerable,
                       Object.prototype.toString.call(it), tag.value, tag.writable, tag.configurable]);
            for (const [fn, value] of [[it.next, [].values()], [[].values().next, it]]) {
                try { fn.call(value); } catch (e) { rows.push(e.name); }
            }
            rows.push([proto.next.call(it).value[0], RegExp.$1, it.next().value[0], RegExp.$1]);
        """)

    def test_match_all_publishes_on_next(self):
        self.compare(r"""
            /(seed)/.test("seed");
            const it = "😀a-b!".matchAll(/([ab])/gu);
            const other = "X1Y2".matchAll(/(\d)/g);
            snapshot();
            it.next(); snapshot();
            other.next(); snapshot();
            other.next(); snapshot();
            /(other)/.test("other"); snapshot();
            it.next(); snapshot();
            RegExp.input = "done";
            it.next(); snapshot();
        """)

    def test_machine_isolation(self):
        with TemporaryDirectory() as tmp:
            files = [Path(tmp) / f"{i}.test.js" for i in range(2)]
            for path in files:
                path.write_text("""
                    import {test, expect} from "bun:test";
                    test("fresh", () => {
                        expect(RegExp.input).toBe("");
                        expect(RegExp.$1).toBe("");
                        /(a)/.test("abc");
                        expect(RegExp.$1).toBe("a");
                    });
                """)
            run = subprocess.run([BLOODJS, "--test", "--json", *files],
                                 capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run)
            self.assertEqual(json.loads(run.stdout)["passed"], 2)

    def test_access_budget_and_uncaught_error(self):
        for source, error in [
            ('/x/.test("x" + "a".repeat(200000)); for(let i=0;i<20000;i++) RegExp.rightContext.length;',
             "allocation limit"),
            ('RegExp.input = Symbol()', "TypeError"),
        ]:
            run = subprocess.run([BLOODJS, "-e", source], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 1, run)
            self.assertIn(error, run.stderr)


if __name__ == "__main__":
    unittest.main()
