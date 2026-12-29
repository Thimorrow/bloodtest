"""Dynamic Function parameters and the callable Function prototype."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class FunctionConstructor(unittest.TestCase):
    def compare(self, source, expected):
        with TemporaryDirectory() as tmp:
            case = Path(tmp) / "case.mjs"
            case.write_text(source)
            for binary in (BLOODJS, shutil.which("node")):
                if binary:
                    with self.subTest(binary=binary):
                        result = subprocess.run(
                            [binary, case], cwd=tmp, capture_output=True, text=True,
                            timeout=10, env={"PATH": "", "HOME": tmp},
                        )
                        self.assertEqual(result.returncode, 0, result)
                        self.assertEqual(result.stdout, expected)

    def test_instanceof_observes_non_callable_objects(self):
        self.compare("""
            let log = [];
            const proto = {
                get [Symbol.hasInstance]() {
                    log.push(this.id);
                    return function(x) {
                        log.push(this.id, arguments.length);
                        return this.value === x ? {} : 0;
                    };
                }
            };
            const right = Object.create(proto);
            right.id = "owner";
            right.value = 42;
            console.log(42 instanceof right, 7 instanceof right, log.join());
            const proxy = new Proxy(right, {
                get(target, key, receiver) {
                    return key === "id" ? "proxy" : Reflect.get(target, key, receiver);
                }
            });
            log = [];
            console.log(42 instanceof proxy, log.join());
            for (const rhs of [null, 3, 0n, Symbol(), {}, {[Symbol.hasInstance]: null},
                               {[Symbol.hasInstance]: 1}]) {
                try { console.log(1 instanceof rhs); } catch (e) { console.log(e.name); }
            }
            const token = {};
            try { console.log(1 instanceof {get [Symbol.hasInstance]() {throw token;}}); }
            catch (e) { console.log(e === token); }
        """, "true false owner,owner,1,owner,owner,1\ntrue proxy,proxy,1\n" +
             "TypeError\n" * 7 + "true\n")

    def test_eval_metadata_and_strict_constructor_targets(self):
        self.compare("""
            const d = Object.getOwnPropertyDescriptor(eval, "length");
            console.log(eval.name, eval.length, eval.prototype, d.value,
                        d.writable, d.enumerable, d.configurable);
            try { new eval("throw 1"); } catch (e) { console.log(e.name); }
            function f() {
                try { new arguments(); } catch (e) { console.log(e.name); }
            }
            f();
        """, "eval 1 undefined 1 false false true\nTypeError\nTypeError\n")

    def test_duplicate_positions_and_last_binding(self):
        self.compare(r"""
            const f = new Function("a,b", "/* comment */ a,", "return a");
            console.log(f.length, f(1, 2, 3), f(1));
            const g = Function("a,b,c,d,e,f,g,h,i,j,k,\\u0061", "return a");
            console.log(g.length, g(1,2,3,4,5,6,7,8,9,10,11,12));
            console.log(Function("x,x", "return arguments[0] + x")(4, 5));
        """, "3 3 undefined\n12 12\n9\n")

    def test_invalid_duplicates(self):
        self.compare("""
            for (const [params, body] of [
                ["a,a", "'use strict'"],
                ["a,a", "'other'; 'use strict'; return a"],
                ["a,a=1", ""], ["a,...a", ""], ["a,{a}", ""],
                ["a,a", "let a"], ["a,,a", ""], ["for,for", ""]
            ]) {
                try { Function(params, body); console.log("accepted"); }
                catch (error) { console.log(error.name); }
            }
        """, "SyntaxError\n" * 8)

    def test_callable_prototype(self):
        self.compare("""
            const p = Function.prototype;
            let calls = 0;
            console.log(p(++calls), p.call(null), Reflect.apply(p, {}, []), calls);
            console.log(p.length, p.name === "", p instanceof Function, [1].map(p)[0]);
            try { new p(); } catch (error) { console.log(error.name); }
            Object.prototype.fromObject = 7;
            p.fromFunction = 9;
            function F() {}
            F.prototype = p;
            const o = new F();
            console.log(p.fromObject, Function.fromFunction, o.fromFunction, o.call === p.call);
            console.log("fromFunction" in Function, "fromObject" in p);
            try { o.apply(); } catch (error) { console.log(error.name); }
        """, "undefined undefined undefined 1\n0 true false undefined\nTypeError\n7 9 9 true\ntrue true\nTypeError\n")

    def test_function_to_string_metadata(self):
        self.compare("""
            const method = Function.prototype.toString;
            console.log(method.name, method.length);
            for (const key of ["name", "length"]) {
                const d = Object.getOwnPropertyDescriptor(method, key);
                console.log(d.writable, d.enumerable, d.configurable);
            }
            try { new method(); } catch (error) { console.log(error.name); }
        """, "toString 0\nfalse false true\nfalse false true\nTypeError\n")

    def test_inherited_instance_check_and_rebinding(self):
        self.compare("""
            function F(a, b, c) {}
            const f = F.bind(null, 1).bind(null, 2);
            const o = new F();
            console.log(f.name, f.length, f[Symbol.hasInstance](o), o instanceof f);
            console.log(F[Symbol.hasInstance]({}), Function[Symbol.hasInstance](F), o instanceof (new Proxy(F, {})));
            console.log(Symbol.hasInstance in f, Symbol.hasInstance in Function);
            let chain = f;
            for (let i = 0; i < 300; i++) chain = chain.bind(null);
            Object.defineProperty(f, Symbol.hasInstance, {configurable: true, value: x => x === 8});
            console.log(8 instanceof chain, o instanceof chain);
            delete f[Symbol.hasInstance];
            Object.defineProperty(F, Symbol.hasInstance, {value: x => x === 7});
            console.log(f[Symbol.hasInstance](7), f[Symbol.hasInstance](o));
        """, "bound bound F 1 true true\nfalse true true\ntrue true\ntrue false\ntrue false\n")

    def test_apply_array_like(self):
        self.compare("""
            function show(x) { console.log(arguments.length, x); }
            show.apply(null, Array);
            show.apply(null, new Int16Array([3, 4]));
            Object.defineProperty(Function.prototype, "0", {
                get() { return this === Array ? 33 : 42; }
            });
            show.apply(null, Array);
        """, "1 undefined\n2 3\n1 33\n")

    def test_callable_subclasses(self):
        self.compare("""
            for (const Base of [Function, (function*() {}).constructor,
                    (async () => {}).constructor, (async function*() {}).constructor]) {
                class Mid extends Base {
                    #value = 2;
                    field = this.#value + 1;
                    method() { return this.field; }
                    constructor(...args) { super(...args); this.target = new.target; }
                }
                const Sub = class extends Mid {};
                const f = new Sub("a", "return a");
                console.log(Object.getPrototypeOf(Mid) === Base,
                    Object.getPrototypeOf(Mid.prototype) === Base.prototype,
                    Object.getPrototypeOf(f) === Sub.prototype, Mid instanceof Function,
                    Mid.prototype instanceof Base, f instanceof Base, f instanceof Mid,
                    f.constructor === Sub, f.target === Sub, f.method());
            }
        """, "true true true true true true true true true 3\n" * 4)

    def test_subclass_invocation(self):
        self.compare("""
            class Add extends Function {}
            class Gen extends (function*() {}).constructor {}
            class Async extends (async () => {}).constructor {}
            class AsyncGen extends (async function*() {}).constructor {}
            const add = new Add("a", "return a + this.b");
            const gen = new Gen("yield 7");
            console.log(add.call({b: 4}, 2), gen().next().value,
                Object.getPrototypeOf(gen()) === gen.prototype);
            console.log(await new Async("return 8")(),
                (await new AsyncGen("yield 9")().next()).value);
            for (const f of [gen, new Async(), new AsyncGen()]) {
                try { new f(); } catch (e) { console.log(e.name); }
            }
        """, "6 7 true\n8 9\nTypeError\nTypeError\nTypeError\n")

    def test_subclass_distinct_new_target(self):
        self.compare("""
            class Derived extends Function {
                constructor(body) { super(body); this.target = new.target; }
            }
            function Other() {}
            const f = Reflect.construct(Derived, ["return new.target"], Other);
            console.log(f.target === Other, f instanceof Other, f instanceof Derived,
                f() === undefined, new f() === f);
            const G = (function*() {}).constructor;
            class Gen extends G { #x = 5; field = this.#x; }
            Other.prototype = Function.prototype;
            const g = Reflect.construct(Gen, ["yield 1"], Other);
            console.log(Object.getPrototypeOf(g) === Function.prototype,
                g instanceof G, g instanceof Gen, g.constructor === Function, g().next().value);
            Other.prototype = 0;
            const fallback = Reflect.construct(Gen, [], Other);
            console.log(Object.getPrototypeOf(fallback) === G.prototype, fallback.field);
        """, "true true false true true\ntrue false false true 1\ntrue 5\n")

    def test_subclass_prototype_lookup_order(self):
        self.compare("""
            class Derived extends Function {}
            const log = [];
            const target = new Proxy(function() {}, {
                get(obj, key) {
                    log.push(key);
                    throw new RangeError();
                }
            });
            for (const body of ["return )", "return 1"]) {
                const source = { toString() { log.push("convert"); return body; } };
                try { Reflect.construct(Derived, [source], target); }
                catch (e) { log.push(e.name); }
            }
            console.log(log.join(","));
        """, "convert,SyntaxError,convert,prototype,RangeError\n")
