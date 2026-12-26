"""Black-box checks against the release binary, using isolated temporary projects."""

import json
import re
import select
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
IMPORT = 'import {test, it, expect, describe, beforeEach, afterEach, beforeAll, afterAll} from "vitest";\n'


class Runner(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.test = self.root / "case.test.ts"
        self.src = self.root / "math.ts"

    def once(self, *args, status=0):
        proc = sp.run(
            [BIN, "--json", *args],
            check=False,
            cwd=self.root,
            capture_output=True,
            timeout=12,
            text=True,
        )
        self.assertEqual(proc.returncode, status, proc)
        return json.loads(proc.stdout)

    def test_information_flags_never_run_a_project(self):
        manifest = (BIN.parent / "package.blood").read_text()
        version = re.search(r'version: "([^"]+)"', manifest)[1]
        (self.root / "package.json").write_text('{"scripts":{"test":"touch ran"}}')
        for flag in ("-V", "--version", "--help", "-h"):
            result = sp.run([BIN, "--project", flag], cwd=self.root, text=True,
                            capture_output=True, timeout=5, check=True)
            if flag in ("-V", "--version"):
                self.assertEqual(result.stdout, f"bloodtest {version}\n")
            else:
                self.assertIn("--version", result.stdout)
                self.assertIn("--watch", result.stdout)
            self.assertFalse((self.root / "ran").exists())

    def test_end_of_options_allows_dash_prefixed_files(self):
        (self.root / "-sample.test.ts").write_text('test("ok", () => {})')
        self.assertEqual(self.once("--native", "--", "-sample.test.ts")["passed"], 1)

    def start(self, *args):
        p = sp.Popen(
            [BIN, "--json", *args],
            cwd=self.root,
            text=True,
            stdin=sp.PIPE,
            stdout=sp.PIPE,
        )

        def stop():
            if p.poll() is None:
                p.terminate()
            p.wait(timeout=5)
            p.stdin.close()
            p.stdout.close()

        self.addCleanup(stop)

        def receive():
            if "--stdin" in args:
                print(file=p.stdin, flush=True)
            self.assertTrue(select.select([p.stdout], [], [], 6)[0], "No report")
            row = p.stdout.readline()
            self.assertTrue(row, f"process exited {p.poll()}")
            return json.loads(row)

        return receive

    def test_strict_keys_cycles_and_collection_equality(self):
        self.test.write_text(
            IMPORT
            + """
          test("values",()=>{
            expect({x:undefined}).toEqual({})
            expect({x:undefined}).not.toStrictEqual({})
            expect(new Array(2)).not.toStrictEqual([undefined,undefined])
            expect(new Map([[1,{a:2}]])).toEqual(new Map([[1,{a:2}]]))
            expect(new Set([1,2])).not.toEqual(new Set([1,3]))
            const a={}, b={}, nested={};
            a.self=a; b.self=b; nested.self=b;
            expect(a).toStrictEqual(b)
            expect(nested).not.toEqual(b)
            expect(b).not.toEqual(nested)
          })
        """
        )
        self.assertEqual(self.once()["passed"], 1)

    def test_tables_nested_properties_and_sets(self):
        self.test.write_text(
            IMPORT
            + """
          describe.each([[2,4],[3,6]])("double %d",(x,n)=>{
            test.each([{label:"demo"}])("$label", ({label})=>{
                expect({items:[{n}]}).toHaveProperty("items[0].n",x*2)
                expect({value:undefined}).toHaveProperty("value",undefined)
                expect({}).not.toHaveProperty("missing")
                expect(new Set([label,4])).toEqual(new Set([4,label]))
            })
          })
        """
        )
        self.assertEqual(self.once()["passed"], 2)
        self.test.write_text(
            IMPORT + 'test.each([1,2])("n %d",n=>expect({n}).toHaveProperty("n",1))'
        )
        r = self.once(status=1)
        self.assertEqual((r["passed"], r["failed"]), (1, 1))
        self.assertIn("n 2", r["errors"][0])

    def test_real_stream_transformation(self):
        self.test.write_text(
            IMPORT
            + """
          it("streams",async()=>{
            const transform=new TransformStream({transform(n,ctrl){ctrl.enqueue(n*2)}})
            const writer=transform.writable.getWriter()
            const read=transform.readable.getReader().read()
            await writer.write(3)
            expect((await read).value).toBe(6)
            await writer.close()
          })
        """
        )
        self.assertEqual(self.once()["passed"], 1)

    def test_lazy_libraries_keep_the_original_function_constructor(self):
        self.test.write_text(
            IMPORT
            + """
          import {expectTypeOf} from "vitest"
          test("libraries", () => {
            const original = globalThis.Function
            globalThis.Function = new Proxy(original, {
              apply() { throw Error("patched Function") }
            })
            try {
              expect(expectTypeOf(3).toBeNumber()).toBe(true)
              expect(new TransformStream().readable).toBeInstanceOf(ReadableStream)
            } finally {
              globalThis.Function = original
            }
          })
        """
        )
        self.assertEqual(self.once("--native")["passed"], 1)

    def test_watch_selects_affected_files(self):
        self.test.write_text(
            IMPORT + 'import {n} from "./math"; test("n",()=>expect(n).toBe(1))'
        )
        (self.root / "other.spec.ts").write_text(IMPORT + 'it("unrelated",()=>{})')
        self.src.write_text("export const n=1")
        read = self.start("--watch", "--hot")
        self.assertEqual(read()["passed"], 2)
        self.src.write_text("export const n=2")
        r = read()
        self.assertEqual((r["files"], r["failed"], r["unchanged_files"]), (1, 1, 1))
        self.src.write_text("export const n=1")
        self.assertEqual(read()["passed"], 1)

    def test_static_vitest_patterns(self):
        (self.root / "package.json").write_text('{"scripts":{"test":"vitest run"}}')
        (
            self.root / "vitest.config.ts"
        ).write_text("""import {defineConfig} from 'vitest/config';
          export default defineConfig({test:{include:["src/**/*.test.ts"], exclude:["**/ignored.test.ts"]}})""")
        (self.root / "src").mkdir()
        (self.root / "src" / "a.test.ts").write_text(IMPORT + 'it("ok",()=>{})')
        self.test.write_text('throw Error("wrong directory")')
        (self.root / "src" / "ignored.test.ts").write_text('throw Error("excluded")')
        r = self.once()
        self.assertEqual((r["files"], r["passed"], r["engine"]), (1, 1, "blood"))

    @unittest.skipUnless(shutil.which("bun"), "requires Bun")
    def test_bun_preload_and_exit_status(self):
        (self.root / "package.json").write_text(
            '{"scripts":{"test":"bun test --preload ./pre.ts ./unit"}}'
        )
        (self.root / "pre.ts").write_text("globalThis.injected = 42")
        (self.root / "unit").mkdir()
        f = self.root / "unit" / "a.test.ts"
        f.write_text(
            'import {expect, test} from "bun:test";test("preload",()=>expect(globalThis.injected).toBe(42))'
        )
        self.test.write_text('throw Error("outside project unit suite")')
        r = self.once()
        self.assertEqual((r["passed"], r["engine"]), (1, "bun"))
        f.write_text(f.read_text().replace("toBe(42)", "toBe(43)"))
        self.assertEqual(self.once(status=1)["failed"], 1)

    @unittest.skipUnless(shutil.which("node"), "requires Node")
    def test_node_project_nested_failure(self):
        (self.root / "package.json").write_text('{"scripts":{"test":"node --test"}}')
        (self.root / "nested.test.js").write_text("""
          const {test, it, describe} = require('node:test');
          test('success',()=>{});
          describe('suite',()=>{
            it('broken',()=>{throw Error('wrong')});
            it.skip('skip',()=>{});
          });
        """)
        r = self.once(status=1)
        self.assertEqual(
            (r["engine"], r["passed"], r["failed"], r["skipped"]), ("node", 1, 1, 1)
        )
        self.assertIn("wrong", r["errors"][0])

    def test_custom_script_is_explicit_only(self):
        (self.root / "package.json").write_text(
            '{"scripts":{"test":"touch ran && echo ok"}}'
        )
        r = sp.run([BIN], cwd=self.root, capture_output=True, timeout=5, check=False)
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.root / "ran").exists())

    def test_hooks_and_assertions(self):
        self.test.write_text(
            IMPORT
            + """
        let order: string[] = []
        beforeAll(() => { order.push('first') })
        beforeEach(() => { order.push('outer') })
        describe('nested', () => {
          beforeEach(() => { order.push('inner') })
          afterEach(() => { order.push('cleanup') })
          it('async', async () => {
            expect(await Promise.resolve(7)).toBe(7)
            expect(order).toEqual(['first','outer','inner'])
            expect({x:[{a:1,b:2}]}).toMatchObject({x:[{a:1}]})
            expect(() => {throw Error('message')}).toThrow(/mess/)
            expect(NaN).toBeNaN()
            expect(-0).not.toBe(0)
            console.log("ok")
          })
          test.skip('unused', () => { throw Error('unreachable') })
        })
        afterAll(() => { expect(order).toContain('cleanup') })
        """
        )
        r = self.once("-t", "nested > async")
        self.assertEqual((r["passed"], r["skipped"]), (1, 1))
        self.assertIn("ok", r["logs"][0])
        self.once("-t", "unknown", status=1)

    def test_collect_failures(self):
        self.test.write_text(
            IMPORT
            + """
        test("yes",()=>expect(1).toBe(1))
        test("bad value",()=>expect(1).toBe(2))
        test("reject",async()=>{throw Error('rejected')})
        """
        )
        r = self.once(status=1)
        self.assertEqual((r["passed"], r["failed"]), (1, 2))
        self.assertIn("expected 1 toBe 2", r["errors"][0])
        self.assertIn("rejected", r["errors"][1])

    def test_no_false_success(self):
        self.once(status=1)
        for code in [
            'test("never",()=>new Promise(()=>{}))',
            'test("forgot",()=>{Promise.reject("bad")})',
            'test("callback",(done)=>done())',
            'test("oops",()=>expect(1).unsupported())',
            'import "./missing"; test("ok",()=>{})',
            'test("bad",()=>{',
            'test.skip("skipped")',
            "",
        ]:
            with self.subTest(code=code):
                self.test.write_text(IMPORT + code)
                self.assertGreater(self.once(status=1)["failed"], 0)

    def test_nested_import_recompile_and_repair(self):
        self.test.write_text(
            IMPORT
            + 'import {value} from "./mid"; test("value",()=>expect(value).toBe(7))'
        )
        mid = self.root / "mid.ts"
        mid.write_text('export {value} from "./math"')
        self.src.write_text("export const value = 7")
        read = self.start("--hot", "--stdin")
        self.assertEqual(read()["compiled"], 3)
        self.assertEqual(read()["compiled"], 0)
        self.src.write_text("export const value = 8")
        r = read()
        self.assertEqual((r["compiled"], r["failed"]), (1, 1))
        self.src.write_text("export const invalid =")
        self.assertEqual(read()["failed"], 1)
        self.src.unlink()
        self.assertEqual(read()["failed"], 1)
        self.src.write_text("export const value = 7")
        self.assertEqual(read()["passed"], 1)
        mid.write_text("export const value = 7")
        self.assertEqual(read()["passed"], 1)
        self.src.write_text("invalid code")
        self.assertEqual(read()["rebuilt"], 0)

    def test_watch_edits_and_recovery(self):
        self.test.write_text(
            IMPORT + 'import {n} from "./math"; test("n",()=>expect(n).toBe(3))'
        )
        self.src.write_text("export const n = 3")
        read = self.start("--watch", "--hot")
        self.assertEqual(read()["passed"], 1)
        for code, failures in [
            ("export const n = 4", 1),
            ("export const n =", 1),
            ("export const n = 3", 0),
        ]:
            tmp = self.root / "next"
            tmp.write_text(code)
            tmp.replace(self.src)
            r = read()
            self.assertEqual(r["failed"], failures, r)

    def test_parallel_isolation_and_discovery(self):
        for i in range(12):
            (self.root / f"file{i}.spec.js").write_text("""
              test('isolated',()=>{expect(globalThis.shared).toBeUndefined(); globalThis.shared = 1})
            """)
        read = self.start("--stdin")
        for _ in range(3):
            self.assertEqual(read()["passed"], 12)
        self.test.write_text('test("new",()=>{})')
        self.assertEqual(read()["passed"], 13)
        self.test.unlink()
        self.assertEqual(read()["passed"], 12)

    def test_pooled_files_keep_fresh_realms_and_report_in_order(self):
        (self.root / "state.ts").write_text("export const state = {runs: 0}")
        # Cross both the small-group threshold and multiple VM retirements.
        for i in range(24):
            (self.root / f"{i:02}.test.ts").write_text(f"""
              import {{state}} from "./state"
              test("fresh", async () => {{
                await Promise.resolve()
                expect(globalThis.visited).toBeUndefined()
                expect(Object.prototype.visited).toBeUndefined()
                expect(++state.runs).toBe(1)
                globalThis.visited = Object.prototype.visited = true
                console.log("ran {i}")
                expect({i}).not.toBe(7)
              }})
            """)
        for flags in (("--serial",), ()):
            with self.subTest(flags=flags):
                r = self.once("--native", *flags, ".", status=1)
                self.assertEqual((r["files"], r["passed"], r["failed"], r["skipped"]),
                                 (24, 23, 1, 0), r)
                self.assertEqual(len(r["errors"]), 1, r)
                self.assertIn("07.test.ts > fresh", r["errors"][0])
                self.assertEqual([line.split(" > ")[-1] for line in r["logs"]],
                                 [f"ran {i}" for i in range(24)])

    def test_fresh_reruns_switch_files_after_failures(self):
        read = self.start("--native", "--stdin")
        clean = """
          test("isolated", async () => {
            await Promise.resolve();
            expect(globalThis.leak).toBeUndefined();
            expect(Object.prototype.leak).toBeUndefined();
            globalThis.leak = 1;
            Object.prototype.leak = 1;
            console.log("ran");
          });
        """
        self.test.write_text(clean + 'test("bad", () => { throw Error("wrong") })')
        result = read()
        self.assertEqual((result["passed"], result["failed"]), (1, 1), result)
        self.assertIn("wrong", result["errors"][0])
        self.test.write_text("import './missing';" + clean)
        self.assertIn("Cannot resolve", read()["errors"][0])
        self.test.unlink()
        self.assertIn("No runnable tests", read()["errors"][0])
        other = self.root / "other.test.ts"
        other.write_text('import "./math";' + clean)
        self.src.write_text('console.log("dependency")')
        for expected in [2, 0, 0]:
            result = read()
            self.assertEqual(
                (result["passed"], result["failed"], result["compiled"]),
                (1, 0, expected),
                result,
            )
            self.assertEqual([s.split(" > ")[-1] for s in result["logs"]], ["dependency", "ran"])
        other.write_text('test("detached", () => { Promise.reject("oops") })')
        self.assertIn("Unhandled promise rejection", read()["errors"][0])
        other.write_text(clean)
        self.assertEqual(read()["passed"], 1)

    def test_fresh_pipelined_requests_and_eof(self):
        self.test.write_text(
            'test("fresh", () => { expect(globalThis.visited).toBeUndefined();'
            'globalThis.visited = true; console.log("executed") })'
        )
        count = 32
        proc = sp.run(
            [BIN, "--native", "--json", "--stdin"], cwd=self.root, text=True,
            input="\n" * count, capture_output=True, timeout=15, check=True,
        )
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(rows), count)
        for i, row in enumerate(rows):
            self.assertEqual(
                (row["engine"], row["passed"], row["failed"], row["compiled"]),
                ("blood", 1, 0, int(i == 0)), row,
            )
            self.assertEqual(len(row["logs"]), 1)
            self.assertTrue(row["logs"][0].endswith(" > executed"))

    def test_hot_runs_repeat_instead_of_caching_verdicts(self):
        self.test.write_text(
            'test("fresh",()=>{globalThis.n=(globalThis.n??0)+1; expect(globalThis.n).toBe(1)})'
        )
        read = self.start("--stdin", "--hot")
        self.assertEqual(read()["passed"], 1)
        self.assertEqual(read()["failed"], 1)

    def test_esm_and_cyclic_imports(self):
        self.test.write_text(
            IMPORT + 'import {a} from "./a.js"; it("cycle",()=>expect(a()).toBe(3))'
        )
        (self.root / "a.ts").write_text(
            'import {b} from "./b"; export function one(){return 1}; export function a(){return b()+1}'
        )
        (self.root / "b.ts").write_text(
            'import {one} from "./a"; export function b(){return one()+1}'
        )
        self.assertEqual(self.once()["passed"], 1)

    def test_reject_dom_environment(self):
        self.test.write_text(
            "// @vitest-environment happy-dom\n" + IMPORT + 'it("dom",()=>{})'
        )
        self.assertIn("DOM", self.once(status=1)["errors"][0])

    def test_local_package_and_json(self):
        package = self.root / "node_modules" / "pkg"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"main":"index.js"}')
        (package / "index.js").write_text("module.exports = 42")
        (self.root / "data.json").write_text('{"n":42}')
        self.test.write_text(
            IMPORT
            + 'import val from "pkg"; import data from "./data.json"; it("json",()=>expect(val).toBe(data.n))'
        )
        self.assertEqual(self.once()["passed"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
