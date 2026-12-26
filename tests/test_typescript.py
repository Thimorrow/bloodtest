"""Type erasure must leave the same runtime graph for BloodRun and BloodPack."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class TypeScript(unittest.TestCase):
    def test_generic_function_types_and_numeric_property_names(self):
        self.check_output("""
            type Api = {
                run: <T>(fn: () => T) => T;
                pick: <T extends object, K extends keyof T>(obj: T, key: K) => T[K];
            };
            const api: Api = {run: f => f(), pick: (obj, key) => obj[key]};
            const values = {10: "ten", 0x10: "hex", 1.5: "fraction", 1e2: "hundred"};
            console.log(api.run(() => api.pick(values, 10)), values[16], values["1.5"], values[100]);
            try { throw "typed"; } catch (e: unknown) { console.log(e); }
        """, "ten hex fraction hundred\ntyped\n")
        for invalid in ("type F = <T>(value: T) T;", "type F = <T>() => run();",
                        "try {} catch (e: run()) {}"):
            self.write("bad.ts", invalid)
            self.cli("bloodjs", "--check", "bad.ts", fails=True)
        self.write("bad.js", "try {} catch (e: unknown) {}")
        self.cli("bloodjs", "--check", "bad.js", fails=True)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bundle = self.root / "out.mjs"

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, tool, *args, fails=False):
        result = subprocess.run(
            [ROOT / tool, *args], cwd=self.root,
            check=False, text=True, capture_output=True, timeout=15,
        )
        if fails:
            self.assertGreater(result.returncode, 0, result)
            self.assertTrue((result.stdout + result.stderr).strip(), result)
        else:
            self.assertEqual(result.returncode, 0, result)
        return result

    def check_output(self, code, expected, entry="entry.ts"):
        self.write(entry, code)
        self.assertEqual(self.cli("bloodrun", entry).stdout, expected)
        self.cli("bloodpack", entry, "-o", self.bundle)
        if NODE:
            self.assertEqual(self.cli(NODE, self.bundle).stdout, expected)
        return self.bundle.read_text(encoding="utf-8")

    def reject(self, source, entry="entry.ts"):
        self.write(entry, 'console.log("ran");\n' + source)
        self.bundle.write_text("old", encoding="utf-8")
        self.assertEqual(self.cli("bloodrun", entry, fails=True).stdout, "")
        self.cli("bloodpack", entry, "-o", self.bundle, fails=True)
        self.assertEqual(self.bundle.read_text(encoding="utf-8"), "old")

    def test_type_imports_never_load(self):
        self.write("trap.ts", 'export const Trap = 1; throw "unexpected";')
        js = self.check_output("""
            import type {Missing, Other as Alias} from "./missing";
            import type {} from "./empty";
            import {type Trap} from "./trap";
            import type * as Schema from "missing-package";
            import type DefaultShape from "missing-package";
            type Row<T> = {id: number; data?: T}
            const values: Array<Row<Schema.Item | Alias>>=[{id: 42}];
            console.log(values[0].id);
        """, "42\n", "entry.mts")
        for text in ("missing", "unexpected", "Trap", "Row", "Schema", "Alias"):
            self.assertNotIn(text, js)

    def test_mixed_imports_keep_live_values_and_contextual_names(self):
        self.write("lib.ts", """
            console.log("loaded");
            export type Count = number | null;
            export let b: Count = 2;
            export const type = 3;
            export function inc() { b++; }
        """)
        self.check_output("""
            import {type Count as C, b as c, type Absent, inc, type as t} from "./lib";
            import {type} from "./lib";
            function add(x: C, y: number | undefined): C { return x + y; }
            console.log(add(c, t));
            inc();
            console.log(c, type);
        """, "loaded\n5\n3 3\n")
        self.reject('import {type Count, absent} from "./lib";')
        self.reject('import {Count} from "./lib";')
        self.reject('import {type Count, b} from "./missing";')

    def test_alias_boundaries_preserve_statements(self):
        self.check_output("""
            const type = 1;
            let value = 0;
            type
            value = type
            type Label =
                | "small"
                | "large"
            console.log(value)
            type Dict = Record<string, (Label | null)[]>
            [console.log("next")]
            const dict: Dict = {key: ["large"]};
            console.log(dict.key[0]);
        """, "1\nnext\nlarge\n")

    def test_type_alias_does_not_hide_failing_assertion(self):
        self.write("case.test.ts", """
            import {type TestContext, test as spec, expect} from "vitest";
            type Context = TestContext | null
            spec("sentinel", () => expect(1).toBe(2));
        """)
        result = self.cli("bloodrun", "--test", "--json", "case.test.ts", fails=True)
        report = json.loads(result.stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1))
        self.assertIn("sentinel", report["errors"][0])
        bundle = self.cli("bloodpack", "case.test.ts").stdout
        self.assertNotIn("TestContext", bundle)
        self.assertIn("sentinel", bundle)

    def test_readonly_generics_predicates_and_assertions(self):
        js = self.check_output("""
            interface Row<T> { readonly id: number; data?: T }
            export interface Active extends Row<number> { active: true }
            type Values = readonly (readonly string[])[];
            type Comparable<T, U> = [T] extends [U] ? true : false;
            type Pair = readonly [key: string, value: number];
            type Dictionary = { readonly [key: string]: Row<unknown> };
            const values: Values = [["m", "n"], ["o"]] as const;
            function keep<T extends Row<number>>(xs: readonly T[], check: (x: T) => boolean): T[] {
                return xs.filter(check);
            }
            const rows = [{id: 1}, {id: 2, data: 4}] satisfies Row<number>[];
            const present = (x: Row<number>): x is Active => x.data !== undefined;
            const selected = keep<Row<number>>(rows, present);
            const m = new Map<string, number>();
            m.set("size", selected[0]!.data as number);
            console.log(values[0].join(""), m.get("size"), 2 < 3, 5 > 3);
            export { Row };
        """, "mn 4 true true\n")
        for token in ("interface", "readonly", "Row", "satisfies", "Comparable"):
            self.assertNotIn(token, js)

    def test_typed_syntax_does_not_consume_runtime_expressions(self):
        self.check_output("""
            let calls = 0;
            const once = (x: number) => { calls++; return x; };
            const row = { n: once(2) } as const
            once(3)
            const less = once(4) < 5;
            const test = true ? (row.n) : 0;
            console.log(test, calls, less, (row.n as number) + 1);
        """, "2 3 true 3\n")
        for code in (
            "const a = 1 as ;", "const b = 1 satisfies ;",
            "type T = readonly ;", "type T = [A, call()];",
            "type F = (x: string) => ;", "type Cond<T> = T extends U ? 1;",
            "interface Missing { a: ; }", "interface A { call(); }",
        ):
            with self.subTest(code=code):
                self.reject(code)

    def test_reject_invalid_or_unsupported_types_before_execution(self):
        for code in (
            'import type {A} from missing;',
            'import type {type A} from "./missing";',
            'import {type A b} from "./missing";',
            'import type {A as} from "./missing";',
            'import {} from "./missing";',
            'type Broken = call();',
            'type Broken = { x: number; console.log("lost"); };',
            'type Broken = A | ;',
            'type Broken = keyof\nconsole.log("unexpected");',
            'type Broken = A console.log("lost");',
            'const value: Box<> = 1;',
            'const value: Box<A = 1;',
            'const value: Box<A, call()> = 1;',
            'const value: ' + 'Box<' * 120 + 'A' + '>' * 120 + ' = 1;',
        ):
            with self.subTest(code=code):
                self.reject(code)

    def test_js_still_requires_javascript(self):
        for code in (
            'import type {A} from "./missing";',
            'import {type A} from "./missing";',
            'type A = string;',
            'const x: A = 1;',
            'interface Row { x: number }',
            'const value = 2 as number;',
            'const value = 2 satisfies number;',
            'const value = ({x: 1})!.x;',
        ):
            with self.subTest(code=code):
                self.reject(code, "entry.js")


if __name__ == "__main__":
    unittest.main()
