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

    def test_case_expression_and_keyword_named_tag(self):
        source = """
            const tags = {case: parts => parts[0]};
            function label(x) {
                switch (x) {
                    case `"`: return "quote";
                    case `a${1}`: return tags.case`hit`;
                    default: return "miss";
                }
            }
            console.log(label('"'), label('a1'), label('b'));
        """
        path = self.root / "switch.mjs"
        path.write_text(source)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, path).stdout, "quote hit miss\n")
        if NODE:
            self.assertEqual(self.cli(NODE, path).stdout, "quote hit miss\n")

    def check_case(self, source, error=None, suffix="ts"):
        path = self.root / ("literal.test." + suffix)
        path.write_text('import {test, expect} from "vitest";\n' + source, encoding="utf-8")
        result = self.cli("bloodjs", "--test", "--json", path, fails=error is not None)
        self.assertEqual(result.returncode, int(error is not None), result)
        report = json.loads(result.stdout)
        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, int(error is None), int(error is not None), 0], report)
        if error:
            self.assertIn(error, report["errors"][0], report)
        else:
            self.assertEqual(report["errors"], [])

    def test_mapped_template_types_and_repair(self):
        source = """
            type Flags<T extends object> = {
                [K in keyof T]?: T[K] extends object ? Flags<T[K]> : Record<`$${K}`, T[K]> & { x: T[K] }
            };
            const flags: Flags<{enabled: boolean}> = {enabled: {$enabled: true, x: true}};
            test("still running", () => expect(flags.enabled.$enabled).toBe(EXPECTED));
        """
        for value in ("true", "false", "true"):
            self.check_case(source.replace("EXPECTED", value), "still running" if value == "false" else None)

    def test_nested_template_types_and_runtime_order(self):
        source = r"""
            type Key<T extends string> = `pre:${T}`;
            type Events<T> = { [P in keyof T as `on${Capitalize<string & P>}`]?: T[P] };
            type Dict = { [K in `slot-${"a" | "b"}`]: number };
            type Seg<T> = T extends `id-${infer N extends number}:${infer Name}` ? [N, Name] : never;
            type Pair<T extends string> = `x${`${T}:${"a" | "b"}`}.${T extends "x" ? "1" : "2"}`;
            type Escape = `\`\${literal}` | `${"a" | "b"}${number}` | `plain`;
            function label<T extends string>(key: T): `pre:${T}` { return `pre:${key}`; }
            const fn = <T extends string>(key: T): `pre:${T}` => `pre:${key}`;
            const copy = <T>(v: T): T => v;
            const item = copy<Record<`a${number}`, Key<"a">>>({a2: label("a")});
            const checked = fn("a") as `pre:${string}`;
            const checked2 = label("a") satisfies `pre:${string}`;
            let i = 0;
            const value: `n${number}:${number}` = `n${++i}:${++i}`;
            console.log(item.a2, checked, checked2, value, i);
        """
        entry = self.root / "literal.ts"
        entry.write_text(source, encoding="utf-8")
        expected = "pre:a pre:a pre:a n1:2 2\n"
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, entry).stdout, expected)
        bundle = self.root / "bundle.mjs"
        self.cli("bloodpack", entry, "-o", bundle)
        self.assertNotIn("Capitalize", bundle.read_text(encoding="utf-8"))
        if NODE:
            self.assertEqual(self.cli(NODE, bundle).stdout, expected)
            tsc = shutil.which("tsc")
            if tsc:
                subprocess.run([tsc, "--target", "es2022", "--skipLibCheck", entry],
                               cwd=self.root, check=True, timeout=30)
                self.assertEqual(self.cli(NODE, entry.with_suffix(".js")).stdout, expected)

    def test_template_types_in_generic_tags(self):
        self.check_case(r"""
            function read<T>(parts: TemplateStringsArray, value: T): string {
                return parts.raw[0] + value + parts[1];
            }
            test("tag", () => {
                const tag = read<`x${number}`>`\n${"x1"}>`;
                expect(tag).toBe("\\nx1>");
            });
        """)

    def test_invalid_template_types_fail_before_execution(self):
        for bad in (
            '("prefix" + fn())', '("prefix" + (T) + "suffix")',
            '`p${fn()}`', '`p${T + U}`', '`p${(T + U)}`', '`p${T, U}`',
            '`p${(value = 2)}`', '`p${T |}`', '`p${}`', '`p${T`',
            '`p${`q${fn()}`}`', 'T extends `p${fn()}` ? T : never',
            'T extends `${infer}` ? T : never', '`${infer N}`',
            '{ [K in keyof T as `${fn()}`]: T[K] }',
            '`${' * 100 + 'T' + '}`' * 100,
        ):
            with self.subTest(bad=bad):
                self.check_case('throw "executed";\ntype Bad<T> = Record<' + bad + ', number>;\n'
                                'test("unreachable", () => expect(1).toBe(1));', "literal.test.ts:3:")

    def test_contextual_object_keys_and_accessors(self):
        source = """
            const obj = {get: 1, set: 2, async: 3};
            const get = 4, set = 5, async = 6;
            const short = {get, set, async};
            const access = {
                get value() { return obj.get; },
                set value(x) { obj.get = x; },
                async read() { return obj.async; }
            };
            test("contextual keys", async () => {
                expect([obj.get, obj.set, obj.async]).toEqual([1, 2, 3]);
                expect([short.get, short.set, short.async]).toEqual([4, 5, 6]);
                access.value = 7;
                expect(access.value).toBe(7);
                expect(await access.read()).toBe(3);
            });
        """
        for suffix in ("js", "ts"):
            self.check_case(source, suffix=suffix)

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
        self.assertEqual(self.cli("bloodjs", "-p", "`${{x: 1}}`").stdout, "[object Object]\n")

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
            ("`a\\\r\nb\n${1 +\n@}`", "<eval>:4: SyntaxError: Expected decorator expression"),
            ("(tag)\n`x`", "line 1: Undefined name 'tag'"),
            ("1;\n`open\nline", "<eval>:2: Unterminated template"),
            ("`a\n${1\n", "<eval>:2: Unterminated template substitution"),
        ):
            with self.subTest(source=source):
                result = self.cli("bloodjs", "-e", source, fails=True)
                self.assertIn(diagnostic, result.stderr)

    def test_bundle_retains_raw_fragments_and_tag_receiver(self):
        path = self.root / "substitutions.js"
        path.write_text(r"""
            const tags = { prefix: "ok", read(parts, a, b) {
                return [this.prefix, parts.raw[0], a, parts[1] === undefined, b, parts[2]].join("|");
            }};
            const key = "read";
            console.log(tags[key]`a\n${1 + 1}\xZZ${3}z`);
        """, encoding="utf-8")
        bundle = self.root / "bundle.mjs"
        self.cli("bloodpack", path, "-o", bundle)
        expected = "ok|a\\n|2|true|3|z\n"
        self.assertEqual(self.cli("bloodjs", path).stdout, expected)
        if NODE:
            self.assertEqual(self.cli(NODE, path).stdout, expected)
            self.assertEqual(self.cli(NODE, bundle).stdout, expected)

    def test_tag_expressions_parse_before_runtime_checks(self):
        path = self.root / "tags.js"
        bundle = self.root / "bundle.mjs"
        prefix = """
            function tag(parts) { return parts[0]; }
            function fn() { return tag; }
            const obj = {tag, if: fn}, key = "tag", x = 1;
        """
        for expr in ("obj[key]`x`", "fn()`x`", "(tag)`x`", "obj.if(x)`x`", "(tag)\n`x`"):
            with self.subTest(expr=expr):
                path.write_text(prefix + "console.log(" + expr + ");", encoding="utf-8")
                self.cli("bloodjs", "--check", path)
                for tool in ("bloodrun", "bloodjs"):
                    self.assertEqual(self.cli(tool, path).stdout, "x\n")
                self.cli("bloodpack", path, "-o", bundle)
                if NODE:
                    self.assertEqual(self.cli(NODE, path).stdout, "x\n")
                    self.assertEqual(self.cli(NODE, bundle).stdout, "x\n")
        for expr in ("let x = {}`x`", "`a``b`"):
            with self.subTest(expr=expr):
                path.write_text(expr, encoding="utf-8")
                self.cli("bloodjs", "--check", path)
                self.cli("bloodpack", path, "-o", bundle)
                for tool in ("bloodjs", "bloodrun"):
                    self.assertIn("TypeError", self.cli(tool, path, fails=True).stderr)
                if NODE:
                    self.assertIn("TypeError", self.cli(NODE, path, fails=True).stderr)
                    self.assertIn("TypeError", self.cli(NODE, bundle, fails=True).stderr)

    def test_invalid_templates_fail_before_execution_or_output(self):
        path = self.root / "entry.js"
        for expr in (
            "`open", "`${1}", "`${}`", "`${/* } */}`", "`${1 +}`", "`${1) + (2}`",
            "`${1; 2}`", "`${x?.}`", "`${/* unterminated", "`${`open",
            r"`\xZZ`", r"`\u{}`", r"`\8`", r"`\01`", r"`\uD80Z`",
            "tag?.`x`", "obj?.return /* comment */ `x`", "obj?.[key]`x`", "fn?.()`x`",
            "obj?.if(x)`x`", "`${tag`${}`}`", "String.raw`${1 +}`",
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
