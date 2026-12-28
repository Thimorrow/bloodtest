"""Exact BigInt operators on synthetic counters, flag masks and event IDs."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class BigIntOperators(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "counters.test.mjs"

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

    def test_signed_arithmetic_and_remainder(self):
        self.compare("""
            const values=["0","1","-1","17","-17","9007199254740993","-18446744073709551617",
                "340282366920938463463374607431768211455"].map(BigInt);
            const out=[];
            for(const x of values){
                for(const y of values){
                    const row=[x+y,x-y,x*y,-x];
                    if(y) row.push(x/y,x%y);
                    out.push(row.map(n=>[typeof n,String(n)]));
                }
            }
            return out;
        """)

    def test_comparisons_and_exact_identity(self):
        self.compare("""
            const ids=["-9007199254740993","-9007199254740992","-10","-2","0","1","9","10",
                "9007199254740992","9007199254740993","0x20000000000001"].map(BigInt);
            return ids.map(a=>ids.map(b=>[a<b,a<=b,a>b,a>=b,a==b,a!=b,a===b,a!==b]));
        """)

    def test_masks_and_signed_shifts(self):
        self.compare("""
            const one=BigInt(1);
            let mask=one<<BigInt(97);
            mask|=one<<BigInt(63);
            mask^=BigInt(5);
            mask&=~one;
            const out=[String(mask)];
            for(const x of [mask,-mask,BigInt(0),BigInt(-1),BigInt(-5),BigInt("0xffffffffffffffff")]){
                out.push([x&mask,x|mask,x^mask,~x].map(String));
                for(const n of [-131,-64,-2,-1,0,1,2,31,32,63,64,65,129]){
                    const count=BigInt(n);
                    out.push([x<<count,x>>count].map(String));
                }
            }
            const huge=BigInt("184467440737095516170");
            out.push([mask>>huge,(-mask)>>huge,mask<<(-huge),BigInt(0)<<huge].map(String));
            return out;
        """)

    def test_power_and_id_fields(self):
        self.compare("""
            const vals=[];
            for(const x of [BigInt(-3),BigInt(0),BigInt(2),BigInt(10)]){
                for(const n of [0,1,2,3,17,65,129]) vals.push(String(x**BigInt(n)));
            }
            for(const y of [BigInt("18446744073709551617"),BigInt("18446744073709551618")]){
                for(const x of [BigInt(-1),BigInt(0),BigInt(1)]) vals.push(String(x**y));
            }
            const sequence=BigInt("0x1234567890abcdef");
            let id=BigInt("12345678901234567890");
            id<<=BigInt(64);
            id|=sequence;
            vals.push(String(id),String(id&BigInt("0xffffffffffffffff")));
            id>>=BigInt(64);
            vals.push(String(id));
            return vals;
        """)

    def test_counter_updates_and_reference_order(self):
        self.compare("""
            const log=[];
            let value=BigInt("9007199254740992");
            const record={get count(){log.push("read");return value},
                set count(x){log.push("write");value=x}};
            function key(){log.push("key");return "count"}
            const before=record[key()]++;
            const after=++record[key()];
            record[key()]--;
            const remaining=--record[key()];
            let n=BigInt(0);
            const limit=BigInt(12);
            while(n<limit) n++;
            n+=BigInt(2); n-=BigInt(5); n*=BigInt(-2);
            n/=BigInt(4); n%=BigInt(3); n**=BigInt(3);
            let numeric="4";
            const old=numeric++;
            return [log,[before,after,remaining,value,n].map(String),typeof n,
                typeof old,old,numeric,"id:"+after,before+" events"];
        """)

    def test_js_errors_and_atomic_assignment(self):
        self.compare("""
            let a=BigInt("9007199254740993");
            const zero=BigInt(0);
            const errors=[()=>a/zero,()=>a%zero,()=>a**BigInt(-1),()=>a>>>zero,()=>+a,
                ()=>a+1,()=>1-a,()=>a*true,()=>null/a,()=>a%1,()=>a**2,()=>1<<a,()=>a>>1,
                ()=>a&1,()=>1|a,()=>a^0,()=>a-undefined,()=>a*"2",()=>{a+=1},()=>{a/=zero}];
            return [errors.map(fn=>{
                try {fn();return "ok"} catch(e){return [e.name,e instanceof TypeError,e instanceof RangeError]}
            }),String(a),a===9007199254740992,a!==null];
        """)

    def test_fatal_bounds_and_unsupported_comparisons(self):
        for code, expected in (
            ('BigInt(1)<<BigInt("18446744073709551616")', "BigInt size limit"),
            ('BigInt(1)>>BigInt("-18446744073709551616")', "BigInt size limit"),
            ('BigInt(2)**BigInt("18446744073709551616")', "BigInt size limit"),
            ('BigInt(2)**BigInt(65536)', "BigInt size limit"),
            ('BigInt("9".repeat(30000))+BigInt(1)', "BigInt size limit"),
            ('BigInt(1)<<BigInt(50000)', "execution limit"),
            ('const a=BigInt("9".repeat(300));for(let i=0;i<500;i++) a*a', "execution limit"),
            ('const a=BigInt(1);const pad="x".repeat(16700000);for(let i=0;i<500;i++) a+a', "allocation limit"),
        ):
            self.entry.write_text("try {" + code + ";} catch(e) {}")
            for tool in ("bloodjs", "bloodrun"):
                with self.subTest(tool=tool, code=code):
                    self.assertIn(expected, self.cli(tool, status=1).stderr)

    def test_mixed_bigint_comparisons(self):
        self.compare("""
            const out = [
                BigInt(1) < 2, BigInt(2) < 2, BigInt(2) <= 2, BigInt(2) > 1.5, BigInt(1) < 1.5,
                1.5 < BigInt(2), 1.5 > BigInt(2), -1.5 > BigInt(-2), -1.5 < BigInt(-1),
                BigInt(1) < Infinity, BigInt(1) > -Infinity, BigInt(1) < NaN, BigInt(1) >= NaN,
                BigInt("1000000000000000000000") > 1e20, BigInt("1000000000000000000000") < 1e22,
                BigInt(1) == 1, BigInt(1) == 1.0, BigInt(1) == 1.5, BigInt(1) != 2,
                BigInt(0) == false, BigInt(1) == true, BigInt(1) == "1", BigInt(16) == "0x10",
                BigInt(0) == "", BigInt(1) == "1.5", BigInt(1) == "abc",
                BigInt(1) < "2", BigInt(1) < "1.5", BigInt(1) < null, BigInt(0) <= null,
                BigInt(1) < undefined, BigInt(1) >= undefined, BigInt(1) == null, BigInt(0) == undefined,
            ];
            return out;
        """)

    def test_async_counter_failure_and_repair(self):
        code = """
            import {test,expect} from "vitest";
            test("event counter",async ()=>{
                let id=BigInt("0x1fffffffffffff");
                id+=await Promise.resolve(BigInt(INPUT));
                const mask=~(await Promise.resolve(BigInt(255)));
                const high=(await Promise.resolve(id))&mask;
                expect(typeof id).toBe("bigint");
                expect(high.toString()).toBe("9007199254740992");
                expect(id).toBe(BigInt("9007199254740993"));
                expect(-(await Promise.resolve(id))).toBe(BigInt("-9007199254740993"));
            });
        """
        for sample, failed in (("2", 0), ("1", 1), ("2", 0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, sample=sample):
                    report = json.loads(self.cli(tool, flag, "--json", status=failed).stdout)
                    self.assertEqual(report["engine"], "bloodjs")
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1-failed, failed, 0))
                    if failed:
                        self.assertIn("event counter", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
