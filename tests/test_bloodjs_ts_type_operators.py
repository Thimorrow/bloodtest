"""Conditional patterns and symbol members must erase before BloodJS evaluation."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class TypeOperators(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "HOME": tmp.name, "PATH": ""}

    def run_tool(self, tool, *args, status=0):
        proc = subprocess.run(
            [ROOT / tool, *args], cwd=self.root, env=self.env, text=True,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def reject(self, code):
        path = self.root / "bad.ts"
        path.write_text('console.log("ran");\n' + code)
        result = self.run_tool("bloodjs", path, status=1)
        self.assertEqual(result.stdout, "")
        self.assertIn("bad.ts:2:", result.stderr)

    def test_conditional_patterns_and_branches(self):
        path = self.root / "patterns.ts"
        path.write_text("""
            type Big = null | 0n | -1n;
            type Unwrap<T> = T extends Promise<infer U> ? Unwrap<U> : T;
            type TextValue<T> = T extends infer S extends string | number ? S : never;
            type Items<T> = T extends readonly (infer I)[] ? I : never;
            type Split<T> = T extends readonly [infer H extends string, ...infer R extends unknown[]]
                ? [H, R] : never;
            type Parsed<T> = T extends `id-${infer N extends number}:${infer S}` ? [N, S] : never;
            type Shape<T> = T extends (fn: (value: infer A) => infer B) => infer R
                ? [A, B, R] : never;
            type Args<T> = T extends (...args: infer A) => infer R
                ? R extends Promise<infer P> ? [A, P] : [A, R] : never;
            type Instance<T> = T extends abstract new (...args: infer A) => infer R ? R : never;
            type Nested<T> = T extends { read<U>(x: U): Promise<infer V extends string> }
                ? V : never;
            type Inner<T> = T extends (infer A extends string ? number : boolean) ? T : never;
            type Callback<T> = T extends (...args: infer A) => (infer R extends string)
                ? [A, R] : never;
            const head: TextValue<"ok"> = "ok";
            const parsed: Parsed<"id-7:x"> = [7, "x"];
            const values: Split<["ok", number]> = [head, [parsed[0]]];
            console.log(values[0], values[1][0], parsed[1]);
        """)
        self.assertEqual(self.run_tool("bloodjs", path).stdout, "ok 7 x\n")
        bundle = self.run_tool("bloodpack", path).stdout
        for name in ("Unwrap", "infer", "Nested", "Parsed"):
            self.assertNotIn(name, bundle)

    def test_infer_failures(self):
        for pattern in (
            "infer X", "Promise<infer X>", "`${infer X}`", "(x: infer A) => void",
            "T extends string ? infer A : never", "T extends string ? T : infer A",
            "T extends infer ? T : never", "T extends infer X extends ? X : never",
            "T extends infer X[] ? X : never", "T extends infer X() ? X : never",
            "T extends [infer A, ...infer] ? A : never",
            "T extends Promise<infer X extends run()> ? X : never",
            "T extends `${infer X extends}` ? X : never",
            "T extends `${infer X + call()}` ? X : never",
            "T extends `${infer X}` ? `${infer Y}` : never",
            "T extends new (this: T) => infer R ? R : never",
            "T extends X extends string ? infer R : never ? R : never",
            "T extends (infer X extends string ? number) ? X : never",
            "T extends infer A extends " + "infer A extends " * 100 + "T ? A : never",
        ):
            with self.subTest(pattern=pattern):
                self.reject("type Bad<T> = " + pattern + ";")
        self.reject("type Bad<T extends infer U> = T;")
        self.reject("type A<T> = T extends infer V ? V : never; type B = infer W;")

    def test_unique_symbol_declarations(self):
        path = self.root / "symbols.ts"
        path.write_text("""
            declare const id: unique symbol;
            type RecordKey = { readonly token: unique symbol };
            interface Identity { readonly key: (unique symbol) }
            declare module "absent" {
                export const tag: unique symbol;
                export class Tokens { static readonly key: unique symbol; }
            }
            let calls = 0;
            function nameOfKey() { calls++; return "key"; }
            const key: unique symbol = Symbol(nameOfKey()), second: unique symbol = Symbol("key");
            class Keys { static readonly field: unique symbol = Symbol("key"); }
            const same: typeof key = key;
            console.log(calls, same === key, typeof second, typeof Keys.field, typeof id);
        """)
        self.assertEqual(self.run_tool("bloodjs", path).stdout, "1 true symbol symbol undefined\n")

    def test_unique_symbol_failures(self):
        for source in (
            "const x: unique = 1;", "const x: unique string = 1;",
            "const x: unique symbol() = 1;", "declare const x: unique symbol | string;",
            "let x: unique symbol;", "var x: unique symbol;", "type X = unique symbol;",
            "type X = { key: unique symbol };", "interface X { key: unique symbol }",
            "interface X { readonly key: Array<unique symbol> }",
            "type X = { readonly [key: string]: unique symbol };",
            "type X = { readonly [K in 'a']: unique symbol };",
            "const x: (unique symbol)[] = [];",
            "class C { readonly key: unique symbol; }",
            "class C { static key: unique symbol; }",
            "function f(k: unique symbol) {}", "type F = () => unique symbol;",
            "const x = 1 as unique symbol;",
        ):
            with self.subTest(source=source):
                self.reject(source)

    def test_computed_methods_and_function_properties(self):
        path = self.root / "members.ts"
        path.write_text("""
            declare const brand: unique symbol;
            interface Collection<T> {
                readonly [brand]: unique symbol;
                [Symbol.iterator](): Iterator<T>;
                ["lookup"]?<K extends keyof T>(k: K): T[K];
                readonly check: (value: unknown) => value is T;
            }
            type Item<T> = T extends { [Symbol.iterator](): Iterator<infer V> } ? V : never;
            type Dict<T> = { readonly [key: string]: { read(): T } };
            type Methods<T> = {
                -readonly [P in keyof T as `get_${string & P}`]-?: () => T[P]
            };
            type Checks<T> = { +readonly [P in keyof T]+?: (v: unknown) => v is T[P] };
            type Result<T> = T extends { [P in keyof T]: { get(x: infer A): infer R } }
                ? [A, R] : never;
            const methods: Methods<{n: number}> = { get_n() { return 5; } };
            const dict: Dict<number> = { box: { read() { return methods.get_n(); } } };
            const v: Item<Collection<string>> = "read";
            console.log(v, dict.box.read(), typeof brand);
        """)
        self.assertEqual(self.run_tool("bloodjs", path).stdout, "read 5 undefined\n")
        self.assertNotIn("Symbol.iterator", self.run_tool("bloodpack", path).stdout)

    def test_invalid_members_do_not_hide_runtime_syntax(self):
        for field in (
            "readonly f(x: T): void", "readonly [Symbol.iterator](): T",
            "[k: string](x: T): T", "[K in keyof T](): T",
            "[k: string]?: number", "[key()]: T", "[Symbol.iterator()](): T",
            "[x + y]: T", "[x = y](): T", "[x](): T { run(); }",
            "[Symbol.iterator](): run()", "[x]: T = run()", "[x]();",
            "-readonly [x]: T", "+readonly [k: string]: T", "[x]-?: T",
            "[K in keyof T]+: T[K]", "[K in keyof T]: T[K]; f(): T",
            "f(): T; [K in keyof T]: T[K]",
        ):
            with self.subTest(field=field):
                self.reject("type Bad<T> = { " + field + " };")

    def test_conditional_type_failure_and_repair(self):
        path = self.root / "guard.test.ts"
        for expected, failed in (("9", 1), ("8", 0)):
            path.write_text("""
                declare const key: unique symbol;
                type Return<T> = T extends { [key](): infer R } ? R : never;
                const value: Return<{ [key](): number }> = 8;
                test("after type", () => expect(value).toBe(EXPECTED));
            """.replace("EXPECTED", expected))
            proc = self.run_tool("bloodjs", "--test", "--json", path, status=failed)
            report = json.loads(proc.stdout)
            self.assertEqual(
                [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                ["bloodjs", 1, 1 - failed, failed, 0], report,
            )
            if failed:
                self.assertIn("after type", report["errors"][0])
                self.assertIn("expected 8 toBe 9", report["errors"][0])
            else:
                self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
