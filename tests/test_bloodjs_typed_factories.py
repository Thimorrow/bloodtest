"""Standalone Float32Array and Uint32Array factories against a Node oracle."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class TypedFactories(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "factory.test.mjs"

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

    def test_of_and_factory_identity(self):
        self.compare("""
            const U=Uint32Array, F=Float32Array;
            const values=[-1,-0,1.25,0.1,16777217,4294967297,"0xff",null,true,undefined,Infinity,NaN];
            const a=U.of(...values);
            const b=F.of(...values);
            return [U.of.name,U.of.length,F.from.name,F.from.length,typeof U.from,
                U.of===F.of,U.from===F.from,U.from!==U.of,U.of().length,F.of().length,
                a.constructor===U,b instanceof F,[...a],Array.from(b,String),Object.is(b[1],-0),
                [...U.from(values,undefined)],Array.from(F.from(values),String),
                [...U.of([3],{},new F([5]),{valueOf(){return -2.9}})]];
        """)

    def test_mapping_arguments_this_and_reentry(self):
        self.compare("""
            const context={scale:0.5};
            const calls=[];
            function map(...args){
                const [x,i]=args;
                calls.push([this===context,args.length,x,i]);
                return this.scale*x+i;
            }
            const a=Float32Array.from([1,4,-7],map,context);
            const b=Uint32Array.from(["2","17","111"],parseInt);
            const c=Uint32Array.from([1,2],function(x){return this===undefined?x:0});
            const d=Float32Array.from([1,2,3],(x,i)=>Uint32Array.of(x+i)[0]/3);
            return [calls,[...a],[...b],[...c],[...d],[...Uint32Array.from(["2","0xf"],Number)]];
        """)

    def test_iterables_snapshot_before_mapping(self):
        self.compare("""
            const log=[];
            function* values(){log.push("a");yield 2;log.push("b");yield 5;log.push("end")}
            const it=values();
            const a=Uint32Array.from(it,(v,i)=>{log.push(i);return v+i});
            const live=new Array(3); live[0]=1; live[2]=3;
            const b=Uint32Array.from(live,(v,i)=>{live[2]=19;live.push(10);return v===undefined?8:v});
            const words=Uint32Array.of(2,3,4);
            const c=Float32Array.from(words,(x,i)=>{words[2]=55;return x/2});
            const floats=Float32Array.of(-1.25,2.75);
            const d=Uint32Array.from(floats,(x,i)=>{floats[1]=7;return x});
            const e=Uint32Array.from("1😀2",x=>x.length);
            const f=Float32Array.from(new Map([[1,3],[2,7]]),pair=>pair[0]+pair[1]);
            const g=Uint32Array.from(new Set([1,2,1,4]));
            const h=Uint32Array.from(new Uint8Array([4,3,2]).values());
            return [log,it.next().done,[...a],[...b],[...c],[...d],[...e],[...f],[...g],[...h],
                c.buffer!==words.buffer,d.buffer!==floats.buffer];
        """)

    def test_array_like_live_reads_and_length_coercion(self):
        self.compare("""
            const log=[];
            const proto={1:3};
            const source=Object.create(proto);
            Object.defineProperty(source,"length",{get(){
                log.push("length");return {valueOf(){log.push("size");return "4.9"}}
            }});
            Object.defineProperty(source,"0",{get(){log.push("read");return 1}});
            const result=Uint32Array.from(source,(v,i)=>{
                log.push([i,v]);
                return {valueOf(){log.push("convert");source[2]=7;return v===undefined?9:v}};
            });
            const f=Float32Array.from({0:3,2:1,length:"3.7"});
            const lengths=[-1,0,0.99,1.9,"0x03",null,undefined,NaN,true,{}];
            return [log,[...result],Array.from(f,String),lengths.map(length=>Uint32Array.from({length}).length),
                Uint32Array.from(3).length,Float32Array.from(new ArrayBuffer(8)).length,
                Uint32Array.from({length:2,0:1,1:2,[Symbol.iterator]:null}).length];
        """)

    def test_custom_iterator_precedence_and_order(self):
        self.compare("""
            const log=[];
            const source={get length(){throw Error("length used")},0:90};
            Object.defineProperty(source,Symbol.iterator,{get(){
                log.push("iterator");
                return function(){
                    log.push(this===source);
                    let i=0;
                    return {get next(){log.push("next");return function(){
                        const index=i++;
                        return {get done(){log.push("done"+index);return index===2},
                            get value(){log.push("value"+index);return index+4}};
                    }}};
                };
            }});
            const a=Uint32Array.from(source,x=>{log.push("map"+x);return x});
            const b=Float32Array.from({[Symbol.iterator]:function*(){yield 1.5;yield 2.5},length:9});
            const c=Uint32Array.from({[Symbol.iterator]:function(){return [4,5][Symbol.iterator]()}});
            class Series {
                [Symbol.iterator](){return b[Symbol.iterator]()}
            }
            const iter=new Series()[Symbol.iterator]();
            const d=Float32Array.from(new Series());
            return [log,[...a],[...b],[...c],[...d],Symbol.iterator in b,
                iter[Symbol.iterator]()===iter,[...Float32Array.from(iter)]];
        """)

    def test_borrowed_calls_and_constructor_validation(self):
        self.compare("""
            const log=[];
            const from=Uint32Array.from, make=Float32Array.of;
            function Larger(n){log.push(n);return new Float32Array(n+1)}
            function Short(n){return new Uint32Array(n-1)}
            function Invalid(n){log.push("invalid");return {}}
            const a=from.call(Float32Array,[1.25,2.75]);
            const b=make.call(Uint32Array,-1,2.9);
            const c=from.call(Larger,{length:2,1:1},function(x,i){return i+this.bias},{bias:3});
            const d=make.call(Larger,3.5);
            const source={get length(){log.push("read");return 2}};
            const checks=[()=>from(source),()=>make(1),()=>from.call(null,source),()=>make.call({},1),
                ()=>from.call(()=>{},source),()=>from.call(Invalid,source),()=>make.call(Short,1,2),
                ()=>from.call(Array,[1]),()=>new Uint32Array.from([1]),()=>new Float32Array.of(1)];
            const errors=checks.map(fn=>{try{fn();return "ok"}catch(e){return e.name}});
            return [a instanceof Float32Array,b instanceof Uint32Array,[...a],[...b],[...c],[...d],log,errors];
        """)

    def test_custom_destination_and_partial_writes(self):
        self.compare("""
            const log=[];
            const target=Uint32Array.of(90,91,92);
            function Reuse(n){log.push(n);return target}
            function* input(){log.push("start");yield 4;yield 5;yield 6;log.push("end")}
            try {
                Float32Array.from.call(Reuse,input(),(v,i)=>{
                    log.push(i);
                    return i===1?Symbol():v;
                });
            }catch(e){log.push(e.name)}
            const before=[...target];
            const out=Uint32Array.of.call(Reuse,1.5,3.25);
            const bytes=Float32Array.from.call(Uint8Array,[-1,257,0]);
            return [log,before,[...out],out===target,bytes instanceof Uint8Array,[...bytes]];
        """)

    def test_abrupt_completion_and_invalid_inputs(self):
        self.compare("""
            const log=[];
            function* gen(){log.push(1);yield 10;log.push(2);yield 20;log.push(3)}
            function fail(){throw new RangeError("stop")}
            const source={get length(){log.push("length");return 3},0:8,1:9,2:10};
            const checks=[()=>Uint32Array.from(),()=>Float32Array.from(null),
                ()=>Uint32Array.from(source,null),()=>Float32Array.from(gen(),{}),
                ()=>Float32Array.from(gen(),fail),()=>Uint32Array.from(source,(v,i)=>{
                    log.push(i);return i===1?{valueOf:fail}:v}),
                ()=>Uint32Array.of(Symbol()),()=>Float32Array.of(BigInt(2)),
                ()=>Uint32Array.from({length:Symbol()}),()=>Float32Array.from({length:BigInt(1)}),
                ()=>Uint32Array.from({[Symbol.iterator]:true,length:2}),
                ()=>Float32Array.from({[Symbol.iterator]:()=>42}),
                ()=>Uint32Array.from({[Symbol.iterator]:()=>({next:()=>0})}),
                ()=>Float32Array.from({[Symbol.iterator]:()=>({next:fail})})];
            const errors=checks.map(fn=>{try{fn();return "ok"}catch(e){return e.name}});
            return [log,errors];
        """)

    def test_uncatchable_limits(self):
        for code, message in (
            ("Uint32Array.from({length:Infinity})", "allocation limit"),
            ("Float32Array.from({length:4194304},()=>1)", "allocation limit"),
            ("Uint32Array.from({length:2000001})", "execution limit"),
            ("function m(){return Float32Array.from([1],m)} m()", "Maximum call stack size exceeded"),
            ("const v={valueOf(){return Uint32Array.of(v)}}; Uint32Array.of(v)", "Maximum call stack size exceeded"),
            ("const a={[Symbol.iterator]:()=>Uint32Array.from(a)};Uint32Array.from(a)", "Maximum call stack size exceeded"),
        ):
            # Only a recursion error may be caught, so any other limit must not reach the catch block.
            rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in message else ""
            self.entry.write_text("try { " + code + "; } catch(e) {" + rethrow + "}")
            for tool in ("bloodjs", "bloodrun"):
                with self.subTest(tool=tool, code=code):
                    self.assertIn(message, self.cli(tool, status=1).stderr)

    def test_quantization_failure_and_repair(self):
        code = """
            import {test,expect} from "vitest";
            let saved;
            test("quantize samples",async ()=>{
                const samples=Float32Array.of(0.25,INPUT,0.75,1);
                saved=Uint32Array.from(await Promise.resolve(samples),function(v,i){
                    return this.scale*v+i;
                },{scale:256});
                expect(saved).toEqual(Uint32Array.of(64,129,194,259));
            });
            test("stored output",()=>{
                const levels=Float32Array.from(saved,(v,i)=>(v-i)/256);
                expect(levels[0]).toBe(0.25);
                expect(levels[3]).toBe(1);
            });
        """
        for sample, failed in (("0.5", 0), ("0.625", 1), ("0.5", 0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, sample=sample):
                    report = json.loads(self.cli(tool, flag, "--json", status=failed).stdout)
                    self.assertEqual(report["engine"], "bloodjs")
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2-failed, failed, 0))
                    if failed:
                        self.assertIn("quantize samples", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
