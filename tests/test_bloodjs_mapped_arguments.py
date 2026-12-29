"""Classic-script parameter bindings and their arguments exotic object."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class MappedArguments(unittest.TestCase):
    def compare(self, source, expected):
        with TemporaryDirectory() as tmp:
            case = Path(tmp) / "case.js"
            case.write_text(source)
            for tool in ("node", BLOODJS):
                with self.subTest(tool=tool):
                    result = subprocess.run([tool, case], cwd=tmp, capture_output=True,
                                            text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected)

    def test_duplicates_and_missing_last_argument(self):
        self.compare("""
            function f(x,x) {
                var x;
                arguments[0] = 9;
                console.log(x, arguments[1], arguments.callee === f);
                x = 7;
                console.log(arguments[0], arguments[1]);
            }
            f(1,2);
            f(1);
            console.log(Function('a','a','a++; return arguments[1]')(1,2));
            function shadow(arguments) { return arguments; }
            console.log(shadow(8));
        """, "2 2 true\n9 7\nundefined undefined true\n9 undefined\n3\n8\n")

    def test_parameter_redeclarations(self):
        self.compare("""
            function f(x) { var x; }
            function simple(x) { var x; return x; }
            function initialized(x) { var x = 4; return arguments[0]; }
            function replace(x) { function x() { return 7; } return arguments[0](); }
            function separate(x = 2, read = () => x) {
                var x;
                x++;
                return [x, read()].join();
            }
            console.log(f(1), simple(1), initialized(1), replace(1), separate());
        """, "undefined 1 4 7 3,2\n")

    def test_escaped_alias_and_permanent_detachment(self):
        self.compare("""
            function make(a,b,c) {
                const args = arguments;
                var arguments = null;
                return [args, () => [a,b,c].join(), () => { a++; b++; c++; }];
            }
            const [args, read, inc] = make(1,2,3);
            inc();
            console.log(Object.getOwnPropertyDescriptor(args, 0).value);
            Object.defineProperty(args, 0, {value: 6, enumerable: false});
            args[1] = 7;
            console.log(read());
            delete args[0];
            Object.defineProperty(args, 0, {value: 20, writable: true});
            Object.defineProperty(args, 1, {get(){ return 21; }});
            Object.defineProperty(args, 2, {writable: false});
            inc();
            console.log(read(), args[0], args[1], args[2]);
        """, "2\n6,7,4\n7,8,5 20 21 4\n")

    def test_reflect_receiver_and_accessor_replacement(self):
        self.compare("""
            function f(x) {
                const args = arguments, other = {};
                console.log(Reflect.set(args, "0", 3, other), x, args[0], other[0]);
                console.log(Reflect.set(args, "0", 4), x, args[0], other[0]);
                Object.defineProperties(args, {0: {enumerable: false}});
                x++;
                console.log(Object.getOwnPropertyDescriptor(args, 0).value);
                Object.defineProperty(args, 0, {get(){ return 20; }, configurable: true});
                Object.defineProperty(args, 0, {value: 7, writable: true});
                x++;
                console.log(x, args[0]);
            }
            f(1);
        """, "true 1 1 3\ntrue 4 4 3\n5\n6 7\n")

    def test_rejected_changes_seal_and_freeze(self):
        self.compare("""
            function f(x) {
                Object.seal(arguments);
                console.log(delete arguments[0], Reflect.defineProperty(arguments, 0, {get(){}}));
                x++;
                console.log(arguments[0]);
                Object.defineProperty(arguments, 0, {value: 5});
                Object.defineProperty(arguments, 0, {writable: false});
                x++;
                console.log(x, arguments[0]);
            }
            f(1);
            function g(x) { x++; Object.freeze(arguments); x++; console.log(x, arguments[0]); }
            g(3);
            function h(x) {
                Object.defineProperty(arguments, 0, {value: 5, writable: false});
                x++;
                console.log(x, arguments[0]);
            }
            h(1);
        """, "false false\n2\n6 5\n5 4\n6 5\n")

    def test_strict_defaults_arrows_and_thrower(self):
        self.compare("""
            const t = Object.getOwnPropertyDescriptor(Function.prototype, 'caller').get;
            function strict(a) { 'use strict'; a++; return () => arguments; }
            function defaults(a=1) { a++; return arguments; }
            for (const args of [strict(2)(), defaults(2)]) {
                const d = Object.getOwnPropertyDescriptor(args, 'callee');
                console.log(args[0], d.get === t, d.set === t, d.configurable);
                try { (function () { "use strict"; args.callee = 1; })(); } catch (e) { console.log(e.name); }
            }
            console.log(Object.isFrozen(t), Reflect.isExtensible(t), Reflect.defineProperty(t,'x',{value:1}));
            for (const k of ['name','length']) console.log(Object.getOwnPropertyDescriptor(t,k).configurable);
        """, "2 true true false\nTypeError\n" * 2 + "true false false\nfalse\nfalse\n")

    def test_caller_visibility(self):
        self.compare("""
            function f() { return f.caller; }
            function g() { return f(); }
            function strict() { 'use strict'; return f(); }
            console.log(f.caller, g() === g, strict(), f.caller);
            for (const fun of [strict, () => {}, f.bind(null)]) {
                try { fun.caller; } catch (e) { console.log(e.name); }
            }
        """, "null true null null\nTypeError\nTypeError\nTypeError\n")

    def test_caller_shadowing_has_a_stable_descriptor(self):
        # Like Node 26, legacy caller access yields to a real own property.
        script = """
            function f() { return [f.caller, Reflect.getOwnPropertyDescriptor(f, "caller")]; }
            function g() { return f(); }
            console.log(g()[0] === g);
            console.log(Reflect.defineProperty(f, "caller", {writable: false, configurable: false}));
            const first = Object.getOwnPropertyDescriptor(f, "caller"), second = g();
            console.log(first.value, second[0], second[1].value, second[1].writable, second[1].configurable);
        """
        with TemporaryDirectory() as tmp:
            case = Path(tmp) / "case.js"
            case.write_text(script)
            self.assertEqual(subprocess.check_output([BLOODJS, case], text=True, timeout=10),
                             "true\ntrue\nundefined undefined undefined false false\n")

    def test_classic_file_and_strict_inline_code(self):
        source = "function f(x,x) { arguments[1]++; return x } console.log(f(2, 4));"
        self.compare(source, "5\n")
        for cmd in (["node", "--input-type=module"], [BLOODJS]):
            result = subprocess.run([*cmd, "-e", source], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1, result)
            self.assertIn("SyntaxError", result.stderr)

    def test_duplicate_early_errors(self):
        for source in ["function f(a,a){'use strict'}", "'use strict'; function f(a,a){}",
                       "(a,a) => a", "({f(a,a){}})", "function f(a,a,b=0){}",
                       "function f(a,a,...b){}", "function f(a,{a}){}"]:
            with self.subTest(source=source), TemporaryDirectory() as tmp:
                case = Path(tmp) / "case.js"
                case.write_text(source)
                for tool, option in [("node", "--check"), (BLOODJS, "--check-script")]:
                    result = subprocess.run([tool, option, case], capture_output=True,
                                            text=True, timeout=10)
                    self.assertEqual(result.returncode, 1, result)
                    self.assertIn("SyntaxError", result.stderr)
