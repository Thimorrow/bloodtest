"""Synthetic signed and unsigned 16-bit storage checks for standalone BloodJS."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Int16Arrays(unittest.TestCase):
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

    def test_conversion_and_indexed_writes(self):
        self.compare("""
            const input=[-1,-32769.5,-32768,-65535.9,-65536,0,-0,1.75,32767,32768,65535,65536,
                65537,4294967297,9007199254740991,NaN,Infinity,-Infinity,null,true,undefined,"0xffff"," -3.9 "];
            const Words=Uint16Array;
            const u=new Words(input);
            const i=new Int16Array(input);
            const initial=[[...u],[...i]];
            u[0]++; i[8]++; i[2]--; i[0]={valueOf(){return 65535}};
            i[-1]=4; u[100]=7; i["-0"]=2; u[1.5]=8;
            return [initial,[...u],[...i],Object.is(i[6],-0),i[-1]===undefined,u[100]===undefined,
                i["-0"]===undefined,u[1.5]===undefined,u.constructor===Words,i.constructor===Int16Array,
                u.constructor.name,i.constructor.name,Words.BYTES_PER_ELEMENT,i.BYTES_PER_ELEMENT,
                Int16Array.BYTES_PER_ELEMENT,u.BYTES_PER_ELEMENT,i instanceof Int16Array,u instanceof Words,
                u instanceof Int16Array,i instanceof Words,i instanceof Uint32Array,ArrayBuffer.isView(i),
                ArrayBuffer.isView(u),new Int16Array().length,new Words("3.9").length];
        """)

    def test_shared_storage_and_offsets(self):
        self.compare("""
            const buf=new ArrayBuffer(15);
            const u=new Uint16Array(buf,2,6);
            const i=new Int16Array(buf,2,6);
            const bytes=new Uint8Array(buf);
            u.set([0x1234,0x8000,0xffff,1,2,3]);
            const original=[[...bytes],[...i]];
            const mid=i.subarray(-5,-1);
            const saved=mid.slice();
            const low=Buffer.from(u);
            const alias=Buffer.from(buf,2,4);
            bytes[7]=0; alias[3]=255;
            const before=[...mid];
            const same=mid.fill(-2,-2,Infinity)===mid;
            return [original,before,same,[...u],[...i],[...bytes],[...saved],saved.buffer!==buf,
                saved.byteOffset,mid.buffer===buf,mid.byteOffset,mid.byteLength,mid.length,
                mid.subarray(3,1).byteOffset,mid.subarray(10).byteOffset,mid.subarray(10).length,
                [...low],[...new Uint8Array(i)],Buffer.byteLength(u),Buffer.isBuffer(i),
                Object.entries(mid),Object.keys(u),Object.hasOwn(mid,4),3 in mid,4 in mid,"fill" in mid];
        """)

    def test_decoder_uses_only_the_view_bytes(self):
        self.compare("""
            const frame=Uint16Array.of(0xffff,0x6948,0x82e2,0x21ac,0xffff);
            const payload=frame.subarray(1,-1);
            const signed=new Int16Array(frame.buffer,payload.byteOffset,payload.length);
            const decoder=new TextDecoder("utf-8",{fatal:true});
            const first=decoder.decode(signed);
            signed[0]=0x6f59;
            return [first,decoder.decode(payload),[...new Uint8Array(payload.buffer)]];
        """)

    def test_overlap_and_cross_width_copy(self):
        self.compare("""
            const a=Int16Array.of(-1,2,-3,4,32767,-32768,0,1);
            const u=new Uint16Array(a.buffer);
            const copy=new Uint16Array(a);
            const ret=a.set(a.subarray(0,5),2);
            const right=[...a];
            a.set(a.subarray(1,7));
            const left=[...a];
            u.set(a.subarray(0,6),1);
            const signed=[...u];
            const bytes=new Uint8Array(a.buffer);
            a.set(bytes.subarray(1,7),1);
            const widened=[...a];
            bytes.set(a,3);
            const narrowed=[...bytes];
            const wide=new Uint32Array(a.buffer);
            wide.set(a.subarray(1,5));
            const words=[...wide];
            u.set(wide,2);
            return [ret===undefined,right,left,signed,widened,narrowed,words,[...u],[...copy],
                copy.buffer!==a.buffer,[...new Int16Array(copy)],[...new Float32Array(a)],
                [...new Uint16Array(new Float32Array([-2.5,65536,NaN,Infinity]))]];
        """)

    def test_iteration_and_factories(self):
        self.compare("""
            const src={length:9,[Symbol.iterator]:function(){return [65535,2,3][Symbol.iterator]()}};
            const a=new Int16Array(src);
            const it=a.values();
            const first=it.next().value;
            a[1]=32768;
            const second=it.next().value;
            const rest=new Uint16Array(it);
            const [head,...tail]=a;
            let sum=0;
            for(const x of a) sum+=x;
            const b=new Uint16Array({length:4,0:"0x11",2:-2,3:true});
            const mapped=Int16Array.from(Uint16Array.of(-1,32767,9),(x,k)=>x+k);
            return [first,second,[...rest],it.next().done,head,tail,sum,[...a.keys()],[...a.entries()],
                Array.from(a.values()),[...b],[...mapped],[...Uint16Array.from(a)],
                [...new Int16Array(new Set([65535,1,1]))],[...new Uint16Array(new DataView(a.buffer))]];
        """)

    def test_bounds_and_coercion_order(self):
        self.compare("""
            const b=new ArrayBuffer(9);
            const a=new Int16Array(b,2,3);
            const log=[];
            function arg(n){return {valueOf(){log.push(n);return n}}}
            const checks=[
                ()=>Int16Array(1),()=>new Uint16Array(-1),()=>new Int16Array(Infinity),
                ()=>new Int16Array(b),()=>new Uint16Array(b,arg(1),arg(7)),()=>new Uint16Array(b,2),
                ()=>new Int16Array(b,2,4),()=>new Uint16Array(b,arg(10),arg(0)),()=>new Int16Array(b,0,-1),
                ()=>new Int16Array([Symbol()]),()=>new Uint16Array([BigInt(1)]),()=>a.fill(Symbol()),
                ()=>a.set([1,2,3,4]),()=>a.set(a,1),()=>a.set([],-1),()=>a.set([],4),()=>a.set(null),
                ()=>{a[0]=BigInt(1)},()=>{a[3]=Symbol()},()=>a.slice(Symbol()),()=>a.subarray(0,BigInt(1)),
                ()=>a.set([arg(65535),Symbol(),4],arg(0))
            ];
            return [checks.map(fn=>{try{fn();return "ok"}catch(e){return e.name}}),[...a],log,
                new Uint16Array(b,8,0).length,new Int16Array(b,2.5,3.9).length];
        """)

    def test_fatal_limits(self):
        for code, error in (
            ("new Uint16Array(8388608)", "allocation limit"),
            ("const a=new Int16Array(1000001);a.set(a)", "execution limit"),
            ("new Uint16Array(1000001).slice()", "execution limit"),
            ("new Int16Array(2000001).fill(-1)", "execution limit"),
            ("const v={[Symbol.iterator]:()=>new Int16Array(v)};new Int16Array(v)", "Maximum call stack size exceeded"),
        ):
            # Only a recursion error may be caught, so any other limit must not reach the catch block.
            rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in error else ""
            self.entry.write_text("try {" + code + ";} catch(e) {" + rethrow + "}")
            for tool in ("bloodjs", "bloodrun"):
                with self.subTest(tool=tool, code=code):
                    self.assertIn(error, self.cli(tool, status=1).stderr)

    def test_sensor_failure_and_repair(self):
        code = """
            import {test,expect} from "vitest";
            let retained;
            test("signed readings",async ()=>{
                const raw=new Uint16Array(await Promise.resolve([0,32767,32768,INPUT]));
                const samples=new Int16Array(raw.buffer);
                retained=samples.subarray(2);
                expect(samples).toBeInstanceOf(Int16Array);
                expect(raw).toBeInstanceOf(Uint16Array);
                expect(samples).toHaveLength(4);
                expect(samples).toEqual(Int16Array.of(0,32767,-32768,-1));
            });
            test("retained view",()=>{
                retained[0]=-2;
                expect(new Uint16Array(retained.buffer)[2]).toBe(65534);
            });
        """
        for sample, failed in (("65535", 0), ("65534", 1), ("65535", 0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, sample=sample):
                    report = json.loads(self.cli(tool, flag, "--json", status=failed).stdout)
                    self.assertEqual(report["engine"], "bloodjs")
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2-failed, failed, 0))
                    if failed:
                        self.assertIn("signed readings", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
