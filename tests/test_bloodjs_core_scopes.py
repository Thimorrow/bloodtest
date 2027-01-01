"""Functions and scopes behave alike before and after translation.

compiled.blood translates a function on its second call, or on the first if it
has a loop. Every case therefore runs four times and has to give one answer.
"""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")

PRELUDE = r"""
const show = v => typeof v === "function" ? "fn:" + v.name : typeof v === "string" ? JSON.stringify(v)
    : v === null || typeof v !== "object" ? String(v) : v === globalThis ? "global" : v instanceof Error ? v.name
    : Array.isArray(v) ? "[" + v.map(show).join() + "]" : "{" + Object.keys(v).map(k => k + ":" + show(v[k])).join() + "}";
// The name of whatever a function throws, otherwise its result.
const E = f => { try { return f() } catch (e) { return e instanceof Error ? e.name : e } };
function CASE(name, run) {
    const rounds = [1, 2, 3, 4].map(() => show(E(run)));
    console.log(name + " => " + (new Set(rounds).size === 1 ? rounds[0] : "varies: " + rounds.join(" | ")));
}
"""

# Name, function body, result. A second result applies to strict code. Thrown
# errors appear as their name, because the wording is not that of Node.
CASES = [
    ("let closures",
     "const a=[];for(let i=0;i<3;i++)a.push(()=>i);return a.map(f=>f())",
     "[0,1,2]"),
    ("let closures mutate in body",
     "const a=[];for(let i=0;i<6;i++){a.push(()=>i++);i++}return [a.map(f=>f()),a.map(f=>f())]",
     "[[1,3,5],[2,4,6]]"),
    ("closure in test and update",
     "const a=[];for(let i=0;a.push(()=>i),i<3;a.push(()=>i*10),i++);return a.map(f=>f())",
     "[0,10,1,20,2,30,3]"),
    ("closure in init setter",
     "let g;const a=[];for(let i=0,f=()=>{i++};i<3;i++){f();a.push(i);if(a.length>5)break}return a",
     "[0,1,2]"),
    ("one captured of two",
     "const a=[];for(let i=0,j=9;i<3;i++,j--)a.push(()=>j);return a.map(f=>f())",
     "[9,8,7]"),
    ("labelled continue closure",
     "const a=[];o:for(let i=0;i<3;i++){for(let j=0;j<3;j++){if(j==1)continue o;a.push(()=>[i,j])}}return a.map(f=>f())",
     "[[0,0],[1,0],[2,0]]"),
    ("for of let reassign closure",
     "const a=[];for(let x of [1,2,3]){a.push(()=>x);x*=2}return a.map(f=>f())",
     "[2,4,6]"),
    ("for of destruct closure",
     "const a=[];for(const [x,{y}] of [[1,{y:2}],[3,{y:4}]])a.push(()=>x+y);return a.map(f=>f())",
     "[3,7]"),
    ("for of default closure",
     "const a=[];for(const {x=()=>y,y=2} of [{},{y:5}])a.push(x);return a.map(f=>f())",
     "[2,5]"),
    ("for of header tdz",
     "const x=1;for(const x of [x]){}return 0",
     '"ReferenceError"'),
    ("for of header tdz closure",
     "let f;const q=[1];for(const x of (f=()=>x,q)){}return f()",
     '"ReferenceError"'),
    ("for let header tdz",
     "for(let i=i;i<1;){}return 0",
     '"ReferenceError"'),
    ("do block closures",
     "const a=[];let i=0;do{let k=i++;a.push(()=>++k)}while(i<3);return [a.map(f=>f()),a.map(f=>f())]",
     "[[1,2,3],[2,3,4]]"),
    ("tdz let",
     "const f=()=>{return x;let x=1};return f()",
     '"ReferenceError"'),
    ("tdz const block",
     "{const g=()=>x;const r=E(g);const x=3;return [r,g()]}",
     '["ReferenceError",3]'),
    ("tdz in own init",
     "let x=x+1;return x",
     '"ReferenceError"'),
    ("tdz function hoisted uses let",
     "const r=E(()=>h());let z=2;function h(){return z}return [r,h()]",
     '["ReferenceError",2]'),
    ("tdz switch",
     "const o=[];for(const v of [0,1]){try{switch(v){case 0:let q=1;o.push(q);break;case 1:o.push(q)}}catch(e){o.push(e.message)}}return o",
     '''[1,"Cannot access 'q' before initialization"]'''),
    ("tdz switch closure",
     "const o=[];for(const v of [0,1]){try{switch(v){case 0:let q=1;o.push((()=>q)());break;case 1:o.push((()=>q)())}}catch(e){o.push(e.message)}}return o",
     '''[1,"Cannot access 'q' before initialization"]'''),
    ("tdz loop body second round",
     "const o=[];for(let i=0;i<3;i++){try{if(i==1){o.push(y)}let y=i;o.push(y)}catch(e){o.push(e.message)}}return o",
     '''[0,"Cannot access 'y' before initialization",2]'''),
    ("tdz compound",
     "try{x+=1}catch(e){return e.message}let x=1",
     '''"Cannot access 'x' before initialization"'''),
    ("tdz logical",
     "try{x??=1}catch(e){return e.message}let x=1",
     '''"Cannot access 'x' before initialization"'''),
    ("tdz destruct self",
     "let [a=b,b=1]=[];return a",
     '"ReferenceError"'),
    ("const assign",
     "const x=1;x=2;return x",
     '"TypeError"'),
    ("const assign closure",
     "const x=1;(()=>{x=2})();return x",
     '"TypeError"'),
    ("const logical short",
     "const x=1;x||=2;x??=3;return x",
     "1"),
    ("const for",
     "for(const i=0;i<2;i++){}",
     '"TypeError"'),
    ("const for no step",
     "let n=0;for(const i=0;n<2;n++){n+=i}return n",
     "2"),
    ("const for of assign",
     "for(const x of [1]){x=2}",
     '"TypeError"'),
    ("const compound valueOf order",
     'const o=[];const x={valueOf(){o.push("v");return 1}};try{x+=(o.push("r"),1)}catch(e){o.push(e.name)}return o',
     '["r","v","TypeError"]'),
    ("shadow closure",
     "let x=1;const a=[()=>x];{let x=2;a.push(()=>x);{let x=3;a.push(()=>x);x=4}x=5}x=6;return a.map(f=>f())",
     "[6,5,4]"),
    ("shadow partly captured",
     "let x=1;{let x=2;x++}const f=()=>x;x=9;{let x=7;x}return f()",
     "9"),
    ("shadow param closure block",
     "function f(x){const g=()=>x;{let x=5;x++;var h=()=>x}return [g(),h()]}return [f(1),f(2),f(3)]",
     "[[1,6],[2,6],[3,6]]"),
    ("catch param closure loop",
     "const a=[];for(let i=0;i<3;i++)try{throw i*2}catch(e){a.push(()=>e)}return a.map(f=>f())",
     "[0,2,4]"),
    ("catch destruct default",
     "try{throw {}}catch({a=1,b=()=>a}){return b()}",
     "1"),
    ("catch var same",
     "try{throw 1}catch(e){var e=2}return e",
     "undefined"),
    ("switch closures",
     "const a=[];for(const k of [0,1,2])switch(k){case 0:let z=k;a.push(()=>z);break;case 1:{let z=k+10;a.push(()=>z)}default:a.push(()=>k)}return a.map(f=>f())",
     "[0,11,1,2]"),
    ("hoisted twice",
     "function h(){return 1}function h(){return 2}return h()",
     "2"),
    ("fn param same name as function",
     "function f(x){return typeof x;function x(){}}return [f(1),f(2),f(3)]",
     '["function","function","function"]'),
    ("fn param var same init",
     "function f(x){var x=x||5;return x}return [f(1),f(0),f()]",
     "[1,5,5]"),
    ("var default separate",
     "function f(x,g=()=>x){var x;const a=x;x=2;return [a,x,g()]}return [f(1),f(5),f()]",
     "[[1,2,1],[5,2,5],[undefined,2,undefined]]"),
    ("body fn same as param default",
     "function f(x,g=()=>x){function x(){}return [typeof x,g()]}return [f(1),f(5),f(6)]",
     '[["function",1],["function",5],["function",6]]'),
    ("default sees other",
     "function f(a,b=a+1,c=a+b){return [a,b,c]}return [f(1),f(1,5),f(1,undefined,9),f()]",
     "[[1,2,3],[1,5,6],[1,2,9],[undefined,NaN,NaN]]"),
    ("default later tdz",
     "function f(a=b,b=1){return a}return [E(()=>f()),f(3),E(()=>f(undefined,2))]",
     '["ReferenceError",3,"ReferenceError"]'),
    ("default self tdz outer",
     "const a=1;function f(a=a){return a}return [E(()=>f()),f(3),f(4)]",
     '["ReferenceError",3,4]'),
    ("default closure sets",
     "function f(a,g=v=>{a=v}){g(4);return a}return [f(1),f(2),f(3)]",
     "[4,4,4]"),
    ("default body not visible",
     'const y="outer";function f(g=()=>y){const y="inner";return [g(),y]}return [f(),f(),f()]',
     '[["outer","inner"],["outer","inner"],["outer","inner"]]'),
    ("default body fn not visible",
     'const q=()=>"outer";function f(g=()=>q()){function q(){return "inner"}return [g(),q()]}return [f(),f(),f()]',
     '[["outer","inner"],["outer","inner"],["outer","inner"]]'),
    ("default eval order",
     'const o=[];function f(a=o.push("a"),b=o.push("b")){}f();f(1);f(undefined,1);f();return o',
     '["a","b","b","a","a","b"]'),
    ("default this",
     "const o={v:3,f(a=this.v){return a}};return [o.f(),o.f(1),o.f()]",
     "[3,1,3]"),
    ("rest",
     "function f(a,...r){return [a,r]}return [f(),f(1),f(1,2,3),f(1,2)]",
     "[[undefined,[]],[1,[]],[1,[2,3]],[1,[2]]]"),
    ("rest closure",
     "function f(...r){return ()=>r.length}return [f()(),f(1)(),f(1,2)(),f(3,4,5)()]",
     "[0,1,2,3]"),
    ("rest pattern",
     "function f(a,...[b,c=7]){return [a,b,c]}return [f(),f(1),f(1,2,3),f(1,2)]",
     "[[undefined,undefined,7],[1,undefined,7],[1,2,3],[1,2,7]]"),
    ("rest and recursion",
     "function f(n,...r){return n?f(n-1,...r,n):r}return [f(3),f(2,9),f(0)]",
     "[[3,2,1],[9,2,1],[]]"),
    ("extra args locals",
     "function f(a){let b;let c;return [a,b,c]}return [f(1,2,3),f(4,5,6),f()]",
     "[[1,undefined,undefined],[4,undefined,undefined],[undefined,undefined,undefined]]"),
    ("named fn expr assign",
     "const f=function g(){g=1;return typeof g};return [E(f),E(f),E(f)]",
     '["function","function","function"]', '["TypeError","TypeError","TypeError"]'),
    ("named fn expr shadow var",
     "const f=function g(){var g=1;return typeof g};return [f(),f(),f()]",
     '["number","number","number"]'),
    ("named fn expr closure",
     "const f=function g(){return ()=>g};return [f()()===f,f()()===f]",
     "[true,true]"),
    ("mutual",
     "function even(n){return n==0||odd(n-1)}function odd(n){return n!=0&&even(n-1)}return [even(10),odd(7),even(501)]",
     "[true,true,false]"),
    ("deep recursion",
     "function d(n){return n?1+d(n-1):0}return [d(10),d(3000),d(7000)]",
     "[10,3000,7000]"),
    ("stack overflow recover",
     "let c=0;function d(){c++;try{return d()}catch(e){return e instanceof RangeError}}return [d(),c>500]",
     "[true,true]"),
    ("compound closure order",
     "let t=1;const set=()=>{t=10;return 1};t+=set();return t",
     "2"),
    ("operand order",
     "let a=1;const r=a+(a=5)+a;return r",
     "11"),
    ("operand order call",
     "function f(...r){return r}let a=1;return f(a,a=2,a,a++,a)",
     "[1,2,2,2,3]"),
    ("operand index order 2",
     "let i=0;const a=[5,6,7];a[i++]+=a[i++];return [a,i]",
     "[[11,6,7],2]"),
    ("swap in loop closures",
     "let a=1,b=2;const g=()=>[a,b];for(let i=0;i<3;i++)[a,b]=[b,a+b];return g()",
     "[5,8]"),
    ("block fn closure",
     "const a=[];for(let i=0;i<3;i++){function q(){return i}a.push(q)}return a.map(f=>f())",
     "[0,1,2]"),
    ("let in loop reset closure",
     'const o=[];for(let i=0;i<3;i++){let v;o.push(v);v=i;o.push(()=>v)}return o.map(x=>typeof x=="function"?x():x)',
     "[undefined,0,undefined,1,undefined,2]"),
    ("inferred names",
     'const a=()=>{};let b=function(){};const c=class{};const o={d:()=>{},e(){},["f"+1]:()=>{},g:class{}};let h;h=()=>{};return [a,b,c,o.d,o.e,o.f1,o.g,h].map(f=>f.name)',
     '["a","b","c","d","e","f1","g","h"]'),
    ("inferred names comma paren",
     "const a=(0,()=>{});const b=(()=>{});const c=1?()=>{}:0;const d=0||(()=>{});return [a,b,c,d].map(f=>f.name)",
     '["","b","",""]'),
    ("this fn",
     'function f(){return this===undefined?"u":this===globalThis?"g":typeof this}return [f(),f(),f.call(1),f.call("a"),f.call(null),f.call({}),f.call(true),f.call(1n),f.call(Symbol())]',
     '["g","g","object","object","g","object","object","object","object"]', '["u","u","number","string","object","object","boolean","bigint","symbol"]'),
    ("this register fn loop",
     'function f(){let s=[];for(let i=0;i<2;i++)s.push(typeof this);return s}return [f.call(5),f.call("x"),f.call()]',
     '[["object","object"],["object","object"],["object","object"]]', '[["number","number"],["string","string"],["undefined","undefined"]]'),
    ("this method grouped",
     'const o={v:1,f(){return this&&this.v}};return [(o.f)(),(o.f)(),(o["f"])(),o?.f(),o?.["f"]()]',
     "[1,1,1,1,1]"),
    ("this primitive method",
     'Number.prototype.zz=function(){return [typeof this,this+1]};String.prototype.zz=function(){return [typeof this,this.length]};const r=[(5).zz(),"ab".zz(),(6).zz(),"abc".zz()];delete Number.prototype.zz;delete String.prototype.zz;return r',
     '[["object",6],["object",2],["object",7],["object",3]]', '[["number",6],["string",2],["number",7],["string",3]]'),
    ("this primitive getter",
     'Object.defineProperty(Number.prototype,"zg",{get(){return typeof this},configurable:true});const r=[(5).zg,(6).zg,(7).zg];delete Number.prototype.zg;return r',
     '["object","object","object"]', '["number","number","number"]'),
    ("this arrow nested",
     "const o={v:2,f(){return [1,2].map(x=>x*this.v)}};return [o.f(),o.f.call({v:3}),o.f()]",
     "[[2,4],[3,6],[2,4]]"),
    ("this arrow fn own",
     "function f(){const g=()=>this;return g()===this}return [f(),f.call({}),f.call(1)]",
     "[true,true,true]"),
    ("this callback prim arg",
     'return [1,2,3].map(function(x){return typeof this},"s")',
     '["object","object","object"]', '["string","string","string"]'),
    ("this callee from array",
     "const a=[function(){return this===a},5];return [a[0](),a[0](),a[0]()]",
     "[true,true,true]"),
    ("getters setters",
     "const o={_v:1,get v(){return this._v*2},set v(x){this._v=x+1}};o.v=4;o.v+=1;o.v++;return [o.v,o._v]",
     "[52,26]"),
    ("getter inherited",
     "const p={get me(){return this.n}};const a=Object.create(p,{n:{value:4}});const b=Object.create(p);b.n=7;return [a.me,b.me,a.me,p.me]",
     "[4,7,4,undefined]"),
    ("call apply bind",
     "function f(a,b){return [this&&this.x,a,b]}const g=f.bind({x:1},2);return [f.call({x:5},1,2),f.apply({x:6},[3,4]),g(3),g.call({x:9},8),f.apply({x:7}),f.apply({x:7},null)]",
     "[[5,1,2],[6,3,4],[1,2,3],[1,2,8],[7,undefined,undefined],[7,undefined,undefined]]"),
    ("bind new",
     "function P(a,b){this.a=a;this.b=b}const Q=P.bind({z:1},1);const q=new Q(2);return [q,q instanceof P,q instanceof Q]",
     "[{a:1,b:2},true,true]"),
    ("class fields order",
     'const o=[];class A{a=o.push("a");constructor(){o.push("c")}b=o.push("b")}class B extends A{d=o.push("d");constructor(){o.push("pre");super();o.push("post")}}new B;new B;new B;return o',
     '["pre","a","b","c","d","post","pre","a","b","c","d","post","pre","a","b","c","d","post"]'),
    ("class fields closure loop",
     "const fs=[];for(let i=0;i<3;i++){class A{v=i;get(){return this.v+i}}fs.push(()=>new A().get())}return fs.map(f=>f())",
     "[0,2,4]"),
    ("private",
     "class A{#x=1;#inc(){return ++this.#x}get v(){return this.#x}set v(q){this.#x=q}bump(){return this.#inc()}static has(o){return #x in o}}const a=new A;a.bump();a.bump();a.v=10;a.bump();return [a.v,A.has(a),A.has({})]",
     "[11,true,false]"),
    ("private static",
     "class A{static #n=0;static next(){return ++A.#n}static get #p(){return A.#n*2}static q(){return A.#p}}A.next();A.next();A.next();return A.q()",
     "6"),
    ("private brand",
     "class A{#x=1;static r(o){return o.#x}}return [A.r(new A),E(()=>A.r({})),E(()=>A.r({})),E(()=>A.r({}))]",
     '[1,"TypeError","TypeError","TypeError"]'),
    ("private brand write",
     "class A{#x=1;static r(o){o.#x=2;return o.#x}}return [A.r(new A),E(()=>A.r({})),E(()=>A.r({}))]",
     '[2,"TypeError","TypeError"]'),
    ("private accessor",
     "class A{#v=3;get #d(){return this.#v*2}set #d(x){this.#v=x}t(){this.#d=5;this.#d+=1;return this.#d}}const a=new A;return [a.t(),a.t(),a.t()]",
     "[22,22,22]"),
    ("private in closure",
     "class A{#x=0;up(){[1,2,3].forEach(n=>{this.#x+=n});return this.#x}}const a=new A;return [a.up(),a.up(),a.up()]",
     "[6,12,18]"),
    ("static block",
     "class A{static x;static{this.x=1;let y=2;for(let i=0;i<3;i++)this.x+=y}static #z=5;static{this.q=this.#z}}return [A.x,A.q]",
     "[7,5]"),
    ("super call args",
     'class A{constructor(...a){this.a=a}}class B extends A{constructor(x,y){super(x,...y,x);this.b=this.a.length}}return [new B(1,[2,3]),new B(1,[]),new B(0,"ab")]',
     '[{a:[1,2,3,1],b:4},{a:[1,1],b:2},{a:[0,"a","b",0],b:4}]'),
    ("super in arrow",
     "class A{m(){return this.n}}class B extends A{n=4;m(){return [1,2].map(()=>super.m())}}const c=new B;return [c.m(),c.m(),c.m()]",
     "[[4,4],[4,4],[4,4]]"),
    ("super getter",
     "class A{get v(){return this.k}set v(x){this.k=x*2}}class B extends A{get v(){return super.v+1}set v(x){super.v=x+1}}const b=new B;b.v=1;b.v=2;b.v=3;return [b.v,b.k]",
     "[9,8]"),
    ("super prop assign",
     "class A{}class B extends A{set(){super.z=5;return this.z}}return [new B().set(),new B().set(),Object.keys(new B)]",
     "[5,5,[]]"),
    ("super static",
     "class A{static m(){return this.n}}class B extends A{static n=3;static m(){return super.m()+1}}return [B.m(),B.m(),B.m()]",
     "[4,4,4]"),
    ("super object",
     'const p={m(){return "p"+this.t}};const o={__proto__:p,t:1,m(){return "o"+super.m()}};return [o.m(),o.m(),o.m()]',
     '["op1","op1","op1"]'),
    ("super in arrow ctor",
     "class A{constructor(){this.v=1}}class B extends A{constructor(){const f=()=>super();f();this.w=this.v+1}}return [new B,new B,new B]",
     "[{v:1,w:2},{v:1,w:2},{v:1,w:2}]"),
    ("this before super",
     "class A{}class B extends A{constructor(x){if(x)this.y=1;super()}}return [E(()=>new B(1)),new B(0),E(()=>new B(1)),E(()=>new B(1))]",
     '["ReferenceError",{},"ReferenceError","ReferenceError"]'),
    ("no super",
     "class A{}class B extends A{constructor(){}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("double super",
     "class A{}class B extends A{constructor(){super();super()}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("derived returns obj no super",
     "class A{}class B extends A{constructor(){return {k:1}}}return [new B,new B,new B]",
     "[{k:1},{k:1},{k:1}]"),
    ("derived returns prim",
     "class A{}class B extends A{constructor(){super();return 1}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["TypeError","TypeError","TypeError"]'),
    ("base returns obj to derived",
     "class A{constructor(){return {k:1}}}class B extends A{x=2}return [new B,new B,new B instanceof B]",
     "[{k:1,x:2},{k:1,x:2},false]"),
    ("derived return in try finally",
     "class A{}class B extends A{constructor(){try{return 1}catch(e){return {c:1}}finally{super()}}}return [E(()=>new B),E(()=>new B)]",
     '["TypeError","TypeError"]'),
    ("derived return this in try catch",
     "class A{}class B extends A{constructor(){try{return 1}catch(e){return {c:1}}}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["TypeError","TypeError","TypeError"]'),
    ("fn ctor returns",
     'function P(r){this.a=1;return r}return [new P,new P(1),new P(null),new P({z:1}),new P([2]),typeof new P(function(){}),new P("s")]',
     '[{a:1},{a:1},{a:1},{z:1},[2],"function",{a:1}]'),
    ("fn ctor proto",
     "function P(x){this.x=x}P.prototype.get=function(){return this.x};P.prototype={get(){return -this.x}};return [new P(1).get(),new P(2).get(),new P(3).get()]",
     "[-1,-2,-3]"),
    ("fn ctor recursion",
     "function N(n){this.n=n;if(n)this.next=new N(n-1)}return [new N(2),new N(3)]",
     "[{n:2,next:{n:1,next:{n:0}}},{n:3,next:{n:2,next:{n:1,next:{n:0}}}}]"),
    ("ctor scope closures",
     "function P(n){let c=n;this.inc=()=>++c;this.self=()=>this}const a=new P(1),b=new P(5);a.inc();return [a.inc(),b.inc(),a.self()===a]",
     "[3,6,true]"),
    ("arrow not ctor",
     "const f=()=>1;return [E(()=>new f),E(()=>new f),E(()=>new f)]",
     '["TypeError","TypeError","TypeError"]'),
    ("new.target",
     'function F(){return new.target===undefined?"u":{t:new.target===F}}return [F(),new F,F(),new F,F.call({})]',
     '["u",{t:true},"u",{t:true},"u"]'),
    ("new.target class",
     "class A{constructor(){this.t=new.target.name}}class B extends A{}return [new A,new B,new B,new A]",
     '[{t:"A"},{t:"B"},{t:"B"},{t:"A"}]'),
    ("new.target arrow",
     "function F(){return (()=>new.target)()===F?{y:1}:{n:1}}return [F(),new F,F(),new F]",
     "[{n:1},{y:1},{n:1},{y:1}]"),
    ("new.target Reflect",
     "class A{constructor(){this.t=new.target.name}}function G(){}return [Reflect.construct(A,[],G),Reflect.construct(A,[],G),Reflect.construct(A,[],G) instanceof G]",
     '[{t:"G"},{t:"G"},true]'),
    ("class extends fn",
     "function P(x){this.x=x}P.prototype.m=function(){return this.x};class B extends P{constructor(x){super(x+1)}m(){return super.m()*2}}return [new B(1).m(),new B(2).m(),new B(3).m()]",
     "[4,6,8]"),
    ("class extends fn returns",
     "function P(){return {odd:1}}class B extends P{y=2}return [new B,new B,new B]",
     "[{odd:1,y:2},{odd:1,y:2},{odd:1,y:2}]"),
    ("extends expr",
     'const mix=B=>class extends B{m(){return "m"+(super.m?.()??"")}};class A{m(){return "a"}}const M=mix(mix(A));return [new M().m(),new M().m(),M.name]',
     '["mma","mma",""]'),
    ("instanceof",
     "function P(){}class C{static [Symbol.hasInstance](x){return x===1}}const f=(x,K)=>x instanceof K;return [f(new P,P),f({},P),f(1,C),f(2,C),E(()=>f(1,2)),E(()=>f(1,{})),E(()=>f({},()=>1))]",
     '[true,false,true,false,"TypeError","TypeError","TypeError"]'),
    ("caller",
     "function a(){return b()}function b(){return E(()=>b.caller===a)}return [a(),a(),a()]",
     "[true,true,true]", '["TypeError","TypeError","TypeError"]'),
    ("caller direct",
     "function a(){return b()}function b(){return b.caller}return [E(()=>a()===a),E(()=>a()===a),E(()=>a()===a)]",
     "[true,true,true]", '["TypeError","TypeError","TypeError"]'),
    ("caller loops",
     "function a(){let r;for(let i=0;i<2;i++)r=b();return r}function b(){return b.caller}return [E(a)===a,E(a)===a]",
     "[true,true]", "[false,false]"),
    ("eval nearby",
     'function f(x){let y=x+1;return eval("x+y")}function g(x){return f(x)+1}return [g(1),g(2),g(3)]',
     "[4,6,8]"),
    ("eval closure",
     'function f(x){return eval("(()=>x++)")}const g=f(1);g();return [g(),f(5)()]',
     "[2,5]"),
    ("new Function",
     'const g=new Function("a","b","let s=0;for(let i=0;i<a;i++)s+=b;return s");return [g(2,3),g(3,3),g(4,5)]',
     "[6,9,20]"),
    ("generator calls core",
     "function sq(x){return x*x}const g=function*(n){for(let i=0;i<n;i++)yield sq(i)};const f=()=>{let s=0;for(const x of g(5))s+=x;return s};return [f(),f(),f()]",
     "[30,30,30]"),
    ("generator closure",
     "const g=function*(){let i=0;const inc=()=>++i;while(i<3){inc();yield i}};return [[...g()],[...g()]]",
     "[[1,2,3],[1,2,3]]"),
    ("generator return from core",
     'const log=[];const g=function*(){try{yield 1;yield 2}finally{log.push("f")}};function f(){for(const x of g())return x}return [f(),f(),f(),log]',
     '[1,1,1,["f","f","f"]]'),
    ("optional call this",
     'const o={f(){return this===o}};const u=null;return [o.f?.(),o?.f?.(),u?.f(),u?.f.g.h(),o.g?.(),o["f"]?.()]',
     "[true,true,undefined,undefined,undefined,true]"),
    ("derived no super uses this",
     "class A{}class B extends A{constructor(){this.y=1}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("derived no super returns this",
     "class A{}class B extends A{constructor(){return this}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("derived no super closure this",
     "class A{}class B extends A{constructor(){const f=()=>1;f();this.y=1}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("derived no super closure returns this",
     "class A{}class B extends A{constructor(){const f=()=>1;f();return this}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("derived no super loop this",
     "class A{}class B extends A{constructor(){for(let i=0;i<2;i++)this.y=i}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("derived no super typeof this",
     "class A{}class B extends A{constructor(){const f=()=>1;f();return {t:typeof this}}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("derived no super arrow this",
     "class A{}class B extends A{constructor(){const f=()=>this;return {t:E(f)}}}return [E(()=>new B),E(()=>new B),E(()=>new B)]",
     '[{t:"ReferenceError"},{t:"ReferenceError"},{t:"ReferenceError"}]'),
    ("derived super in try",
     'class A{constructor(x){if(x)throw new Error("no");this.ok=1}}class B extends A{constructor(x){try{super(x)}catch(e){return {c:e.message}}this.z=2}}return [new B(0),new B(1),new B(0),new B(1)]',
     '[{ok:1,z:2},{c:"no"},{ok:1,z:2},{c:"no"}]'),
    ("derived super in loop",
     "class A{constructor(x){this.x=x}}class B extends A{constructor(n){for(let i=0;i<n;i++)if(i==n-1)super(i);this.q=1}}return [new B(3),new B(2),new B(1),E(()=>new B(0))]",
     '[{x:2,q:1},{x:1,q:1},{x:0,q:1},"ReferenceError"]'),
    ("derived super in cond",
     "class A{}class B extends A{constructor(a){a?super():0;this.q=a}}return [new B(1),E(()=>new B(0)),new B(2),E(()=>new B(0))]",
     '[{q:1},"ReferenceError",{q:2},"ReferenceError"]'),
    ("derived super value",
     "class A{}class B extends A{constructor(){const t=super();this.s=t===this}}return [new B,new B,new B]",
     "[{s:true},{s:true},{s:true}]"),
    ("derived shadow super args",
     "class A{constructor(...a){this.a=a}}class B extends A{constructor(a,b=a,...r){let c=a+1;{let c=9;super(a,b,c,...r)}this.c=c}}return [new B(1),new B(2,3,4,5),new B(1)]",
     "[{a:[1,1,9],c:2},{a:[2,3,9,4,5],c:3},{a:[1,1,9],c:2}]"),
    ("operand destruct assign",
     "let a=1;const r=a+([a]=[5],1)+a;return r",
     "7"),
    ("operand closure assign",
     "let a=1;const s=()=>a=7;const r=a+s()+a;return r",
     "15"),
    ("operand nested fn args",
     "let a=1;const f=(...v)=>v;return f(a,f(a=2,a),a,[a,a=3,a],{p:a,q:a=4,r:a})",
     "[1,[2,2],2,[2,3,3],{p:3,q:4,r:4}]"),
    ("operand cmp",
     "let a=1;const r=[a<(a=5),a==(a=5),a>(a=1),a<=a++];return [r,a]",
     "[[true,true,true,true],2]"),
    ("operand member",
     "let o={v:1};const p=o;o.v=(o={v:9}).v;return [p,o]",
     "[{v:9},{v:9}]"),
    ("operand index compound",
     "let o=[1,2],i=0;const p=o;o[i]+=(o=[5,5],i=1,3);return [p,o,i]",
     "[[4,2],[5,5],1]"),
    ("operand logical",
     "let a=0;const r=a||(a=3)&&a+1;return [r,a]",
     "[4,3]"),
    ("operand ternary target",
     "let a=5;a=a>3?a-1:a+1;a=a&&a*2;a=a??1;return a",
     "8"),
    ("operand call callee reassigned",
     "let f=x=>x+1;const r=f((f=null,3));return [r,f]",
     "[4,null]"),
    ("operand method receiver reassigned",
     "let o={k:1,m(x){return this.k+x}};const r=o.m((o=null,3));return [r,o]",
     "[4,null]"),
    ("operand new reassigned",
     "let K=class{constructor(x){this.x=x}};return new K((K=1,K))",
     "{x:1}"),
    ("operand delete",
     'let o={a:1};const p=o;const r=delete o[(o={a:2},"a")];return [r,p,o]',
     "[true,{},{a:2}]"),
    ("operand switch",
     'let a=1;switch(a){case (a=2,1):return ["x",a];default:return "d"}',
     '["x",2]'),
    ("operand spread",
     "let a=[1];return [...a,...(a=[2,3]),...a]",
     "[1,2,3,2,3]"),
    ("operand unary",
     "let a=1;return [-a,-(a=3),+a,~a,!a,typeof a,void a]",
     '[-1,-3,3,-4,false,"number",undefined]'),
    ("return var then finally",
     "let a=1;try{return a}finally{a=2}",
     "1"),
    ("return var closures finally",
     "let a=1;const g=()=>a;try{return [a,g]}finally{a=2}",
     "[1,fn:g]"),
    ("catch fn param shadow fn",
     "function f(e){try{throw e+1}catch(e){e++;var q=e}return [e,q]}return [f(1),f(2),f(3)]",
     "[[1,3],[2,4],[3,5]]"),
    ("loop var captured outside reg",
     "let s=0;for(let i=0,n=3;i<n;i++){const add=()=>{s+=i;n=Math.min(n,3)};add()}return s",
     "3"),
    ("loop closures with break inside try",
     "const a=[];for(let i=0;i<4;i++){try{if(i==2)break;a.push(()=>i)}finally{a.push(()=>-i)}}return a.map(f=>f())",
     "[0,0,1,-1,-2]"),
    ("loop closures with continue inside try catch",
     "const a=[];for(let i=0;i<4;i++){try{if(i==2)continue;if(i==1)throw 0;a.push(()=>i)}catch{const q=i;a.push(()=>q*100)}}return a.map(f=>f())",
     "[0,100,3]"),
    ("throw from nested scopes",
     "const a=[];for(let i=0;i<4;i++){try{{let z=i;a.push(()=>z);{let y=z;a.push(()=>y+1);if(i&1)throw y}}}catch(e){a.push(()=>e)}}return a.map(f=>f())",
     "[0,1,1,2,1,2,3,3,4,3]"),
    ("throw through callee scopes",
     'let d=0;function t(n){const g=()=>n;if(n==0)throw new Error("z"+g());{const k=n-1;const h=()=>k;t(h())}}const o=[];for(let i=1;i<4;i++){try{t(i)}catch(e){const q=i;o.push((()=>e.message+q)())}}return o',
     '["z01","z02","z03"]'),
    ("for of closure break return",
     "function f(l){for(const [k,v] of l){const g=()=>k+v;if(v>1)return g}}return [f([[1,1],[2,2]])(),f([[5,5]])(),f([[1,0]])]",
     "[4,10,undefined]"),
    ("for of outer let",
     "let v;const a=[];for(v of [1,2]){a.push(()=>v)}return [a.map(f=>f()),v]",
     "[[2,2],2]"),
    ("for of member",
     'const o={};for(o.x of [1,2]);for(o["y"] of [3]);return o',
     "{x:2,y:3}"),
    ("for of assign pattern",
     "let p,q;for({p,q=7} of [{p:1},{p:2,q:3}]);return [p,q]",
     "[2,3]"),
    ("fn in if",
     "const o=[];for(let i=0;i<2;i++){if(i){let q=i;o.push((()=>q)())}else{let q=-1;o.push((()=>q)())}}return o",
     "[-1,1]"),
    ("class in loop capturing",
     "const r=[];for(let i=0;i<3;i++){class K{static v=i;m(){return [i,K.v]}}r.push(K)}return r.map(K=>new K().m())",
     "[[0,0],[1,1],[2,2]]"),
    ("class uses block names",
     "function f(p){const q=p*2;class K{x=q;[`m${p}`](){return p+q+this.x}}return new K()[`m${p}`]()}return [f(1),f(2),f(3)]",
     "[5,10,15]"),
    ("object methods use params",
     "function f(p){let n=p;return {get v(){return n},set v(x){n=x+p},inc(){n++;return this}}}const a=f(1),b=f(10);a.v=5;b.inc().inc();return [a.v,b.v,a.inc().v]",
     "[6,12,7]"),
    ("generator captures",
     "function f(p){let n=p;const g=function*(){while(n<p+3)yield n++};return [[...g()],n]}return [f(1),f(5),f(7)]",
     "[[[1,2,3],4],[[5,6,7],8],[[7,8,9],10]]"),
    ("async captures",
     "function f(p){let n=p;const g=async()=>{n++;await 0;n+=100};g();return n}return [f(1),f(5),f(7)]",
     "[2,6,8]"),
    ("default param generator",
     "function f(a,g=function*(){yield a}){a++;return [...g()]}return [f(1),f(2),f(3)]",
     "[[2],[3],[4]]"),
    ("default arrow with body var",
     "function f(a,g=()=>a){var b=a;{let a=9;b+=a}return [b,g()]}return [f(1),f(2),f(3)]",
     "[[10,1],[11,2],[12,3]]"),
    ("default param closure vs body let",
     "function f(a,g=()=>a){let c=a;a=50;const h=()=>a+c;return [g(),h()]}return [f(1),f(2),f(3)]",
     "[[50,51],[50,52],[50,53]]"),
    ("default param call",
     'function f(a,b=f2(a)){return b}function f2(x){return x?f(x-1)+"!":"z"}return [f(0),f(1),f(3)]',
     '["z","z!","z!!!"]'),
    ("destruct default closures",
     'function f({a,b=()=>a},[c=b]=[]){a+=1;return [b(),c()]}return [f({a:1}),f({a:2}),f({a:3},[()=>"c"])]',
     '[[2,2],[3,3],[4,"c"]]'),
    ("param props none",
     "function f(a,{b,...r},[c,...d]){return [a,b,r,c,d]}return [f(1,{b:2,x:3},[4,5,6]),f(1,{b:2},[4]),f(1,{},[])]",
     "[[1,2,{x:3},4,[5,6]],[1,2,{},4,[]],[1,undefined,{},undefined,[]]]"),
    ("rest param closure mutate",
     "function f(...r){const g=()=>r.push(1);g();r=[...r,0];return [r,g()]}return [f(),f(5),f(5,6)]",
     "[[[1,0,1],3],[[5,1,0,1],4],[[5,6,1,0,1],5]]"),
    ("rest captured and default",
     "function f(a=()=>r,...r){return E(a)}return [f(),f(undefined,1),f(undefined,2,3)]",
     "[[],[1],[2,3]]"),
    ("fn expr name in default",
     "const f=function g(a=g){return a===f};return [f(),f(1),f()]",
     "[true,false,true]"),
    ("hoisted captures var",
     "function f(p){return g();function g(){return [p,typeof v,v]}var v=1}return [f(1),f(2),f(3)]",
     '[[1,"undefined",undefined],[2,"undefined",undefined],[3,"undefined",undefined]]'),
    ("hoisted assigned",
     "function f(){const a=g();g=()=>2;return [a,g()];function g(){return 1}}return [f(),f(),f()]",
     "[[1,2],[1,2],[1,2]]"),
    ("hoisted fn reassign uncaptured",
     "function f(){let r=typeof g;g=5;return [r,g];function g(){}}return [f(),f(),f()]",
     '[["function",5],["function",5],["function",5]]'),
    ("block fn sees block let",
     "function f(p){{const r=[];r.push(E(()=>g()));let k=p;r.push(g());return r;function g(){return k}}}return [f(1),f(2),f(3)]",
     '[["ReferenceError",1],["ReferenceError",2],["ReferenceError",3]]'),
    ("arrow this in ctor before super closure",
     "class A{}class B extends A{constructor(){const t=()=>this;const r=E(t);super();this.r=r;this.s=t()===this}}return [new B,new B,new B]",
     '[{r:"ReferenceError",s:true},{r:"ReferenceError",s:true},{r:"ReferenceError",s:true}]'),
    ("nested class this",
     "class A{m(){const me=this;class I{n(){return [this===me,this instanceof I]}}return new I().n()}}return [new A().m(),new A().m(),new A().m()]",
     "[[false,true],[false,true],[false,true]]"),
    ("static this fields",
     "class A{static a=this.name;static b=()=>this.a;static c(){return this.b()}}return [A.a,A.b(),A.c(),A.c()]",
     '["A","A","A","A"]'),
    ("private in nested arrow fn",
     "class A{#p=1;m(){const f=()=>{this.#p++;return ()=>this.#p};return f()()}}const a=new A;return [a.m(),a.m(),a.m()]",
     "[2,3,4]"),
    ("private other instance",
     "class V{#x;constructor(x){this.#x=x}add(o){return new V(this.#x+o.#x)}get x(){return this.#x}}let v=new V(0);for(let i=0;i<5;i++)v=v.add(new V(i));return v.x",
     "10"),
    ("private static method ref",
     "class A{static #f(x){return x*2}static g(l){return l.map(A.#f)}static h(l){return l.map(x=>this.#f(x))}}return [A.g([1,2]),A.h([1,2]),A.h([3])]",
     "[[2,4],[2,4],[6]]"),
    ("private optional",
     "class A{#x={y:1};m(o){return o?.#x?.y}}const a=new A;return [a.m(a),a.m(null),a.m(undefined)]",
     "[1,undefined,undefined]"),
    ("instance setter in super ctor",
     "class A{constructor(){this.v=1}}class B extends A{set v(x){this._v=x*10}get v(){return this._v}}return [new B().v,new B().v,new B().v]",
     "[10,10,10]"),
    ("field shadows setter",
     "class A{set v(x){throw 1}}class B extends A{v=5}return [new B,new B,new B]",
     "[{v:5},{v:5},{v:5}]"),
    ("method overriding in ctor",
     'class A{constructor(){this.r=this.m()}m(){return "a"}}class B extends A{k=1;m(){return "b"+this.k}}return [new B,new B,new A]',
     '[{r:"bundefined",k:1},{r:"bundefined",k:1},{r:"a"}]'),
    ("getter on proto this is primitive strict class",
     'class S extends String{get l2(){return this.length*2}}return [new S("ab").l2,new S("abc").l2,new S("").l2]',
     "[4,6,0]"),
    ("Object.create call",
     'const P={init(x){this.x=x;return this},get(){return this.x}};const C=Object.create(P);C.get=function(){return "c"+P.get.call(this)};return [Object.create(C).init(1).get(),Object.create(C).init(2).get(),Object.create(P).init(3).get()]',
     '["c1","c2",3]'),
    ("recursion closures each level",
     "function r(n){if(!n)return [];const g=()=>n;return [...r(n-1),g]}return r(5).map(f=>f())",
     "[1,2,3,4,5]"),
    ("stack overflow via ctor",
     "class N{constructor(){this.n=new N}}return [E(()=>new N),E(()=>new N)]",
     '["RangeError","RangeError"]'),
    ("stack overflow via getter",
     "const o={get g(){return this.g}};return [E(()=>o.g),E(()=>o.g)]",
     '["RangeError","RangeError"]'),
    ("stack overflow via map",
     "const f=()=>[1].map(f);return [E(f),E(f)]",
     '["RangeError","RangeError"]'),
    ("sloppy this primitive identity",
     "function f(){return this}const a=f.call(5);return [typeof a,a==5]",
     '["object",true]', '["number",true]'),
    ("undefined shadow",
     "function f(undefined){return undefined}return [f(1),f(2),f(3)]",
     "[1,2,3]"),
    ("new expr member callee",
     'const ns={K:class{constructor(x){this.x=x}},f(){return new this.K(4)}};return [ns.f(),new ns.K(1),new (class{y=1}),new ns["K"](2)]',
     "[{x:4},{x:1},{y:1},{x:2}]"),
    ("tail ternary calls",
     'const o={a(n){return n?o.b(n-1):"a"},b(n){return n?o.a(n-1):"b"}};return [o.a(3),o.a(4),o.b(501)]',
     '["b","a","a"]'),
    ("async decl calls core",
     "function c(x){return x+1}async function g(x){let s=c(x);for(let i=0;i<3;i++)s=c(s);return s}function f(){return g(1) instanceof Promise}return [f(),f(),f()]",
     "[true,true,true]"),
    ("comma decl captured",
     "function f(p){let a=p,b=()=>a,c=b()+1;var d=()=>c,e=d();return [a,c,e]}return [f(1),f(2),f(3)]",
     "[[1,2,2],[2,3,3],[3,4,4]]"),
    ("var destruct captured",
     "function f(p){var {a,b:[c]}=p;const g=()=>a+c;a++;return g()}return [f({a:1,b:[2]}),f({a:3,b:[4]}),f({a:5,b:[6]})]",
     "[4,8,12]"),
    ("class decl in loop",
     "const r=[];for(let i=0;i<3;i++){class K{}r.push(K)}return [r[0]===r[1],r[0].name]",
     '[false,"K"]'),
    ("class decl reassign",
     "function f(){class K{}const o=K;K=1;return [K,o.name]}return [f(),f(),f()]",
     '[[1,"K"],[1,"K"],[1,"K"]]'),
    ("class decl self ref after reassign",
     'function f(){class K{me(){return K.name}}const o=K;K={name:"z"};return [new o().me(),K.name]}return [f(),f(),f()]',
     '[["K","z"],["K","z"],["K","z"]]'),
    ("class heritage closure",
     "function f(p){const B=class{b(){return p}};class K extends(()=>B)(){c(){return super.b()+1}}return new K().c()}return [f(1),f(2),f(3)]",
     "[2,3,4]"),
    ("ctor arrow returning this before",
     "class A{}class B extends A{constructor(x){const s=()=>{super();return this};if(x)s();else super();this.t=s===s}}return [new B(0),new B(1),new B(1)]",
     "[{t:true},{t:true},{t:true}]"),
    ("new.target in derived arrow",
     "class A{constructor(){this.n=new.target===B}}class B extends A{constructor(){const t=()=>new.target;super();this.m=t()===B}}return [new B,new B,new B]",
     "[{n:true,m:true},{n:true,m:true},{n:true,m:true}]"),
    ("new.target default param",
     "function F(a=new.target){return {a:a===F,u:a===undefined}}return [new F,F(),new F,F()]",
     "[{a:true,u:false},{a:false,u:true},{a:true,u:false},{a:false,u:true}]"),
    ("new.target nested plain call",
     "function F(){return G()}function G(){return {t:new.target===undefined}}return [new F,F(),new F]",
     "[{t:true},{t:true},{t:true}]"),
    ("reflect construct prim newtarget",
     "function F(){}return [E(()=>Reflect.construct(F,[],()=>1)),E(()=>Reflect.construct(F,[],()=>1)) ,Reflect.construct(F,[],Array) instanceof Array]",
     '["TypeError","TypeError",true]'),
    ("ctor returns fn and called",
     "function F(x){return ()=>x}return [new F(1)(),new F(2)(),new F(3)()]",
     "[1,2,3]"),
    ("ctor return this explicit",
     "class A{constructor(x){this.x=x;if(x>1)return this;this.y=1}}return [new A(1),new A(2),new A(3)]",
     "[{x:1,y:1},{x:2},{x:3}]"),
    ("ctor throws midway",
     'let n=0;class A{constructor(x){n++;if(x)throw new Error("c"+x);this.ok=1}}return [E(()=>new A(1)),new A(0),E(()=>new A(2)),n]',
     '["Error",{ok:1},"Error",3]'),
    ("field initializer calls core",
     "const inc=x=>x+1;class A{a=inc(1);b=inc(this.a);#c=inc(this.b);get c(){return this.#c}}return [new A().c,new A().c,new A().c]",
     "[4,4,4]"),
    ("field arrow this super",
     'class A{v(){return "A"}}class B extends A{v(){return "B"}f=()=>super.v()+this.v()}return [new B().f(),new B().f(),new B().f()]',
     '["AB","AB","AB"]'),
    ("static inheritance",
     'class A{static n=1;static inc(){return this.n+=1}}class B extends A{}return [B.inc(),B.inc(),A.n,B.n,Object.hasOwn(B,"n")]',
     "[2,3,1,3,true]"),
    ("accessor inheritance via super static",
     "class A{static get x(){return this.y}static y=1}class B extends A{static y=2;static z(){return super.x}}return [B.z(),B.z(),B.z()]",
     "[2,2,2]"),
    ("super in object getter",
     "const o={__proto__:{get x(){return this.k}},k:5,get x(){return super.x*2}};return [o.x,o.x,o.x]",
     "[10,10,10]"),
    ("super increments",
     "class A{}A.prototype.c=1;class B extends A{w(){super.c++;return [super.c,this.c]}}const b=new B;return [b.w(),b.w(),b.w()]",
     "[[1,2],[1,2],[1,2]]"),
    ("method borrowed super",
     'class A{m(){return "A"+this.t}}class B extends A{m(){return "B"+super.m()}}const o={t:1,m:B.prototype.m};return [o.m(),o.m(),o.m()]',
     '["BA1","BA1","BA1"]'),
    ("this after arrow reg rebinding",
     "function F(){let self=this;self.x=1;const r=this.x;{let self=5;self++}return r+(this===self?1:0)}return [new F().x,F.call({}),F.call({})]",
     "[1,2,2]"),
    ("receivers of callbacks forEach",
     "const o={k:2,run(l){let s=0;l.forEach(function(x){s+=x*this.k},this);return s}};return [o.run([1,2]),o.run([3]),o.run([])]",
     "[6,6,0]"),
    ("method extracted",
     "const o={k:1,m(){return this&&this.k}};const m=o.m;return [E(()=>m()),E(()=>m()),o.m()]",
     "[undefined,undefined,1]"),
    ("ternary callee this",
     'const o={k:1,m(){return this===undefined||this===globalThis?"n":this.k}};return [(1?o.m:0)(),(0,o.m)(),(o.m||0)(),o.m()]',
     '["n","n","n",1]'),
    ("optional computed call this",
     'const o={k:3,m(){return this.k}};const f=k=>o?.[k]?.();return [f("m"),f("x"),f("m")]',
     "[3,undefined,3]"),
    ("getter returning fn called",
     "const o={k:3,get m(){return function(){return this.k}}};const f=()=>o.m();return [f(),f(),f()]",
     "[3,3,3]"),
    ("instanceof after proto change",
     "function F(){}const a=new F;F.prototype={};const b=new F;const f=x=>x instanceof F;return [f(a),f(b),f(a),f(b)]",
     "[false,true,false,true]"),
    ("instanceof bound",
     "function F(){}const G=F.bind();const f=x=>x instanceof G;return [f(new F),f({}),f(new G)]",
     "[true,false,true]"),
    ("ctor name props",
     'function f(){const K=class{static name="q"};const L=class{static name(){}};return [K.name,typeof L.name]}return [f(),f(),f()]',
     '[["q","function"],["q","function"],["q","function"]]'),
    ("inferred names in fn",
     'function f(){const a=()=>{},o={b:()=>{},"c d":()=>{},1:()=>{},get e(){return ()=>{}}};let z;z=class{};let {q=()=>{}}={};return [a,o.b,o["c d"],o[1],o.e,z,q].map(x=>x.name)}return [f(),f(),f()]',
     '[["a","b","c d","1","","z","q"],["a","b","c d","1","","z","q"],["a","b","c d","1","","z","q"]]'),
    ("inferred names default param",
     "function f(a=()=>{},b=class{},c=function(){},d=function n(){}){return [a,b,c,d].map(x=>x.name)}return [f(),f(),f()]",
     '[["a","b","c","n"],["a","b","c","n"],["a","b","c","n"]]'),
    ("inferred logical assign",
     "function f(){let a,b=0,c=1;a??=()=>{};b||=()=>{};c&&=()=>{};return [a,b,c].map(x=>x.name)}return [f(),f(),f()]",
     '[["a","b","c"],["a","b","c"],["a","b","c"]]'),
    ("inferred array destruct",
     "function f(){const [a=()=>{},{b=()=>{}}={}]=[];let c;[c=()=>{}]=[];return [a,b,c].map(x=>x.name)}return [f(),f(),f()]",
     '[["a","b","c"],["a","b","c"],["a","b","c"]]'),
    ("tdz captured in catch",
     "function f(){try{const g=()=>z;g();let z=1}catch(e){return e.message}}return [f(),f(),f()]",
     '''["Cannot access 'z' before initialization","Cannot access 'z' before initialization","Cannot access 'z' before initialization"]'''),
    ("tdz param captured",
     "function f(a=(()=>b)(),b=1){return a}return [E(()=>f()),f(2),E(()=>f())]",
     '["ReferenceError",2,"ReferenceError"]'),
    ("tdz loop header captured closure",
     "function f(){const a=[];for(let i=0,j=(()=>i)();i<2;i++)a.push(()=>i+j);return a.map(g=>g())}return [f(),f()]",
     "[[0,1],[0,1]]"),
    ("tdz for of closure",
     "function f(){const o=[];for(const x of [1,2]){o.push(E(()=>y));const y=x;o.push((()=>y)())}return o}return [f(),f()]",
     '[["ReferenceError",1,"ReferenceError",2],["ReferenceError",1,"ReferenceError",2]]'),
    ("tdz assign captured",
     "function f(){const s=()=>{z=1};const r=E(s);let z;s();return [r,z]}return [f(),f(),f()]",
     '[["ReferenceError",1],["ReferenceError",1],["ReferenceError",1]]'),
    ("tdz typeof captured",
     "function f(){const r=E(()=>typeof z);let z=1;return r}return [f(),f(),f()]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("tdz class captured",
     "function f(){const r=E(()=>new K);class K{}return [r,typeof new K]}return [f(),f(),f()]",
     '[["ReferenceError","object"],["ReferenceError","object"],["ReferenceError","object"]]'),
    ("tdz const in switch shared",
     "function f(v){switch(v){case 1:const c=1;return (()=>c)();default:return E(()=>c)}}return [f(1),f(2),f(1),f(2)]",
     '[1,"ReferenceError",1,"ReferenceError"]'),
    ("tdz in destruct default closure",
     "function f(){const {a=(()=>b)(),b=1}={};return a}return [E(f),E(f),E(f)]",
     '["ReferenceError","ReferenceError","ReferenceError"]'),
    ("closure over catch and loop var",
     "function f(){const o=[];for(const k of [1,2,3]){try{throw k}catch(e){for(let j=0;j<2;j++)o.push(()=>e*10+j+k*100)}}return o.map(g=>g())}return [f(),f()]",
     "[[110,111,220,221,330,331],[110,111,220,221,330,331]]"),
    ("closure in while cond",
     "function f(){let n=0;const a=[];while((()=>n<3)()){const m=n;a.push(()=>m);n++}return a.map(g=>g())}return [f(),f()]",
     "[[0,1,2],[0,1,2]]"),
    ("closure in for of iterable",
     "function f(l){const o=[];for(const x of l.map(x=>x*2))o.push(()=>x);return o.map(g=>g())}return [f([1,2]),f([3]),f([])]",
     "[[2,4],[6],[]]"),
    ("closure in do cond",
     "function f(){let i=0;const a=[];do{let k=i;a.push(()=>k)}while((()=>++i<3)());return a.map(g=>g())}return [f(),f()]",
     "[[0,1,2],[0,1,2]]"),
    ("closure in return value",
     "function f(l){let t=5;return l.map(x=>x+t)}return [f([1]),f([2,3]),f([])]",
     "[[6],[7,8],[]]"),
    ("closure in throw",
     "function f(x){let t=x;throw (()=>t+1)()}return [E(()=>f(1)),E(()=>f(2)),E(()=>f(3))]",
     "[2,3,4]"),
    ("nested three levels writes",
     "function f(){let a=0;const g=()=>{let b=0;const h=()=>{a++;b+=a;return [a,b]};h();return h};const h1=g(),h2=g();h1();return [h2(),h1(),a]}return [f(),f()]",
     "[[[4,6],[5,9],5],[[4,6],[5,9],5]]"),
    ("same var read outer inner",
     "let g0=1;function f(){const r=[g0];{let g0=2;r.push((()=>g0)())}r.push(g0);return r}return [f(),f(),f()]",
     "[[1,2,1],[1,2,1],[1,2,1]]"),
    ("outer var changes between calls",
     "let v=0;const get=()=>v;function f(){v++;return get()}return [f(),f(),f()]",
     "[1,2,3]"),
    ("same fn node different closures",
     "function mk(n){return function(){return n++}}const a=mk(1),b=mk(10);return [a(),b(),a(),b(),a(),b()]",
     "[1,10,2,11,3,12]"),
    ("same node different depth",
     "function mk(n){const g=()=>n;return n>2?(()=>{const q=n;return ()=>g()+q})():g}return [mk(1)(),mk(3)(),mk(2)(),mk(4)()]",
     "[1,6,2,8]"),
    ("recursive closure chain",
     "function f(n,k){return n?f(n-1,()=>k()+n):k()}return [f(3,()=>0),f(50,()=>1)]",
     "[6,1276]"),
    ("y combinator",
     "const Y=f=>(x=>x(x))(x=>f(y=>x(x)(y)));return Y(f=>n=>n?n*f(n-1):1)(6)",
     "720"),
    ("throw in default param",
     'function f(a=(()=>{throw new Error("d")})()){return a}return [E(()=>f()),f(1),E(()=>f())]',
     '["Error",1,"Error"]'),
    ("throw in destructure param closes",
     'const log=[];const it={[Symbol.iterator](){return {next(){log.push("n");return {done:false}},return(){log.push("r");return {}}}}};function f([a=(()=>{throw 1})()]){return a}return [E(()=>f(it)),E(()=>f(it)),log]',
     '[1,1,["n","r","n","r"]]'),
    ("unused params closures",
     "function f(_,$,__proto__){return [_,$,(()=>__proto__)()]}return [f(1,2,3),f(4,5,6),f(7,8,9)]",
     "[[1,2,3],[4,5,6],[7,8,9]]"),
    ("names proto constructor",
     "function f(){const constructor=1,toString=2,hasOwnProperty=3;return (()=>[constructor,toString,hasOwnProperty])()}return [f(),f(),f()]",
     "[[1,2,3],[1,2,3],[1,2,3]]"),
    ("object shorthand captured",
     "function f(a,b){const g=()=>({a,b});a++;return [g(),{a,b}]}return [f(1,2),f(3,4),f(5,6)]",
     "[[{a:2,b:2},{a:2,b:2}],[{a:4,b:4},{a:4,b:4}],[{a:6,b:6},{a:6,b:6}]]"),
    ("try finally in callee",
     'const o=[];function f(x){try{if(x)return "t";o.push("b")}finally{o.push(x)}return "e"}return [f(0),f(1),f(0),o]',
     '["e","t","e",["b",0,1,"b",0]]'),
    ("closures with finally override",
     "function f(x){const g=()=>x;try{return g()}finally{x=9;if(g()==9&&false)return 1}}return [f(1),f(2),f(3)]",
     "[1,2,3]"),
    ("labels across closures",
     "function f(n){const o=[];a:for(let i=0;i<n;i++){b:for(let j=0;j<n;j++){const g=()=>[i,j];if(j==1)continue a;if(i==2)break a;if(j==0&&i==1)continue b;o.push(g)}}return o.map(g=>g())}return [f(2),f(4)]",
     "[[[0,0]],[[0,0]]]"),
    ("symbols iterator this",
     "class C{constructor(){this.l=[1,2]}[Symbol.iterator](){const t=this;let i=0;return {next(){return i<t.l.length?{value:t.l[i++],done:false}:{done:true}}}}}const f=()=>{const o=[];for(const x of new C)o.push(x);return o};return [f(),f(),f()]",
     "[[1,2],[1,2],[1,2]]"),
]

# Only valid or only interesting in sloppy code.
SLOPPY = [
    ("with basic",
     "const o={x:1};function f(){with(o){x=x+1;return x}}return [f(),f(),f()]",
     "[2,3,4]"),
    ("with calls core",
     "const o={k:2};function t(n){return n*2}function f(){with(o){return t(k)}}return [f(),f(),f()]",
     "[4,4,4]"),
    ("with method this",
     "const o={k:2,m(){return this===o}};function f(){with(o){return m()}}return [f(),f(),f()]",
     "[true,true,true]"),
    ("closure created in with",
     "const o={k:1};function f(){with(o){return ()=>k}}const g=f();const a=[g(),g(),g()];o.k=5;return [a,g()]",
     "[[1,1,1],5]"),
    ("closure created in with called from core",
     "const o={k:1};function f(){with(o){return function(a){let s=a;for(let i=0;i<2;i++)s+=k;return s}}}const g=f();function c(){const r=[];for(let i=0;i<3;i++)r.push(g(i));return r}const a=c();delete o.k;var k=7;return [a,c()]",
     "[[2,3,4],[14,15,16]]"),
    ("with shadow added later",
     'var z=1;const o={};const g=(function(){with(o)return ()=>z})();function c(){const r=[];for(let i=0;i<6;i++){if(i==3)o.z="w";r.push(g())}delete o.z;r.push(g());return r}return c()',
     '[1,1,1,"w","w","w",1]'),
    ("sloppy this global",
     "function f(){return this===globalThis}return [f(),f(),f()]",
     "[true,true,true]"),
    ("sloppy block fn",
     "function f(a){if(a){function q(){return a}}return typeof q}return [f(1),f(0),f(1)]",
     '["function","undefined","function"]'),
    ("sloppy arguments mapped closure",
     "function f(a){const g=()=>a;arguments[0]=9;return g()}return [f(1),f(2),f()]",
     "[9,9,undefined]"),
    ("sloppy implicit global",
     "function f(i){zzimp=i;return zzimp}const r=[f(1),f(2),f(3)];delete globalThis.zzimp;return r",
     "[1,2,3]"),
    ("sloppy eval var shadows outer for closure",
     'var w=1;function f(d){const g=()=>w;const a=g();if(d)eval("var w=2");return [a,g(),w]}return [f(0),f(1),f(0),f(1)]',
     "[[1,1,1],[1,2,2],[1,1,1],[1,2,2]]"),
    ("sloppy eval generator mid run",
     'let x=1;const h=function*(){const g=()=>x;yield g;eval("var x=5");yield g};function m(){const o=[];for(const g of h()){for(let i=0;i<3;i++)o.push(g())}return o}return [m(),m()]',
     "[[1,1,1,5,5,5],[1,1,1,5,5,5]]"),
    ("sloppy fn name assign",
     "const f=function g(){g=1;return typeof g};return [f(),f(),f()]",
     '["function","function","function"]'),
    ("sloppy frozen silent",
     "const o=Object.freeze({a:1});function f(){o.a=2;o.b=3;delete o.a;return o}return [f(),f(),f()]",
     "[{a:1},{a:1},{a:1}]"),
    ("sloppy this prim boxed eq",
     "function f(){return [typeof this,this instanceof Number,this==5]}return [f.call(5),f.call(5),f.call(5)]",
     '[["object",true,true],["object",true,true],["object",true,true]]'),
    ("sloppy mixed strict callee",
     'function s(){"use strict";return this===undefined}function f(){return s()}return [f(),f(),f()]',
     "[true,true,true]"),
    ("sloppy strict inner inherits",
     'function f(){"use strict";function g(){return this===undefined}return [g(),g(),(()=>this===undefined)()]}return [f(),f(),f()]',
     "[[true,true,true],[true,true,true],[true,true,true]]"),
    ("sloppy caller chain",
     "function a(n){return n?a(n-1):b()}function b(){return b.caller===a}return [a(0),a(1),a(2)]",
     "[true,true,true]"),
    ("sloppy caller from loop",
     'function a(){for(let i=0;i<3;i++){const r=b();if(r!==a)return "no"}return "yes"}function b(){return b.caller}return [a(),a(),a()]',
     '["yes","yes","yes"]'),
    ("sloppy caller ctor",
     "function a(){return new b().r}function b(){this.r=b.caller===a}return [a(),a(),a()]",
     "[true,true,true]"),
    ("sloppy caller after return",
     "function b(){}function a(){b();return b.caller}return [a(),a(),a()]",
     "[null,null,null]"),
    ("sloppy callee recursion",
     "const f=function(n){return n?n+arguments.callee(n-1):0};return [f(3),f(4),f(5)]",
     "[6,10,15]"),
]

STACKS = r"""
const plain = () => new Error("x").stack;
function named() { return new Error("x").stack }
const o = { m() { return new Error("x").stack }, n() { return this.m() }, get g() { return new Error("x").stack } };
o.alias = o.m;
class K {
    constructor() { this.st = new Error("x").stack }
    m() { return new Error("x").stack }
    static s() { return new Error("x").stack }
    #p() { return new Error("x").stack }
    q() { return this.#p() }
}
class L extends K { constructor() { super() } m() { return super.m() } }
function F() { this.st = new Error("x").stack }
function hide() { const t = {}; Error.captureStackTrace(t, hide); return t.stack }
function keep() { const t = {}; Error.captureStackTrace(t); return t.stack }
function deep(n) { if (n) return deep(n - 1); throw new Error("x") }
function loop() { let r; for (let i = 0; i < 2; i++) r = named(); return r }
class E2 extends Error { constructor() { super("x") } }
const make = () => new E2().stack;
const all = {
    plain, named, loop, hide, keep, make, m: () => o.m(), n: () => o.n(), alias: () => o.alias(),
    K: () => new K().st, Km: () => new K().m(), Ks: () => K.s(), Kq: () => new K().q(), L: () => new L().st, Lm: () => new L().m(),
    F: () => new F().st, nul: () => o.m.call(null), other: () => o.m.call(new K),
    deep: () => { try { deep(2) } catch (e) { return e.stack } },
};
const shape = s => s.split("\n").slice(1, 4).map(l => l.trim().slice(3).replace(/\(?[^ (]*case\.js/, "@").replace(")", "")).join(", ");
const rounds = f => { const r = []; for (let i = 0; i < 4; i++) r.push(f()); return new Set(r).size === 1 ? r[0] : "varies: " + r.join(" | ") };
for (const k in all) { const f = all[k]; console.log(k + ": " + rounds(() => shape(f()))) }
"""

CALL_SITES = r"""
const { join } = require("path");
Error.prepareStackTrace = (e, sites) => sites;
const probe = function (x) { const t = {}; Error.captureStackTrace(t); return t.stack[0] };
const o = { probe }, arrow = () => { const t = {}; Error.captureStackTrace(t); return t.stack[0] };
const site = (s, f) => [s.getFunctionName(), s.getTypeName(), s.getMethodName(), s.isConstructor(), s.isToplevel(),
    s.getThis() === o, s.getFunction() === f, s.getLineNumber(), s.getColumnNumber()].join();
const out = new Set();
for (let i = 0; i < 4; i++) out.add(site(o.probe(1), probe)).add(site(probe(1), probe)).add(site(arrow(), arrow));
console.log([...out].join("\n"), typeof join);
"""

STACK_LINES = """\
plain: plain @:2:21, @:29:84, rounds @:28:72
named: named @:3:27, @:29:84, rounds @:28:72
loop: named @:3:27, loop @:18:58, @:29:84
hide: @:29:84, rounds @:28:72, Object.<anonymous> @:29:65
keep: keep @:16:39, @:29:84, rounds @:28:72
make: make @:20:20, @:29:84, rounds @:28:72
m: Object.m @:4:26, m @:22:54, @:29:84
n: Object.m @:4:26, Object.n @:4:68, n @:22:70
alias: Object.m @:4:26, alias @:22:90, @:29:84
K: new K @:7:31, K @:23:14, @:29:84
Km: K.m @:8:18, Km @:23:44, @:29:84
Ks: K.s @:9:25, Ks @:23:61, @:29:84
Kq: #p @:10:19, K.q @:11:25, Kq @:23:84
L: new K @:7:31, new L @:13:37, L @:23:98
Lm: L.m @:8:18, L.m @:13:66, Lm @:23:128
F: new F @:14:26, F @:24:14, @:29:84
nul: m @:4:26, nul @:24:41, @:29:84
other: K.m @:4:26, other @:24:70, @:29:84
deep: deep @:17:53, deep @:17:34, deep @:17:34
"""

# Sloppy, then strict, which hides this and the function.
CALL_SITE_LINES = ["""\
probe,Object,probe,false,false,true,true,4,50
probe,,,false,true,false,true,4,50
arrow,,,false,true,false,true,5,58 function
""", """\
probe,Object,probe,false,false,false,false,4,50
probe,,,false,true,false,false,4,50
arrow,,,false,true,false,false,5,58 function
"""]

GC = r"""
import { test, expect } from "bun:test";
const J=JSON.stringify;
const churn=n=>{const a=[];for(let i=0;i<n;i++)a.push({i,s:[i]});Bun.gc();return a.length};
// every collector request runs at the next poll of whichever loop is running
const T=(n,f,w)=>test(n,()=>{for(let i=0;i<12;i++){churn(3);expect(J(f(i))).toBe(J(w(i)))}});
T("row under construction",i=>{const f=(a,b,c,d)=>{churn(2);return [a,b,c,d]};return f({i},churn(4),[{i:i+1}],churn(3))},i=>[{i},4,[{i:i+1}],3]);
T("array literal",i=>[{i},churn(3),[{i}],churn(2),{z:[i]}],i=>[{i},3,[{i}],2,{z:[i]}]);
T("object literal",i=>({a:{i},b:churn(3),c:[{i}],...{d:{i},e:churn(2)},f:churn(1)}),i=>({a:{i},b:3,c:[{i}],d:{i},e:2,f:1}));
T("spread call",i=>{const f=(...r)=>{churn(2);return r};return f({i},...[{i},[i]],churn(2),...new Set([{i}]))},i=>[{i},{i},[i],2,{i}]);
T("rest and recursion",i=>{const f=(n,...r)=>{const o={n};churn(1);return n?f(n-1,...r,o,{k:n}):r};return f(4)},i=>[4,3,2,1].flatMap(n=>[{n},{k:n}]));
T("nested results",i=>{const t=n=>{const l={n};churn(1);return n?{l,a:t(n-1),b:t(n-1)}:l};return t(3)},i=>{const t=n=>n?{l:{n},a:t(n-1),b:t(n-1)}:{n};return t(3)});
T("iterator of generator",i=>{const g=function*(){for(let k=0;k<4;k++){churn(1);yield {k}}};const o=[];for(const x of g()){const y={x};churn(1);o.push(()=>y)}return o.map(f=>f())},i=>[0,1,2,3].map(k=>({x:{k}})));
T("iterator object in register",i=>{const it=()=>{let k=0;return {[Symbol.iterator](){return {next(){churn(1);return {done:k>3,value:{k:k++}}},return(){return {}}}}}};const o=[];for(const {k} of it()){churn(1);o.push([k])}return o},i=>[[0],[1],[2],[3]]);
T("array iterated only in register",i=>{const o=[];for(const x of [{a:1},{a:2},{a:3}].map(y=>({y}))){churn(2);o.push(x)}return o},i=>[1,2,3].map(a=>({y:{a}})));
T("for in only in register",i=>{const o=[];for(const k in {a:{},b:{},c:{}}){churn(2);o.push(k)}return o},i=>["a","b","c"]);
T("destructuring source",i=>{const g=function*(){yield {i};churn(1);yield {j:i};churn(1);yield {k:i}};const [a,b=churn(1),...r]=g();const {x,y=churn(2),...z}={x:{i},q:[{i}]};churn(1);return [a,b,r,x,y,z]},i=>[{i},{j:i},[{k:i}],{i},2,{q:[{i}]}]);
T("builtin callbacks",i=>[1,2,3].map(x=>{churn(1);return {x}}).filter(o=>{churn(1);return o.x!=2}).reduce((a,o)=>{churn(1);return {a,o}},{s:i}),i=>({a:{a:{s:i},o:{x:1}},o:{x:3}}));
T("sort comparator",i=>[3,1,2].map(k=>({k})).sort((a,b)=>{churn(1);return a.k-b.k}),i=>[{k:1},{k:2},{k:3}]);
class A{#p;constructor(x){churn(1);this.x={x};this.#p={p:x};churn(1)}f=churn(1);get p(){return this.#p}}
class B extends A{g={g:churn(1)};constructor(x){const before={x};churn(1);super(before);churn(1);this.b=before}}
T("constructors",i=>{const a=new A(i);churn(2);const b=new B({i});churn(1);return [a,a.p,b,b.p]},i=>[{f:1,x:{x:i}},{p:i},{f:1,x:{x:{x:{i}}},g:{g:1},b:{x:{i}}},{p:{x:{i}}}]);
function P(x){churn(1);this.x={x};this.y=churn(1)}
T("function constructor",i=>[new P(i),new P({i}),churn(1),new P([i])],i=>[{x:{x:i},y:1},{x:{x:{i}},y:1},1,{x:{x:[i]},y:1}]);
T("exceptions",i=>{const f=n=>{const l={n};churn(1);if(!n)throw {deep:l};try{return f(n-1)}catch(e){churn(1);throw {e,l}}};try{f(3)}catch(e){churn(2);return e}},i=>{let e={deep:{n:0}};for(let n=1;n<4;n++)e={e,l:{n}};return e});
T("closures per round",i=>{const a=[];for(let k=0,o={v:0};k<5;k++,o={v:k}){churn(1);a.push(()=>[k,o])}churn(3);return a.map(f=>f())},i=>[0,1,2,3,4].map(k=>[k,{v:k}]));
T("closures in try",i=>{const a=[];for(let k=0;k<5;k++){try{const o={k};churn(1);a.push(()=>o);if(k&1)throw {k}}catch(e){churn(1);a.push(()=>e)}}churn(2);return a.map(f=>f().k)},i=>[0,1,1,2,3,3,4]);
T("binary operands",i=>{const s=x=>({x,toString(){churn(1);return "s"+x}});return s(i)+s(i+1)+`${s(1)}${s(2)}`+(s(3)+"")},i=>`s${i}s${i+1}s1s2s3`);
T("receivers",i=>{const o={v:{i},m(f){churn(2);return [this.v,f()]}};return ({v:{w:i},m:o.m}).m(()=>{churn(1);return {i}})},i=>[{w:i},{i}]);
T("compound targets",i=>{const mk=()=>({a:{t:"x"}});const o=mk();o.a=(churn(2),{t:[i]});mk()[(churn(1),"a")]=churn(1);o["b"+churn(1)]??={n:churn(1)};return o},i=>({a:{t:[i]},b1:{n:1}}));
T("bind and apply",i=>{const f=function(a,b){churn(1);return [this,a,b]};return [f.bind({i},{a:1})({b:2}),f.apply({i},[{a:2},churn(1)]),f.call([i],churn(1),{c:3})]},i=>[[{i},{a:1},{b:2}],[{i},{a:2},1],[[i],1,{c:3}]]);
T("defaults",i=>{const f=(a={i},b=()=>a,c=churn(2),{d={q:c}}={})=>{churn(1);return [a,b(),c,d]};return f()},i=>[{i},{i},2,{q:2}]);
T("switch and ternary",i=>{const k={i};switch(churn(2)){case churn(1):return 0;case 2:{const z={k};churn(1);return churn(1)?z:0}}},i=>({k:{i}}));
T("getters",i=>{const o={get a(){churn(1);return {i}},get b(){return [this.a,this.a]}};return {...o,c:o.b}},i=>({a:{i},b:[{i},{i}],c:[{i},{i}]}));
"""


class CoreScopes(unittest.TestCase):
    def run_js(self, binary, source, name="case.js", *flags):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / name).write_text(source, encoding="utf-8")
            result = subprocess.run([binary, *flags, name], cwd=root, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def check(self, cases, strict):
        calls = "".join(f"CASE({json.dumps(name)}, function () {{{body}}});\n" for name, body, *_ in cases)
        source = ('"use strict";\n' if strict else "") + PRELUDE + calls
        for binary in ([NODE, BLOODJS] if NODE else [BLOODJS]):
            result = self.run_js(binary, source)
            self.assertEqual(result.returncode, 0, result.stderr)
            found = dict(line.split(" => ", 1) for line in result.stdout.splitlines())
            for name, body, *expected in cases:
                with self.subTest(binary=str(binary), case=name, strict=strict, body=body):
                    self.assertEqual(found.get(name), expected[-1 if strict else 0])

    def test_sloppy_code(self):
        self.check(CASES + SLOPPY, False)

    def test_strict_code(self):
        self.check(CASES, True)

    def test_late_eval_declaration(self):
        # Forty calls make sure that no other fast path answers for the closure.
        source = """
            let x = { v: 1 };
            function id(a) { return [a] }
            function make(i) {
                const read = () => { let r; for (let k = 0; k < 1; k++) r = id(x)[0].v; return r };
                if (i > 40) eval("var x = { v: i }");
                return read;
            }
            const out = [];
            (function () { for (let i = 0; i < 44; i++) { const read = make(i); out.push(read()) } })();
            console.log(out.slice(38).join());
        """
        for binary in ([NODE, BLOODJS] if NODE else [BLOODJS]):
            with self.subTest(binary=str(binary)):
                result = self.run_js(binary, source)
                self.assertEqual(result.stdout, "1,1,1,41,42,43\n", result.stderr)

    def test_stack_traces(self):
        for strict in [False, True]:
            for source, expected in [(STACKS, STACK_LINES), (CALL_SITES, CALL_SITE_LINES[strict])]:
                for binary in ([NODE, BLOODJS] if NODE else [BLOODJS]):
                    with self.subTest(binary=str(binary), strict=strict):
                        result = self.run_js(binary, ('"use strict";' if strict else "") + source)
                        self.assertEqual(result.stdout, expected, result.stderr)

    def test_constructor_errors_name_the_line_of_the_call(self):
        source = """class A {}
            class One extends A { constructor() { if (false) super(); return 1; } }
            class None extends A { constructor() { if (false) super(); } }
            function one() {
                return new One();
            }
            function none() {
                return new None();
            }
            for (const make of [one, none]) for (let i = 0; i < 4; i++) try { make(); } catch (e) {
                console.log(e.stack.split("\\n").some(line => line.includes(`case.js:${make === one ? 5 : 8}:`)), /case.js:1:/.test(e.stack));
            }
        """
        for binary in ([NODE, BLOODJS] if NODE else [BLOODJS]):
            with self.subTest(binary=str(binary)):
                self.assertEqual(self.run_js(binary, source).stdout, "true false\n" * 8)

    def test_collections_keep_registers(self):
        result = self.run_js(BLOODJS, GC, "case.test.mjs", "--test", "--json")
        report = json.loads(result.stdout)
        self.assertEqual((report["passed"], report["failed"]), (GC.count("\nT("), 0), report["errors"][:3])


if __name__ == "__main__":
    unittest.main()
