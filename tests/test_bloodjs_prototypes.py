"""Mutable ordinary prototype chains in the standalone BloodJS VM."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")
NODE = shutil.which("node")


class Prototypes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "case.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=10,
                              env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.case.write_text(source)
        for tool in TOOLS + ((NODE,) if NODE else ()):
            with self.subTest(tool=tool):
                proc = self.cli(tool, self.case)
                self.assertEqual(proc.stdout, expected)
                self.assertEqual(proc.stderr, "")

    def test_identity_aliases_null_and_live_lookup(self):
        self.compare("""
            const key=Symbol('key');
            const root={x:1, [key]:9}, middle=Object.create(root);
            const target=Object.create(null), alias=target;
            function read(a) { return a.x; }
            console.log(read(alias),alias instanceof Object,'constructor' in alias);
            console.log(Object.setPrototypeOf(target,middle)===target,
                        Object.getPrototypeOf(alias)===middle,root.isPrototypeOf(alias));
            console.log(alias.__proto__===middle);
            console.log(read(alias),alias[key],key in alias,'x' in target,
                        alias.constructor===Object,alias instanceof Object);
            root.x=3;
            console.log(read(target),Object.keys(target).length,alias.hasOwnProperty('x'));
            alias.x=4;
            console.log(read(target),root.x,alias.propertyIsEnumerable('x'));
            delete target.x;
            Object.setPrototypeOf(middle,null);
            console.log(read(target),key in alias,target instanceof Object,typeof target.constructor);
            Object.setPrototypeOf(alias,null);
            console.log(Object.getPrototypeOf(target)===null,'constructor' in alias);
            Object.setPrototypeOf(target,Object.prototype);
            console.log(Object.getPrototypeOf(alias)===Object.prototype,alias instanceof Object);
        """, "undefined false false\ntrue true true\ntrue\n1 9 true true true true\n"
             "3 0 false\n4 3 true\nundefined false false undefined\ntrue false\ntrue true\n")

    def test_setters_and_argument_evaluation(self):
        self.compare("""
            const log=[];
            const input={get target(){log.push('target');return dst},
                         get proto(){log.push('proto');return parent}};
            const dst=Object.create({v:2});
            const parent={get v(){log.push('get');return this.count},
                          set v(x){log.push('set');this.count=x}};
            Object.setPrototypeOf(input.target,input.proto);
            console.log(log.join());
            dst.v=4;
            console.log(dst.v,log.join(),Object.keys(dst).join(),Object.hasOwn(parent,"count"));
            Object.preventExtensions(dst);
            dst.v=7;
            console.log(dst.v,log.join(),Object.isExtensible(dst));
            Object.defineProperty(parent,'readonly',{value:1});
            try {dst.readonly=3} catch(e) {console.log(e.name)}
            console.log(dst.readonly, Object.hasOwn(dst,'readonly'));
        """, "target,proto\n4 target,proto,set,get count false\n"
             "7 target,proto,set,get,set,get false\nTypeError\n1 false\n")

    def test_constructor_and_static_inheritance(self):
        self.compare("""
            function Base(v){this.v=v}
            Base.tag='base';
            Base.prototype.get=function(){return this.v};
            Object.defineProperty(Base,'size',{get(){return this.factor*2}, set(n){this.factor=n}});
            function Child(v){Base.apply(this,[v])}
            const early=new Child(5);
            Object.setPrototypeOf(Child,Base);
            Object.setPrototypeOf(Child.prototype,Base.prototype);
            Child.size=4;
            const c=new Child(7);
            console.log(Child.tag,'tag' in Child,Object.hasOwn(Child,'tag'),Child.size,Base.factor,c.get());
            console.log(c.constructor===Child,early.get(),early instanceof Base,Child instanceof Function,
                        Child instanceof Base);
            console.log(Object.getPrototypeOf(Child)===Base,Object.getPrototypeOf(Base)===Function.prototype,
                        Child.constructor===Function);
            Object.setPrototypeOf(Child,null);
            console.log(Child instanceof Object,Child instanceof Function,typeof Child.call,
                        typeof Child.bind,'bind' in Child,typeof Child.size);
            Object.setPrototypeOf(Child,Function.prototype);
            console.log(Child instanceof Object,Child instanceof Function,'bind' in Child,typeof Child.call);
            Object.setPrototypeOf(Child.prototype,null);
            console.log(c instanceof Base,c instanceof Child,c instanceof Object,typeof c.get);
            const q={};
            Object.setPrototypeOf(q,Child);
            console.log(q instanceof Function,q instanceof Object,q.prototype===Child.prototype);
            try {Object.setPrototypeOf(Child,q)} catch(e) {console.log(e.name)}
        """, "base true false 8 undefined 7\ntrue 5 true true false\ntrue true true\n"
             "false false undefined undefined false undefined\ntrue true true function\n"
             "false true false undefined\ntrue true true\nTypeError\n")

    def test_cycles_and_invalid_arguments_are_atomic(self):
        self.compare("""
            function check(fn){try{fn();console.log('miss')}catch(e){console.log(e.name,e instanceof TypeError)}}
            const a={},b={},c=function(){};
            Object.setPrototypeOf(a,b);
            Object.setPrototypeOf(b,c);
            check(()=>Object.setPrototypeOf(c,a));
            check(()=>Object.setPrototypeOf(b,a));
            check(()=>Object.setPrototypeOf(a,a));
            console.log(Object.getPrototypeOf(c)===Function.prototype,
                        Object.getPrototypeOf(b)===c,Object.getPrototypeOf(a)===b);
            check(()=>Object.setPrototypeOf(null,{}));
            check(()=>Object.getPrototypeOf(undefined));
            check(()=>Object.setPrototypeOf({},7));
            check(()=>Object.setPrototypeOf(1,false));
            check(()=>Object.setPrototypeOf(a));
            check(()=>Object.setPrototypeOf({},Symbol('key')));
            console.log(Object.setPrototypeOf(7,null),Object.setPrototypeOf('ok',{}),
                        Object.setPrototypeOf(Object.prototype,null)===Object.prototype);
            check(()=>Object.setPrototypeOf(Object.prototype,{}));
        """, "TypeError true\n" * 3 + "true true true\n" + "TypeError true\n" * 6 +
             "7 ok true\nTypeError true\n")

    def test_frozen_and_non_extensible_targets(self):
        self.compare("""
            const proto={x:5};
            const a=Object.create(proto);
            a.n=1;
            const f=function(){};
            Object.setPrototypeOf(f,proto);
            for(const target of [Object.preventExtensions(a),Object.freeze(f),Object.freeze({n:1})]){
                const parent=Object.getPrototypeOf(target);
                console.log(Object.setPrototypeOf(target,parent)===target,
                            Object.isExtensible(target),Object.isFrozen(target));
                try{Object.setPrototypeOf(target,null)}catch(e){console.log(e.name)}
                try{Object.defineProperty(target,'new',{value:5})}catch(e){console.log(e.name)}
                try{target.y=9}catch(e){console.log(e.name)}
                console.log(Object.getPrototypeOf(target)===parent,Object.hasOwn(target,'y'));
            }
            a.n=3;
            console.log(a.n,a.x,f.x);
        """, "true false false\n" + "TypeError\n"*3 + "true false\n" +
             ("true false true\n" + "TypeError\n"*3 + "true false\n")*2 + "3 5 5\n")

    def test_inherited_has_instance_is_called_only_for_instanceof(self):
        self.compare("""
            function Base(){}
            function Derived(){}
            const seen=[];
            Object.defineProperty(Base,Symbol.hasInstance,{
                value:function(v){seen.push(this===Derived); return v===42}
            });
            Object.setPrototypeOf(Derived,Base);
            console.log(seen.length,42 instanceof Derived,3 instanceof Derived,seen.join());
        """, "0 true false true,true\n")

    def test_inherited_methods_keep_the_original_receiver(self):
        self.compare("""
            function Base() {}
            function Child() {}
            Base.lookup=function(){return this.label};
            Base.call=function(){return this.label+"!"};
            Child.label="child";
            Object.setPrototypeOf(Child,Base);
            console.log(Child.lookup(),Child.call(),Object.hasOwn(Child,"call"));
            const proto={method(){return this.value}};
            for(const obj of [{value:2},Object.fromEntries([["value",3]]),JSON.parse('{"value":4}')]){
                Object.setPrototypeOf(obj,proto);
                console.log(obj.method(),Object.hasOwn(obj,'method'));
            }
        """, "child child! false\n2 false\n3 false\n4 false\n")

    def test_legacy_event_emitter(self):
        self.compare("""
            import {EventEmitter} from "node:events";
            function Legacy(label){EventEmitter.call(this); this.label=label}
            Object.setPrototypeOf(Legacy,EventEmitter);
            Object.setPrototypeOf(Legacy.prototype,EventEmitter.prototype);
            function Derived(label) { Legacy.call(this,label); }
            Object.setPrototypeOf(Derived,Legacy);
            Object.setPrototypeOf(Derived.prototype,Legacy.prototype);
            const events=[];
            const e=new Derived("x");
            e.on("value", function(n){events.push(this.label+n)});
            e.emit("value",3);
            console.log(events.join(),e instanceof EventEmitter,e instanceof Legacy,
                        Derived.listenerCount(e,"value"),e.constructor===Derived);
            console.log(Legacy.call===Function.prototype.call,Derived.apply===Function.prototype.apply);
        """, "x3 true true 1 true\ntrue true\n")

    def test_typed_array_changes_prototype_without_losing_storage(self):
        self.compare("""
            const a = new Uint8Array(1), other = new Uint8Array(1), proto = {};
            console.log(Object.setPrototypeOf(a, proto) === a,
                        Object.getPrototypeOf(a) === proto, a.length);
            proto.flag = 42;
            a[0] = 257;
            console.log(a[0], a.flag, other.flag, other.length, ArrayBuffer.isView(a));
        """, "true true undefined\n1 42 undefined 1 true\n")

    def test_array_and_host_parents_preserve_identity(self):
        self.compare("""
            for (const parent of [[], globalThis, process]) {
                const child = {};
                console.log(Object.setPrototypeOf(child, parent) === child,
                            Object.getPrototypeOf(child) === parent, child.__proto__ === parent);
            }
        """, "true true true\n" * 3)

    def test_unsupported_targets_do_not_succeed(self):
        for args in ("globalThis,{}", "process,{}", "process.env,{}", "process.versions,{}",
                     "Math,{}", "Array,{}", "Function.prototype,{}"):
            self.case.write_text('try { Object.setPrototypeOf(' + args + '); } catch(e) {} console.log("ran")')
            for tool in TOOLS:
                with self.subTest(tool=tool, args=args):
                    proc = self.cli(tool, self.case, status=1)
                    self.assertIn("Unsupported prototype", proc.stderr)
                    self.assertEqual(proc.stdout, "")

    def test_no_proxy_fallback_and_bounded_traversal(self):
        for source, error in (
            ("function f(){f.call(this)} f();", "recursion limit"),
            ("let obj={}; for(let i=0;i<140;i++) obj=Object.create(obj); obj.missing;", "chain too deep"),
        ):
            self.case.write_text(source)
            for tool in TOOLS:
                with self.subTest(tool=tool, source=source):
                    self.assertIn(error, self.cli(tool, self.case, status=1).stderr)

    def test_inheritance_in_typed_tests_failure_and_repair(self):
        module = """
            function Base(n: number) {this.n=n;}
            Base.prototype.scale=function(){return this.n*2};
            Base.kind="base";
            export function Item(n: number) {Base.call(this,n)}
            Object.setPrototypeOf(Item,Base);
            Object.setPrototypeOf(Item.prototype,Base.prototype);
        """
        case = self.root / "item.test.ts"
        case.write_text("""
            import {Item} from "./item.js";
            import {test, expect} from "vitest";
            test("scale",()=>expect(new Item(6).scale()).toBe(12));
            test("static",()=>expect(Item.kind).toBe("base"));
        """)
        for broken in (False, True, False):
            (self.root / "item.ts").write_text(module.replace("n*2", "n*3") if broken else module)
            for tool in TOOLS:
                report = json.loads(self.cli(tool, "--test", "--json", case, status=int(broken)).stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 2 - int(broken), int(broken), 0], report)
                self.assertEqual(len(report["errors"]), int(broken))
                if broken:
                    self.assertIn("scale", report["errors"][0])
                    self.assertIn("toBe", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
