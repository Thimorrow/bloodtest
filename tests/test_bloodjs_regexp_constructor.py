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
