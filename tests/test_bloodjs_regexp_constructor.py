"""RegExp constructor protocols, observable conversion order and limits."""

from pathlib import Path
import subprocess
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


def execute(tool, source):
    return subprocess.run([tool, "-e", source], text=True, capture_output=True, timeout=15)


class RegExpConstructor(unittest.TestCase):
    def compare(self, source):
        node = execute("node", source)
        self.assertEqual(node.returncode, 0, node)
        self.assertTrue(node.stdout)
        actual = execute(BLOODJS, source)
        self.assertEqual(actual.returncode, 0, actual)
        self.assertEqual(actual.stdout, node.stdout)

    def test_compile_updates_aliases_and_preserves_copies(self):
        self.compare(r"""
            const re = /old/y, alias = re;
            re.lastIndex = 5;
            console.log(re.compile("(b)", "ig") === alias, alias.lastIndex, alias.toString());
            console.log(alias.test("aB"), re.lastIndex, re.exec("aBb")[1]);
            console.log("bB".match(alias).join(","), "bB".replace(alias, "<$1>"),
                        "bB".replace(alias, x => x + "!"), "aBb".split(alias).join(","));
            const copy = new RegExp(alias);
            const clone = structuredClone(alias);
            const other = /x/;
            Object.defineProperty(alias, "source", {get() { throw 1; }});
            Object.defineProperty(alias, "flags", {get() { throw 2; }});
            Object.defineProperty(alias, Symbol.match, {get() { throw 3; }});
            other.compile(alias);
            re.compile(re);
            console.log(other.toString(), re.lastIndex, re.test("B"));
            alias.compile();
            console.log(re.test(""), copy.toString(), clone.toString(), other.test("B"));
        """)

    def test_compile_validation_and_last_index_failure(self):
        self.compare(r"""
            const re = /old/g;
            for (const receiver of [undefined, {}, RegExp.prototype]) {
                try { RegExp.prototype.compile.call(receiver, "x"); }
                catch (e) { console.log(e.name); }
            }
            re.lastIndex = 4;
            const log = [];
            const pattern = {toString() { log.push("pattern"); return "("; }};
            const flags = {toString() { log.push("flags"); return "i"; }};
            for (const args of [[pattern, flags], ["x", "gg"], [/x/, flags], [Symbol()]]) {
                try { re.compile(...args); }
                catch (e) { console.log(e.name, re.toString(), re.lastIndex); }
            }
            console.log(log.join(","));
            Object.defineProperty(re, "lastIndex", {writable: false});
            try { re.compile(/fresh/i); }
            catch (e) { console.log(e.name, re.toString(), re.lastIndex, re.test("FRESH")); }
        """)

    def test_regexp_function_and_builtin_conversion(self):
        self.compare(r"""
            function subject() {}
            console.log(/^function/.test(subject), /subject/.exec(subject)[0]);
            subject.toString = () => "custom";
            console.log(/^custom$/.test(subject), new RegExp(Math).source);
            const re = /old/;
            re.compile("fresh");
            console.log(/fresh/.test(re));
        """)

    def test_compile_during_split(self):
        self.compare(r"""
            const re = /a/;
            Object.defineProperty(re, Symbol.match, {get() { re.compile("b"); }});
            console.log(re[Symbol.split]("abba").join(","));
            const limit = {valueOf() { re.compile("a"); return -1; }};
            console.log(re[Symbol.split]("abba", limit).join(","), re.source);
            const copy = new RegExp(re, {toString() { re.compile("c"); return "i"; }});
            console.log(copy.toString(), re.toString());
        """)

    def test_escaped_line_terminators_before_source_serialization(self):
        self.compare(r"""
            for (const c of ["\n", "\r", "\u2028", "\u2029"]) {
                for (const flag of ["u", "v"]) {
                    for (const pattern of ["\\" + c, "[\\" + c + "]"]) {
                        try { new RegExp(pattern, flag); console.log("accepted"); }
                        catch (e) { console.log(e instanceof SyntaxError); }
                    }
                    console.log(new RegExp(c, flag).test(c),
                                new RegExp("\\\\" + c, flag).test("\\" + c));
                }
                console.log(new RegExp("\\" + c).test(c));
            }
        """)

    def test_gets_before_coercion_and_override(self):
        self.compare(r"""
            const log = [];
            const obj = {
                get [Symbol.match]() { log.push("match"); return 1; },
                get constructor() { log.push("ctor"); return Object; },
                get source() { log.push("source"); return {
                    toString() { log.push("pattern text"); return "a/b"; }
                }; },
                get flags() { log.push("flags"); return {
                    toString() { log.push("flags text"); return "ig"; }
                }; }
            };
            const a = RegExp(obj, undefined);
            const b = new RegExp(obj, "m");
            console.log(a.source, a.flags, a.test("A/B"), b.flags, b.test("A/B"));
            console.log(log.join(","));
        """)

    def test_identity_and_internal_slots(self):
        self.compare("""
            const obj = { [Symbol.match]: true, constructor: RegExp, source: "x" };
            console.log(RegExp(obj) === obj, new RegExp(obj) === obj);
            const re = /abc/gi;
            re.lastIndex = 5;
            Object.defineProperty(re, "source", { get() { throw 1; } });
            Object.defineProperty(re, "flags", { get() { throw 2; } });
            console.log(RegExp(re) === re);
            re.constructor = Object;
            console.log(RegExp(re) === re);
            re.constructor = RegExp;
            re[Symbol.match] = false;
            const copy = RegExp(re);
            console.log(copy === re, copy.source, copy.flags, copy.lastIndex, re.lastIndex);
        """)

    def test_abrupt_completion(self):
        self.compare("""
            const obj = { [Symbol.match]: true,
                get flags() { throw "flags"; },
                source: { toString() { throw "source text"; } }
            };
            try { new RegExp(obj); } catch (e) { console.log(e); }
            try { new RegExp(obj, "gg"); } catch (e) { console.log(e); }
            try { RegExp(Symbol()); } catch (e) { console.log(e instanceof TypeError); }
            try { new RegExp("x", { toString() { return "gg"; } }); }
            catch (e) { console.log(e instanceof SyntaxError); }
        """)

    def test_limits_propagate(self):
        for body, message in (
            ('return "x".repeat(4097);', "Regular expression too long"),
            ('while (true) {}', "BloodJS execution limit exceeded"),
        ):
            with self.subTest(message=message):
                result = execute(BLOODJS, """
                    try { new RegExp({ [Symbol.match]: true, get source() {
                """ + body + """
                    } }); } catch (e) {}
                    console.log("continued");
                """)
                self.assertEqual(result.returncode, 1, result)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
