"""Object and function proxies in the standalone interpreter, without a JS fallback."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Proxies(unittest.TestCase):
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

    def test_constructor_metadata_uses_real_descriptors(self):
        self.compare("""
            function f(a, b) {}
            class Parent { constructor(a, b, c = 1) {} }
            class Child extends Parent {}
            console.log(Parent.length, Child.length);
            for (const fn of [f, Child]) {
                for (const key of ["name", "length"]) {
                    const d = Object.getOwnPropertyDescriptor(fn, key);
                    console.log(d.writable, d.enumerable, d.configurable, Object.hasOwn(fn, key));
                    console.log(Reflect.deleteProperty(fn, key), Object.hasOwn(fn, key),
                                Object.getOwnPropertyNames(fn).includes(key),
                                key in Object.getOwnPropertyDescriptors(fn));
                }
            }
            console.log(f.name === "", f.length, Child.name, Child.length);
            console.log(Reflect.deleteProperty(Child, "prototype"));
            Object.defineProperty(Child, "name", {value: 42, enumerable: true});
            console.log(Child.name, Object.keys(Child).join(), Reflect.deleteProperty(Child, "name"));
            class Custom { static name = 3; static length() { return 7; } }
            console.log(Custom.name, Custom.length(), Reflect.set(Custom, "length", 4), Custom.length);
            Object.freeze(Parent);
            console.log(Reflect.deleteProperty(Parent, "length"), Parent.length);
        """, "2 0\n" + "false false true true\ntrue false false false\n" * 4 +
            "true 0 Parent 2\nfalse\n42 name false\n3 7 true 4\nfalse 2\n")

    def test_inherited_iterator_and_builtin_descriptors(self):
        self.compare("""
            const a = [1, 2, 3];
            const original = Array.prototype[Symbol.iterator];
            const seen = [];
            Object.defineProperty(Array.prototype, Symbol.iterator, {
                configurable: true,
                get() {
                    seen.push(this === a);
                    return function* () {
                        try { yield this[1]; yield 42; yield 19; }
                        finally { seen.push("closed"); }
                    };
                }
            });
            const [x, y] = a;
            Object.defineProperty(a, Symbol.iterator, { value: original });
            const [z] = a;
            Object.defineProperty(Array.prototype, Symbol.iterator, {value: original, writable: true});
            console.log(x, y, z, seen.join());
            try { Array.prototype = {}; } catch (e) { console.log(e.name); }
            console.log(Reflect.set(Map, "prototype", null), Array.prototype.length);
        """, "2 42 1 true,closed\nTypeError\nfalse 0\n")

    def test_computed_class_and_reflect_keys_coerce_once(self):
        self.compare("""
            let calls = 0;
            const sym = Symbol("method");
            const key = {
                [Symbol.toPrimitive](hint) {
                    if (hint !== "string") throw Error("wrong coercion");
                    calls++;
                    return sym;
                }
            };
            class C { [key]() { return 7; } }
            const value = new C();
            console.log(value[key](), key in value, calls);
            console.log(Object.hasOwn(C.prototype, key), C.prototype.propertyIsEnumerable(key), calls);
            const target = {};
            const proxy = new Proxy(target, {});
            console.log(Reflect.set(proxy, key, 5), Reflect.get(proxy, key), Reflect.has(proxy, key), calls);
            console.log(Reflect.deleteProperty(proxy, key), sym in target, calls);
            target["[object Object]"] = 1;
            console.log(Reflect.deleteProperty(proxy, {}), "[object Object]" in target);
            const bad = { toString() { throw new RangeError(); } };
            try { class D { [bad]() {} } } catch (e) { console.log(e.name); }
        """, "7 true 3\ntrue false 5\ntrue 5 true 8\ntrue false 9\ntrue false\nRangeError\n")

    def test_handler_and_receiver_identity_and_order(self):
        self.compare("""
            const events = [];
            const target = {n: 2, read() { return this.n; }};
            const handler = {
                get(t,k,r) {
                    if (this !== handler || t !== target || r !== p) throw Error("get");
                    events.push("get " + k);
                    return Reflect.get(t,k,r);
                },
                set(t,k,v,r) {
                    if (this !== handler || t !== target || r !== p) throw Error("set");
                    events.push("set " + k);
                    return Reflect.set(t,k,v*2,r);
                },
                has(t,k) {
                    if (this !== handler || t !== target) throw Error("has");
                    events.push("has " + k);
                    return k === "virtual" || Reflect.has(t,k);
                }
            };
            const p = new Proxy(target,handler);
            console.log(typeof Proxy, typeof p, p === target, p instanceof Object, Array.isArray(p));
            const old = p.n++;
            const {n} = p;
            console.log(old, n, p?.read(), "virtual" in p, Reflect.has(p,"x"));
            console.log(events.join(","));
            handler.get = (t,k) => 11;
            console.log(p.n, target.n);
            handler.get = null;
            console.log(p.n);
        """, "function object false true false\n2 6 6 true false\n"
             "get n,set n,get n,get read,get n,has virtual,has x\n11 6\n6\n")

    def test_accessors_and_distinct_reflect_receivers(self):
        self.compare("""
            const t = {n: 1, get x(){ return this.n; }, set x(v){ this.n = v + 1; }};
            const p = new Proxy(t, {get: Reflect.get, set: Reflect.set, has: Reflect.has});
            const other = {n: 7};
            console.log(p.x, Reflect.get(p, "x", other), Reflect.has(p,"x"));
            console.log(Reflect.set(p, "x", 9, other), other.n, t.n);
            console.log(Reflect.set(t, "n", 4, other), other.n, t.n);
            p.x = 2;
            console.log(p.x, t.n, Reflect.set(t, "n", 4, false));
            let hits = 0;
            const r = new Proxy(other, {set(){ hits++; return false; }});
            console.log(Reflect.set(t,"n",5,r), other.n, hits);
            console.log(Reflect.set(t,"n",6,{set n(x){ hits++; }}),hits);
        """, "1 7 true\ntrue 10 1\ntrue 4 1\n3 3 false\ntrue 5 0\nfalse 0\n")

    def test_live_traps_keys_and_forwarding(self):
        self.compare(r"""
            const target = Object.create(null);
            const key = Symbol("id");
            let reads = 0;
            const p = new Proxy(target, {
                get get() {
                    reads++;
                    return (t,k,r) => k === key ? 2*t[k] : typeof k + ":" + t[k];
                }
            });
            p[key] = 4;
            p[42] = 5;
            p["\0@1"] = 6;
            console.log(p[key], p[42], Reflect.get(p,"\0@1"), reads, key in p);
            console.log("toString" in p, p instanceof Object, Object.getPrototypeOf(p) === null);
            const q = new Proxy({},{});
            q.a = 1;
            console.log(q.a, q.b, "constructor" in q, q.constructor === Object, q.__proto__ === Object.prototype);
            console.log(Reflect.has({}, "toString"), Reflect.get({}, "missing"));
        """, "8 string:5 string:6 3 true\nfalse false true\n1 undefined true true true\ntrue undefined\n")

    def test_trap_exceptions_and_type_errors(self):
        self.compare("""
            function check(fn) {
                try { fn(); return "miss"; }
                catch (e) { return e instanceof TypeError ? "type" : e; }
            }
            const p = new Proxy({}, {get: 1, set(){return 0;}, has(){throw "thrown";}});
            console.log(check(()=>Proxy({},{})), check(()=>new Proxy(null,{})), check(()=>new Proxy({})));
            console.log(check(()=>p.x), check(()=>{p.x=1;}), check(()=>"x" in p));
            console.log(Reflect.set(p, "x", 1),check(()=>p()),check(()=>new p()));
            console.log(check(()=>Reflect.has(null,"x")),check(()=>Reflect.set(1,"x",3)),check(()=>Reflect.get()));
            const other = new Proxy({}, {has(){return "yes";},set(){return {}; }});
            console.log("x" in other, Reflect.set(other,"x",9), other.x);
        """, "type type type\ntype type thrown\nfalse type type\ntype type type\ntrue true undefined\n")

    def test_frozen_target_invariants_and_trap_mutation(self):
        self.compare("""
            function check(fn) {
                try { fn(); return false; } catch(e) { return e instanceof TypeError; }
            }
            const t = Object.freeze({n: NaN, zero: -0});
            const p = new Proxy(t,{get(){return 0;}, set(){return true;}, has(){return false;}});
            console.log(check(()=>p.zero),check(()=>"n" in p),check(()=>Reflect.set(p,"zero",0)));
            console.log(Reflect.set(p, "n", NaN), Reflect.set(p, "zero", -0), Reflect.has(p,"missing"));
            const q = new Proxy(t,{});
            console.log(Reflect.set(q,"n",NaN),Reflect.set(q,"new",3),check(()=>{q.n = 1;}));
            const locked = new Proxy({x:1}, { get(t,k){Object.freeze(t); return 9;} });
            console.log(check(()=>locked.x));
            const a = Object.freeze({get ro(){return 1;}, set wo(v){}});
            const b = new Proxy(a,{get(){return 1;}, set(){return true;}});
            console.log(check(()=>b.wo), check(()=>{b.ro = 3;}), Reflect.set(a,"ro",3), Reflect.set(a,"wo",3));
        """, "true true true\ntrue true false\nfalse false true\ntrue\ntrue true false true\n")

    def test_inherited_accessors_class_handler_and_method_receiver(self):
        self.compare("""
            const events = [];
            class Counter {
                constructor(n) { this.n=n; }
                get double() { return this.n*2; }
                set double(v) { this.n=v/2; }
                read() { return this.n; }
                owner() { return this; }
            }
            class Child extends Counter {
                read() { return super.read()+1; }
            }
            class HandlerBase {
                get(t,k,r) {
                    if (this!==handler || t!==target) throw Error("wrong context");
                    events.push("get "+k);
                    return Reflect.get(t,k,r);
                }
                set(t,k,v,r) {
                    if (this!==handler || t!==target) throw Error("wrong context");
                    events.push("set "+k);
                    return Reflect.set(t,k,v,r);
                }
            }
            class Handler extends HandlerBase {
                has(t,k) { return this===handler && Reflect.has(t,k); }
            }
            const target = new Child(3);
            const handler = new Handler();
            const p = new Proxy(target,handler);
            console.log(p instanceof Child, p instanceof Counter, p instanceof Object,
                        Object.getPrototypeOf(p)===Child.prototype, p.constructor===Child);
            console.log("read" in p, "double" in p, "missing" in p, p.owner()===p);
            p.double=12;
            console.log(p.double, p.read(), target.n);
            console.log(events.join(","));
            const alt = {n:10};
            console.log(Reflect.get(p, "double", alt), Reflect.set(p, "double", 30, alt), alt.n, target.n);
            const detached = p.read;
            console.log(detached.call(alt), p.read.bind(alt)(), p.read.apply(alt,[]));
            console.log(p.read===Child.prototype.read);
        """, "true true true true true\ntrue true false true\n12 7 6\n"
             "get constructor,get owner,set double,set n,get double,get n,get read,get n\n20 true 15 6\n16 16 16\ntrue\n")

    def test_private_brand_and_explicit_method_binding(self):
        self.compare("""
            class Box {
                #n = 8;
                read() { return this.#n; }
                get value() { return this.#n; }
                static owns(obj) { return #n in obj; }
            }
            const b = new Box();
            const p = new Proxy(b,{});
            console.log(Box.owns(p),Box.owns(b),p.read===b.read);
            try { p.read(); } catch(e) { console.log(e.name); }
            try { console.log(p.value); } catch(e) { console.log(e.name); }
            const bound = new Proxy(b, {get(t,k){
                const v = Reflect.get(t,k,t);
                return typeof v === "function" ? v.bind(t) : v;
            }});
            const read = bound.read;
            console.log(read(), bound.value, Reflect.apply(p.read,b,[]));
        """, "false true true\nTypeError\nTypeError\n8 8 8\n")

    def test_inherited_descriptor_writes_and_frozen_target(self):
        self.compare("""
            class Base { get fixed(){ return 1; } get x(){ return this.n; } }
            class Child extends Base {}
            Object.defineProperty(Base.prototype,"locked",{value:2});
            Object.defineProperty(Base.prototype,"open",{value:3,writable:true});
            const t = new Child();
            const p = new Proxy(t, {});
            console.log(Reflect.set(p,"fixed",4), Reflect.set(p,"locked",5), Reflect.set(p,"open",6));
            console.log(p.fixed,p.locked,p.open,Base.prototype.open);
            const a = new Child();
            console.log(Reflect.set({x:1},"x",42,a), a.x);
            Object.freeze(t);
            const q = new Proxy(t,{get(){return 9;},has(){return false;}});
            console.log(q.locked,"locked" in q,Reflect.set(p,"new",42));
            try { console.log(q.open); } catch(e) { console.log(e.name); }
        """, "false false true\n1 2 6 3\ntrue 42\n9 false false\nTypeError\n")

    def test_apply_and_function_prototype_methods(self):
        self.compare("""
            const log = [];
            const lists = [];
            function sum(a,b) { return this.base + a + b; }
            class Handler {
                apply(fn, receiver, args) {
                    if (this!==handler || fn!==sum || !Array.isArray(args)) throw Error("trap");
                    log.push(receiver.base);
                    lists.push(args);
                    args[0]++;
                    return Reflect.apply(fn, receiver, args);
                }
            }
            const handler = new Handler();
            const p = new Proxy(sum,handler);
            const obj = {base:10, sum:p};
            const other = {base:20};
            const input = [2,3];
            console.log(typeof p,p instanceof Function,p!==sum,p.name,p.length,p.prototype===sum.prototype);
            console.log(obj.sum(1,2), Reflect.apply(p,other,input), p.call(obj,3,4),p.apply(other,[4,5]));
            const bound = p.bind(obj, 5);
            console.log(bound(6),bound.call(other,7),input.join(","),lists[0]!==lists[1],lists[1][0]);
            console.log(log.join(","));
            handler.apply = null;
            console.log(obj.sum(1,2),p["call"](other,1,3));
            handler.apply = Reflect.apply;
            console.log(obj.sum(2,2));
        """, "function true true sum 2 true\n14 26 18 30\n22 23 2,3 true 3\n10,20,10,20,10,10\n13 24\n14\n")

    def test_callable_property_traps_metadata_and_callbacks(self):
        self.compare("""
            function f(x) { return this.scale*x; }
            const keys = [];
            const p = new Proxy(f, {
                get(t,k,r) {keys.push(k); return Reflect.get(t,k,r);},
                set(t,k,v,r) {return Reflect.set(t,k,v,r);},
                has:Reflect.has
            });
            p.scale=3;
            console.log(f.scale,p.scale,"prototype" in p,Reflect.has(p,"name"),"none" in p);
            console.log(p.call(p,4),p.apply(p,[5]),p.bind(p)(6));
            console.log(keys.join(","));
            console.log(Reflect.set(p,"name","changed"),Reflect.set(p,"length",8));
            console.log([1,2,3].map(p,{scale:4}).join(","));
            Object.freeze(f);
            const fake = new Proxy(f,{get(){return 99;}});
            try {console.log(fake.scale);} catch(e){console.log(e.name);}
            const forward = new Proxy(function(){return this;},{});
            console.log(forward()===undefined,forward.apply(null,null)===null);
            const arrow = new Proxy(x=>x+1,{apply:Reflect.apply});
            console.log(arrow(8),"prototype" in arrow);
            try {new arrow();} catch(e){console.log(e.name);}
            const boundArrow = new Proxy(arrow.bind(null),{});
            try {new boundArrow();} catch(e){console.log(e.name);}
        """, "3 3 true true false\n12 15 18\nscale,call,scale,apply,scale,bind,length,name,scale\n"
             "false false\n4,8,12\nTypeError\ntrue true\n9 false\nTypeError\nTypeError\n")

    def test_apply_reads_array_like_in_order_and_propagates_errors(self):
        self.compare("""
            const seen = [];
            const args = new Proxy({length:2, 0:7, 1:8}, {
                get(t,k,r) { seen.push(k); return t[k]; }
            });
            function pair(x,y) {return this.n+x+y;}
            console.log(Reflect.apply(pair,{n:1},args),seen.join(","));
            const boom = Error("trap");
            const fn = new Proxy(pair,{apply(){throw boom;}});
            try {fn();} catch(e){console.log(e===boom);}
            const bad = new Proxy(pair,{apply:1});
            for(const call of [()=>bad(),()=>Reflect.apply({},null,[]),()=>Reflect.apply(pair,{},null),
                               ()=>Reflect.apply(pair,{},"bad"),()=>Reflect.apply(pair)]) {
                try {call();} catch(e) {console.log(e.name);}
            }
        """, "16 length,0,1\ntrue\n"+"TypeError\n"*5)

    def test_function_instance_and_bound_metadata(self):
        self.compare("""
            class Adder {
                constructor(n){this.n=n;}
                read(a,b){return this.n+a+b;}
            }
            const a = new Adder(1);
            const p = new Proxy(a.read,{apply:Reflect.apply});
            const q = p.bind(a,3);
            console.log(a.read.name,p.name,q.name,q.length,q(2));
            function Cat(m){this.m=m;}
            Cat.prototype.show = function(){return this.m;};
            const c = new Proxy(new Cat("a"),{});
            const Maker = new Proxy(Cat,{});
            console.log(c instanceof Cat,c instanceof Maker,c.show(),c.constructor===Cat);
            const custom = new Proxy(p.bind(a),{get(t,k,r){
                if(k==="length") return 5;
                if(k==="name") return "custom";
                return Reflect.get(t,k,r);
            }});
            const b = custom.bind(null,7);
            console.log(b.name,b.length,b(3));
        """, "read read bound read 1 6\ntrue true a true\nbound custom 4 11\n")

    def test_apply_getter_array_like_mutation_and_call_shadowing(self):
        self.compare("""
            const f = function(a,b) { return [this.x,a,b].join(","); };
            const p = new Proxy(f,{ get apply() { return Reflect.apply; } });
            console.log(f.name,p.name,p.length,p.call({x:1},2,3));
            const seen = [];
            const list = {get length(){seen.push("length"); return "2.7";}, 1:55};
            Object.defineProperty(list,"0",{get(){
                seen.push("0");
                this[1]=100;
                return 60;
            }});
            console.log(Reflect.apply(p,{x:2},list),seen.join(","));
            console.log(p.__proto__===Function.prototype,p.constructor===Function);
            f.call = function(){return this===p;};
            console.log(p.call());
        """, "f f 2 1,2,3\n2,60,100 length,0\ntrue true\ntrue\n")

    def test_class_and_apply_failure_and_repair(self):
        source = """
            import {test, expect} from "vitest";
            class Source {
                constructor(n) { this.n=n; }
                get price() { return this.n*2; }
                total(amount) { return this.price*amount; }
            }
            class Handler {
                get(t,k,r) {
                    const value = Reflect.get(t,k,r);
                    if (typeof value !== "function") return value;
                    return new Proxy(value,{
                        apply(fn,self,args) {
                            args[0] += 1;
                            return Reflect.apply(fn,self,args);
                        }
                    });
                }
            }
            const p = new Proxy(new Source(3),new Handler());
            test("price", () => expect(p.price).toBe(6));
            test("total", async () => {
                const total = p.total(await Promise.resolve(2));
                expect(total).toBe(18);
            });
        """
        case = self.root / "source.test.js"
        for failed in (0, 1, 0):
            case.write_text(source.replace("args[0] += 1", "args[0] += 2") if failed else source)
            for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, failed=failed):
                    proc = self.cli(ROOT / binary, mode, "--json", case, status=failed)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, 2 - failed, failed, 0], report,
                    )
                    self.assertEqual(len(report["errors"]), failed, report)
                    if failed:
                        self.assertIn("24", report["errors"][0])
                        self.assertIn("total", report["errors"][0])

    def test_delete_trap_receiver_keys_and_order(self):
        self.compare(r"""
            const events = [];
            const key = Symbol("id");
            const t = Object.create(null);
            t[key] = 5;
            t[2] = 6;
            t["\0@1"] = 7;
            t.undefined = 8;
            class Base {
                deleteProperty(target, prop, ...extra) {
                    if (this !== h || target !== t || extra.length !== 0) throw Error("wrong trap call");
                    events.push(prop === key ? "symbol" : typeof prop + ":" + prop.length);
                    return Reflect.deleteProperty(target,prop);
                }
                get() { throw Error("unexpected get"); }
                has() { throw Error("unexpected has"); }
            }
            class Handler extends Base {}
            const h = new Handler();
            const p = new Proxy(t,h);
            function base(){ events.push("base"); return p; }
            function index(){ events.push("index"); return 2; }
            const remove = Reflect.deleteProperty;
            console.log(delete base()[index()], remove(p,key,42), remove(p,"\0@1"), remove(p));
            console.log(2 in t,key in t,"\0@1" in t,"undefined" in t);
            console.log(events.join(","));
        """, "true true true true\nfalse false false false\nbase,index,string:1,symbol,string:3,string:9\n")

    def test_delete_default_forwarding_own_inherited_and_class_fields(self):
        self.compare("""
            let reads = 0;
            const target = { x:1, get value(){ reads++; return 3; } };
            const p = new Proxy(target,{});
            console.log(delete p.x, Reflect.deleteProperty(p,"value"), reads, Object.keys(target).length);
            console.log(delete p.missing, Reflect.deleteProperty(p,"missing"),"missing" in p);
            class Base { read(){return 9;} }
            class Child extends Base { read = 4; static label = "child"; }
            const child = new Child();
            const proxy = new Proxy(child,{deleteProperty:Reflect.deleteProperty});
            console.log(proxy.read, delete proxy.read, proxy.read(), "read" in proxy);
            console.log(Reflect.deleteProperty(proxy,"read"),proxy.read(),Object.hasOwn(child,"read"));
            console.log(Reflect.deleteProperty(Child,"label"),Child.label,Reflect.deleteProperty(Child,"prototype"));
            const locked = Object.defineProperty({},"a",{value:12});
            const other = Object.create(locked);
            console.log(Reflect.deleteProperty(other,"a"),other.a,Reflect.deleteProperty(locked,"a"));
            const fields = {};
            for(let i=0;i<20;i++) fields["x"+i] = i;
            const q = new Proxy(fields,{deleteProperty(t,k){return delete t[k];}});
            function last(){ return fields.x19; }
            console.log(last(),delete q.x3, last(), q.x4, "x3" in q, Object.keys(fields).length);
        """, "true true 0 0\ntrue true false\n4 true 9 true\ntrue 9 false\ntrue undefined false\n"
             "true 12 false\n19 true 19 4 false 19\n")

    def test_delete_and_reinsert_across_field_index_threshold(self):
        self.compare("""
            const target = {};
            for (let i=0; i<15; i++) target["id"+i] = i;
            const p = new Proxy(target,{deleteProperty:Reflect.deleteProperty});
            for (let i=0; i<8; i++) delete p["id"+i];
            p.z = 42;
            console.log(p.z,target.z,"z" in p,Reflect.deleteProperty(p,"z"),Object.keys(target).join(","));
            for (let i=0; i<8; i++) p["id"+i] = i+10;
            console.log(p.id0,p.id7,p.id14,delete p.id10,"id10" in target,Object.keys(target).length);
        """, "42 42 true true id8,id9,id10,id11,id12,id13,id14\n10 17 14 true false 14\n")

    def test_delete_truthiness_strict_failures_live_traps_and_exceptions(self):
        self.compare("""
            function check(f) {
                try { return f(); }
                catch (e) { return e instanceof TypeError ? "type" : e; }
            }
            const target = {a:1,b:2,c:3};
            let reads = 0;
            let trap;
            const handler = {get deleteProperty(){ reads++; return trap; }};
            const p = new Proxy(target,handler);
            for (const result of [0, false, null, "", undefined, NaN, BigInt(0), 1, "false", {}, []]) {
                trap = () => result;
                console.log(Reflect.deleteProperty(p,"a"),check(()=>delete p.a),target.a);
            }
            trap = (t,k) => { delete t[k]; return false; };
            console.log(Reflect.deleteProperty(p,"a"),"a" in target,check(()=>delete p.b),"b" in target);
            trap = 42;
            console.log(check(()=>Reflect.deleteProperty(p,"c")),check(()=>delete p.c));
            trap = () => { throw "trap"; };
            console.log(check(()=>delete p.c),check(()=>Reflect.deleteProperty(p,"c")));
            trap = null;
            console.log(delete p.c, "c" in target, reads);
            const q = new Proxy({},{get deleteProperty(){throw "lookup";}});
            console.log(check(()=>delete q.x),check(()=>Reflect.deleteProperty(null,"x")),
                        check(()=>Reflect.deleteProperty(1,"x")),check(()=>Reflect.deleteProperty()));
        """, "false type 1\n"*7 + "true true 1\n"*4 +
             "false false type false\ntype type\ntrap trap\ntrue false 29\nlookup type type type\n")

    def test_delete_checks_live_descriptors_only_after_success(self):
        self.compare("""
            function check(f) {
                try { return f(); }
                catch (e) { return e instanceof TypeError ? "type" : e; }
            }
            const t = Object.defineProperty({}, "data",{value:5,writable:true});
            Object.defineProperty(t,"access",{get(){throw "must not read";}});
            const fake = new Proxy(t,{deleteProperty(){return {};}});
            const noop = new Proxy(t,{deleteProperty(){return 0;}});
            const plain = new Proxy(t,{});
            for(const k of ["data","access"]) {
                console.log(check(()=>delete fake[k]),check(()=>Reflect.deleteProperty(fake,k)),
                    Reflect.deleteProperty(noop,k),check(()=>delete noop[k]),
                    Reflect.deleteProperty(plain,k),check(()=>delete plain[k]));
            }
            const obj = {a:1,b:2,c:3};
            const p = new Proxy(obj,{deleteProperty(t,k){
                if (k === "a") Object.defineProperty(t,k,{configurable:false});
                if (k === "b") { delete t[k]; Object.freeze(t); }
                return true;
            }});
            console.log(check(()=>Reflect.deleteProperty(p,"a")),delete p.b,check(()=>delete p.c),
                        delete p.absent,Reflect.deleteProperty(obj,"c"),Reflect.deleteProperty(obj,"b"));
            const create = new Proxy({},{deleteProperty(t,k){
                Object.defineProperty(t,k,{value:0});
                return true;
            }});
            console.log(check(()=>delete create.x));
            class C { fn(){return 1;} }
            Object.freeze(C.prototype);
            const q = new Proxy(Object.freeze(new C()),{deleteProperty(){return 1;}});
            console.log(delete q.fn,q.fn());
        """, "type type false type false type\n"*2 + "type true type true false true\ntype\ntrue 1\n")

    def test_delete_callable_proxy_uses_function_record(self):
        self.compare("""
            function fn(n){return n+1;}
            fn.tag = 5;
            const proxy = new Proxy(fn,{deleteProperty:Reflect.deleteProperty});
            console.log(proxy.tag,delete proxy.tag,fn.tag,proxy(4));
            console.log(Reflect.deleteProperty(proxy,"prototype"),typeof fn.prototype);
            console.log(delete proxy.name,proxy.name==="",Reflect.deleteProperty(fn,"length"),proxy.length);
            const fake = new Proxy(fn,{deleteProperty(){return true;}});
            try { delete fake.prototype; } catch (e) { console.log(e.name); }
            const log = [];
            const observed = new Proxy(fn,{get(t,k,r){log.push(k);return Reflect.get(t,k,r);}});
            const bound = observed.bind(null);
            console.log(log.join(","),bound.length,bound.name==="bound ",bound(6));
        """, "5 true undefined 5\nfalse object\ntrue true true 0\nTypeError\nbind,name 0 true 7\n")

    def test_delete_awaited_key_failure_and_repair(self):
        case = self.root / "cache.test.js"
        source = """
            import {test, expect} from "vitest";
            class Cache { first=1; second=2; }
            test("evict", async () => {
                const target = new Cache();
                const log = [];
                const proxy = new Proxy(target,{
                    get(){throw Error("unexpected read");},
                    deleteProperty(t,k){
                        log.push(k);
                        return Reflect.deleteProperty(t,k);
                    }
                });
                function select(){log.push("base");return proxy;}
                const ok = delete select()[await Promise.resolve("first")];
                expect(ok).toBe(true);
                expect("first" in target).toBe(false);
                expect(log.join(",")).toBe("base,first");
                const holder = await Promise.resolve({proxy});
                expect(delete (await Promise.resolve(holder)).proxy.second).toBe(true);
                expect("second" in target).toBe(false);
            });
            test("keep", () => {
                const cache = new Cache();
                const proxy = new Proxy(cache,{deleteProperty(){return false;}});
                expect(Reflect.deleteProperty(proxy,"first")).toBe(false);
                expect(cache.first).toBe(1);
            });
        """
        for failed in (0, 1, 0):
            case.write_text(source.replace("return Reflect.deleteProperty(t,k);","return true;") if failed else source)
            for binary, mode in (("bloodjs","--test"), ("bloodtest","--blood")):
                with self.subTest(binary=binary, failed=failed):
                    proc = self.cli(ROOT / binary, mode, "--json", case, status=failed)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, 2-failed, failed, 0], report,
                    )
                    self.assertEqual(len(report["errors"]), failed, report)
                    if failed:
                        self.assertIn("evict",report["errors"][0])
                        self.assertIn("expected true toBe false",report["errors"][0])

    def test_class_name_deletion_and_redefinition(self):
        self.compare("""
            class Base {}
            class Derived extends Base {}
            console.log(Reflect.deleteProperty(class {}, "name"));
            console.log(Reflect.deleteProperty(Derived, "name"), Derived.name,
                        Object.hasOwn(Derived, "name"), Reflect.ownKeys(Derived).includes("name"));
            console.log(Object.getOwnPropertyDescriptor(Derived, "name") === undefined,
                        Object.hasOwn(Object.getOwnPropertyDescriptors(Derived), "name"));
            Object.defineProperty(Derived, "name", {value:"fixed", configurable:false});
            console.log(Derived.name, Object.hasOwn(Derived, "name"), Reflect.deleteProperty(Derived, "name"));
        """, "true\ntrue Base false false\ntrue false\nfixed true false\n")

    def test_json_forwards_properties_and_propagates_trap_errors(self):
        self.compare("""
            const p = new Proxy({x:1}, {});
            console.log(JSON.stringify(p));
            const stop = {};
            try { JSON.stringify(new Proxy(p, {ownKeys() {throw stop;}})); }
            catch (e) { console.log(e === stop); }
        """, '{"x":1}\ntrue\n')

    def test_unsupported_features_cannot_be_caught(self):
        for expr, message in (
            ("const f=new Proxy(()=>0,{apply(){return f();}});f()", "Maximum call stack size exceeded"),
            ("function f(){return Reflect.apply(f,null,[]);} f()", "Maximum call stack size exceeded"),
            ("new Proxy({}, [])", "plain object"),
            ("const P=new Proxy(function(){},{construct(){return new P();}});new P()", "Maximum call stack size exceeded"),
            ("new (new Proxy(function(){},{construct(){return missingName();}}))()", "Undefined name"),
            ("Reflect.apply(()=>0,null,{length:1000000})", "argument limit"),
            ("new Proxy(()=>0,{apply(){return missingName();}})()", "Undefined name"),
            # A sloppy setter boxes the number before the write.
            ("Reflect.set({set x(v){'use strict';this.n=v;}},'x',3,1)", "Unsupported write"),
            ("Object.hasOwn(new Proxy({},{getOwnPropertyDescriptor(){return missingName();}}),'x')", "Undefined name"),
            ("Object.freeze(new Proxy(p, {defineProperty(){return missingName();}}))", "Undefined name"),
            ("const q=new Proxy({},{ownKeys(){return Reflect.ownKeys(q);}});Reflect.ownKeys(q)", "Maximum call stack size exceeded"),
            ("Object.keys(new Proxy({},{ownKeys(){return {length:999999};}}))", "key limit"),
            ("const q=new Proxy({},{deleteProperty(){return delete (1).x;}});delete q.x", "deletion"),
            ("const q=new Proxy({},{deleteProperty(){return delete q.x;}});delete q.x", "Maximum call stack size exceeded"),
            ("const q=new Proxy({},{deleteProperty(){return unknown();}});delete q.x", "Undefined name"),
            ("({...new Proxy({},{ownKeys(){return missingName();}})})", "Undefined name"),
            ("JSON.stringify(new Proxy(p, {ownKeys(){return missingName();}}))", "Undefined name"),
            ("new Proxy({}, {get(t,k,r){return r[k];}}).x", "Maximum call stack size exceeded"),
            ("new Proxy({}, {set(t,k,v,r){r[k]=v; return true;}}).x=3", "Maximum call stack size exceeded"),
            ("({set x(v){this.x=v;}}).x=3", "Maximum call stack size exceeded"),
            ("Reflect.get({get x(){return Reflect.get(this,'x');}},'x')", "Maximum call stack size exceeded"),
        ):
            with self.subTest(expr=expr):
                # Only a recursion error may be caught, so any other limit must not print the marker.
                handler = "if (e instanceof RangeError) throw e;" if "call stack" in message else 'console.log("hidden");'
                source = 'const p=new Proxy({x:1},{});try {' + expr + '}catch(e){' + handler + '}'
                result = self.cli(ROOT / "bloodjs", "-e", source, status=1)
                self.assertIn(message, result.stderr)
                self.assertNotIn("hidden", result.stdout)

    def test_a_proxied_cleanup_waits_for_its_thenable(self):
        case = self.root / "cleanup.test.js"
        case.write_text("""import {beforeEach, test, expect} from "vitest";
            beforeEach(() => {
                // Keep the proxy heap index beyond the end of the program.
                for (let i=0; i<200; i++) { const record={}; }
                return new Proxy(() => ({then(){}}), {});
            });
            test("cleanup", () => { expect(true).toBe(true); });
        """)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            proc = self.cli(ROOT / binary, mode, "--json", case, status=1)
            report = json.loads(proc.stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual(len(report["errors"]), 1, report)
            self.assertIn("cleanup (afterEach): Promise did not settle and no jobs remain", report["errors"][0])

    def test_dynamic_thenables_and_unsupported_comparisons_cannot_pass(self):
        case = self.root / "protocol.test.js"
        case.write_text("""
            import {test, expect} from "vitest";
            const p = new Proxy({}, {get(t,k){ if (k === "then") throw Error("not resolved"); }});
            test("return", () => p);
            test("resolve", async () => { await Promise.resolve(p); });
            test("deep", () => { expect(p).not.toEqual({}); });
            test("identity", () => { expect(p).toBe(p); });
        """)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            proc = self.cli(ROOT / binary, mode, "--json", case, status=1)
            report = json.loads(proc.stdout)
            self.assertEqual(
                [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                ["bloodjs", 1, 1, 3, 0], report,
            )
            self.assertIn("not resolved", report["errors"][0])
            self.assertIn("not resolved", report["errors"][1])
            self.assertIn("not.toEqual {}", report["errors"][2])

    def test_async_failure_and_repair_in_blood(self):
        case = self.root / "store.test.js"
        source = """
            import {test, expect} from "vitest";
            test("writes through a proxy", async () => {
                const state = {count: 2};
                const p = new Proxy(state, {
                    set(t,k,v,r) { return Reflect.set(t,k,v*3,r); },
                    get(t,k,r) { return Reflect.get(t,k,r); },
                    has(t,k) { return Reflect.has(t,k); }
                });
                p.count += await Promise.resolve(1);
                expect((await Promise.resolve("count")) in p).toBe(true);
                expect(p[await Promise.resolve("count")]).toBe(9);
                expect(state.count).toBe(9);
            });
        """
        for failed in (0, 1, 0):
            case.write_text(source.replace("v*3", "v*4") if failed else source)
            for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, failed=failed):
                    proc = self.cli(ROOT / binary, mode, "--json", case, status=failed)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, 1 - failed, failed, 0], report,
                    )
                    self.assertEqual(len(report["errors"]), failed, report)
                    if failed:
                        self.assertIn("12", report["errors"][0])

    def test_proxy_strict_equal_preserves_prototype_identity(self):
        case = self.root / "proto_strict.test.js"
        case.write_text("""
            import {test, expect} from "vitest";
            class Box { constructor(v) { this.v = v; } }
            class Other { constructor(v) { this.v = v; } }
            test("strict equal respects class and null prototypes through proxies", () => {
                const p = new Proxy(new Box(1), {});
                expect(p).toStrictEqual(new Box(1));
                expect(p).not.toStrictEqual({v: 1});
                expect(p).not.toStrictEqual(new Other(1));
                expect({nested: p}).toStrictEqual({nested: new Box(1)});
                expect({nested: p}).not.toStrictEqual({nested: {v: 1}});
                const nullP = new Proxy(Object.assign(Object.create(null), {a: 1}), {});
                expect(nullP).toStrictEqual(Object.assign(Object.create(null), {a: 1}));
                expect(nullP).not.toStrictEqual({a: 1});
                const spoof = new Proxy({v: 1}, { getPrototypeOf() { return Box.prototype; } });
                expect(spoof).toStrictEqual(new Box(1));
                expect(spoof).not.toStrictEqual({v: 1});
                const sparse = new Proxy([1, , 3], {});
                expect(sparse).toStrictEqual([1, , 3]);
                expect(sparse).not.toStrictEqual([1, undefined, 3]);
            });
        """)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = self.cli(ROOT / binary, mode, "--json", case, status=0)
                report = json.loads(proc.stdout)
                self.assertEqual(
                    [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                    ["bloodjs", 1, 1, 0, 0], report,
                )



if __name__ == "__main__":
    unittest.main()
