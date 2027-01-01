"""Proxy key collection, descriptor invariants and enumeration consumers."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ProxyKeys(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        for binary in ("bloodjs", "bloodrun"):
            with self.subTest(binary=binary):
                self.assertEqual(self.cli(ROOT / binary, entry).stdout, expected)

    def test_handler_receiver_key_order_and_live_descriptors(self):
        self.compare("""
            const s = Symbol("id");
            const t = {a:1, b:2, 1:11, 2:22, [s]:3};
            Object.defineProperty(t,"hidden",{get(){throw 42;}});
            let log = [];
            class Handler {
                ownKeys(...args) {
                    if (this!==h || args.length!==1 || args[0]!==t) throw 1;
                    return ["b","2",s,"a","1","virtual","hidden"];
                }
                getOwnPropertyDescriptor(target,k) {
                    if (this!==h || target!==t) throw 2;
                    log.push(k===s?"symbol":k);
                    if (k==="virtual") return {configurable:true, enumerable:true};
                    return Reflect.getOwnPropertyDescriptor(t,k);
                }
                get(target,k,r) {
                    if (r!==p) throw 3;
                    log.push("read");
                    return k==="virtual"?10:Reflect.get(target,k,r);
                }
            }
            const h = new Handler();
            const p = new Proxy(t,h);
            console.log(Reflect.ownKeys(p)[2]===s,Object.getOwnPropertySymbols(p)[0]===s);
            console.log(Object.getOwnPropertyNames(p).join(","),log.length);
            console.log(Object.keys(p).join(","),log.join(","));
            log=[];
            console.log(Object.values(p).join(","),log.join(","));
            console.log(Object.entries(p)[4].join(","),Object.hasOwn(p,"virtual"));
            console.log(Object.getOwnPropertyDescriptors(p)[s].value);
            console.log(Object.prototype.propertyIsEnumerable.call(p,"hidden"));
        """, "true true\nb,2,a,1,virtual,hidden 0\nb,2,a,1,virtual b,2,a,1,virtual,hidden\n"
             "2,22,1,11,10 b,read,2,read,a,read,1,read,virtual,read,hidden\nvirtual,10 true\n3\nfalse\n")

    def test_fallback_dynamic_lookup_and_distinct_symbols(self):
        self.compare(r"""
            const a=Symbol("id"), b=Symbol("id");
            const t={z:1,10:2,2:3,[a]:4,[b]:5};
            const h={ownKeys:null,getOwnPropertyDescriptor:undefined};
            const p=new Proxy(t,h);
            console.log(Object.keys(p).join(","),Reflect.ownKeys(p)[3]===a);
            h.ownKeys=Reflect.ownKeys;
            h.getOwnPropertyDescriptor=Object.getOwnPropertyDescriptor;
            console.log(Object.getOwnPropertyNames(p).join(","),Object.hasOwn(p,b));
            h.ownKeys=()=>[a,"\0@1",b,"x"];
            const keys=Reflect.ownKeys(p);
            console.log(keys.length,keys[0]===a,keys[1]==="\0@1",keys[2]===b);
            console.log(Object.keys(p).length,Object.getOwnPropertyNames(p).length);
            const thrown={};
            Object.defineProperty(h,"ownKeys",{get(){throw thrown;}});
            try { Object.keys(p); } catch(e) { console.log(e===thrown); }
        """, "2,10,z true\n2,10,z true\n4 true true true\n0 2\ntrue\n")

    def test_array_like_validation_and_abrupt_completion_order(self):
        self.compare("""
            let log=[];
            const list=new Proxy({length:"3.9",0:"x",1:"x",2:"y"},{
                get(t,k){log.push(k);return t[k];}
            });
            const p=new Proxy({},{ownKeys(){return list;}});
            try { Reflect.ownKeys(p); } catch(e) { console.log(e.name,log.join(",")); }
            list[1]=false;
            log=[];
            try { Object.keys(p); } catch(e) { console.log(e.name,log.join(",")); }
            list[1]="z";
            console.log(Object.getOwnPropertyNames(p).join(","));
            const t={x:1};
            const q=new Proxy(t,{ownKeys(){return Object.defineProperty({length:1},"0",{
                get(){delete t.x;Object.preventExtensions(t);return "x";}});}});
            try { Object.keys(q); } catch(e) { console.log(e.name); }
        """, "TypeError length,0,1,2\nTypeError length,0,1\nx,z,y\nTypeError\n")

    def test_invalid_key_lists_before_filtering(self):
        self.compare("""
            const s=Symbol();
            function check(f){try{f();return "ok";}catch(e){return e.name;}}
            const errors=[];
            for(const result of [null,undefined,"str",1,["x","x"],[s,s],[1],[{}],new Array(1),[undefined],[null]]) {
                errors.push(check(()=>Object.keys(new Proxy({},{ownKeys(){return result;}}))));
            }
            errors.push(check(()=>Reflect.ownKeys(new Proxy({},{ownKeys:1}))));
            errors.push(check(()=>Reflect.ownKeys(false)));
            errors.push(check(()=>Object.getOwnPropertySymbols(new Proxy({},{ownKeys(){return ["x","x"];}}))));
            console.log(errors.join(","));
        """, ",".join(["TypeError"] * 14) + "\n")

    def test_nonextensible_and_nonconfigurable_target_sets(self):
        self.compare("""
            const s=Symbol();
            const t={x:1};
            Object.defineProperty(t,s,{value:3});
            Object.defineProperty(t,"hidden",{value:2});
            let keys=["hidden"];
            const p=new Proxy(t,{ownKeys(){return keys;}});
            function check(f){try{return f();}catch(e){return e.name;}}
            console.log(check(()=>Object.getOwnPropertyNames(p)));
            keys=[s];
            console.log(check(()=>Object.getOwnPropertySymbols(p)));
            keys=["hidden","extra",s];
            console.log(Reflect.ownKeys(p).length,Object.keys(p).length,Object.isExtensible(p));
            console.log(Reflect.preventExtensions(p),Reflect.isExtensible(t));
            console.log(check(()=>Object.keys(p)));
            keys=["hidden","x",s,"extra"];
            console.log(check(()=>Object.keys(p)));
            keys=["hidden","x",s];
            console.log(Object.keys(p).join(","),Reflect.set(t,"x",7),t.x,Reflect.set(t,"y",8));
            console.log(Reflect.deleteProperty(t,"x"),check(()=>Reflect.ownKeys(p)));
            keys=[s,"hidden"];
            console.log(Reflect.ownKeys(p).length);
            const u=Object.seal({y:1});
            console.log(check(()=>Reflect.ownKeys(new Proxy(u,{ownKeys(){return ["y","more"];}}))));
        """, "TypeError\nTypeError\n3 0 true\ntrue false\nTypeError\nTypeError\nx true 7 false\n"
             "true TypeError\n2\nTypeError\n")

    def test_dynamic_traps_and_non_extensible_mutation(self):
        self.compare("""
            let lookups=0;
            const t={a:1,b:2};
            const h={get ownKeys(){
                if(this!==h)throw "receiver";
                lookups++;
                return lookups===1?undefined:()=>["b","a"];
            }};
            const p=new Proxy(t,h);
            console.log(Object.keys(p).join(","),Object.keys(p).join(","),lookups);
            console.log(Object.preventExtensions(t)===t,Reflect.isExtensible(p));
            const errors=[];
            for(const f of [()=>{t.newKey=1;},()=>Object.defineProperty(t,"c",{value:2}),
                         ()=>Reflect.has(new Proxy(t,{has(){return false;}}),"b"),
                         ()=>Reflect.deleteProperty(new Proxy(t,{deleteProperty(){return true;}}),"b")]) {
                try{f();}catch(e){errors.push(e.name);}
            }
            console.log(errors.join(","),Object.keys(p).join(","));
            Object.defineProperty(t,"b",{enumerable:false});
            console.log(Object.keys(p).join(","),Object.getOwnPropertyNames(p).join(","));
            h.getOwnPropertyDescriptor=0;
            console.log(Reflect.ownKeys(p).join(","));
            try{Object.keys(p);}catch(e){console.log(e.name);}
        """, "a,b b,a 2\ntrue false\nTypeError,TypeError,TypeError,TypeError b,a\na b,a\nb,a\nTypeError\n")

    def test_descriptor_completion_inheritance_and_order(self):
        self.compare("""
            const events=[];
            const d=Object.create({get enumerable(){events.push("e");return 1;},
                get configurable(){events.push("c");return true;},get value(){events.push("v");return 5;},
                get writable(){events.push("w");return 0;}});
            const p=new Proxy({},{getOwnPropertyDescriptor(){return d;}});
            const desc=Object.getOwnPropertyDescriptor(p,"a");
            console.log(events.join(""),desc.value,desc.enumerable,desc.writable,desc.configurable);
            const t={a:1};
            const q=new Proxy(t,{getOwnPropertyDescriptor(){return {
                get configurable(){Object.freeze(t);return true;}
            };}});
            const b=Reflect.getOwnPropertyDescriptor(q,"a");
            console.log(b.value===undefined,b.enumerable,b.writable,b.configurable);
            const r=new Proxy({a:1},{getOwnPropertyDescriptor(){return undefined;}});
            console.log(Object.hasOwn(r,"a"),Object.keys(r).length,Reflect.ownKeys(r).length);
        """, "ecvw 5 true false true\ntrue false false true\nfalse 0 1\n")

    def test_descriptor_invariants_and_same_value(self):
        self.compare("""
            function check(t,d) {
                const p=new Proxy(t,{getOwnPropertyDescriptor(){return d;}});
                try{return Object.hasOwn(p,"x");}catch(e){return e.name;}
            }
            const locked=Object.preventExtensions({x:1});
            const fixed=Object.freeze({x:-0});
            const writable=Object.seal({x:1});
            const a=()=>1;
            const acc=Object.defineProperty({},"x",{get:a});
            console.log(check({},null),check({},{}),check({x:1},{}),check(locked,undefined),
                check(Object.preventExtensions({}),{configurable:true}));
            console.log(check({}, {get:1,configurable:true}),check({}, {get:a,value:1,configurable:true}),
                check(fixed,undefined),check(fixed,{value:-0}),check(writable,{value:1,enumerable:true}));
            console.log(check(fixed,{value:0,enumerable:true}),check(fixed,{value:-0,enumerable:true}),
                check(Object.freeze({x:NaN}),{value:NaN,enumerable:true}));
            console.log(check(acc,{get:a}),check(acc,{get:()=>1}),check(acc,{get:a,set:a}),
                check(writable,{enumerable:true,writable:true,value:3}));
            const marker={};
            const p=new Proxy({x:1},{getOwnPropertyDescriptor(){throw marker;}});
            try { Object.keys(p); } catch(e) { console.log(e===marker); }
        """, ("TypeError " * 4 + "TypeError\n") * 2 + "TypeError true true\ntrue TypeError TypeError true\ntrue\n")

    def test_copy_operations_consult_each_remaining_descriptor(self):
        self.compare("""
            const s=Symbol();
            const t={a:1,b:2,[s]:3};
            let log=[];
            const p=new Proxy(t,{ownKeys(){return ["b",s,"a"];},getOwnPropertyDescriptor(t,k){
                log.push(k===s?"s":k);return Reflect.getOwnPropertyDescriptor(t,k);
            }});
            const {b,...rest}=p;
            console.log(b,rest[s],Object.keys(rest).join(","),log.join(","));
            const spread={...p};
            console.log(spread[s],Object.keys(spread).join(","));
            const target={set b(v){delete t.a;}};
            Object.assign(target,p);
            console.log(target[s],Object.hasOwn(target,"a"),Object.hasOwn(p,"a"));
            p.b=7;
            console.log(t.b,Reflect.set(p,"x",8),t.x);
        """, "2 3 a s,a\n3 b,a\n3 false false\n7 true 8\n")

    def test_for_in_live_checks_and_inherited_keys(self):
        self.compare("""
            function C(){ this.x=1; this.y=2; }
            C.prototype.z=3;
            C.prototype.hidden=4;
            const t=new C();
            Object.defineProperty(t,"hidden",{value:0});
            const log=[];
            const p=new Proxy(t,{
                ownKeys(){return ["x","missing","y","hidden"];},
                getOwnPropertyDescriptor(t,k){
                    log.push(k);
                    return Reflect.getOwnPropertyDescriptor(t,k);
                }
            });
            for(const k in p){log.push("key"+k);delete t.y;}
            console.log(log.join(","));
            console.log(p.hasOwnProperty("x"),p.propertyIsEnumerable("hidden"),p.hasOwnProperty("z"));
        """, "x,keyx,missing,y,hidden,z,keyz\ntrue false false\n")

    def test_descriptor_trap_on_forwarded_writes(self):
        self.compare("""
            const t={x:1};
            const h={getOwnPropertyDescriptor(t,k){
                if(k==="x")return {configurable:true, writable:false};
                if(k==="v")return {configurable:true, writable:true};
                return undefined;
            }};
            const p=new Proxy(t,h);
            console.log(Reflect.set(p,"x",2),t.x,Reflect.set(p,"v",3));
            const v=Object.getOwnPropertyDescriptor(t,"v");
            console.log(v.value,v.writable,v.enumerable,v.configurable);
            h.getOwnPropertyDescriptor=Reflect.getOwnPropertyDescriptor;
            console.log(Reflect.set(p,"x",5),Object.keys(p).join(","),t.x);
            const thrown={};
            h.getOwnPropertyDescriptor=()=>{throw thrown;};
            try{ Reflect.set(p,"x",6); }catch(e){console.log(e===thrown,t.x);}
        """, "false 1 true\n3 false false false\ntrue x 5\ntrue 5\n")

    def test_inherited_proto_setter_with_descriptor_trap(self):
        self.compare("""
            const p = new Proxy({}, {getOwnPropertyDescriptor:Reflect.getOwnPropertyDescriptor});
            const proto = {x: 1};
            console.log(Reflect.set(p, '__proto__', proto), Object.getPrototypeOf(p) === proto,
                        p.x, Object.hasOwn(p, '__proto__'));
        """, "true true 1 false\n")

    def test_recursive_descriptor_traps_cannot_pass(self):
        for source, message in (
            ("const p=new Proxy({x:1},{});function visit(){for(const k in p)return visit();}visit()", "Maximum call stack size exceeded"),
            ("const p=new Proxy({x:1},{getOwnPropertyDescriptor(){return Object.getOwnPropertyDescriptor(p,'x');}});Object.keys(p)", "Maximum call stack size exceeded"),
            ("const p=new Proxy({x:1},{getOwnPropertyDescriptor(){return {get enumerable(){return Object.hasOwn(p,'x');}};}});Object.keys(p)", "Maximum call stack size exceeded"),
        ):
            with self.subTest(source=source):
                result = self.cli(ROOT / "bloodjs", "-e", "try{" + source + "}catch(e){if (e instanceof RangeError) throw e; console.log('hidden');}", status=1)
                self.assertIn(message, result.stderr)
                self.assertNotIn("hidden", result.stdout)

    def test_function_targets_keep_protected_prototype_and_bind_observation(self):
        self.compare("""
            function f(a,b){}
            f.x=3;
            const p=new Proxy(f,{ownKeys(){return ["x","prototype"];},
                getOwnPropertyDescriptor(t,k){
                    if (k==="length") return undefined;
                    return Reflect.getOwnPropertyDescriptor(t,k);
                }});
            console.log(Object.keys(p).join(","),Object.getOwnPropertyNames(p).join(","),p.bind(null).length);
            try { Object.keys(new Proxy(f,{ownKeys(){return ["x"];}})); } catch(e){console.log(e.name);}
            console.log(Reflect.ownKeys(new Proxy(f,{})).join(","));
        """, "x x,prototype 0\nTypeError\nlength,name,prototype,x\n")

    def test_both_runners_detect_broken_enumeration_and_repair(self):
        entry = self.root / "registry.test.js"
        source = """import { test, expect } from "vitest";
            test("enumerate active services",()=>{
                const items={inactive:0,ready:1,waiting:2};
                const registry=new Proxy(items,{
                    ownKeys(t){return ["waiting","ready"];},
                    getOwnPropertyDescriptor:Reflect.getOwnPropertyDescriptor
                });
                expect(Object.keys(registry).join(",")).toBe("waiting,ready");
            });
            test("cannot hide a frozen key",()=>{
                const p=new Proxy(Object.freeze({id:1}),{ownKeys(){return [];}});
                let error;
                try { Object.keys(p); } catch(e) { error=e; }
                expect(error instanceof TypeError).toBe(true);
            });"""
        for broken in (False, True, False):
            entry.write_text(source.replace('["waiting","ready"]', '["ready"]') if broken else source)
            for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, broken=broken):
                    result = self.cli(ROOT / binary, mode, "--json", entry, status=int(broken))
                    report = json.loads(result.stdout)
                    self.assertEqual(report["engine"], "bloodjs")
                    self.assertEqual((report["files"], report["passed"], report["failed"], report["skipped"]),
                                     (1, 2 - int(broken), int(broken), 0), report)
                    if broken:
                        self.assertIn("enumerate active services", report["errors"][0])
