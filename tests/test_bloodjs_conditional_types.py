"""Keep TypeScript annotations distinct from executable conditional branches."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TOOLS = ("bloodjs", "bloodrun")


class ConditionalTypes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"PATH": "", "HOME": tmp.name}
        self.node_ts = NODE and int(self.cli(NODE, "-p", "process.versions.node.split('.')[0]").stdout) >= 24

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "entry.mts"
        entry.write_text(source, encoding="utf-8")
        self.cli("bloodjs", "--check", entry)
        for tool in TOOLS:
            self.assertEqual(self.cli(tool, entry).stdout, expected)
        if self.node_ts:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        bundle = self.root / "packed.mjs"
        self.cli("bloodpack", entry, "-o", bundle)
        if NODE:
            self.assertEqual(self.cli(NODE, bundle).stdout, expected)
        return bundle.read_text(encoding="utf-8")

    def test_destructured_callback_property(self):
        bundle = self.compare("""
            interface Options {
                handler?: ({first,second}: {first?:string;second?:string}) => unknown;
                nested: <T>({meta: {value: item}, ...extra}: {meta: {value: T}, id: number}) => T;
                select([head, , ...tail]: [number, number, ...number[]]): number;
            }
            type Construct = new ({name, age}: {name: string; age: number}) => object;
            type Optional = ({first,second}?: {first?: string; second?: string}) => string;
            type Project<T> = (this: Options, [left, right]: [T, T]) => T;
            type Grouped = ({a: number, b: number}) | ([number, number]);
            type Conditional<T> = T extends ({a, b}: infer P) => unknown ? P : never;
            const first = "outer";
            const opts: Options = {
                handler: ({first,second}) => first + second,
                nested: ({meta: {value: item}, ...extra}) => item + extra.id,
                select: ([head, , ...tail]) => head + tail[0]
            };
            function invoke(param: {handler?: ({first,second}: {first?:string;second?:string}) => unknown}) {
                console.log(param.handler?.({first:"A", second:"B"}));
            }
            async function later(param: {handler?: ({first,second}: {first?:string;second?:string}) => unknown}) {
                return param.handler?.({first:"A", second:"B"});
            }
            invoke(opts);
            console.log(opts.nested({meta: {value: 4}, id: 3}), opts.select([1, 2, 8]), first, later.length);
        """, "AB\n7 9 outer 1\n")
        for text in ("Options", "Construct", "Optional", "Grouped", "Conditional", "Project"):
            self.assertNotIn(text, bundle)

    def test_destructured_callback_in_generator_signature(self):
        # Generator functions are interpreter-only.
        entry = self.root / "generator.mts"
        entry.write_text("""
            function* f(param: { handler?: ({first,second}: {first?:string;second?:string})=>unknown }) {
                yield 1;
                yield param.handler?.({first:"A", second:"B"});
            }
            const it = f({handler: ({first,second}) => first + second});
            console.log(it.next().value, it.next().value, it.next().done);
        """, encoding="utf-8")
        self.cli("bloodjs", "--check", entry)
        for tool in TOOLS:
            self.assertEqual(self.cli(tool, entry).stdout, "1 AB true\n")
        if self.node_ts:
            self.assertEqual(self.cli(NODE, entry).stdout, "1 AB true\n")

    def test_implicit_annotations_are_confined_to_types(self):
        bundle = self.compare("""
            type Pair = [label?: string | null, priority?: number];
            type Options = [(string | null)?, number?];
            type Higher<T> = T extends (left, right) => infer R ? R : never;
            type Identity = (value) => unknown;
            type Factory = new (id, options?: object) => object;
            type Guard = <T>(input, sample: T) => input is T;
            interface Registry {
                readonly id, title?, run?: (label?: string | null, options?) => string,
                find(value, index?: number): number;
                (value, key): string;
            }
            type Summary<T> = T extends { id, title? } ? T : never;
            const row = {id: 7, title: "ready"} satisfies {id, title?};
            const pair: Pair = [null, row.id];
            const format: (label?, n?) => string = (label, n) => (label ?? row.title) + n;
            const data: {name, count?} = {name: format(pair[0], pair[1]), count: 2};
            console.log(data.name, data.count, format.length);
        """, "ready7 2 2\n")
        for name in ("Registry", "Higher", "Guard", "Identity", "satisfies"):
            self.assertNotIn(name, bundle)

    def test_group_before_arrow_fallback(self):
        self.compare("""
            const calls: string[] = [];
            function choose(flag: boolean) {
                const plus = (n: number) => n + 1;
                const handlers = {
                    pick: flag ? (plus) : n => n < 0 ? 0 : n * 2,
                    get: flag ? ((n: number) => n - 1) : (n: number) => n + 3,
                    value: flag ? (calls.push("left") + 10) : () => calls.push("right"),
                    nest: flag ? false ? (plus) : (n: number) => n + 4 : n => n + 5,
                    end: calls.push("end")
                };
                const list = [flag ? () => ({n: 1}) : () => ({n: 2}), handlers.end];
                console.log(handlers.pick(3), handlers.get(3), handlers.nest(3),
                            flag ? handlers.value : handlers.value(), list[0]().n, list[1]);
            }
            choose(true);
            choose(false);
            console.log(calls.join(","));
        """, "4 2 7 11 1 2\n6 6 8 4 2 3\nleft,end,end,right\n")

    def test_typed_return_and_branch_colons(self):
        self.compare("""
            function keep<T, U>(n: number) { return n; }
            const flag = true;
            const methods = [
                flag ? (x): number => (x > 0) ? x : -1 : (x) => x + 1,
                flag ? (x: number): number => keep<Array<number>, string>(x) : () => 0,
                flag ? (x): number => x < 2 ? 4 : 5 : (x): number => x - 1,
                (v?: string | null): typeof v extends string ? string : number => v ? v.length : 0
            ];
            console.log(methods[0](3), methods[1](2), methods[2](1), methods[3]("abc"));
        """, "3 2 4 3\n")

    def test_generic_values_optional_calls_and_comparisons(self):
        self.compare("""
            const log: number[] = [];
            function left<T,U>(a: T, b: U) { return [a, b]; }
            function right<T,U>(a: T, b: U) { return [b, a]; }
            function run(flag: boolean) {
                const pair = flag ? left<string, number> : right<string, number>;
                const values = [flag ? left<string, number>?.("a", log.push(2)) : null, log.length];
                const obj = {make: flag ? left<string, number> : right<string, number>, size: log.length};
                console.log(pair("x", 1).join(""), obj.make("y", 2).join(""),
                            values[0]?.join("") ?? "-", values[1], obj.size);
            }
            run(false);
            run(true);
            console.log(log.push(1) < 5, log.push(2) > 2, log.join(","));
        """, "1x 2y - 0 0\nx1 y2 a1 1 1\ntrue true 2,1,2\n")

    def test_invalid_syntax_stops_before_execution(self):
        for source in (
            "type F = ({x, y}:) => number;", "type F = ({a:, b}: P) => void;",
            "type F = ({a, ...rest, b}: P) => void;", "type F = ([a, ...b, c]: T) => void;",
            "type F = ({a:x, b:x}: P) => void;", "type F = ({a, b}: P) number;",
            "type F = ({x = run(), y}: P) => number;", "interface S { f({[run()]: x}: P): void }",
            "type F = <T>({x: [a, b] = run()}: T) => number;",
            "type F = ({x: {y = run()}}: P) => number;",
            "type F = (x:, y) => number;", "type F = (x?,,y?) => void;",
            "type F = (this, y) => void;", "type F = (...x, y) => void;",
            "type F = (x = run(), y) => void;", "type F = (x, y);",
            "interface R { name?:, id: number }", "type R = { id title? };",
            "type R = { x = run(), y };", "type R = { [run()], x };",
            "type R = { [key:string], y };", "type R = { id, y: run() };",
            "type R<T> = T extends {id, name} ? T, never;",
            "const x = [true ? (a), b => b];", "const x = [true ? (a) : b =>, 1];",
            "const x = [true ? fn<A,,B> : null, 1];", "const x = [true ? fn<A,run()> : null, 1];",
            "const x = [true ? fn?.<A,B> : null, 1];", "const x = (v): T extends U ? T => v;",
        ):
            with self.subTest(source=source):
                entry = self.root / "bad.mts"
                entry.write_text('console.log("must not run");\n' + source, encoding="utf-8")
                for tool in (*TOOLS, "bloodpack"):
                    proc = self.cli(tool, entry, status=1)
                    self.assertEqual(proc.stdout, "")
                    self.assertIn("bad.mts:2:", proc.stderr)

    def test_assertion_failure_and_repair(self):
        entry = self.root / "case.test.mts"
        for actual in (42, 41, 42):
            entry.write_text("""
                import {test} from "node:test";
                import assert from "node:assert/strict";
                type Handler = (n, options?) => number;
                const plus: Handler = n => n + 1;
                const cfg: {run: ({first,second}: {first:number;second:number})=>number, value: number} = {
                    run: false ? (plus) : ({first,second}) => first + second, value: VALUE
                };
                test("selected branch", () => assert.equal(cfg.run({first: cfg.value, second: 2}), 44));
                test("other branch", () => assert.equal(plus(2), 3));
            """.replace("VALUE", str(actual)), encoding="utf-8")
            failed = int(actual != 42)
            for tool in TOOLS:
                data = json.loads(self.cli(tool, "--test", "--json", entry, status=failed).stdout)
                self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 2 - failed, failed, 0], data)
                self.assertEqual(len(data["errors"]), failed)
                if failed:
                    self.assertIn("selected branch", data["errors"][0])
            if self.node_ts:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", entry, status=failed).stdout
                self.assertIn(f"# pass {2 - failed}", tap)
                self.assertIn(f"# fail {failed}", tap)


if __name__ == "__main__":
    unittest.main()
