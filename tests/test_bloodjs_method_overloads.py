"""Erased TypeScript class signatures must lead to one concrete method."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("bloodjs", "bloodrun")
NODE = shutil.which("node")


class MethodOverloads(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        self.node_ts = NODE and int(self.cli(NODE, "-p", "process.versions.node.split('.')[0]").stdout) >= 24

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.root, env=self.env,
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected, *, properties=False):
        entry = self.root / "entry.mts"
        entry.write_text(source, encoding="utf-8")
        self.cli("bloodjs", "--check", entry)
        for tool in TOOLS:
            self.assertEqual(self.cli(tool, entry).stdout, expected)
        if self.node_ts:
            args = ["--experimental-transform-types"] if properties else []
            self.assertEqual(self.cli(NODE, *args, entry).stdout, expected)

    def reject(self, source, suffix="mts"):
        entry = self.root / f"bad.{suffix}"
        entry.write_text('console.log("must not run");\n' + source, encoding="utf-8")
        for tool in TOOLS:
            proc = self.cli(tool, entry, status=1)
            self.assertEqual(proc.stdout, "")
            self.assertIn(entry.name + ":", proc.stderr)
            self.assertNotIn("blood trap", proc.stderr)

    def test_predicates_and_optional_parameters(self):
        self.compare("""
            class Guard {
                calls = 0;
                public is(x: unknown): x is string;
                public is(x: unknown, strict?: boolean): x is string;
                public is(value: unknown, strict = false): value is string {
                    this.calls++;
                    return typeof value === "string" && (!strict || value.length > 0);
                }
            }
            const guard = new Guard();
            console.log(guard.is("x"), guard.is(2), guard.is("", true), guard.calls, guard.is.length);
            console.log(Object.getOwnPropertyNames(Guard.prototype).join(","), Object.keys(guard).join(","));
        """, "true false false 3 1\nconstructor,is calls\n")

    def test_protected_static_and_generic_class_expression(self):
        self.compare("""
            class Base { prefix() { return "base:"; } }
            const Label = class extends Base {
                protected format(value: number, suffix?: string): string;
                protected format(value: string, suffix?: string): string;
                protected format(input: number | string, suffix = "!") {
                    return super.prefix() + String(input) + suffix;
                }
                public static get<T>(value: T): T;
                static get<T>(value: T, fallback?: T): T;
                public static get<T>(value: T, fallback?: T) { return value ?? fallback; }
                public render() { return this.format(4) + "/" + this.format("x", "?"); }
            };
            const item = new Label();
            console.log(item.render(), Label.get(8), Label.get(null, 3), "get" in item, "format" in Label);
        """, "base:4!/base:x? 8 3 false false\n")

    def test_bindings_this_rest_and_implementation_defaults(self):
        self.compare("""
            const log: string[] = [];
            function seed() { log.push("seed"); return 7; }
            class Reader {
                read(this: Reader, {a,b}: {a:number,b:number}): number;
                read(this: Reader, {a,b}: {a:number,b?:number}, offset?: number): number;
                read({a, b = seed()}: {a:number,b?:number}, offset = 0) {
                    log.push("read");
                    return a + b + offset;
                }
                sum(...parts: number[]): number;
                sum(first = 0, ...other: number[]) { return first + other.length; }
                echo?(value: number): number
                echo?(value: number) { return value; }
            }
            const item = new Reader();
            console.log(log.length, item.read({a:1,b:2}), item.read({a:2}, 3), log.join(","));
            console.log(item.sum(), item.sum(3,4,5), item.echo!(6), item.read.length);
        """, "0 3 12 read,seed,read\n0 5 6 1\n")

    def test_constructor_overloads_do_not_instantiate_fields(self):
        self.compare("""
            const seen: string[] = [];
            function make() { seen.push("default"); return 5; }
            class Base { constructor() { seen.push("base"); } }
            class Box extends Base {
                constructor();
                constructor(seed:number);
                constructor(public seed:number = make()) { super(); seen.push("body"); }
                get value() { return this.seed; }
                set value(n:number) { this.seed = n; }
            }
            const a = new Box();
            const b = new Box(9);
            b.value = 10;
            console.log(a.value, b.value, seen.join(","));
        """, "5 10 default,base,body,base,body\n", properties=True)

    def test_private_and_contextual_member_names(self):
        self.compare("""
            class Codec {
                #id(x:string):string;
                #id(x:number):number;
                #id(value: string | number) { return value; }
                private set<T>(x:T): T;
                private set(x:any) { return x; }
                "decode"(value:string): string;
                decode(value:string) { return this.set(this.#id(value)); }
                load(): Promise<number>;
                async load() { return 1; }
            }
            const codec = new Codec();
            console.log(codec.decode("ready"), "#id" in codec, typeof codec.load);
        """, "ready false function\n")

    def test_requires_immediate_matching_implementation(self):
        for body in (
            "f(x: number): number;", "f(): number; f(): number;",
            "f(): number; g() { return 1; }", "f(): number; f = () => 1;",
            "f(): number; n = side(); f() { return 1; }",
            "f(): number; static { side(); } f() { return 1; }",
            "f(): number; ; f() { return 1; }",
            "f(): number; declare f: number; f() { return 1; }",
            "f(): number; get f() { return 1; }",
            "f(): number; static f() { return 1; }", "static f(): number; f() { return 1; }",
            "public f(): number; protected f() { return 1; }",
            "protected f(): number; f() { return 1; }",
            "private f(): number; public f() { return 1; }",
            "protected f(): number; private f(): number; protected f() { return 1; }",
            "public protected f(): number; public f() { return 1; }",
            "f?(): number; f() { return 1; }",
            "#f(): number; f() { return 1; }",
            "f(): number; f() { return 1; } f() { return 2; }",
            "f() { return 1; } f(): number; f() { return 2; }",
            "f(): number; f(x: number): number; f(x: number) { return x; }",
            "f(x?: number,y: number): number; f(x: number, y: number) { return x; }",
            "f(x: unknown): x is; f(x: unknown) { return true; }",
        ):
            with self.subTest(body=body):
                self.reject("class C { " + body + " }")
        self.reject("abstract class C { f(): number; abstract f(): number; }")
        self.reject("class C { f(); f() {} }", "mjs")
        self.reject("class C { f(): void; static")
        self.reject("class C { static")

    def test_signatures_never_erase_executable_initializers(self):
        for body in (
            "f(x = run()): void; f(x?: number) {}",
            "f({x = run()}: T): void; f(x: T) {}",
            "f({a: {b} = run()}: T): void; f(x: T) {}",
            "f({[run()]: value}: T): void; f(x: T) {}",
            "f(...[x = run()]: T[]): void; f(...xs: T[]) {}",
            "[run()](x: number): void; [run()](x: number) {}",
            "f(): void; [run()]() {}",
            "constructor(x = run()); constructor(x: number) {}",
            "constructor(public x: number); constructor(x: number) {}",
            "constructor(x: number): void; constructor(x: number) {}",
            "constructor(); constructor() {} constructor() {}",
            "constructor(); static constructor() {}",
            "get value(): number; get value() { return 1; }",
            "set value(x: number); set value(x: number) {}",
            "get value(x: number) { return x; }", "set value() {}",
        ):
            with self.subTest(body=body):
                self.reject("class C { " + body + " }")

    def test_implementation_fault_and_repair(self):
        entry = self.root / "case.test.mts"
        for actual in (1, 2, 1):
            entry.write_text("""
                import {test} from "node:test";
                import assert from "node:assert/strict";
                class Counter {
                    public next(): number;
                    public next(value?: number): number;
                    public next(value = 41) { return value + DELTA; }
                }
                const counter = new Counter();
                test("overload dispatch", () => assert.equal(counter.next(), 42));
                test("shape", () => assert.equal(counter.next.length, 0));
            """.replace("DELTA", str(actual)), encoding="utf-8")
            failed = int(actual != 1)
            for tool in TOOLS:
                data = json.loads(self.cli(tool, "--test", "--json", entry, status=failed).stdout)
                self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 2 - failed, failed, 0], data)
                self.assertEqual(len(data["errors"]), failed)
                if failed:
                    self.assertIn("overload dispatch", data["errors"][0])
            if self.node_ts:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", entry, status=failed).stdout
                self.assertIn(f"# pass {2 - failed}", tap)
                self.assertIn(f"# fail {failed}", tap)


if __name__ == "__main__":
    unittest.main()
