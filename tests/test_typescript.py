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
        ):
            with self.subTest(code=code):
                self.reject(code, "entry.js")


if __name__ == "__main__":
    unittest.main()
