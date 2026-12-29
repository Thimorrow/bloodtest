"""RegExp assertions and legacy accessors from the pinned Test262 revision."""

from pathlib import Path
import subprocess
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class RegExpBoundaries(unittest.TestCase):
    def check_js(self, source, expected):
        result = subprocess.run([BLOODJS, "--experimental", "-e", source], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), expected)

    def test_buffer_assertions(self):
        self.check_js(r"""
            for (const flags of ["um", "vm"]) {
                const end = new RegExp("\\Z", flags);
                console.log(["", "\n", "\r", "\u2028", "\u2029", "\r\n", "\n\n"]
                    .map(t => end.exec("😀" + t).index).join(","));
            }
            console.log(/\Ax/um.test("\nx"), /x\z/vm.test("x\n"), /\Az\Z/.test("AzZ"));
            console.log(/(?<=\Ax)\Z/u.exec("x\r\n").index, /x(?=\z)/v.test("x"),
                        /x\r\Z\n/u.test("x\r\n"));
        """, "2,2,2,2,2,2,3\n2,2,2,2,2,2,3\nfalse false true\n1 true true")

    def test_legacy_descriptors_and_receivers(self):
        self.check_js(r"""
            const keys = ["input", "$_", "lastMatch", "$&", "lastParen", "$+", "leftContext",
                          "$`", "rightContext", "$'", "$1", "$2", "$3", "$4", "$5", "$6", "$7", "$8", "$9"];
            class Derived extends RegExp {}
            const child = Object.create(RegExp);
            let rejected = 0;
            for (const key of keys) {
                const d = Object.getOwnPropertyDescriptor(RegExp, key);
                const writable = key === "input" || key === "$_";
                if (!(key in Derived) || !d.configurable || d.enumerable ||
                    typeof d.get !== "function" || (writable ? typeof d.set !== "function" : d.set !== undefined))
                    throw new Error(key);
                for (const fn of writable ? [d.get, d.set] : [d.get]) {
                    for (const receiver of [null, {}, Derived, child, /./, RegExp.prototype]) {
                        try { fn.call(receiver); } catch (e) {
                            if (!(e instanceof TypeError)) throw e;
                            rejected++;
                        }
                    }
                }
            }
            console.log(rejected);
            for (const obj of [child, Derived]) {
                try { Reflect.set(obj, "input", 1); } catch (e) { console.log(e.name); }
                Object.defineProperty(obj, "input", {value: 2, writable: true});
                obj.input = 3;
                console.log(obj.input);
            }
        """, "126\nTypeError\n3\nTypeError\n3")

    def test_static_accessors(self):
        self.check_js(r"""
            class Derived extends RegExp {}
            const input = Object.getOwnPropertyDescriptor(RegExp, "$_");
            const match = Object.getOwnPropertyDescriptor(RegExp, "$1");
            /(x)/.test("xyz");
            console.log(match.get.call(RegExp), typeof match.set, Reflect.set(RegExp, "$1", 1));
            let converted = false;
            const value = { toString() { converted = true; return "oops"; } };
            for (const run of [() => match.get(), () => Derived.$1, () => { Derived.input = value; },
                               () => input.set.call({}, value), () => Reflect.get(RegExp, "$1", {})]) {
                try { run(); } catch (e) { console.log(e.name); }
            }
            console.log(converted, RegExp.input);
            input.set.call(RegExp, 123);
            console.log(RegExp.input, RegExp.$1);
        """, "x undefined false\n" + "TypeError\n" * 5 + "false xyz\n123 x")

    def test_subclass_groups(self):
        self.check_js(r"""
            class Custom extends RegExp {
                exec() {
                    const result = ["ab"];
                    result.index = 0;
                    result.groups = Object.create({name: "inherited"});
                    result.groups.other = "own";
                    return result;
                }
            }
            console.log("abc".replace(new Custom(), "$<name>:$<other>"));
            class Native extends RegExp {}
            const re = new Native("x", "g");
            re.lastIndex = 1;
            console.log(re.exec("xx").index, "xx".replace(re, "y"), re.lastIndex);
            console.log(Reflect.set(re, "lastIndex", 1), re.exec("xx").index, re.lastIndex);
            Function.prototype.marker = 17;
            console.log(RegExp.marker);
        """, "inherited:ownc\n1 yy 0\ntrue 1 2\n17")

    def test_literal_source_spans(self):
        self.check_js(r"""
            function construct() { return new /* keep */ /x/(); }
            function anchored() { return /\Az\Z/um; }
            console.log(construct.toString());
            console.log(anchored.toString());
        """, "function construct() { return new /* keep */ /x/(); }\n"
             r"function anchored() { return /\Az\Z/um; }")

    def test_uncaught_errors(self):
        for source, error in [(r"/\A+/u", "SyntaxError"), (r"/\Z{2}/v", "SyntaxError"),
                              (r"/x/\u0067", "SyntaxError"), ("new /x/()", "TypeError"),
                              ('"use strict"; RegExp.$1 = 1', "TypeError"),
                              ("class R extends RegExp {} R.input", "TypeError")]:
            with self.subTest(source=source):
                result = subprocess.run([BLOODJS, "--experimental", "-e", source], capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 1, result)
                self.assertIn(error, result.stderr)


if __name__ == "__main__":
    unittest.main()
