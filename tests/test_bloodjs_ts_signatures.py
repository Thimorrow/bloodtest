"""TypeScript signatures must erase without changing BloodJS calls or assertions."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class TypeScriptSignatures(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "HOME": str(self.root), "PATH": ""}

    def cli(self, tool, *args, status=0):
        result = subprocess.run(
            [ROOT / tool, *args], cwd=self.root, env=self.env, text=True,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, status, result)
        return result

    def test_predicate_results(self):
        (self.root / "entry.ts").write_text("""
            type Check = (v: unknown) => v is string;
            type Present = <T>(value: T | null) => value is T;
            interface Guards {
                readonly import: (x: unknown) => x is string | number;
                interface?: <T>(v: T | null) => v is T;
                arguments(x: unknown): x is string;
                match<T>(x: { value?: T }): x is { value: T };
            }
            const check: Check = (x: unknown): x is string => typeof x === "string";
            const present: Present = <T>(v: T | null): v is T => v !== null;
            const guards: Guards = {
                import: check, interface: present, arguments: check,
                match<T>(x: { value?: T }): x is { value: T } { return x.value !== undefined; }
            };
            function apply(x: unknown, f: (v: unknown) => v is string | number): boolean {
                return f(x);
            }
            console.log(apply("ok", guards.import), guards.interface(null),
                        guards.arguments(42), guards.match({value: 0}));
        """)
        self.assertEqual(self.cli("bloodjs", "entry.ts").stdout, "true false false true\n")

    def test_nested_generic_guard_and_shift(self):
        (self.root / "entry.ts").write_text("""
            type Guards = Array<<T = unknown>(v: T) => v is NonNullable<T>>;
            const guards: Guards = [<T>(x: T): x is NonNullable<T> => x != null];
            const read = (): Array<<T>(v: T) => v is NonNullable<T>> => guards;
            const bits = 2;
            console.log(read()[0](null), read()[0](0), 3 as number << bits,
                        1 as number << bits > (2));
        """)
        self.assertEqual(self.cli("bloodjs", "entry.ts").stdout, "false true 12 true\n")
        self.reject("type Bad = Array<<T>(x: T) => x is >;")

    def test_assertion_signatures(self):
        (self.root / "entry.ts").write_text("""
            type Assert = (ok: unknown) => asserts ok;
            type AssertString = (value: unknown) => asserts value is string;
            interface Assertable { check(): asserts this is { ready: true }; }
            type asserts = boolean;
            type Ordinary = () => asserts;
            function assertString(value: unknown): asserts value is string {
                if (typeof value !== "string") throw "not a string";
            }
            assertString("ok");
            try { assertString(5); } catch (e) { console.log(e); }
        """)
        self.assertEqual(self.cli("bloodjs", "entry.ts").stdout, "not a string\n")

    def test_receiver_erasure(self):
        (self.root / "entry.ts").write_text("""
            type Box = { n: number };
            type Add = (this: Box, x: number, ...rest: number[]) => number;
            type Guard = <T>(this: Box, x: unknown) => x is T;
            interface Reader {
                ready(this: Box): this is Box & { active: true };
                read: (this: Box) => number;
            }
            function add(this: Box, x: number, ...rest: number[]): number;
            function add(this: Box, x: number, ...rest: number[]): number {
                return this.n + x + rest.length;
            }
            const read = function (this: Box) { return this.n; };
            const box = {
                n: 5, add, read,
                plus(this: Box, x = this.n) { return this.n + x; }
            };
            class Counter {
                n = 9;
                apply<T>(this: Counter, fn: (x: number) => T) { return fn(this.n); }
            }
            console.log(box.add(4, 8, 9), box.read(), box.plus(), box.plus(6),
                        new Counter().apply(x => x * 2));
        """)
        self.assertEqual(self.cli("bloodjs", "entry.ts").stdout, "11 5 10 11 18\n")

    def test_erased_names_and_call_signatures(self):
        (self.root / "entry.ts").write_text("""
            type Check = (arguments: unknown) => arguments is string;
            interface Callable {
                (this: void, arguments: unknown): arguments is string;
                <T>(value: T | null): value is T;
                readonly<T>(value: T | null): value is T;
                import<T>(value: T | null): value is T;
                interface(value: unknown): value is string;
                arguments: Check;
            }
            type Imported = import("missing-types").Guard;
            const api = {
                import(value: unknown): value is string { return typeof value === "string"; },
                interface(value: number) { return value + 1; },
                arguments: "kept"
            };
            const is = (x: number) => console.log(api.import("s"), api.interface(x), api.arguments);
            type Read = () => Imported
            is(2);
        """)
        self.assertEqual(self.cli("bloodjs", "entry.ts").stdout, "true 3 kept\n")
        bundle = self.cli("bloodpack", "entry.ts").stdout
        for erased in ("missing-types", "Callable", "Imported"):
            self.assertNotIn(erased, bundle)

    def test_assertion_failure_and_repair(self):
        for expected, failed in (("false", 1), ("true", 0)):
            (self.root / "case.test.ts").write_text("""
                type Guard = (this: void, x: unknown) => x is string;
                function check(this: void, x: unknown): x is string {
                    return typeof x === "string";
                }
                const guard: Guard = check;
                test("after signature", () => expect(guard("ok")).toBe(EXPECTED));
            """.replace("EXPECTED", expected))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, expected=expected):
                    result = self.cli(tool, flag, "--json", "case.test.ts", status=failed)
                    report = json.loads(result.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, 1 - failed, failed, 0], report,
                    )
                    if failed:
                        self.assertIn("after signature", report["errors"][0])
                        self.assertIn("expected true toBe false", report["errors"][0])
                    else:
                        self.assertEqual(report["errors"], [])

    def test_reject_invalid_receivers(self):
        for source in (
            "function f(this) {}",
            "function f(this?: object) {}",
            "function f(this: object = {}) {}",
            "function f(this: object this: object) {}",
            "function f(this: object, this: object) {}",
            "function f(n: number, this: object) {}",
            "function f(...this: object[]) {}",
            "function f(this: run()) {}",
            "const f = (this: object) => 1;",
            "const f = <T>(this: T) => 1;",
            "class C { constructor(this: C) {} }",
            "class C { get x(this: C) { return 1; } }",
            "const obj = { set x(this: object, v: number) {} };",
            "type Bad = (this?: object) => number;",
            "type Bad = <T>(x: T, this: T) => void;",
            "interface Bad { f(...this: number[]): void }",
            "interface Bad { new(this: object): Bad }",
            "abstract class C { abstract f(this): void; }",
            "declare module 'x' { class C { constructor(this: C); } }",
        ):
            with self.subTest(source=source):
                self.reject(source)
        self.reject("function f(this: object) {}", "bad.js")

    def test_reject_invalid_predicates(self):
        for source in (
            "type F = (x: unknown) => x is ;",
            "type F = <T>(x: unknown) => x is run();",
            "type F = (x: unknown) => import is number;",
            "type F = (x: unknown) => x is string is boolean;",
            "type F = (x: unknown) => asserts x is ;",
            "type F = (x: unknown) => asserts x();",
            "interface Bad { check(): asserts return }",
            "interface Bad { check: x is number }",
            "interface Bad { check(x: unknown): x is ; }",
            "interface Bad { (x: unknown): x is run(); }",
            "interface Bad { readonly f(x: unknown): x is number }",
            "interface Bad { [k: string](x: unknown): x is number }",
            "interface Bad { f<T>: number }",
            "type F = (import: unknown) => void;",
            "type F = (interface: unknown) => void;",
            "type F = (return: unknown) => void;",
            "function f(arguments: unknown) {}",
            "const interface = 1;",
            "const import = 2;",
            "function f(x: unknown): x\nis number { return true; }",
            "function f(x: unknown): return is string { return true; }",
        ):
            with self.subTest(source=source):
                self.reject(source)

    def reject(self, source, file="bad.ts"):
        (self.root / file).write_text('console.log("ran");\n' + source)
        result = self.cli("bloodjs", file, status=1)
        self.assertEqual(result.stdout, "")
        self.assertIn(file, result.stderr)


if __name__ == "__main__":
    unittest.main()
