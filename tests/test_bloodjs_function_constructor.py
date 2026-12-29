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
