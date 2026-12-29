"""Standalone constructor expressions, delete evaluation and Error branding."""

from pathlib import Path
import subprocess
import unittest

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class ConstructorExpressions(unittest.TestCase):
    def compare(self, source):
        def run(binary):
            result = subprocess.run([binary, "-e", source], text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout
        expected = run("node")
        self.assertTrue(expected)
        self.assertEqual(run(BINARY), expected)

    def test_nested_new_and_constructor_arguments(self):
        self.compare("""
            const events = [];
            const obj = new new function Outer(x) {
                events.push(new.target.name, x);
                return function Inner(y) { this.x = y; events.push(new.target.name); };
            }(1)(2);
            const c = new function() { this.ok = true; };
            console.log(events.join(), obj.x, c.ok);
            console.log(new [class C { constructor(n) { this.n = n; } }][0](7).n);
            console.log(new {C: function Box() { this.n = 3; }}.C().n);
            for (const f of [() => new null, () => new 1, () => new Math, () => new new Math()]) {
                try { f(); } catch (e) { console.log(e.name); }
            }
        """)

    def test_delete_evaluates_non_references_and_super_keys(self):
        self.compare("""
            let log = "";
            const key = { toString() { log += "coerce"; } };
            const obj = { m() { delete super[(log += "key", key)]; } };
            try { obj.m(); } catch (e) { console.log(e.name, log); }
            new function() { console.log(delete new.target, delete void (log += "side"), log); };
            try { delete (() => {throw "sentinel";})(); } catch (e) { console.log(e); }
        """)

    def test_error_brand_does_not_follow_prototypes_or_proxies(self):
        self.compare("""
            class Child extends TypeError {}
            const child = new Child("a");
            const input = new Error();
            const p = new Proxy(input, {get(){ throw "get"; }});
            for (const x of [undefined, Symbol(), 1n, new DOMException(), child, Error.prototype,
                             Object.create(Error.prototype), input, p]) console.log(Error.isError(x));
            Object.setPrototypeOf(child, null);
            console.log(Error.isError(child), Error.isError.length, Error.isError.name);
        """)

    def test_error_coercion_and_cause(self):
        self.compare("""
            const log = [];
            const message = { [Symbol.toPrimitive](hint) { log.push(hint); return "converted"; } };
            const options = new Proxy({}, {
                has(t,k) { log.push("has " + k); return true; },
                get(t,k) { log.push("get " + k); return 42; }
            });
            for (const error of [Error(message, options), new RangeError(message, options, 3)]) {
                console.log(error.message, error.cause, Object.keys(error).length);
            }
            try { new Error(Symbol(), options); } catch (e) { console.log(e.name); }
            console.log(log.join(","));
        """)

    def test_nested_constructor_limit(self):
        proc = subprocess.run([BINARY, "-e", "new " * 2048 + "Object"], text=True,
                              capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("nesting limit", proc.stderr)


if __name__ == "__main__":
    unittest.main()
