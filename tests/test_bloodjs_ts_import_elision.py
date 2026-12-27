"""Only TS imports with exclusively erased references can disappear before linking."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("bloodjs", "bloodrun")
NODE = shutil.which("node")
ESBUILD = ROOT / "node_modules" / "esbuild" / "lib" / "main.js"


class ImportElision(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        self.write("impl.ts", """
            export type T = {id: number};
            export let value: T = {id: 3};
            export function bump() { value = {id: value.id + 1}; }
        """)
        self.write("barrel.ts", 'export {value as v, type T, bump} from "./impl";')

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, tool, *args, status=0):
        result = subprocess.run([ROOT / tool, *args], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, status, result)
        return result

    def reference(self, entry):
        # Node's native type stripping requires an explicit type modifier.
        bundle = self.root / "reference.mjs"
        self.cli(NODE, "-e", """
            require(process.argv[1]).buildSync({
              entryPoints: [process.argv[2]], outfile: process.argv[3],
              platform: "node", format: "esm", bundle: true
            });
        """, ESBUILD, entry, bundle)
        return bundle

    def compare(self, source, expected, *, pack_error=None):
        entry = self.write("entry.ts", source)
        self.cli("bloodjs", "--check", entry)
        for tool in TOOLS:
            self.assertEqual(self.cli(tool, entry).stdout, expected)
        packed = self.root / "packed.mjs"
        if pack_error:
            error = self.cli("bloodpack", entry, "-o", packed, status=1)
            self.assertIn(pack_error, error.stderr)
        else:
            self.cli("bloodpack", entry, "-o", packed)
            if NODE:
                self.assertEqual(self.cli(NODE, packed).stdout, expected)
        if NODE and ESBUILD.is_file():
            self.assertEqual(self.cli(NODE, self.reference(entry)).stdout, expected)

    def reject(self, source, diagnostic, suffix="ts"):
        entry = self.write("bad." + suffix, 'console.log("must not run");\n' + source)
        for args in (("bloodjs",), ("bloodrun",), ("bloodjs", "--check"), ("bloodpack",)):
            result = self.cli(*args, entry, status=1)
            self.assertEqual(result.stdout, "")
            self.assertIn(diagnostic, result.stderr)

    def test_mixed_barrel_preserves_live_values(self):
        self.compare("""
            import {T, v, bump} from "./barrel";
            const before: T = v;
            const update: typeof bump = bump;
            update();
            const after = v satisfies T;
            console.log(before.id, after.id);
        """, "3 4\n")

    def test_dual_use_import_keeps_module_and_class(self):
        self.write("model.ts", """
            console.log("model loaded");
            export class Model { id = 6; }
            export type Data = {id: number};
        """)
        self.compare("""
            import {Data, Model} from "./model";
            const item: Model = new Model();
            const result: Data = item;
            console.log(item instanceof Model, result.id);
        """, "model loaded\ntrue 6\n", pack_error="Unsupported JavaScript node 'class'")

    def test_local_aliases_and_erased_exports(self):
        self.write("local.ts", """
            import {T as Row, v} from "./barrel";
            import {Missing} from "./absent";
            export {type Row as Item, v as item};
            export type {Missing};
        """)
        self.compare("""
            import {Item as Record, item} from "./local";
            import * as api from "./local";
            const copy: Record = item;
            console.log(copy.id, Object.keys(api).join(","));
        """, "3 item\n")

    def test_side_effect_import_keeps_its_position(self):
        self.write("first.ts", 'console.log("first");')
        self.write("trap.ts", 'console.log("trap"); export interface Row { id: number }')
        self.compare("""
            import {Row} from "./trap";
            import "./first";
            import "./trap";
            import Default from "./missing";
            import * as Schema from "./absent";
            import {key, factory} from "./types";
            type Fields = { [key]: typeof factory; value: Schema.Item | Default };
            const row: Row = {id: 7};
            console.log(row.id);
        """, "first\ntrap\n7\n")

    def test_lexical_bindings_and_property_names(self):
        self.compare("""
            import {T} from "./barrel";
            const row: T = {id: 5};
            function id(T: number) { return () => T; }
            const read = ({T}) => T;
            const obj = {T: 2};
            for (const T of [3]) { console.log(id(T)(), read(obj), obj.T); }
            try { throw 4; } catch (T) { console.log(T); }
            { const T = row.id; console.log(T); }
        """, "3 2 2\n4\n5\n")

    def test_type_scope_ends_before_next_reference(self):
        self.compare("""
            import {T} from "./barrel";
            type Id<T> = T;
            interface Methods { id<T>(x: T): T; next(): T; }
            type Example<A> = A extends {item: infer T} ? T : T;
            const identity = <T>(x: T) => x;
            const row: T = identity({id: 9});
            console.log(row.id);
        """, "9\n")

    def test_value_references_still_link(self):
        for use in (
            "export {T as live};", "export default T;", "const f = () => T;",
            "const obj = {T};", "const obj = {[T]: 1};", "const kind = typeof T;",
            "function f({x = T}) {}", "class C extends T {}", "for (T of []) {}",
            "if (false) console.log(T);",
        ):
            with self.subTest(use=use):
                self.reject('import {T} from "./barrel"; type Row = T; ' + use, "does not export 'T'")

    def test_unrelated_names_do_not_hide_missing_exports(self):
        for unrelated in (
            "", "type X = { T: string };", "type X = Space.T;", 'type X = import("./impl").T;',
            'export {type T} from "./impl";', "type X<T> = T;", "function id<T>(x: T): T {return x;}",
            "type X = {[T in Keys]: T};", "type X<A> = A extends {item: infer T} ? T : never;",
            "function f(T: number): typeof T { return T; }", "type X = (T: number) => typeof T;",
            "function f() { type T = number; const x: T = 1; }",
            'declare module "mod" { import type {T} from "other"; type Row = T; }',
        ):
            with self.subTest(unrelated=unrelated):
                self.reject('import {T} from "./barrel"; ' + unrelated, "does not export 'T'")

    def test_ordinary_linking_and_duplicate_checks_remain(self):
        self.reject('import {T} from "./barrel.ts";', "does not export 'T'", "js")
        self.reject('import {T} from "./barrel.ts"; console.log(T);', "does not export 'T'", "mjs")
        self.reject('import {T, bad} from "./barrel"; type Row = T;', "does not export 'bad'")
        self.reject('import {T} from "./barrel"; type Row = T; import "./absent";', "cannot resolve './absent'")
        self.reject('import {T, v} from "./absent"; const x: T = v;', "cannot resolve './absent'")
        self.reject('import {T, T} from "./barrel"; type Row = T;', "Duplicate import 'T'")
        self.reject('export {T} from "./barrel";', "does not export 'T'")

    def test_type_limits_and_host_namespaces_remain_checked(self):
        nested = "(" * 100 + "T" + ")" * 100
        self.reject('import {T} from "./barrel"; type Row = ' + nested + ";", "Type nesting limit reached")
        self.reject('import * as tests from "node:test"; type API = typeof tests; console.log(tests);',
                    "Host namespace 'tests' only supports direct member reads")

    def test_assertion_failure_and_repair(self):
        entry = self.write("case.test.ts", """
            import {test, TestContext} from "node:test";
            import assert from "node:assert/strict";
            import {T, v} from "./barrel";
            const row: T = v;
            type Context = TestContext;
            test("record id", () => assert.equal(row.id, 42));
            test("identity", () => assert.equal(row, v));
        """)
        for actual in (42, 41, 42):
            self.write("impl.ts", """
                export type T = {id: number};
                export const value: T = {id: ACTUAL};
                export function bump() {}
            """.replace("ACTUAL", str(actual)))
            failed = int(actual != 42)
            for tool in TOOLS:
                data = json.loads(self.cli(tool, "--test", "--json", entry, status=failed).stdout)
                self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 2 - failed, failed, 0], data)
                self.assertEqual(len(data["errors"]), failed)
                if failed:
                    self.assertIn("record id", data["errors"][0])
            if NODE and ESBUILD.is_file():
                tap = self.cli(NODE, "--test", "--test-reporter=tap", self.reference(entry), status=failed).stdout
                self.assertIn(f"# pass {2 - failed}", tap)
                self.assertIn(f"# fail {failed}", tap)


if __name__ == "__main__":
    unittest.main()
