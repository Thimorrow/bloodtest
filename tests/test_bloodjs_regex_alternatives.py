"""Pure BloodJS checks for disjoint capture names and legacy control escapes."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")


def run(tool, source):
    return subprocess.run([tool, "-e", source], capture_output=True, text=True, timeout=15)


class RegExpAlternatives(unittest.TestCase):
    def compare(self, source):
        reference = run("node", source)
        self.assertEqual(reference.returncode, 0, reference)
        self.assertTrue(reference.stdout)
        for tool in TOOLS:
            with self.subTest(tool=tool):
                actual = run(tool, source)
                self.assertEqual(actual.returncode, 0, actual)
                self.assertEqual(actual.stdout, reference.stdout)

    def test_capture_order_and_reset(self):
        self.compare(r"""
            const r = /^(?:(?<z>α)|(?:(?<a>β)(?<z>γ)|(?<\u007a>δ))|!)\k<z>$/du;
            const matches = ["αα","βγγ","δδ","!","δγ"].map(s => {
                const m = r.exec(s);
                return m && [m, Object.keys(m.groups), m.groups, m.indices, m.indices.groups];
            });
            const repeat = /^(?:(?:(?<x>a)|(?<x>b)|c)\k<x>){2}$/;
            console.log(JSON.stringify([matches, ["aabb","bbaa","aac","aaca"].map(s =>
                repeat.exec(s)?.groups), /(?<=\k<x>(?:(?<x>a)|(?<x>b)))!/.test("bb!")]));
        """)

    def test_numeric_references_and_replacements(self):
        self.compare(r"""
            const r = /(?<x>a)|(?<x>b)/g;
            console.log(JSON.stringify([
                "ba".replace(r, "$<x>-$1-$2"),
                "ba".replace(r, (m, a, b, i, s, groups) => groups.x.toUpperCase()),
                ["a","aa","b","bb"].map(s => /^(?:(?<x>a)|(?<x>b))\2$/.test(s)),
                /^(?:\k<x>(?<x>a)|(?<x>b))$/.test("a")
            ]));
        """)

    def test_same_path_duplicates_are_syntax_errors(self):
        for pattern in [r"(?<x>a)(?<x>b)", r"(?<x>a|(?<x>b))", r"(?:(?<x>a)|b)(?<x>c)",
                        r"(?<x>a)(?:b|(?<x>c))", r"(?=(?<x>a))(?<x>a)"]:
            for tool in TOOLS:
                with self.subTest(pattern=pattern, tool=tool):
                    result = run(tool, 'console.log("started"); /' + pattern + '/;')
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("SyntaxError", result.stderr)

    def test_legacy_control_escapes(self):
        self.compare(r"""
            const text = "\x00\x01\x10\x19\x1f\\c0_Я";
            const patterns = [/[\c0-\c9]/g, /[\c_]/g, /[\c]/g, /\c0/g, /\cЯ/g, /\cA/gu];
            console.log(JSON.stringify([patterns.map(r => text.match(r)),
                /^\c+$/.test("\\ccc"), /[\c-f]/.test("e")]));
        """)
        for tool in TOOLS:
            for flags in ("u", "v"):
                result = run(tool, r'new RegExp("[\\c0]", "' + flags + '")')
                self.assertEqual(result.returncode, 1, result)
                self.assertIn("SyntaxError", result.stderr)


if __name__ == "__main__":
    unittest.main()
