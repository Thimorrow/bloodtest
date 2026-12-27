"""Classic for headers in the Blood interpreter, test engine and JS emitter."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ForDeclarations(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        packed = self.root / "packed.mjs"
        self.cli(ROOT / "bloodpack", entry, "-o", packed)
        for binary in (ROOT / "bloodjs", ROOT / "bloodrun", NODE):
            if binary:
                with self.subTest(binary=binary):
                    self.assertEqual(self.cli(binary, entry).stdout, expected)
        if NODE:
            self.assertEqual(self.cli(NODE, packed).stdout, expected)

    def test_header_body_and_update_closures_shadow_import(self):
        (self.root / "limit.mjs").write_text("export const limit = 42;")
        self.compare("""
            import {limit as len} from "./limit.mjs";
            const items = [1,2,3], bodies = [], steps = [];
            let save;
            for (let i=0, len=items.length, k=1, initial=()=>[i,len,k].join();
                 i<len; steps.push(()=>[i,len,k].join()), i++, k+=2) {
                save = initial;
                bodies.push(()=>[i,len,k].join());
                if (i===1) continue;
                k++;
            }
            console.log(save(), bodies.map(f=>f()).join("|"), steps.map(f=>f()).join("|"));
            console.log(len, typeof i, typeof k, typeof initial);
        """, "0,3,1 0,3,2|1,3,4|2,3,7 1,3,4|2,3,7|3,3,9\n42 undefined undefined undefined\n")

    def test_indexed_scope_copies_all_bindings_in_order(self):
        self.compare("""
            const reads = [];
            for (let i=0, a=1, b=2, c=3, d=4, e=5, f=6, g=7, h=8, j=9, k=10, l=11, m=12;
                 i<3; i++, a++, f+=2, m--) {
                reads.push(()=>[i,a,b,c,d,e,f,g,h,j,k,l,m].join());
            }
            console.log(reads.map(read=>read()).join("|"));
        """, "0,1,2,3,4,5,6,7,8,9,10,11,12|1,2,2,3,4,5,8,7,8,9,10,11,11|2,3,2,3,4,5,10,7,8,9,10,11,10\n")

    def test_order_uninitialized_let_shadowing_and_const(self):
        self.compare("""
            let calls = 0;
            function next() { return ++calls; }
            for (let value, i=next(), end=i+next(); i<end; ++i) {
                console.log(value, i, end);
                value = i;
                { const end = 7; console.log(end); }
            }
            let count = 0;
            for (const a=next(), b=a+next(); count<2; ++count) console.log(a, b);
            console.log(calls, typeof a, typeof b, typeof end);
        """, "undefined 1 3\n7\n1 2 3\n7\n3 7\n3 7\n4 undefined undefined undefined\n")

    def test_all_names_reserved_before_initialization_and_const_write(self):
        self.compare("""
            const len = 42;
            function report(e) { console.log(e.name, e instanceof ReferenceError); }
            try { for (let i=len, len=3; false;) {} } catch (e) { report(e); }
            try { for (let i=0, len=typeof len; false;) {} } catch (e) { report(e); }
            try { for (let read=()=>len, i=read(), len=2; false;) {} } catch (e) { report(e); }
            try { for (let i=(len=2), len=1; false;) {} } catch (e) { report(e); }
            try { for (let i=len++, len=1; false;) {} } catch (e) { report(e); }
            try { for (const i=0, len=1; i<len; len++) {} } catch (e) { report(e); }
            console.log(len, typeof i);
        """, "ReferenceError true\n" * 5 + "TypeError false\n42 undefined\n")

    def test_invalid_headers_are_early_errors(self):
        for source, error in (
            ("for(let i=0, n=1, n=2; false;) {}", "Duplicate declaration 'n'"),
            ("for(const i=0, i=1; false;) {}", "Duplicate declaration 'i'"),
            ("for(let i=0, n=1; false;) { if(false) {var n;} }", "Duplicate declaration 'n'"),
            ("for(const i=0, n; false;) {}", "Expected '='"),
        ):
            with self.subTest(source=source):
                entry = self.root / "bad.mjs"
                entry.write_text("console.log('ran'); if (false) { " + source + " }")
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, entry, status=1).stderr)
                for args in (("bloodjs", entry), ("bloodpack", entry, "-o", "bad-out.mjs")):
                    proc = self.cli(ROOT / args[0], *args[1:], status=1)
                    self.assertIn(error, proc.stderr)
                    self.assertNotIn("ran", proc.stdout)

    def test_yield_with_multiple_bindings_works(self):
        source = "function* f(){for(let i=0, n=2; i<n; i++) {yield i;}} console.log([...f()].join(','));"
        proc = self.cli(ROOT / "bloodjs", "-e", source, status=0)
        self.assertEqual(proc.stdout.strip(), "0,1")

    def test_await_in_initializers_body_and_step(self):
        helper = """
            async function errors() {
                const len=20, out=[];
                try {
                    for (let i=await Promise.resolve(0), j=len, len=3; false;) {}
                } catch(e) { out.push(e.name); }
                try {
                    for (let i=await Promise.reject("stop"), j=out.push("wrong"); false;) {}
                } catch(e) { out.push(e); }
                try {
                    for (const a=await Promise.resolve(0), b=1; a<b; b++) { await Promise.resolve(); }
                } catch(e) { out.push(e.name); }
                return out;
            }
            async function run() {
                const out = [];
                for (let i=await Promise.resolve(0), cap=await Promise.resolve(3), n=i+1;
                     i<cap; i++, n+=await Promise.resolve(10)) {
                    await Promise.resolve();
                    out.push(()=>i+":"+n+":"+cap);
                    if (i===1) continue;
                    n+=1;
                }
                return out.map(f=>f());
            }
        """
        if NODE:
            oracle = self.root / "oracle.mjs"
            oracle.write_text(helper + "console.log((await errors()).join(), (await run()).join());")
            self.assertEqual(self.cli(NODE, oracle).stdout, "ReferenceError,stop,TypeError 0:2:3,1:12:3,2:23:3\n")
        case = self.root / "loop.test.js"
        test = """
            test("capture", async () => {
                expect(await errors()).toEqual(["ReferenceError", "stop", "TypeError"]);
                expect(await run()).toEqual(["0:2:3","1:12:3","2:23:3"]);
            });
        """
        for limit in (3, 2, 3):
            case.write_text('import { test, expect } from "vitest";\n'
                            + helper.replace("resolve(3)", f"resolve({limit})") + test)
            failed = int(limit != 3)
            for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, limit=limit):
                    proc = self.cli(ROOT / binary, mode, "--json", case, status=failed)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, 1 - failed, failed, 0], report,
                    )
                    self.assertEqual(len(report["errors"]), failed, report)
                    if failed:
                        self.assertIn("2:23:3", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
