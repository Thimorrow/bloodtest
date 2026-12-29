"""Unicode property syntax, error timing and matching in pure BloodJS."""

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")


def run(tool, source):
    return subprocess.run([tool, "-e", source], capture_output=True, text=True, timeout=15)


class PropertyEscapes(unittest.TestCase):
    def compare(self, source):
        node = run("node", source)
        self.assertEqual(node.returncode, 0, node)
        for tool in TOOLS:
            with self.subTest(tool=tool):
                result = run(tool, source)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stdout, node.stdout)
        return node.stdout.strip()

    def test_literal_is_early(self):
        for literal in (r"/\P{ASCII=F}/u", r"/[\p{gc=ASCII}]/u", r"/\p{sc=greek}/u",
                        r"/[\p{Assigned}-a]/u", r"/\P{RGI_Emoji}/v", r"/\p{}/u", r"/\p{Letter/u", r"/\P/u"):
            for tool in ("node", *TOOLS):
                with self.subTest(tool=tool, literal=literal):
                    result = run(tool, 'console.log("ran"); if (false) { ' + literal + '; }')
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("SyntaxError", result.stderr)

    def test_constructor_errors_are_catchable(self):
        names = ["ASCII=F", "Alphabetic=Yes", "White_Space=0", "Alpha=True", "Emoji=N",
                 "gc=ASCII", "General_Category=Alpha", "gc=L=", "gc=", "=L", "GC=L",
                 "script=Greek", "sc=greek", "Script=Grek ", "Script_Extensions=Hrkt",
                 "scx=Latin-1", "Greek", "IsLetter", "Blk=Basic_Latin", "L&", "L ",
                 "ascii", "Uppercase-Letter", "Assigned=Y", "RGI_Emoji", ""]
        cases = [["\\" + p + "{" + n + "}", "u"] for n in names for p in "pP"]
        cases += [[r"\P{Basic_Emoji}", "v"], [r"[\p{ASCII=Y}]", "v"], [r"\p", "u"],
                  [r"[a-\P{Letter}]", "u"], [r"\P{Letter", "u"], [r"\p{sc=Greek}\p{Bad}", "u"]]
        source = "const cases = " + json.dumps(cases) + r""";
            let caught = 0;
            for (const pair of cases) {
                try { new RegExp(pair[0], pair[1]); }
                catch (e) {
                    if (!(e instanceof SyntaxError)) throw e;
                    caught++;
                }
            }
            console.log(caught);
        """
        self.assertEqual(self.compare(source), str(len(cases)))

    def test_valid_but_unsupported(self):
        for pattern, flags in [(r"\P{sc=Grek}", "u"), (r"\p{Script_Extensions=Qaai}", "u"),
                               (r"\p{scx=Tolong_Siki}", "u"), (r"\p{CWKCF}", "u"),
                               (r"\p{RGI_Emoji}", "v")]:
            source = 'try { new RegExp(%s, "%s"); } catch (e) { console.log(e.name); }' % (
                json.dumps(pattern), flags)
            for tool in ("node", *TOOLS):
                with self.subTest(tool=tool, pattern=pattern):
                    result = run(tool, source)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.returncode, 0 if tool == "node" else 1, result)
                    if tool != "node":
                        self.assertIn("Unsupported", result.stderr)
                        self.assertNotIn("SyntaxError", result.stderr)

    def test_limits_and_uncaught_errors_propagate(self):
        for tool in TOOLS:
            with self.subTest(tool=tool):
                error = run(tool, r'new RegExp("\\p{Any=True}", "u")')
                self.assertEqual(error.returncode, 1, error)
                self.assertIn("SyntaxError", error.stderr)
                limit = run(tool, r'try { new RegExp("\\p{Assigned}".repeat(350), "u"); } catch (e) {}')
                self.assertEqual(limit.returncode, 1, limit)
                self.assertIn("Regular expression too long", limit.stderr)

    def test_assigned_and_aliases(self):
        self.compare(r"""
            const chars = ["A", "\u0378", "\ud800", "\ue000", "😀", "\u{10ffff}"];
            const patterns = [/\p{Assigned}/u, /\P{Assigned}/iu, /[^\p{Assigned}]/u,
                /[\P{Assigned}\p{gc=Lu}]/u, /\p{General_Category=Letter}/u,
                /\P{cntrl}/u, /\p{Alpha}/u, new RegExp("\\p{Assigned}", "u")];
            console.log(JSON.stringify(patterns.map(r => [r.source, chars.map(c => r.test(c))])));
            console.log(/^\\p\{Bad\}\p{Assigned}+$/u.test("\\p{Bad}ab"));
        """)


if __name__ == "__main__":
    unittest.main()
