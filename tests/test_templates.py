"""Template literals across the standalone BloodJS tools."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Templates(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, name, *args, fails=False):
        result = subprocess.run(
            [ROOT / name, *args], cwd=self.root, env={**os.environ, "PATH": ""},
            capture_output=True, text=True, timeout=15, check=False,
        )
        if fails:
            self.assertGreater(result.returncode, 0, result)
        else:
            self.assertEqual(result.returncode, 0, result)
        return result

    def test_grouped_function_tags_keep_raw_and_cooked_values(self):
        source = r"""
            (function(parts) {
                console.log(parts[0] === "\uFEFFtest", parts.raw[0] === "\\uFEFFtest");
            })`\uFEFFtest`;
            console.log(((parts, n) => parts[0] + n + parts[1])`before${42}after`);
        """
        for binary in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(binary, "-e", source).stdout, "true true\nbefore42after\n")

    def test_grouping_primitive_conversion_and_evaluation_order(self):
        source = """
            let i = 0;
            if ((true)) `${i += 1}`;
            if (false) {} `${i += 2}`;
            console.log(i);
            i = 0;
            const next = () => { i += 1; return i; };
            console.log(`` === "", typeof `${1}`, `${1}${2}`);
            console.log(`${next()}${next()}${i += 4}:${i}`);
            console.log(`${1 + 2 * 3}/${i > 3 ? "yes" : "no"}/${false || true}`);
            console.log(`${null}:${undefined}:${false}`);
            console.log(2 * `${1}${2}`, `a${1}`.length, `${i}x`[1]);
        """
        expected = "3\ntrue string 12\n126:6\n7/yes/true\nnull:undefined:false\n24 2 x\n"
        self.assertEqual(self.cli("bloodjs", "-e", source).stdout, expected)
        if NODE:
            self.assertEqual(self.cli(NODE, "-e", source).stdout, expected)
        failed = self.cli("bloodjs", "-p", "`${{x: 1}}`", fails=True)
        self.assertIn("Unsupported object conversion", failed.stderr)

    def test_cooked_escapes_and_line_terminators(self):
        source = r"`\` \${name} \\${2} $ // /* \x41\u0042\u{1F604}\uD83D\uDE04\t\n`"
        expected = "` ${name} \\2 $ // /* AB😄😄\t\n\n"
        self.assertEqual(self.cli("bloodjs", "-p", source).stdout, expected)
        source = "`a\r\nb\rc\nd\\\r\ne\\\nf\u2028g\u2029h`"
        # Compare in the interpreter so text-mode subprocess I/O cannot normalize CR.
        literal = json.dumps("a\nb\nc\ndef\u2028g\u2029h")
        self.assertEqual(self.cli("bloodjs", "-p", f"{source} === {literal}").stdout, "true\n")

    def test_nested_templates_in_modules_and_bundle(self):
        (self.root / "label.ts").write_text("""
            export function label(n: number): string {
                return `outer ${[n].map(x => {
                    /* } ${ ` */ const obj = {key: {value: "}" + x}};
                    return `inner ${obj.key.value}${ // } `
                        /[}]/.test("}") ? `=${x / 2}` : "no"
                    }`;
                })[0]}
done`;
            }
            `${label(2)}`;
        """, encoding="utf-8")
        (self.root / "entry.ts").write_text(
            'import {label as name} from "./label"; console.log(`[${name(8)}]`);',
            encoding="utf-8",
        )
        expected = "[outer inner }8=4\ndone]\n"
        self.cli("bloodjs", "--check", "entry.ts")
        self.assertEqual(self.cli("bloodrun", "entry.ts").stdout, expected)
        self.cli("bloodpack", "entry.ts", "-o", "bundle.mjs")
        self.assertTrue((self.root / "bundle.mjs").read_text(encoding="utf-8").strip())
        if NODE:
            self.assertEqual(self.cli(NODE, "bundle.mjs").stdout, expected)

    def test_original_lines_and_statement_boundaries(self):
        for source, diagnostic in (
            ("`start\r\n${\nmissing}\nend`", "line 3: Undefined name"),
            ("`a\n${1}\rb\u2028c\u2029d`;\nthrow 'after'", "line 6: after"),
            ("`line 1\nline 2` console.log(1)", "<eval>:2: Expected end"),
            ("`a\\\r\nb\n${1 +\n@}`", "<eval>:4: Unsupported character"),
            ("(tag)\n`x`", "<eval>:2: Tagged templates"),
            ("1;\n`open\nline", "<eval>:2: Unterminated template"),
            ("`a\n${1\n", "<eval>:2: Unterminated template substitution"),
        ):
            with self.subTest(source=source):
                result = self.cli("bloodjs", "-e", source, fails=True)
                self.assertIn(diagnostic, result.stderr)

    def test_invalid_templates_fail_before_execution_or_output(self):
        path = self.root / "entry.js"
        for expr in (
            "`open", "`${1}", "`${}`", "`${/* } */}`", "`${1 +}`", "`${1) + (2}`",
            "`${1; 2}`", "`${x?.}`", "`${/* unterminated", "`${`open",
            r"`\xZZ`", r"`\u{}`", r"`\8`", r"`\01`", r"`\uD800`",
            "tag?.`x`", "obj?.return /* comment */ `x`", "obj[key]`x`", "fn()`x`",
            "(tag)`x`", "obj.if(x)`x`", "let x = {}`x`", "`a``b`", "`${tag`${}`}`", "String.raw`${1 +}`",
            "`${" * 120 + "1" + "}`" * 120,
        ):
            with self.subTest(expr=expr):
                path.write_text('throw "ran";\n' + expr, encoding="utf-8")
                for command in (("bloodjs", "--check"), ("bloodrun",), ("bloodpack",)):
                    result = self.cli(*command, path, fails=True)
                    self.assertIn("entry.js:2:", result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_interpolated_test_name_and_failure(self):
        (self.root / "example.test.ts").write_text("""
            const n = 3;
            test(`example ${n}`, () => expect(`value ${n}`).toBe("value 4"));
        """, encoding="utf-8")
        result = self.cli("bloodjs", "--test", "--json", "example.test.ts", fails=True)
        report = json.loads(result.stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1))
        self.assertIn("example 3", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
