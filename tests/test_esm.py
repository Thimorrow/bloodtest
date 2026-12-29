"""ES module semantics for BloodJS, the --blood engine and BloodPack output."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Modules(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bundle = self.root / "out" / "bundle.mjs"
        self.bundle.parent.mkdir()

    def write(self, **sources):
        for name, source in sources.items():
            stem, _, suffix = name.rpartition("_")
            (self.root / f"{stem}.{suffix}").write_text(source, encoding="utf-8")

    def cli(self, tool, *args, fails=False):
        result = subprocess.run(
            [tool if tool == NODE else ROOT / tool, *args], cwd=self.root,
            check=False, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode != 0, fails, result)
        return result

    def pack(self, entry):
        self.cli("bloodpack", entry, "-o", self.bundle)
        return self.bundle.read_text(encoding="utf-8")

    def output(self, expected, entry="entry.mjs"):
        """Node also runs untranslated .mjs sources as an independent oracle."""
        self.assertEqual(self.cli("bloodrun", entry).stdout, expected)
        bundle = self.pack(entry)
        if NODE:
            if entry.endswith(".mjs"):
                self.assertEqual(self.cli(NODE, entry).stdout, expected)
            self.assertEqual(self.cli(NODE, self.bundle).stdout, expected)
        return bundle

    def reject(self, source, message, entry="entry.mjs"):
        (self.root / entry).write_text('console.log("ran");\n' + source, encoding="utf-8")
        self.bundle.write_text("old", encoding="utf-8")
        for args in (("bloodrun", entry), ("bloodjs", "--check", entry),
                     ("bloodpack", entry, "-o", self.bundle)):
            result = self.cli(*args, fails=True)
            self.assertEqual(result.stdout, "")
            self.assertIn(message, result.stderr)
        self.assertEqual(self.bundle.read_text(encoding="utf-8"), "old")

    def report(self, passed, failed, entry="case.test.ts"):
        result = self.cli("bloodtest", "--blood", "--json", entry, fails=failed > 0)
        data = json.loads(result.stdout)
        self.assertEqual((data["engine"], data["passed"], data["failed"]), ("bloodjs", passed, failed), data)
        return data

    def test_default_expressions_and_functions(self):
        self.write(
            value_mjs="export default 6 * 7;",
            object_mjs='export default {label: "row", items: [1, 2]}',
            arrow_mjs="export default (a, b = 2) => a + b;",
            named_mjs="export default function fact(n) { return n < 2 ? 1 : n * fact(n - 1); }",
            anonymous_mjs="export default function (x) { return x * 2; } export const after = 1;",
            pattern_mjs="export default /^a+$/;",
            template_mjs="const n = 3; export default `n=${n}`;",
            entry_mjs="""
                import value from "./value.mjs";
                import row from "./object.mjs";
                import add from "./arrow.mjs";
                import factorial from "./named.mjs";
                import twice, {after} from "./anonymous.mjs";
                import pattern from "./pattern.mjs";
                import {default as text} from "./template.mjs";
                console.log(value, row.label, row.items.length, add(1), factorial(5));
                console.log(twice(4), after, pattern.test("aaa"), text);
            """)
        self.output("42 row 2 3 120\n8 1 true n=3\n")

    def test_default_snapshot_and_live_forms(self):
        self.write(
            snapshot_mjs="let n = 1; export default n; export function inc() { n++; }",
            live_mjs="let n = 1; export {n as default, n as count}; export function inc() { n++; }",
            replaced_mjs="""
                export default function current() { return "old"; }
                export function replace() { current = () => "new"; }
            """,
            entry_mjs="""
                import fixed, {inc as incFixed} from "./snapshot.mjs";
                import live, {count, inc} from "./live.mjs";
                import current, {replace} from "./replaced.mjs";
                incFixed(); inc(); replace();
                console.log(fixed, live, count, current());
            """)
        self.output("1 2 2 new\n")

    def test_reexports_stay_live_through_a_chain(self):
        self.write(
            origin_mjs="""
                let n = 1;
                export {n, n as if};
                export function inc() { n += 1; }
                export default "origin";
            """,
            middle_mjs="""
                const n = "private";
                export {n as total, if as class, inc, default} from "./origin.mjs";
                export const own = n;
            """,
            last_mjs="""
                import {total as local} from "./middle.mjs";
                export {local as again};
                export {default as label, class as default, inc as bump, own} from "./middle.mjs";
            """,
            entry_mjs="""
                import live, {again, label, bump, own} from "./last.mjs";
                console.log(live, again, label, own);
                bump();
                console.log(live, again);
            """)
        self.output("1 1 origin private\n2 2\n")

    def test_reexport_adds_no_local_binding(self):
        self.write(
            dep_mjs="export const hidden = 1;",
            entry_mjs="""
                export {hidden} from "./dep.mjs";
                console.log(typeof hidden);
                { const hidden = 2; console.log(hidden); }
            """)
        self.output("undefined\n2\n")

    def test_evaluation_follows_source_order_once(self):
        for name in "abcd":
            self.write(**{f"{name}_mjs": f'console.log("{name}"); export const {name} = "{name}";'})
        self.write(
            nested_mjs='import "./d.mjs"; console.log("nested"); import "./a.mjs";',
            entry_mjs="""
                console.log(c, "entry");
                import "./nested.mjs";
                export {b} from "./b.mjs";
                import {} from "./a.mjs";
                import {c} from "./c.mjs";
                import "./b.mjs";
            """)
        self.output("d\na\nnested\nb\nc\nc entry\n")
        self.write(empty_mjs='export {} from "./c.mjs"; export {}; import {a,} from "./a.mjs"; console.log(a);')
        self.output("c\na\na\n", "empty.mjs")

    def test_exports_may_precede_declarations(self):
        self.write(
            lib_mjs="""
                export {later as value, run,};
                const later = run();
                function run() { return 5; }
            """,
            entry_mjs='import {value, run as default_} from "./lib.mjs"; console.log(value, default_());')
        self.output("5 5\n")

    def test_shadowing_and_generated_names(self):
        self.write(
            dep_mjs='export default function pick() { return "dep"; } export const $bp1 = "taken";',
            other_mjs='const pick = "other"; export default () => pick; export {pick};',
            entry_mjs="""
                import pick, {$bp1} from "./dep.mjs";
                import other, {pick as name} from "./other.mjs";
                function inner(pick) { return pick; }
                const outer = () => { const other = "local"; return other; };
                console.log(pick(), other(), name, inner("argument"), outer(), $bp1);
                try { throw "caught"; } catch (pick) { console.log(pick); }
                for (const name of ["loop"]) { console.log(name); }
            """)
        self.output("dep other other argument local taken\ncaught\nloop\n")

    def test_imports_are_read_only(self):
        self.write(dep_mjs="let n = 1; export {n as default}; export {n};")
        for clause in ('n from "./dep.mjs"', '{n} from "./dep.mjs"'):
            self.write(entry_mjs=f"import {clause}; n = 2;")
            self.cli("bloodrun", "entry.mjs", fails=True)
            self.cli("bloodpack", "entry.mjs", fails=True)

    @unittest.skipUnless(NODE, "requires Node")
    def test_bundle_namespace(self):
        self.write(
            dep_mjs="let n = 1; export {n}; export const inc = () => { n++; };",
            entry_mjs="""
                export {n as count, inc} from "./dep.mjs";
                export default () => "value";
                const local = 3;
                export {local as class};
            """,
            check_mjs="""
                const m = await import(process.argv[2]);
                m.inc();
                console.log(JSON.stringify([Object.keys(m), m.count, m.default(), m.default.name, m.class]));
            """)
        self.pack("entry.mjs")
        expected = [["class", "count", "default", "inc"], 2, "value", "default", 3]
        for target in (self.root / "entry.mjs", self.bundle):
            result = self.cli(NODE, "check.mjs", target.as_uri())
            self.assertEqual(json.loads(result.stdout), expected)

    def test_types_are_erased(self):
        self.write(
            trap_ts='console.log("trap"); export type Row = number; export default 1;',
            lib_ts="""
                type Row = {id: number};
                export {Row, make as build, type Row as Alias};
                export type {Row as Renamed};
                export type {Gone, default as Absent} from "./missing";
                export type * from "./missing";
                export type * as Everything from "./missing";
                export {type Row as Other} from "./trap";
                function make(id: number): Row { return {id: id}; }
                export default (row: Row): number => row.id;
            """,
            model_ts="type Model = string; export default Model; export const kind = 1;",
            type_ts='export default "type"; export const type = "named";',
            entry_ts="""
                import type Trap from "./trap";
                import type from from "./missing";
                import type, {type as as_} from "./type";
                import read, {build, type Row} from "./lib";
                import {kind} from "./model";
                import type Model from "./model";
                export type {Trap};
                export {Row, kind as type};
                const row: Row = build(7);
                console.log(read(row), type, as_, kind);
            """)
        bundle = self.output("7 type named 1\n", "entry.ts")
        for word in ("trap", "missing", "Row", "Model"):
            self.assertNotIn(word, bundle)
        self.reject('import {Row} from "./lib";', "does not export 'Row'", "entry.ts")
        self.reject('import Model from "./model";', "does not export 'default'", "entry.ts")

    def test_invalid_exports(self):
        self.write(dep_mjs="export const a = 1;")
        for source, message in (
            ("export default 1; export default 2;", "Duplicate export 'default'"),
            ("export default function () {} export default function () {}", "Duplicate export 'default'"),
            ("const a = 1; export {a as default}; export default a;", "Duplicate export 'default'"),
            ("const a = 1; export {a, a};", "Duplicate export 'a'"),
            ('export const a = 1; export {a} from "./dep.mjs";', "Duplicate export 'a'"),
            ("export {absent};", "'absent' is not declared"),
            ("export {console};", "'console' is not declared"),
            ("{ const nested = 1; } export {nested};", "'nested' is not declared"),
            ('export {a} from "./dep.mjs"; export {a as b};', "'a' is not declared"),
            ("export {if};", "reserved word"),
            ('import a from "./dep.mjs";', "does not export 'default'"),
            ('import {b} from "./dep.mjs";', "does not export 'b'"),
            ('export {b} from "./dep.mjs";', "does not export 'b'"),
            ('import a, {a} from "./dep.mjs";', "Duplicate import 'a'"),
            ('import {a} from "./dep.mjs"; const a = 1;', "Duplicate declaration 'a'"),
            ('import {default} from "./dep.mjs";', "Expected 'as'"),
            ('import "./absent.mjs";', "cannot resolve"),
            ('export {a} from "./entry.mjs";', "Cyclic import"),
            ("export {default as x};", "reserved word"),
            ("export default 1, 2;", "Expected end of statement"),
        ):
            with self.subTest(source=source):
                self.reject(source, message)

    def test_default_async_function_export(self):
        self.write(
            dep_mjs="export default async function () { await Promise.resolve(1); }",
            entry_mjs='import fn from "./dep.mjs"; console.log(typeof fn);',
        )
        self.output("function\n")

    def test_anonymous_default_generator_is_interpreter_only(self):
        for body in ("", "yield 11;"):
            with self.subTest(body=body):
                self.write(dep_mjs="export default function* () {" + body + "}",
                           entry_mjs='import f from "./dep.mjs"; console.log(f().next().value);')
                expected = "11\n" if body else "undefined\n"
                self.assertEqual(self.cli("bloodjs", "--check", "entry.mjs").stdout, "")
                self.assertEqual(self.cli("bloodrun", "entry.mjs").stdout, expected)
                if NODE:
                    self.assertEqual(self.cli(NODE, "entry.mjs").stdout, expected)
                self.bundle.write_text("old", encoding="utf-8")
                result = self.cli("bloodpack", "entry.mjs", "-o", self.bundle, fails=True)
                self.assertEqual(result.stdout, "")
                self.assertIn("Generator functions are interpreter-only", result.stderr)
                self.assertEqual(self.bundle.read_text(encoding="utf-8"), "old")

    def test_standalone_dynamic_import_and_pack_rejection(self):
        self.write(dep_mjs="export const a = 1;",
                   entry_mjs='console.log("start"); import("./dep.mjs").then(ns => console.log(ns.a));')
        self.assertEqual(self.cli("bloodjs", "--check", "entry.mjs").stdout, "")
        for tool in (("bloodrun", "bloodjs", NODE) if NODE else ("bloodrun", "bloodjs")):
            self.assertEqual(self.cli(tool, "entry.mjs").stdout, "start\n1\n")
        self.bundle.write_text("old", encoding="utf-8")
        result = self.cli("bloodpack", "entry.mjs", "-o", self.bundle, fails=True)
        self.assertIn("cannot emit dynamic import", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.bundle.read_text(encoding="utf-8"), "old")

    def test_quoted_module_names_and_live_reexports(self):
        self.write(
            dep_mjs='let a = 7; export {a as "a", a as "not-an-id"}; export function inc() { a++; }',
            middle_mjs='export {"not-an-id" as "☿"} from "./dep.mjs";',
            entry_mjs=r"""
                import {"a" as b, inc} from "./dep.mjs";
                import {"☿" as x} from "./middle.mjs";
                const a = 1;
                export {a as "b", x as "punctuation;\""};
                console.log(a, b, x);
                inc();
                console.log(b, x);
            """,
        )
        self.output("1 7 7\n8 8\n")
        if NODE:
            result = self.cli(NODE, "--input-type=module", "-e",
                              'import * as ns from "./out/bundle.mjs"; console.log(ns.b, ns[\'punctuation;"\']);')
            self.assertEqual(result.stdout, "1 7 7\n8 8\n1 8\n")

    def test_unsupported_forms_fail_before_execution(self):
        self.write(dep_mjs="export const a = 1; export default 1;", dep_ts="export const a = 1;")
        for source, message in (
            ("import.meta.env;", "import.meta"),
            ('import {"a"} from "./dep.mjs";', "Expected 'as'"),
            ('const a = 1; export {"a" as b};', "Expected 'from'"),
            ("export default class { constructor() {} constructor() {} }", "duplicate class member"),
            ("export default function* 4() {}", "Expected '('"),
            ('import "package";', "unsupported import 'package'"),
            ('import {a} from "./dep.mjs" with {type: "json"};', "Expected end"),
            ('{ import "./dep.mjs"; }', "Expected identifier"),
            ("{ export default 1; }", "Expected identifier"),
            ('import type T from "./dep.mjs";', "Expected 'from'"),
        ):
            with self.subTest(source=source):
                self.reject(source, message)
        for source, message in (
            ('import {} from "./dep";', "Expected named imports"),
            ('export {} from "./dep";', "Expected named exports"),
            ('import type T, {a} from "./dep";', "cannot mix"),
            ('export type {type T} from "./dep";', "Redundant type"),
        ):
            with self.subTest(source=source):
                self.reject(source, message, "entry.ts")

    def test_runner_fault_and_repair(self):
        self.write(api_ts='import "vitest"; export {test as spec, expect as default} from "vitest";', lib_ts="let n = 1; export {n as count}; export function inc() { n++; } export default (x: number) => x * 2;", index_ts='export {default as twice, count, inc} from "./lib";', setup_ts='console.log("setup");')
        (self.root / "case.test.ts").write_text("""
            import "./setup";
            import check, {spec} from "./api";
            import {twice, count, inc} from "./index";
            spec("default", () => check(twice(3)).toBe(6));
            spec("live", () => { inc(); check(count).toBe(2); });
            spec("control", () => check(1).toBe(1));
        """, encoding="utf-8")
        source = (self.root / "lib.ts").read_text(encoding="utf-8")
        data = self.report(3, 0)
        self.assertEqual([line.split(" > ")[-1] for line in data["logs"]], ["setup"])
        for old, new, name in (("x * 2", "x * 3", "default"), ("n++", "n", "live")):
            with self.subTest(fault=name):
                self.write(lib_ts=source.replace(old, new))
                errors = self.report(2, 1)["errors"]
                self.assertEqual(len(errors), 1)
                self.assertIn(f"{name}:", errors[0])
        self.write(lib_ts=source.replace("count", "renamed"))
        data = self.report(0, 1)
        self.assertIn("does not export 'count'", data["errors"][0])
        self.assertEqual(data["logs"], [])
        self.write(lib_ts=source)
        self.report(3, 0)

    @unittest.skipUnless(NODE, "requires Node")
    def test_bundled_framework_reexport(self):
        # Replace only the external specifier, then let Node run the bundle.
        self.write(
            api_mjs='import "vitest"; export {test as default, expect} from "vitest";',
            entry_mjs="""
                import spec, {expect} from "./api.mjs";
                spec("sum", () => expect(1 + 1).toBe(2));
            """,
            host_mjs="""
                export const test = (name, run) => { run(); console.log("ok", name); };
                export const expect = a => ({toBe(b) { if (a !== b) throw new Error(`${a} is not ${b}`); }});
            """)
        bundle = self.pack("entry.mjs")
        self.assertIn('import "vitest";', bundle)
        host = (self.root / "host.mjs").as_uri()
        for fault in (False, True):
            code = bundle.replace('"vitest"', json.dumps(host))
            if fault:
                code = code.replace("1 + 1", "1 + 2")
            self.bundle.write_text(code, encoding="utf-8")
            result = self.cli(NODE, self.bundle, fails=fault)
            self.assertEqual(result.stdout, "" if fault else "ok sum\n")

    def test_native_program_or_explicit_rejection(self):
        self.write(
            lib_ts='export default (n: number) => n * 2; const base = 1; export {base as one}; console.log("init");',
            index_ts='export {default as twice, one} from "./lib";',
            limit_ts="export default 40;",
            entry_ts="""
                import {twice, one} from "./index";
                import limit from "./limit";
                console.log(twice(limit) + one);
            """)
        self.assertEqual(self.cli("bloodrun", "entry.ts").stdout, "init\n81\n")
        program = self.root / "out" / "program"
        result = subprocess.run(
            [ROOT / "bloodpack", "entry.ts", "--compile", "-o", program], cwd=self.root,
            check=False, text=True, capture_output=True, timeout=130,
        )
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.cli(program).stdout, "init\n81\n")
        for lib in ('let n = 1; export {n as one};', 'export {test as one} from "vitest";'):
            with self.subTest(lib=lib):
                self.write(index_ts=lib, entry_ts='import {one} from "./index"; console.log(1);')
                result = self.cli("bloodpack", "entry.ts", "--emit", "blood", fails=True)
                self.assertIn("AOT", result.stderr)


if __name__ == "__main__":
    unittest.main()
