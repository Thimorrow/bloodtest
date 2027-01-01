"""Module namespaces and star re-exports in BloodJS and BloodPack, checked against Node."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Namespaces(unittest.TestCase):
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

    def test_namespace_reads_are_live_and_sorted(self):
        self.write(
            dep_mjs="""
                export let n = 1;
                export const inc = () => { n++; };
                export default () => "default";
                const b = [2], A = "upper";
                export {b, A, n as $alias, n as _u};
            """,
            middle_mjs='export {n as total, inc} from "./dep.mjs"; export let own = "own"; export const set = v => { own = v; };',
            entry_mjs="""
                import * as ns from "./dep.mjs";
                import * as middle from "./middle.mjs";
                console.log(Object.keys(ns).join(), typeof ns, typeof ns.missing, ns.toString === undefined);
                const read = () => ns.n;
                const copy = {...ns};
                const {n, default: call, missing = "none"} = ns;
                console.log(read(), ns.$alias, middle.total, ns["n"], n, call(), missing);
                ns.inc();
                middle.inc();
                middle.set("new");
                console.log(read(), ns._u, middle.total, copy.n, middle.own);
                console.log(ns?.b[0], ns.absent?.x === undefined, ns.default(), Object.hasOwn(ns, "n"), Object.hasOwn(ns, "x"));
                console.log(Object.entries(middle).map(row => row[0] + ":" + typeof row[1]).join(), Object.values(ns).length);
                const {total, own} = middle;
                console.log(total, own);
            """)
        self.output(
            "$alias,A,_u,b,default,inc,n object undefined true\n"
            "1 1 1 1 1 default none\n3 3 3 1 new\n2 true default true false\n"
            "inc:function,own:string,set:function,total:number 7\n3 new\n")

    def test_one_namespace_per_module(self):
        self.write(
            dep_mjs='console.log("dep"); export const a = 1;',
            twin_mjs='export const a = 1;',
            left_mjs='import * as ns from "./dep.mjs"; export {ns}; export default ns;',
            right_mjs='export * as ns from "./dep.mjs"; export * as default from "./twin.mjs";',
            entry_mjs="""
                import value, {ns as left} from "./left.mjs";
                import twin, * as right from "./right.mjs";
                import * as direct from "./dep.mjs";
                import * as again from "././dep.mjs";
                console.log(direct === again, direct === left, direct === right.ns, direct === value);
                console.log(direct === twin, right.default === twin, new Set([direct, left, right.ns, twin]).size);
                console.log(Object.is(right.ns, direct), right.ns.a, Object.keys(right).join());
            """)
        self.output("dep\ntrue true true true\nfalse true 2\ntrue 1 default,ns\n")

    def test_star_exports(self):
        self.write(
            origin_mjs="""
                export let n = 1;
                export const inc = () => { n += 1; }, shared = "origin";
                export default "hidden";
            """,
            left_mjs='export * from "./origin.mjs"; export const only = "left", winner = "left";',
            right_mjs='export * from "./origin.mjs"; export {n as renamed} from "./origin.mjs"; export const winner = "right";',
            barrel_mjs="""
                export * from "./left.mjs";
                export * from "./right.mjs";
                export * from "./left.mjs";
                export const winner = "explicit";
            """,
            outer_mjs='export * from "./barrel.mjs"; export {default} from "./origin.mjs"; export * as inner from "./barrel.mjs";',
            entry_mjs="""
                import text, {n, inc, only, winner, renamed, shared, inner} from "./outer.mjs";
                import * as barrel from "./barrel.mjs";
                import * as outer from "./outer.mjs";
                inc();
                console.log(text, n, renamed, outer.n, barrel.renamed, only, winner, shared, inner === barrel);
                console.log(Object.keys(barrel).join());
                console.log(Object.keys(outer).join(), barrel.default);
            """)
        self.output(
            "hidden 2 2 2 2 left explicit origin true\n"
            "inc,n,only,renamed,shared,winner\n"
            "default,inc,inner,n,only,renamed,shared,winner undefined\n")

    def test_conflicts_hide_a_name_until_it_is_requested(self):
        self.write(
            a_mjs='export const x = "a", y = "a", own = "a";',
            b_mjs='export const x = "b", z = "b";',
            c_mjs='export const x = "c";',
            ab_mjs='export * from "./a.mjs"; export * from "./b.mjs";',
            abc_mjs='export * from "./c.mjs"; export * from "./ab.mjs";',
            fixed_mjs='export * from "./ab.mjs"; export {x} from "./b.mjs";',
            entry_mjs="""
                import * as ab from "./ab.mjs";
                import * as fixed from "./fixed.mjs";
                import {y, z} from "./abc.mjs";
                console.log(Object.keys(ab).join(), Object.keys(fixed).join());
                console.log(ab.x, "x" === fixed.x, fixed.x, y, z);
            """)
        self.output("own,y,z own,x,y,z\nundefined false b a b\n")
        # A conflict also passes through an outer star export. Node rejects the
        # named import below, but its namespace still lists the name. Follow
        # the specification in both places.
        self.write(outer_mjs='import * as abc from "./abc.mjs"; console.log(Object.keys(abc).join(), abc.x);')
        self.assertEqual(self.cli("bloodrun", "outer.mjs").stdout, "own,y,z undefined\n")
        self.pack("outer.mjs")
        if NODE:
            self.assertEqual(self.cli(NODE, self.bundle).stdout, "own,y,z undefined\n")
        for source in ('import {x} from "./ab.mjs";', 'import {x} from "./abc.mjs";', 'export {x as y} from "./ab.mjs";'):
            with self.subTest(source=source):
                self.reject(source, "conflicting star exports for 'x'")
                if NODE:
                    result = self.cli(NODE, "entry.mjs", fails=True)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("conflicting star exports", result.stderr)

    def test_same_origin_is_not_a_conflict(self):
        # Node 24 rejects duplicate star paths to one namespace even for a
        # direct export. Node 26 implements the current ResolveExport rule.
        # Always check BloodJS and the emitted bundle against the same result.
        self.write(
            dep_mjs="export const a = 1;",
            left_mjs='export * as ns from "./dep.mjs"; export {join} from "node:path";',
            entry_ts="""
                export * from "./left.mjs";
                export * from "./right.mjs";
                import {ns, join} from "./both.mjs";
                console.log(ns.a, join("a", "b"));
            """,
            both_mjs='export * from "./left.mjs"; export * from "./right.mjs";')
        for right in (
            'export * as ns from "./dep.mjs";',
            'import * as other from "./dep.mjs"; export {other as ns};',
        ):
            self.write(right_mjs=right + ' export {join} from "node:path";')
            self.output("1 a/b\n", "entry.ts")
            if NODE and int(self.cli(NODE, "-p", "process.versions.node.split('.')[0]").stdout) >= 26:
                self.assertEqual(self.cli(NODE, "entry.ts").stdout, "1 a/b\n")

    def test_namespaces_are_read_only(self):
        self.write(
            dep_mjs="export let n = 1; export const fixed = 1; export const read = () => n;",
            entry_mjs="""
                import * as ns from "./dep.mjs";
                import * as again from "./dep.mjs";
                const attempt = run => {
                    try { run(); return "wrote"; } catch (e) { return e.message.length > 0; }
                };
                console.log(attempt(() => { ns.n = 2; }), attempt(() => { ns.fixed = 2; }), attempt(() => { ns.added = 2; }));
                console.log(attempt(() => { ns.n++; }), attempt(() => { ns["n"] += 1; }), attempt(() => { ns.n = ns.n; }));
                console.log(ns.n, ns.fixed, ns.added, again.n, ns.read(), Object.keys(ns).join());
            """)
        self.output("true true true\ntrue true true\n1 1 undefined 1 1 fixed,n,read\n")
        self.write(throw_mjs='import * as ns from "./dep.mjs"; ns.n = 2;')
        message = "Cannot assign to property 'n' of [object Module]"
        self.assertIn(message, self.cli("bloodrun", "throw.mjs", fails=True).stderr)
        if NODE:
            self.assertIn("TypeError", self.cli(NODE, "throw.mjs", fails=True).stderr)
        for write in ("ns = 1;", "ns++;"):
            self.write(bind_mjs=f'import * as ns from "./dep.mjs"; {write}')
            self.cli("bloodrun", "bind.mjs", fails=True)
            self.cli("bloodpack", "bind.mjs", fails=True)

    def test_side_effects_run_once_in_source_order(self):
        for name in "abcd":
            self.write(**{f"{name}_mjs": f'console.log("{name}"); export const {name} = 1;'})
        self.write(
            barrel_mjs='export * from "./c.mjs"; console.log("barrel"); import "./b.mjs"; export * as d from "./d.mjs";',
            entry_mjs="""
                console.log("entry", typeof ns.c, typeof c);
                export * from "./barrel.mjs";
                export * from "./empty.mjs";
                import * as unused from "./a.mjs";
                import * as ns from "./barrel.mjs";
            """,
            empty_mjs='console.log("empty");')
        self.output("c\nb\nd\nbarrel\nempty\na\nentry number undefined\n")

    @unittest.skipUnless(NODE, "requires Node")
    def test_bundle_namespace_objects_match_node(self):
        self.write(
            dep_mjs="""
                export let n = 1;
                export const inc = () => { n++; };
                export function f() { return "f"; }
                export default 5;
            """,
            star_mjs='export * from "./dep.mjs"; const Object = "local", Symbol = "local"; export {Object, Symbol};',
            entry_mjs="""
                import * as dep from "./dep.mjs";
                export * from "./star.mjs";
                export * as nested from "./star.mjs";
                export {dep};
                const ns = "own";
                export default (dep => dep)(ns);
            """,
            check_mjs="""
                import assert from "node:assert/strict";
                const m = await import(process.argv[2]);
                m.inc();
                const seen = [Object.keys(m), m.n, m.dep.n, m.nested.n, m.default, m.Object, m.nested.Symbol];
                for (const ns of [m.dep, m.nested]) {
                    assert.throws(() => { ns.n = 9; }, TypeError);
                    assert.throws(() => { ns.f = 9; }, TypeError);
                    assert.throws(() => { ns.extra = 9; }, TypeError);
                    assert.throws(() => { delete ns.n; }, TypeError);
                    assert.throws(() => String(ns), TypeError);
                    seen.push(Object.keys(ns), Object.getPrototypeOf(ns), Object.isExtensible(ns), "n" in ns,
                        Object.prototype.toString.call(ns), Reflect.ownKeys({...ns}).map(String), ns.f.name);
                }
                console.log(JSON.stringify(seen));
            """)
        self.pack("entry.mjs")
        seen = [self.cli(NODE, "check.mjs", path.as_uri()).stdout for path in (self.root / "entry.mjs", self.bundle)]
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(json.loads(seen[1])[:4], [["Object", "Symbol", "default", "dep", "f", "inc", "n", "nested"], 2, 2, 2])

    def test_wide_modules(self):
        names = [f"v{i}" for i in range(400)]
        self.write(
            wide_mjs="".join(f"export let {name} = {i};" for i, name in enumerate(names)) + "export const bump = () => { v399 = -1; };",
            barrel_mjs='export * from "./wide.mjs"; export const v7 = "own";',
            entry_mjs="""
                import * as ns from "./barrel.mjs";
                import {v0, v7, v399} from "./barrel.mjs";
                ns.bump();
                console.log(Object.keys(ns).length, v0, v7, v399, ns.v399, ns.v200, ns.v400);
            """)
        self.output("401 0 own -1 -1 200 undefined\n")

    def test_typescript_star_and_namespace(self):
        self.write(
            types_ts="export type Row = {id: number}; export interface Other { x: number }",
            lib_ts='import type * as Types from "./types"; export * from "./types"; export const make = (id: number): Types.Row => ({id: id});',
            index_ts='export * from "./lib"; export type * from "./missing"; export * as lib from "./lib.js";',
            entry_ts="""
                import * as index from "./index";
                import type * as Gone from "./missing";
                const row: index.Row = index.lib.make(4);
                console.log(row.id, Object.keys(index).join(), index.lib.make === index.make);
            """)
        self.assertNotIn("missing", self.output("4 lib,make true\n", "entry.ts"))
        self.reject('import {Row} from "./index";', "does not export 'Row'", "entry.ts")

    def test_early_errors(self):
        self.write(dep_mjs="export const a = 1;", bad_mjs="export const = 1;")
        for source, message in (
            ('export * from "./dep.mjs"; import {b} from "./dep.mjs";', "does not export 'b'"),
            ('import {default as d} from "./star.mjs";', "does not export 'default'"),
            ('export * as a from "./dep.mjs"; export const a = 1;', "Duplicate export 'a'"),
            ('export * as a from "./dep.mjs"; export * as a from "./dep.mjs";', "Duplicate export 'a'"),
            ('import * as a from "./dep.mjs"; import {a} from "./dep.mjs";', "Duplicate import 'a'"),
            ('import * as a from "./dep.mjs"; const a = 1;', "Duplicate declaration 'a'"),
            ('import * as if from "./dep.mjs";', "Expected identifier"),
            ('import * from "./dep.mjs";', "Expected 'as'"),
            ('import * as a, {b} from "./dep.mjs";', "Expected 'from'"),
            ('export * as default from "./dep.mjs"; export default 1;', "Duplicate export 'default'"),
            ('export * from "./absent.mjs";', "cannot resolve"),
            ('import * as ns from "./absent.mjs";', "cannot resolve"),
            ('import * as ns from "./bad.mjs";', "Expected identifier"),
            ('export * as "*" from "./dep.mjs";', "Unsupported empty or star module name"),
        ):
            self.write(star_mjs='export * from "./dep.mjs"; export {a as b2} from "./dep.mjs";')
            with self.subTest(source=source):
                self.reject(source, message)

    def test_quoted_namespace_export(self):
        self.write(dep_mjs="export const n = 8;",
                   ns_mjs='export * as "a" from "./dep.mjs";',
                   entry_mjs='import {a} from "./ns.mjs"; console.log(a.n);')
        self.output("8\n")

    def test_bun_exposes_vi_in_its_test_namespace(self):
        source = """
            import * as v from "bun:test";
            v.test("vi", () => {
                const f = v.vi.fn(x => x + 1);
                v.expect(f(2)).toBe(3);
                v.expect(f).toHaveBeenCalledWith(2);
            });
        """
        self.write(entry_mjs=source)
        data = json.loads(self.cli("bloodjs", "--test", "--json", "entry.mjs").stdout)
        self.assertEqual((data["engine"], data["passed"], data["failed"]), ("bloodjs", 1, 0), data)

    def test_host_namespaces_resolve_members_before_running(self):
        self.write(entry_mjs="""
            import * as path from "node:path";
            import * as assert from "node:assert/strict";
            import * as unused from "node:url";
            const inner = path => path.join, shadow = () => { const path = {join: "own"}; return path.join; };
            console.log(path.join("a", "..", "b"), path?.isAbsolute("/x"), inner({join: 1}), shadow(), typeof path.dirname);
            for (const path of [{join: 2}]) { console.log(path.join); }
            try { throw {join: 3}; } catch (path) { console.log(path.join); } finally { console.log(path.normalize("a//b")); }
            assert.deepEqual([1], [1]);
        """)
        self.output("b true 1 own function\n2\n3\na/b\n")
        for source, message in (
            ('import * as path from "node:path"; path.nonexistent;', "unsupported import 'nonexistent'"),
            ('import * as v from "vitest"; v.bench();', "unsupported test API 'bench'"),
            ('import * as v from "@jest/globals"; v.vi.fn();', "unsupported test API 'vi'"),
            ('import * as v from "bun:test"; v.unavailable();', "unsupported test API 'unavailable'"),
            ('import * as v from "vitest"; console.log(v);', "only supports direct member reads"),
            ('import * as v from "vitest"; Object.keys(v);', "only supports direct member reads"),
            ('import * as v from "vitest"; v["test"];', "only supports direct member reads"),
            ('import * as v from "vitest"; v.test = 1;', "only supports direct member reads"),
            ('import * as v from "vitest"; const {test} = v;', "only supports direct member reads"),
            ('import * as v from "vitest"; v = 1;', "only supports direct member reads"),
            ('import * as v from "vitest"; export {v};', "Exporting a host namespace"),
            ('import * as v from "vitest"; export default v;', "only supports direct member reads"),
            ('export * as v from "vitest";', "Exporting a host namespace"),
            ('export * from "vitest";', "star exports from 'vitest'"),
            ('export * from "node:path";', "star exports from 'node:path'"),
            ('import * as hooks from "node:async_hooks"; hooks.createHook();', "unsupported import 'createHook'"),
        ):
            with self.subTest(source=source):
                self.reject(source, message)

    def test_runner_uses_namespaces_and_reports_faults(self):
        self.write(
            math_ts="let calls = 0; export const add = (a: number, b: number) => { calls++; return a + b; }; export {calls};",
            twin_ts="export const add = 1, calls = 2;",
            index_ts='export * from "./math"; export * as math from "./math";')
        (self.root / "case.test.ts").write_text("""
            import * as vt from "vitest";
            import * as index from "./index";
            import * as math from "./math";
            import * as twin from "./twin";
            vt.describe("suite", () => {
                vt.beforeEach(() => { index.add(0, 0); });
                vt.it("adds", () => { vt.expect(index.add(2, 3)).toBe(5); });
                vt.it("stays live", () => { const before = math.calls; index.add(1, 1); vt.expect(index.calls).toBe(before + 1); });
                vt.test.each([[1, 2], [2, 3]])("row %i", (n, next) => { vt.expect(math.add(n, 1)).toBe(next); });
            });
            vt.it("identity", () => {
                vt.expect(index.math).toBe(math);
                vt.expect(index.math).toEqual(math);
                vt.expect(index).not.toBe(math);
                vt.expect(twin).not.toEqual(math);
                vt.expect(twin).not.toEqual({add: 1, calls: 2});
                vt.expect({...twin}).toStrictEqual({add: 1, calls: 2});
                vt.expect(() => { math.calls = 9; }).toThrow("Cannot assign");
            });
        """, encoding="utf-8")
        self.report(5, 0)
        source = (self.root / "math.ts").read_text(encoding="utf-8")
        for old, new, passed, failed in (("a + b", "a - b", 2, 3), ("calls++", "calls", 4, 1)):
            with self.subTest(fault=new):
                self.write(math_ts=source.replace(old, new))
                self.report(passed, failed)
        self.write(math_ts=source)
        self.report(5, 0)

    def test_namespace_equality(self):
        self.write(
            a_mjs='import * as c from "./c.mjs"; export let n = 1; export const set = v => { n = v; }; export {c};',
            b_mjs='import * as c from "./d.mjs"; export let n = 1; export {c}; export {set} from "./a.mjs";',
            c_mjs="export const items = [1, {x: 2}];",
            d_mjs="export const items = [1, {x: 2}];",
            entry_mjs="""
                import * as a from "./a.mjs";
                import * as b from "./b.mjs";
                import assert from "node:assert/strict";
                assert.deepEqual(a, a);
                assert.deepEqual(a, b);
                assert.deepEqual({nested: [a]}, {nested: [b]});
                assert.notDeepEqual(a.c, {items: [1, {x: 2}]});
                a.set(2);
                assert.notDeepEqual(a, b);
                a.set(1);
                assert.deepEqual(a, b);
                console.log("ok");
            """)
        self.output("ok\n")

    def test_native_backend_accepts_stars_and_rejects_namespaces(self):
        self.write(
            lib_ts="export const base = 2; export const twice = (n: number) => n * base;",
            index_ts='export * from "./lib"; export const own = 1;',
            entry_ts='import {twice, own} from "./index"; console.log(twice(4) + own);')
        self.assertEqual(self.cli("bloodrun", "entry.ts").stdout, "9\n")
        program = self.root / "out" / "program"
        result = subprocess.run(
            [ROOT / "bloodpack", "entry.ts", "--compile", "-o", program], cwd=self.root,
            check=False, text=True, capture_output=True, timeout=130,
        )
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.cli(program).stdout, "9\n")
        for source in (
            'import * as lib from "./lib"; console.log(lib.twice(4));',
            'import * as lib from "./lib"; console.log(1);',
            'export * as lib from "./lib"; console.log(1);',
        ):
            with self.subTest(source=source):
                self.write(entry_ts=source)
                program.write_bytes(b"old")
                for args in (("--emit", "blood"), ("--compile", "-o", program)):
                    result = self.cli("bloodpack", "entry.ts", *args, fails=True)
                    self.assertIn("AOT: Namespace of './lib' is unsupported", result.stderr)
                    self.assertEqual(result.stdout, "")
                self.assertEqual(program.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
