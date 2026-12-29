"""Standalone subclass, JSON callback and reflection parity with Node."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")
NODE = shutil.which("node")


class BuiltinClasses(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=15,
                              env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected):
        path = self.root / "example.mjs"
        path.write_text(source)
        for tool in TOOLS + ((NODE,) if NODE else ()):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool, path), expected)

    def test_collection_fields_super_and_new_target(self):
        self.compare("""
            class A extends Array {
                tag='array';
                constructor(...x){super(...x); this.target=new.target.name}
                sum(){return this.reduce((a,x)=>a+x,0)}
            }
            class B extends A {}
            const a=new B(1,2,3);
            a[1]=7;
            a.push(5);
            console.log(a.tag,a.target,a.length,a.sum(),a instanceof A,a instanceof B,
                        a instanceof Array,Array.isArray(a),a.map(x=>x+1).join(),a.map(x=>x) instanceof B);
            a.length=2;
            console.log(a.pop(),a.join(),JSON.stringify(a),Object.getPrototypeOf(A)===Array);
            class M extends Map { tag='map'; set(k,v){return super.set(k,v+1)}}
            class N extends M {}
            const m=new N([['x',1]]);
            console.log(m.set('y',3)===m,m.size,m.get('x'),m.tag,m instanceof Map,m instanceof N,
                        Array.from(m.keys()).join());
            m.forEach((v,k,r)=>console.log(v,k,r===m));
            class S extends Set {count(){return this.size} }
            const s=new S([1,1,2]);
            s.add(3);
            console.log(s.count(),Array.from(s).join(),s instanceof Set);
        """, "array B 4 16 true true true true 2,8,4,6 true\n7 1 [1] true\n"
             "true 2 2 map true true x,y\n2 x true\n4 y true\n3 1,2,3 true\n")

    def test_array_iteration_identity_and_own_keys(self):
        self.compare("""
            class Rows extends Array {tag='array'}
            const a=new Rows(4);
            a[1]=7;a[3]=11;
            const context={n:2};
            const b=a.map(function(x,i,owner){
                console.log(i,owner===a,this===context);return x*this.n;
            },context);
            console.log(b instanceof Rows,b.length,b.join(),b.tag);
            console.log(a.reduce((sum,v,i,owner)=>sum+(owner===a?v:0),0));
            console.log(Object.keys(a).join(),Object.getOwnPropertyNames(a).join());
            console.log(Object.hasOwn(a,'0'),Object.hasOwn(a,'1'),Object.hasOwn(a,'length'));
            console.log(Object.values(a).join(),JSON.stringify(a));
            delete a[1];
            console.log(a.length,Object.keys(a).join(),JSON.stringify(a));
        """, "1 true true\n3 true true\ntrue 4 ,14,,22 array\n18\n"
             "1,3,tag 1,3,length,tag\nfalse true true\n7,11,array [null,7,null,11]\n4 3,tag [null,null,null,11]\n")

    def test_error_types_and_names(self):
        self.compare("""
            class A extends Error {
                constructor(s){super(s); this.tag=new.target.name}
                describe(){return this.name+":"+this.message}
            }
            class B extends A {}
            class C extends SyntaxError {}
            class D extends ReferenceError {}
            class E extends RangeError {}
            class F extends TypeError {}
            for(const T of [B,C,D,E,F]){
                const e=new T('bad');
                console.log(e.toString(),e instanceof T,e instanceof Error,
                            Object.getOwnPropertyNames(e).join(),Object.keys(e).length);
            }
            console.log(new B("example").describe(),new B("x").tag);
            const cause=new Error('original');
            const err=new F('failed',{cause});
            console.log(err.cause===cause,err instanceof TypeError,typeof err.stack,
                        Object.getPrototypeOf(F.prototype)===TypeError.prototype);
            console.log(Error.prototype.name,typeof Error.prototype.toString,TypeError.prototype.name);
            for(const item of [new Error(),new TypeError("x"),Error.prototype,TypeError.prototype,
                               TypeError,Set,function f(){},()=>{}]){
                console.log(Object.getOwnPropertyNames(item).join());
            }
            const names=Object.getOwnPropertyNames(Error);
            console.log(names.slice(0,3).join(),names.includes("captureStackTrace"),names.includes("stackTraceLimit"));
        """, "Error: bad true true stack,message,tag 1\n" +
             "".join(f"{name}Error: bad true true stack,message 0\n"
                     for name in ("Syntax", "Reference", "Range", "Type")) +
             "Error:example B\ntrue true string true\nError function TypeError\nstack\nstack,message\n"
             "constructor,name,message,toString\nconstructor,name,message\n" +
             "length,name,prototype\n"*3 + "length,name\nlength,name,prototype true true\n")

    def test_error_prototype_descriptors_and_global_deletion(self):
        self.compare("""
            const p = Error.prototype;
            for (const key of ["constructor", "name", "message", "toString"]) {
                const d = Object.getOwnPropertyDescriptor(p, key);
                console.log(d.value === p[key], d.writable, d.enumerable, d.configurable);
            }
            console.log(delete p.name, Object.hasOwn(p, "name"), p.name);
            for (const key of ["encodeURI", "Symbol", "Error"]) {
                const original = globalThis[key];
                globalThis[key] = 123;
                console.log(globalThis[key], delete globalThis[key], Object.hasOwn(globalThis, key));
                globalThis[key] = original;
            }
        """, "true true false true\n" * 4 + "true false undefined\n" + "123 true false\n" * 3)

    def test_error_allowlist_and_ownership(self):
        self.compare("""
            const err=new TypeError("bad");
            console.log(Object.hasOwn(err,"stack"),Object.hasOwn(err,"name"),Object.hasOwn(err,"message"));
            console.log(Object.hasOwn(Error.prototype,"name"),Object.keys(err).length,Object.keys(TypeError).length,Object.keys(Error).join());
            console.log(JSON.stringify(err,["code","message","name","missing","message"]));
        """, 'true false true\ntrue 0 0 stackTraceLimit\n{"message":"bad","name":"TypeError"}\n')

    def test_commonjs_readable(self):
        (self.root / "read.cjs").write_text("""
            const {Readable, Stream, Writable}=require('node:stream');
            const {EventEmitter}=require('node:events');
            class Source extends Readable {
                constructor(){super({objectMode:true});this.label=new.target.name;}
                _read(){this.push(42);this.push(null)}
            }
            class Child extends Source {}
            const s=new Child();
            console.log(s.label,s instanceof Stream,s instanceof Readable,s instanceof EventEmitter,
                        s instanceof Writable,s.read(),s.read());
        """)
        self.compare('import "./read.cjs";', "Child true true true false 42 null\n")

    def test_readable_transform_and_writable_pipeline(self):
        self.compare("""
            import Stream,{Transform,Writable,Duplex,PassThrough} from "node:stream";
            import {EventEmitter} from "node:events";
            class A extends Stream.Readable {
                constructor(values){super({objectMode:true});this.target=new.target.name;this.chunks=values;}
                _read(){this.push(this.chunks.length?this.chunks.shift():null)}
                _destroy(e,cb){this.shut=true;cb(e)}
            }
            class B extends A {}
            class Up extends Transform {
                constructor(){super({objectMode:true})}
                _transform(x,enc,cb){cb(null,x*2)}
                _flush(cb){cb(null,77)}
            }
            class Sink extends Writable {
                chunks=[];
                constructor(){super({objectMode:true})}
                _write(x,e,cb){this.chunks.push(x);cb()}
                _final(cb){this.chunks.push(99);cb()}
                _destroy(e,cb){this.shut=true;cb(e)}
            }
            const b=new B([2,4,6]),up=new Up(),sink=new Sink();
            console.log(b.target,b instanceof Stream,b instanceof EventEmitter,b instanceof Writable,
                        up instanceof Duplex,up instanceof Stream.Readable);
            b.pipe(up).pipe(new PassThrough({objectMode:true})).pipe(sink);
            sink.on("close",()=>console.log(sink.chunks.join(),b.shut,sink.shut,b.destroyed));
        """, "B true true false true true\n4,8,12,77,99 true true true\n")

    def test_destroy_once_and_propagation(self):
        self.compare("""
            import {PassThrough} from 'node:stream';
            class X extends PassThrough {
                _destroy(error,done){console.log(this.destroyed,error.message);done(error)}
            }
            const x=new X();
            x.on("error",err=>console.log("error",err.message));
            x.on("close",()=>console.log("close",x.closed));
            x.destroy(new Error("fault"));
            x.destroy();
            console.log("returned");
        """, "true fault\nreturned\nerror fault\nclose true\n")

    def test_json_order_reentrancy_and_holder_identity(self):
        self.compare("""
            const log=[];
            const src={list:[1,undefined,()=>{},Symbol("x")],
                child:{toJSON(k){log.push("json:"+k);return {n:7}}},
                x:2,skip:"skip",get later(){log.push("read");return this.x}};
            const out=JSON.stringify(src,function(k,v){
                log.push(k+":"+(this===src?"obj":Array.isArray(this)?"arr":"other"));
                if(k==="")console.log(this[""]===src);
                if(k==="x"){this.x=9;this.newKey=true}
                if(k==="skip")return undefined;
                if(k==="n")return v+1;
                return v;
            },"..");
            console.log(out);console.log(log.join());
            console.log(JSON.stringify(1,(k,v)=>v+1));
            const base=Object.create({i:3},{a:{value:{i:8,b:2}}});
            console.log(JSON.stringify(base,["i","a","a","b"]));
            const a={};a.a=a;
            console.log(JSON.stringify(a,(k,v)=>k==="a"?42:v));
            try{JSON.stringify(a,(k,v)=>v)}catch(e){console.log(e.name)}
            console.log(JSON.stringify([new Date(0),{toJSON(k){return k}}],(k,v)=>v));
        """, 'true\n{\n.."list": [\n....1,\n....null,\n....null,\n....null\n..],\n'
             '.."child": {\n...."n": 8\n..},\n.."x": 2,\n.."later": 9\n}\n'
             ':other,list:obj,0:arr,1:arr,2:arr,3:arr,json:child,child:obj,n:other,x:obj,skip:obj,read,later:obj\n'
             '2\n{"i":3,"a":{"i":8,"b":2}}\n{"a":42}\nTypeError\n["1970-01-01T00:00:00.000Z","1"]\n')

    def test_reflect_conversions_and_rejections(self):
        self.compare("""
            const obj={};const log=[];
            const desc={get enumerable(){log.push(1);return true},get value(){log.push(2);return 3}};
            console.log(Reflect.defineProperty(obj,"x",desc),Reflect.defineProperty(obj,"x",{value:5}),obj.x,log.join());
            console.log(Reflect.defineProperty(obj,"x",{value:3}),Reflect.defineProperty(obj,"x",{configurable:true}));
            Object.preventExtensions(obj);
            console.log(Reflect.defineProperty(obj,"y",desc),log.join());
            try{Reflect.defineProperty(obj,"z",{get:2})}catch(e){console.log(e.name)}
            const o={}; const key=Symbol("s");
            let set=0; const d={get(){return set},set(x){set=x},configurable:false};
            console.log(Reflect.defineProperty(o,key,d));
            o[key]=7;
            console.log(o[key],Reflect.defineProperty(o,key,{get:d.get}),Reflect.defineProperty(o,key,{get(){return 2}}));
            const a=Object.create({enumerable:true});a.value=4;
            console.log(Reflect.defineProperty(o,'y',a),Object.keys(o).join(),o.y);
            for (const input of [{get:3},{set:false},{get(){},value:4},null]){
                try{Reflect.defineProperty(o,"z",input)}catch(e){console.log(e.name)}
            }
        """, "true false 3 1,2\ntrue false\nfalse 1,2,1,2\nTypeError\ntrue\n7 true false\ntrue y 4\n" +
             "TypeError\n"*4)

    def test_reflect_same_value_and_throwing_descriptor(self):
        self.compare("""
            const obj=Object.freeze({x:-0,y:NaN});
            console.log(Reflect.defineProperty(obj,"x",{value:0}),Reflect.defineProperty(obj,"x",{value:-0}));
            console.log(Reflect.defineProperty(obj,"y",{value:NaN}),Reflect.defineProperty(obj,"y",{writable:true}));
            try{Reflect.defineProperty(obj,"absent",{get value(){throw new Error("read")}})}
            catch(e){console.log(e.message)}
            function f(){}
            console.log(Reflect.defineProperty(f,"hidden",{value:42}),f.hidden,Object.getOwnPropertyNames(f).join());
        """, "false true\ntrue false\nread\ntrue 42 length,name,prototype,hidden\n")

    def test_offline_failure_and_repair(self):
        source = """
            import Stream,{Writable} from 'node:stream';
            export class Rows extends Stream.Readable {
                rows=[3,5];
                constructor(){super({objectMode:true})}
                _read(){this.push(this.rows.length?this.rows.shift():null)}
            }
            class Counts extends Map {save(x){this.set(x,x*2)}}
            export class Sink extends Writable {
                counts=new Counts();
                constructor(){super({objectMode:true})}
                _write(x,e,cb){this.counts.save(x);cb()}
                _final(cb){Reflect.defineProperty(this,'result',{value:Array.from(this.counts.values())});cb()}
            }
        """
        case = self.root / "rows.test.ts"
        case.write_text("""
            import {Rows,Sink} from './rows.js';
            import {test,expect} from 'vitest';
            test('pipeline',()=>new Promise((resolve,reject)=>{
                const sink=new Sink();
                sink.on('error',reject);
                sink.on('finish',()=>{
                    expect(JSON.stringify(sink.result,(k,v)=>k==='1'?v+1:v)).toBe('[6,11]');
                    resolve();
                });
                new Rows().pipe(sink);
            }));
        """)
        for broken in (False, True, False):
            (self.root / "rows.ts").write_text(source.replace("x*2","x*3") if broken else source)
            for tool in (*TOOLS, ROOT / "bloodtest"):
                mode = "--blood" if tool.name == "bloodtest" else "--test"
                for flags in ([], ["--serial"]):
                    output = self.cli(tool, mode, "--json", *flags, case, status=int(broken))
                    report = json.loads(output)
                    self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                     ["bloodjs", 1, int(not broken), int(broken), 0], report)
                    self.assertEqual(len(report["errors"]), int(broken))
                    if broken:
                        self.assertIn("[9,16]", report["errors"][0])
                        self.assertIn("[6,11]", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
