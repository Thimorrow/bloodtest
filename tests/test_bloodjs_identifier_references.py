"""Assignment references survive user code between resolution and PutValue."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODJS = Path(os.environ.get("BLOODJS_BIN", ROOT / "bloodjs")).resolve()


class IdentifierReferences(unittest.TestCase):
    def execute(self, source, status=0, *, experimental=False):
        with TemporaryDirectory() as home:
            script = Path(home, "case.js")
            script.write_text(source, encoding="utf-8")
            result = subprocess.run([BLOODJS, *(["--experimental"] if experimental else []), script], cwd=home, capture_output=True,
                                    text=True, timeout=10, env={"PATH": "", "HOME": home})
        self.assertEqual(result.returncode, status, result)
        return result

    def test_eval_adds_local_after_resolution(self):
        # Node 24's direct eval lookup differs from Test262 in these cases.
        for op, expected in (("=", 4), ("+=", 7), ("&&=", 4)):
            with self.subTest(op=op):
                source = """
                    function outer(x) {
                        function inner() {
                            x %s (eval("var x = 20"), 4);
                            return x;
                        }
                        console.log(inner(), x, arguments[0]);
                    }
                    outer(3);
                """ % op
                self.assertEqual(self.execute(source).stdout, f"{expected} 3 3\n")
                result = self.execute(source, experimental=True)
                self.assertEqual(result.stdout, f"20 {expected} {expected}\n")

    def test_assignment_expression_and_destructuring_default(self):
        source = """
            let x = 1;
            function run() {
                const r = (x *= (eval("var x = 3"), 5));
                return [r, x];
            }
            function pattern() {
                ({ x = (eval("var x = 7"), 8) } = {});
                return x;
            }
            console.log(run().join(), x, pattern(), x);
        """
        self.assertEqual(self.execute(source).stdout, "5,5 1 8 1\n")
        result = self.execute(source, experimental=True)
        self.assertEqual(result.stdout, "5,3 5 7 8\n")

    def test_reference_survives_await(self):
        source = """
            let x = 2;
            async function run() {
                x += await (eval("var x = 3"), 4);
                return x;
            }
            run().then(inner => console.log(inner, x));
        """
        self.assertEqual(self.execute(source).stdout, "6 2\n")
        result = self.execute(source, experimental=True)
        self.assertEqual(result.stdout, "3 6\n")

    def test_global_accessor_and_abrupt_completion(self):
        source = """
            let log = [];
            Object.defineProperty(globalThis, "score", {
                get() { log.push("get"); return 3; },
                set(v) { log.push("set" + v); if (v === 5) throw Error("setter failed"); }
            });
            score += (log.push("rhs"), 2);
            score++;
            score = 9;
            console.log(log.join());
        """
        self.assertIn("setter failed", self.execute(source, 1).stderr)
        repaired = source.replace('if (v === 5) throw Error("setter failed");', '')
        self.assertEqual(self.execute(repaired).stdout, "get,rhs,set5,get,set4,set9\n")

    def test_with_keeps_receiver_and_stops_on_poison(self):
        result = self.execute("""
            let x = 1, log = [];
            const obj = {
                get x() { log.push("get"); return 3; },
                set x(v) { log.push("set" + v); }
            };
            with (obj) { x += (obj[Symbol.unscopables] = {x:true}, 4); }
            Object.defineProperty(obj, Symbol.unscopables, {
                get() { throw Error("poison"); }
            });
            try { with (obj) { x = log.push("rhs"); } }
            catch (e) { log.push(e.message); }
            console.log(log.join(), x);
        """)
        self.assertEqual(result.stdout, "get,set7,poison 1\n")

    def test_computed_update_checks_base_before_coercion(self):
        result = self.execute("""
            let log = [];
            function key() {
                log.push("key");
                return { toString() { throw Error("coerced"); } };
            }
            try { ++null[key()]; } catch (e) { log.push(e.name); }
            try { (void 0)[key()]--; } catch (e) { log.push(e.name); }
            console.log(log.join());
        """)
        self.assertEqual(result.stdout, "key,TypeError,key,TypeError\n")

    def test_annex_call_targets(self):
        for statement in ("f() = g()", "f() += g()", "++f()", "for (f() of [1]) {}",
                          "for (f() in [1]) {}"):
            with self.subTest(statement=statement):
                result = self.execute("""
                    function f() { console.log("called"); return { valueOf: g }; }
                    function g() { throw Error("unexpected"); }
                    try { %s } catch (e) { console.log(e.name); }
                """ % statement)
                self.assertEqual(result.stdout, "called\nReferenceError\n")
        for invalid in ('"use strict"; f() = 3', 'f() ||= 1', '[f()] = [2]', 'f?.() = 1'):
            with self.subTest(invalid=invalid):
                self.assertIn("SyntaxError", self.execute(invalid, 1).stderr)

    def test_inference_builtin_conversion_and_rest(self):
        result = self.execute("""
            let fn, rest, numeric = parseInt;
            (fn) = function() {};
            ({ 1: fn.extra, ...rest } = "a😀z");
            console.log(fn.name === "", Object.keys(rest).join(), rest[2].charCodeAt(0));
            console.log(Number.isNaN(numeric++), Number.isNaN(numeric));
        """)
        self.assertEqual(result.stdout, "true 0,2,3 56832\ntrue true\n")


if __name__ == "__main__":
    unittest.main()
