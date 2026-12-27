"""Standalone TS module erasure, alias boundaries and nested binding defaults."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class TypeScriptAugmentations(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"PATH": "", "HOME": tmp.name}

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.write("entry.mts", source)
        if NODE and int(self.cli(NODE, "-p", "process.versions.node.split('.')[0]").stdout) >= 24:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, entry).stdout, expected)
        bundle = self.root / "packed.mjs"
        self.cli("bloodpack", entry, "-o", bundle)
        if NODE:
            self.assertEqual(self.cli(NODE, bundle).stdout, expected)
        return bundle.read_text(encoding="utf-8")

    def reject(self, source, suffix="mts"):
        path = self.write(f"bad.{suffix}", 'console.log("must not run");\n' + source)
        for tool in ("bloodjs", "bloodpack"):
            proc = self.cli(tool, path, status=1)
            self.assertEqual(proc.stdout, "")
            self.assertIn(path.name, proc.stderr)

    def test_global_block_and_nested_namespaces(self):
        bundle = self.compare("""
            export {};
            const log = ["before"];
            declare global {
                interface Window { trace: string[]; }
                namespace NodeJS {
                    interface ProcessEnv { readonly MODE?: string }
                    export namespace Test {
                        type Guard = (value: unknown) => value is string;
                    }
                }
                namespace Project.Model { interface Row { id: number } }
                var registry: { readonly [key: string]: Project.Model.Row };
                function lookup<T>(name: string): T | undefined;
                class Store<T> { constructor(name: string); get(): T; }
            }
            log.push("middle");
            declare global { interface Window { other: number } }
            log.push("after");
            console.log(log.join(","), typeof registry, typeof lookup, typeof Store, typeof Project);
        """, "before,middle,after undefined undefined undefined undefined\n")
        for text in ("declare", "NodeJS", "ProcessEnv", "trace", "Guard"):
            self.assertNotIn(text, bundle)
        self.reject("declare global { interface Internal {} } export {Internal};")

    def test_type_aliases_preserve_live_imports_and_module_order(self):
        self.write("setup.mts", 'console.log("setup");')
        self.write("lib.mts", """
            console.log("loaded");
            export type as = number;
            export type Shape = {value: number};
            export const type = 2;
            export let value = 5;
            export function bump() { value++; }
        """)
        self.write("barrel.mts", """
            export { type Shape as "new-shape", value as n, type as runtime, bump } from "./lib.mts";
        """)
        bundle = self.compare("""
            import "./setup.mts";
            import { type "new-shape" as Row, n, bump, runtime } from "./barrel.mts";
            import { type as as Count, type as as, type Shape as S } from "./lib.mts";
            import type { "missing-key" as Key } from "./missing.mts";
            export type { "missing-key" as "other-key" } from "./absent.mts";
            export type * as "missing-namespace" from "./missing.mts";
            export { type S as "public-row" };
            declare module "service" {
                import { type Shape as Remote } from "./uninstalled.mts";
                export { type Remote as Alias };
            }
            bump();
            const row: Row = { value: n };
            const current: Count = as;
            console.log(row.value, runtime, current, typeof Remote);
        """, "setup\nloaded\n6 2 2 undefined\n")
        for text in ("new-shape", "public-row", "missing", "uninstalled", "Alias"):
            self.assertNotIn(text, bundle)
        self.reject('declare module "m" { import {type T as Hidden} from "other"; } export {Hidden};')

    def test_exported_defaults_share_live_bindings(self):
        self.write("values.mts", """
            function init() { console.log("once"); return {x: 4}; }
            export let { row: {x, y = x + 1} = init(), z = y + 1 } = {};
            export const { data: [{n: count} = {n: z}] = [] } = {};
            export function update() { x++; }
        """)
        self.compare("""
            import {x, y, z, count, update} from "./values.mts";
            import * as ns from "./values.mts";
            update();
            console.log(x, ns.x, y, z, count);
        """, "once\n5 5 5 6 6\n")
        self.reject("export const {row: {a} = {a: 2}} = {}; export {a};")

    def test_computed_order_getters_rest_and_abrupt_completion(self):
        self.compare("""
            const log: string[] = [];
            function key() { log.push("key"); return "row"; }
            function fallback() { log.push("fallback"); return {a: 3, b: 4}; }
            function read() {
                log.push("rhs");
                return Object.defineProperty({tail: 9}, "row", {
                    enumerable: true, get() { log.push("get"); return undefined; }
                });
            }
            const { [key()]: {a, b: second, c = a + second} = fallback(), ...rest } = read();
            const { row: {a: present} = fallback() } = {row: {a: 0}};
            try { const { row: {a: bad} = fallback() } = {row: null}; }
            catch (e) { log.push(e.name); }
            function stop() { log.push("stop"); throw "caught"; }
            try { const { row: {v} = stop(), later = fallback() } = {}; }
            catch (e) { log.push(e); }
            console.log(log.join(","), a, second, c, Object.keys(rest).join(","), rest.tail, present);
        """, "rhs,key,get,fallback,TypeError,stop,caught 3 4 7 tail 9 0\n")

    def test_parameter_and_loop_slots(self):
        self.compare("""
            type Row = { pair?: {a: number; b?: number}; extra?: number };
            function read({ pair: { a, b = a + 1 } = {a: 2}, extra = a + b }: Row = {},
                          after = extra + 1) {
                return [a, b, extra, after].join(",");
            }
            const pick = ({0: [x, {y = x + 1} = {}] = [3], z = y + 1} = {}) => z;
            console.log(read(), read({pair:{a: 5, b: 9}}), pick(), pick({0:[7]}));
            for (const { empty: {} = {}, row: {x, y} = {x:1, y:2}, z = x + y }
                    of [{}, {row:{x:3,y:4}}]) {
                console.log(x, y, z);
            }
            const [{left: {right = 2} = {}} = {}, next = right + 1] = [];
            console.log(right, next);
        """, "2,3,5,6 5,9,14,15 5 9\n1 2 3\n3 4 7\n2 3\n")

    def test_assignment_expression_as_nested_default(self):
        self.compare("""
            const {a: {x} = {} = {x: 4}} = {};
            console.log(x);
        """, "4\n")

    def test_invalid_global_bodies_and_bindings_fail_before_execution(self):
        for body in (
            "run();", "const n: number = run();", "var x: number = 1;",
            "function f(): void { run(); }", "class X { x: number = run(); }",
            "interface Bad { [run()]: number; }", "namespace N { export const n: number = run(); }",
            'import "./side.mts";', 'export {value} from "./side.mts";',
            "namespace { interface A {} }", "type Broken = ;",
        ):
            with self.subTest(body=body):
                self.reject("export {}; declare global { " + body + " }")
        self.reject("export {}; declare global { interface X {}")
        self.reject("export {}; declare global { " + "namespace N { " * 100 + "}" * 101)
        self.reject("function f() { declare global { interface X {} } }")
        self.reject("declare global {}", "js")
        for code in (
            "const {a: {x} = } = {};", "const {a: {x} = {}, x} = {};",
            "function f({a: {x} = {}}, x) {}", "const {a: {...rest = {}} = {}} = {};",
            "const {a: {x} = {} = } = {};", "const {0 = {}} = {};",
            "function f({a:{x} = run()}: T): void; function f(t:T) {}",
            "function f({a:{x = run()}}: T): void; function f(t:T) {}",
            "function f({a:{[run()]:x}}: T): void; function f(t:T) {}",
        ):
            with self.subTest(code=code):
                self.reject(code)

    def test_invalid_aliases_do_not_erase_values(self):
        self.write("lib.mts", "export const value = 1;")
        for code in (
            'import {type "a"} from "./lib.mts";',
            'import {type Shape as} from "./lib.mts";',
            'import {type Shape as "alias"} from "./lib.mts";',
            'import {type Shape as alias, absent} from "./lib.mts";',
            'import {type as missing} from "./lib.mts";',
            'import type {type Shape as alias} from "./lib.mts";',
            'export {type Shape as} from "./lib.mts";',
            'export {type default as Alias};', 'export type {"x" as Y};',
            'declare module "m" { import {type T as Alias, value} from "./lib.mts"; }',
            'declare module "m" { export {type T as Alias, value} from "./lib.mts"; }',
        ):
            with self.subTest(code=code):
                self.reject(code)

    def test_failure_and_repair(self):
        for actual in (42, 41, 42):
            entry = self.write("case.test.ts", """
                import {type TestContext as C, test as spec, expect} from "vitest";
                let calls = 0;
                declare global { namespace NodeJS { interface ProcessEnv { FOO?: string } } }
                function init() { calls++; return {n: VALUE}; }
                spec("nested default", () => {
                    const {data: {n} = init()} = {};
                    expect(n).toBe(42);
                });
                spec("after declaration", () => expect(calls).toBe(1));
            """.replace("VALUE", str(actual)))
            failed = int(actual != 42)
            proc = self.cli("bloodjs", "--test", "--json", entry, status=failed)
            data = json.loads(proc.stdout)
            self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 1, 2 - failed, failed, 0], data)
            self.assertEqual(len(data["errors"]), failed)
            if failed:
                self.assertIn("nested default", data["errors"][0])


if __name__ == "__main__":
    unittest.main()
