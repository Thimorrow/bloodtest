"""Strict functions expose their own argument list, arrows capture it."""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FunctionArguments(unittest.TestCase):
    def compare(self, source, expected):
        proc = subprocess.run([ROOT / "bloodjs", "-e", source], capture_output=True,
                              env={"PATH": ""}, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual(proc.stdout, expected)
        if shutil.which("node"):
            self.assertEqual(subprocess.check_output(
                ["node", "--input-type=module", "-e", source], text=True, timeout=15), expected)

    def test_strict_identity_and_iteration(self):
        self.compare("""
          function f(x) {
            const original = arguments;
            x = 7;
            console.log(arguments[0], arguments.length, Array.isArray(arguments));
            arguments[0] = 4;
            console.log(x, original === arguments, Object.keys(arguments).join(','));
            return () => [...arguments];
          }
          const get = f(1,2,3);
          console.log(get(9).join(','));
        """, "1 3 false\n7 true 0,1,2\n4,2,3\n")

    def test_changed_elements(self):
        self.compare("""
          function f(x) {
            const seen = [arguments[0], arguments[1], arguments[2], arguments[0.5], arguments[-1], arguments["0"]];
            delete arguments[0]; seen.push(arguments[0]);
            arguments[0] = "again"; seen.push(arguments[0], arguments[1]);
            Object.defineProperty(arguments, 1, {get(){ return "got"; }}); seen.push(arguments[1]);
            arguments.length = 0; seen.push(arguments[0], arguments.length);
            return seen.map(String).join();
          }
          console.log(f("a", "b"));
          Object.prototype[2] = "inherited";
          console.log(f("a", "b"));
          delete Object.prototype[2];
          console.log(f("a", "b", parseInt), f());
        """, "a,b,undefined,undefined,undefined,a,undefined,again,b,got,again,0\n"
             "a,b,inherited,undefined,undefined,a,undefined,again,b,got,again,0\n"
             "a,b,function parseInt() { [native code] },undefined,undefined,a,undefined,again,b,got,again,0 "
             "undefined,undefined,undefined,undefined,undefined,undefined,undefined,again,undefined,got,again,0\n")

    def test_defaults_nested_functions_and_methods(self):
        self.compare("""
          function f(a = arguments.length) {
            function own(){ return arguments.length; }
            return [a, own(1,2), () => arguments.length];
          }
          const x = f();
          const y = f(undefined, 9);
          const methods = {size(){ return arguments.length; }};
          console.log(x[0], x[1], x[2](1), y[0], y[2](), methods.size(1,2,3));
        """, "0 2 0 2 2 3\n")

    def test_callee(self):
        self.compare("""
          function f(){
            try { return arguments.callee; } catch (e) { return e.name; }
          }
          console.log(f());
        """, "TypeError\n")

    def test_numeric_global_coercion(self):
        self.compare("""
          console.log(isNaN(), isNaN("x"), Number.isNaN("x"), isNaN([]), isNaN(null));
          console.log(isFinite("0x10"), Number.isFinite("0x10"), isFinite(Infinity));
          console.log(isFinite({valueOf(){return 5}}), isNaN([1, 2]));
          try { isFinite(1n); } catch (e) { console.log(e.name); }
        """, "true true false false false\ntrue false false\ntrue true\nTypeError\n")

    def test_detached_host_methods_and_apply(self):
        self.compare("""
          const own = Function.prototype.call.bind(Object.prototype.hasOwnProperty);
          const map = Function.prototype.call.bind(Array.prototype.map);
          const hasA = own.bind(null, {a:1});
          console.log(hasA("a"), hasA("b"), own({b:2}, "b"));
          console.log(map([1, 2], x => x * 2).join(","));
          function add(a, b) { return this.value + a + b; }
          function relay() { return add.apply({value: 1}, arguments); }
          console.log(relay(2, 3), add.bind({value:2},4).call(null,5));
          try { add.apply(null, 3); } catch (e) { console.log(e.name); }
        """, "true false true\n2,4\n6 11\nTypeError\n")

    def test_reject_strict_bindings_and_assignment(self):
        for body in ("arguments = 1", "arguments++", "let arguments = 1"):
            with self.subTest(body=body):
                proc = subprocess.run([ROOT / "bloodjs", "-e", "function f(){" + body + "}"],
                                      env={"PATH": ""}, capture_output=True, timeout=15)
                self.assertEqual(proc.returncode, 1, proc)
