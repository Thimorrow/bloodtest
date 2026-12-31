"""Self-contained array callback checks for both standalone BloodJS CLIs."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ArrayCallbacks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "callbacks.test.mjs"

    def cli(self, tool, *flags, status=0):
        run = subprocess.run([ROOT / tool, *flags, self.entry], cwd=self.entry.parent,
                             env={**os.environ, "PATH": ""}, capture_output=True, text=True, timeout=12)
        self.assertEqual(run.returncode, status, run)
        return run

    def compare(self, body):
        if not NODE:
            self.skipTest("Node needed for differential check")
        self.entry.write_text("function run(){\n" + body + "\n}\nconsole.log(JSON.stringify(run()));")
        expected = json.loads(self.cli(NODE).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool).stdout), expected)

    def test_unbound_converters_and_radix(self):
        self.compare(r"""
            const convert = Number;
            const values = [" 3 ", "-0", "", "0x10", "0b11", "no", null, true, false, undefined, [], [2], {}];
            const digits = ["10","11","11","10","19","23"];
            const nums = values.map(convert);
            return [nums, nums.map(Number.isNaN), Object.is(nums[1],-0), values.map(String),
                    values.map(Boolean), values.filter(Boolean), digits.map(parseInt),
                    digits.map(Number.parseInt), digits.map(parseInt).map(Number.isNaN),
                    ["3.5kg","-1.5e2x"].map(parseFloat), [1,2].map(Array),
                    ["4","5"]["map"](Number, null, 42), ["12","23"].map(BigInt).map(String),
                    ["a","b"].map(Symbol).map(String), ["a","b"].map(Symbol.for).map(Symbol.keyFor)];
        """)

    def test_predicates_search_flatten_and_math(self):
        self.compare("""
            const mixed = [0,"3",false,2.5,null,-3,[],[9]];
            return [mixed.filter(Number.isInteger), mixed.filter(Array.isArray),
                    mixed.find(Number.isFinite), mixed.findIndex(Boolean),
                    mixed.findLast(Number.isInteger), mixed.findLastIndex(Array.isArray),
                    mixed.some(Array.isArray), mixed.every(Boolean), ["1","7"].flatMap(Number),
                    [-2,0,3].map(Math.abs), [2,3,4].map(Math.pow), [1,2].map(Math.max),
                    [65,66].map(String.fromCharCode), ["[1,2]","[3]"].flatMap(JSON.parse),
                    [{a:1},{b:2,c:3}].map(Object.keys), [0,1,3].map(Object.is)];
        """)

    def test_receivers_order_and_argument_counts(self):
        self.compare("""
            const src = [2,3,4], ctx = {factor:5}, seen = [];
            function visit(...args) {
                seen.push([this === ctx,args.length,args[0],args[1],args[2] === src]);
                return args[0] * this.factor;
            }
            const owner = {factor:7, run(){return src.map(x=>x*this.factor,ctx)}};
            const out = src.map(visit,ctx,99);
            const each = src.forEach(visit,ctx);
            const from = Array.from(src,visit,ctx);
            const bound = src.map(visit.bind(ctx),{factor:1});
            const total = src.reduceRight(function(...args){
                seen.push([args.length,args[0],args[1],args[2],args[3] === src]);
                return args[0]+args[1];
            },0);
            return [out,each,from,bound,owner.run(),seen,total,src.reduce(Number),src.reduceRight(String),
                    Array.from(["10","11","11"], parseInt),Array.from(src,undefined,ctx),
                    src.map(function(){return this === false},false),src.map(Number, ctx)];
        """)

    def test_borrowed_methods_holes_and_live_reads(self):
        self.compare("""
            const obj = {length:4,0:"2",2:"3",3:"4"};
            const mapped = Array.prototype.map.call(obj,Number);
            const filtered = Array.prototype.filter.call(obj,Boolean);
            const seen = [];
            Array.prototype.forEach.call(obj,function(v,i,s){
                seen.push([v,i,s===obj,this.tag]);
                if (i===0) { s[2]="8"; s[4]="10"; s.length=5; }
            },{tag:"row"});
            const like = {get length(){return 2},1:"8"};
            Object.defineProperty(like,"0",{get(){return "6"}});
            const sparse = new Array(3);
            sparse[1] = "3";
            return [mapped,1 in mapped,filtered,seen,Array.from(like,Number),
                    sparse.map(Number),sparse.findIndex(x=>x===undefined),
                    sparse.reduceRight(Number),Array.prototype.map.call(new Uint8Array([3,4]),String),
                    Array.prototype.map.call("123",Number),Array.prototype.map.call("aé",String)];
        """)

    def test_invalid_callbacks_receivers_and_exception_order(self):
        self.compare("""
            const events = [];
            function check(f) {
                try { f(); events.push("ok"); } catch(e) { events.push(e.name); }
            }
            check(()=>[].map());
            check(()=>[].filter(null));
            check(()=>[].forEach(Math));
            check(()=>[].some(JSON));
            check(()=>[].every(Array.prototype));
            check(()=>[].reduce({},1));
            check(()=>[].reduce(Number));
            check(()=>Array.from({get length(){events.push("bad read");return 0}},false));
            check(()=>Array.prototype.map.call({get length(){events.push("length");return 0}},null));
            check(()=>Array.prototype.map.call(null,Number));
            const m = [].map;
            check(()=>m(Number));
            check(()=>[1].map(m));
            check(()=>[Symbol("a")].map(Number));
            check(()=>["bad"].map(JSON.parse));
            const fmt = new Intl.NumberFormat("en-US");
            check(()=>[1].map(fmt.formatToParts));
            check(()=>[1].map(fmt.formatToParts,fmt));
            const entries = [{valueOf(){events.push("first"); return 2}},
                             {valueOf(){events.push("throw"); throw new Error("stop")}},
                             {valueOf(){events.push("late"); return 3}}];
            check(()=>entries.some(Number));
            check(()=>entries.map(Number));
            check(()=>entries.forEach(Number));
            return events;
        """)

    def test_builtins_receive_all_arguments_and_validate_receivers(self):
        self.entry.write_text("""
            [7,8].forEach(console.log);
            const hex = Uint8Array.prototype.toHex;
            try { [1].map(hex); } catch(e) { console.log(e.name); }
            console.log([1,2].map(hex,new Uint8Array([10,255])).join(","));
            console.log([0,0,0].sort(Number).join(","));
        """)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool).stdout, "7 0 [7, 8]\n8 1 [7, 8]\nTypeError\n0aff,0aff\n0,0,0\n")

    def test_borrowed_methods_enforce_budgets(self):
        for method, limit in (("map", "length limit"), ("forEach", "execution limit")):
            self.entry.write_text("try { Array.prototype." + method +
                                  ".call({length:400000000},Number); } catch(e) {}")
            for tool in ("bloodjs", "bloodrun"):
                with self.subTest(method=method, tool=tool):
                    self.assertIn(limit, self.cli(tool, status=1).stderr)

    def test_native_callbacks_stay_bounded(self):
        for source in ("function f(){return [1].map(f)} f()",
                       "function f(){return Array.from([1],f)} f()",
                       "const obj = {valueOf(){return Number(obj)}}; [obj].map(Number)",
                       "const obj = {toString(){return String(obj)}}; [obj].map(String)"):
            self.entry.write_text("try {" + source + ";} catch(e) { if (e instanceof RangeError) throw e; }")
            for tool in ("bloodjs", "bloodrun"):
                with self.subTest(source=source, tool=tool):
                    self.assertIn("Maximum call stack size exceeded", self.cli(tool, status=1).stderr)

    def test_radix_rounding_once_and_invalid_trailing_digits(self):
        self.compare("""
            const strings = ["0x200000000000011", "0x1000000000000081",
                "0x1000001000000081", "0x1000001000000080", "0x100000100000007f",
                "0b1"+"0".repeat(52)+"11", "0o20000000000000000011",
                "0x"+"f".repeat(256), "0x"+"f".repeat(300)+"z",
                "0b"+"0".repeat(1100)+"1", "0o"+"7".repeat(400)+"8"];
            const n = strings.map(Number);
            return [n.map(String), n.map(Number.isNaN), n.map(Boolean),
                    Array.from(new Float32Array(strings),String)];
        """)

    def test_borrowed_to_length_and_invalid_argument_order(self):
        self.compare("""
            const seen = [];
            const source = {0:"3",1:"5",length:{valueOf(){seen.push("length");return 2.9}}};
            function check(f) {try {seen.push(f())} catch(e) {seen.push(e.name)}}
            check(()=>Array.prototype.map.call(source,Number));
            check(()=>Array.prototype.filter.call(source,Boolean));
            check(()=>Array.prototype.map.call({length:Infinity},null));
            check(()=>Array.prototype.map.call({length:Infinity},Number));
            check(()=>Array.prototype.some.call({length:Infinity,0:1},Boolean));
            check(()=>Array.prototype.map.call({length:Symbol()},Boolean));
            check(()=>Array.from({length:Symbol()},String));
            check(()=>Array.prototype.map.call(undefined,Number));
            check(()=>Array.prototype.map.call(3,Number));
            check(()=>Array.prototype.map.call(new DataView(new ArrayBuffer(2)),Boolean));
            check(()=>Array.prototype.map.call(function(a,b){},String));
            check(()=>Array.prototype.map(Number));
            check(()=>Array.prototype.map.call(/a/,Number));
            return seen;
        """)

    def test_typed_values_and_live_iterators(self):
        self.compare("""
            const values = [new Float32Array(), new Float32Array([-0]),
                new Float32Array([0.25]),new Uint8Array([9]),new Uint8Array([1,2])];
            const data = new Float32Array([1,2,3]);
            const it = data.values();
            const first = it.next().value;
            const rest = Array.from(it,(x,i)=>{data[2]=7;return x+i});
            return [values.map(Number),values.map(Boolean),Object.is(Number(values[1]),-0),
                    first,rest,it.next().done,Array.from(data.entries(),String)];
        """)

    def test_nested_sparse_map_reserves_output_before_callback(self):
        self.entry.write_text("""
            const src = {length:150000,0:1};
            let calls=0;
            function f() {
                calls++;
                if (calls>2) throw new Error("unexpected reentry");
                return Array.prototype.map.call(src,f);
            }
            try { Array.prototype.map.call(src,f); } catch(e) {}
        """)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertIn("Array length limit", self.cli(tool, status=1).stderr)

    def test_import_failure_then_repair(self):
        body = """
            import {test,expect} from "vitest";
            test("import quantities",()=>{
                const fields = ["2","","INPUT","3"];
                const quantities = fields.filter(Boolean).map(Number);
                expect(quantities).toEqual([2,5,3]);
                expect(quantities.every(Number.isFinite)).toBe(true);
            });
            test("radix and callback count",()=>{
                expect(["10","11","11"].map(parseInt).map(String)).toEqual(["10","NaN","3"]);
                const log = [];
                [1,2].forEach(function(...args){this.push(args.length)},log);
                expect(log).toEqual([3,3]);
            });
        """
        for sample, failed in (("5", 0), ("x", 1), ("5", 0)):
            self.entry.write_text(body.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(sample=sample, tool=tool):
                    run = self.cli(tool, flag, "--json", status=failed)
                    report = json.loads(run.stdout)
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2-failed, failed, 0))
                    if failed:
                        self.assertIn("import quantities", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
