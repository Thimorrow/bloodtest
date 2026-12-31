"""Synthetic unsigned word storage checks for standalone BloodJS."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Uint32Arrays(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "words.test.mjs"

    def cli(self, tool, *flags, status=0):
        run = subprocess.run([ROOT / tool, *flags, self.entry], cwd=self.entry.parent,
                             env={**os.environ, "PATH": ""}, capture_output=True, text=True, timeout=12)
        self.assertEqual(run.returncode, status, run)
        return run

    def compare(self, body):
        if not NODE:
            self.skipTest("Node needed for differential check")
        self.entry.write_text('import {Buffer} from "node:buffer";\nfunction run(){\n' + body +
                              '\n}\nconsole.log(JSON.stringify(run()));')
        expected = json.loads(self.cli(NODE).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool).stdout), expected)

    def test_unsigned_conversion_and_indexed_updates(self):
        self.compare("""
            const Words = Uint32Array;
            const a = new Words([-1,-1.9,-0,0,1.9,2147483648,4294967295,4294967296,4294967297,
                -4294967297,9007199254740991,1e40,NaN,Infinity,-Infinity,true,null,undefined,"0xff"," -3.5 "]);
            const initial = new Words(a);
            a[0]++; a[1] += 3; a[2] = 1 << 31; a[3] = ~1; a[4] = a[2] >>> 2;
            a[-1]=4; a[100]=3; a["-0"]=2; a[0.5]=1;
            return [[...initial],[...a],a.buffer!==initial.buffer,Object.is(initial[2],-0),
                a[100]===undefined,a[-1]===undefined,a["-0"]===undefined,a[0.5]===undefined,
                a.constructor===Words,a.constructor.name,Words.BYTES_PER_ELEMENT,a.BYTES_PER_ELEMENT,
                a.length,a.byteLength,a.byteOffset,a instanceof Words,a instanceof Float32Array,
                a instanceof Uint8Array,new Float32Array(4) instanceof Words,ArrayBuffer.isView(a),
                new Words().length,new Words("3.9").length,new Words(null).length];
        """)

    def test_shared_storage_and_slice(self):
        self.compare("""
            const buf=new ArrayBuffer(21);
            const a=new Uint32Array(buf,4,4);
            const bytes=new Uint8Array(buf);
            const floats=new Float32Array(buf,4,4);
            a.set([0x10203040,0x3f800000,0x80000000,0xffffffff]);
            const original=[...bytes];
            const one=floats[1];
            const middle=a.subarray(-3,-1);
            const saved=middle.slice();
            const low=Buffer.from(a);
            const alias=Buffer.from(buf,4,4);
            alias[0]=255; bytes[9]=1; floats[2]=-0.5;
            const before=[...middle];
            const same=middle.fill(-3.5,-1,Infinity)===middle;
            return [original,one,before,same,[...a],[...saved],saved.byteOffset,saved.buffer!==buf,
                middle.buffer===buf,middle.byteOffset,middle.byteLength,middle.length,
                a.subarray(3,1).byteOffset,a.subarray(9).length,Array.from(a.slice(-4,-1)),
                [...low],Array.from(new Uint8Array(a)),Buffer.byteLength(a),Buffer.isBuffer(a),
                Object.entries(middle),Object.hasOwn(middle,2),1 in middle,2 in middle,"fill" in middle];
        """)

    def test_iterables_and_array_like(self):
        self.compare("""
            function* samples(){yield -1;yield 1.9;yield 7;}
            const a=new Uint32Array(samples());
            const it=a.values();
            const first=it.next().value;
            a[1]=20;
            const second=it.next().value;
            const rest=new Uint32Array(it);
            const set=new Uint32Array(new Set([2,3,2,4]));
            const [head,...tail]=set;
            let sum=0;
            for(const x of a) sum+=x;
            const b=new Uint32Array({length:4,0:"0x11",2:-2,3:true});
            return [first,second,[...rest],it.next().done,head,tail,sum,[...a.keys()],
                [...a.entries()],Array.from(a.values()),[...b],Object.keys(a),Array.from(a,(x,i)=>x+i),
                [...new Uint32Array(new Uint8Array([5,255]))],[...new Uint32Array(new DataView(a.buffer))]];
        """)

    def test_overlapping_set_and_cross_type_conversion(self):
        self.compare("""
            const a=new Uint32Array([1,2,3,4,5,6]);
            const ret=a.set(a.subarray(0,4),1);
            const right=[...a];
            a.set(a.subarray(1,5),0);
            const left=[...a];
            const bytes=new Uint8Array(a.buffer);
            bytes.set([7,8,9,10,11,12]);
            a.set(bytes.subarray(0,6));
            const widened=[...a];
            bytes.set(a,5);
            const narrow=[...bytes];
            const floats=new Float32Array(a.buffer);
            floats.set([-2.5,0,1.9,NaN,Infinity,10]);
            a.set(floats.subarray(0,5),1);
            const converted=[...a];
            floats.set(a.subarray(1,6));
            return [ret===undefined,right,left,widened,narrow,converted,[...floats],
                [...new Float32Array(new Uint32Array([0xffffffff,0x80000001]))]];
        """)

    def test_coercion_order_and_partial_writes(self):
        self.compare("""
            const log=[];
            function arg(n){return {valueOf(){log.push(n);return n}}}
            const a=new Uint32Array(4);
            a.fill(arg(-1),arg(1.7),arg(4));
            a[0]=arg(9); a[10]=arg(11);
            const copy=a.slice(arg(0),arg(2));
            const part=a.subarray(arg(-3),arg(-1));
            const input=[{valueOf(){input[1]=42;return -7}},3];
            const snapshot=new Uint32Array(input);
            input[1]=9;
            a.set(input,arg(1));
            const live=[...a];
            try {a.set([5,Symbol(),3])} catch(e) {log.push(e.name)}
            try {a.set([7,7,7,7,7])} catch(e) {log.push(e.name)}
            return [log,[...copy],[...part],[...snapshot],live,[...a]];
        """)

    def test_alignment_and_set_order(self):
        self.compare("""
            const log=[];
            const buf=new ArrayBuffer(16);
            const a=new Uint32Array(buf);
            function arg(n){return {valueOf(){log.push(n);return n}}}
            const src={get length(){log.push("len");return 1},0:arg(19)};
            function check(fn){try{fn()}catch(e){log.push(e.name)}}
            check(()=>new Uint32Array(buf,arg(1),arg(7)));
            check(()=>new Uint32Array(buf,arg(20),arg(8)));
            check(()=>a.set(src,arg(-1)));
            check(()=>a.set(src,arg(Infinity)));
            check(()=>a.set(src,arg(1.8)));
            const before=[...a];
            a.fill(-1,-Infinity,2);
            a.fill(3,3,2);
            const after=[...a];
            a.fill();
            return [log,before,after,[...a]];
        """)

    def test_range_and_type_errors(self):
        self.compare("""
            const b=new ArrayBuffer(10);
            const a=new Uint32Array(b,4,1);
            const checks=[
                ()=>Uint32Array(1),()=>new Uint32Array(-1),()=>new Uint32Array(Infinity),
                ()=>new Uint32Array(b),()=>new Uint32Array(b,1,1),()=>new Uint32Array(b,4),
                ()=>new Uint32Array(b,4,2),()=>new Uint32Array(b,12,0),()=>new Uint32Array(b,0,-1),
                ()=>new Uint32Array([Symbol()]),()=>new Uint32Array([BigInt(1)]),()=>a.fill(Symbol()),
                ()=>a.set([1,2]),()=>a.set(a,1),()=>a.set([],-1),()=>a.set([],2),()=>a.set(null),
                ()=>{a[0]=BigInt(1)},()=>{a[2]=Symbol()},()=>a.slice(Symbol()),()=>a.subarray(0,BigInt(1))
            ];
            return [checks.map(fn=>{try{fn();return "ok"}catch(e){return e.name}}),[...a],
                new Uint32Array(b,8,0).length,new Uint32Array(b,4.5,1.9).length];
        """)

    def test_limits_are_fatal_without_fallback(self):
        for code, error in (
            ("new Uint32Array(4194304)", "allocation limit"),
            ("new Uint32Array({length:9007199254740991})", "allocation limit"),
            ("const a=new Uint32Array(510000);a.set(a)", "execution limit"),
            ("new Uint32Array(510000).slice()", "execution limit"),
            ("new Uint32Array(2000001).fill(-1)", "execution limit"),
            ("const a=new Uint32Array(1);const v={valueOf(){a[0]=v;return 0}};a[0]=v", "Maximum call stack size exceeded"),
            ("const v={get length(){return new Uint32Array(v)}};new Uint32Array(v)", "Maximum call stack size exceeded"),
        ):
            # Only a recursion error may be caught, so any other limit must not reach the catch block.
            rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in error else ""
            self.entry.write_text("try {" + code + ";} catch(e) {" + rethrow + "}")
            for tool in ("bloodjs", "bloodrun"):
                with self.subTest(tool=tool, code=code):
                    self.assertIn(error, self.cli(tool, status=1).stderr)

    def test_histogram_failure_and_repair(self):
        code = """
            import {test,expect} from "vitest";
            let retained;
            test("histogram",async ()=>{
                const counts=new Uint32Array(await Promise.resolve(4));
                counts[0]=0xffffffff;
                for(const x of [0,2,1,3,INPUT,1]) counts[x]++;
                retained=counts.subarray(1);
                expect(counts).toBeInstanceOf(Uint32Array);
                expect(counts).toHaveLength(4);
                expect(counts).toEqual(new Uint32Array([0,2,2,1]));
            });
            test("reuse storage",async ()=>{
                const snapshot=retained.slice();
                retained.fill(7);
                expect(await Promise.all(retained)).toEqual([7,7,7]);
                expect(snapshot.buffer===retained.buffer).toBe(false);
            });
        """
        for sample, failed in (("2", 0), ("3", 1), ("2", 0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, sample=sample):
                    report = json.loads(self.cli(tool, flag, "--json", status=failed).stdout)
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2-failed, failed, 0))
                    if failed:
                        self.assertIn("histogram", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
