"""Self-contained regressions for semantics first exposed by the Test262 sample."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")
SHOW = """
const show = (...a) => console.log(a.map(v => typeof v + ":" + (Object.is(v, -0) ? "-0" :
    typeof v === "object" ? JSON.stringify(v) : String(v))).join(" "));
const caught = f => { try { return f(); } catch (e) { return e.name; } };
"""


class Test262Fixes(unittest.TestCase):
    def execute(self, binary, code, *flags, name="case.mjs", status=0):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / name).write_text(code, encoding="utf-8")
            result = subprocess.run([binary, *flags, name], cwd=tmp, text=True, capture_output=True,
                                    env={"PATH": "", "HOME": tmp}, timeout=20)
            self.assertEqual(result.returncode, status, result)
            return result

    def check(self, code, expected, name="case.mjs"):
        """Compare against literal output, and confirm that output with Node."""
        if name == "case.mjs":
            code = SHOW + code
        self.assertEqual(self.execute(BIN, code, name=name).stdout.splitlines(), expected)
        if NODE:
            self.assertEqual(self.execute(NODE, code, name=name).stdout.splitlines(), expected)

    def rejects(self, code, diagnostic, name="case.mjs"):
        for flags in (("--check",), ()):
            result = self.execute(BIN, code, *flags, name=name, status=1)
            self.assertEqual(result.stdout, "")
            self.assertIn(diagnostic, result.stderr)
        return result.stderr

    def test_boxed_primitives_convert_in_operators(self):
        self.check("""
            const n = new Number(5), s = new String("7"), b = new Boolean(false);
            show(n + 1, n * s, -n, ~n, +s, n < 6, n | 0, 1 + b, s + 1);
            show(typeof n, n === n, n === new Number(5), b ? 1 : 2, !n);
            show(Object(2n) + 1n, 3n * Object(2n), -Object(2n));
        """, ["number:6 number:35 number:-5 number:-6 number:7 boolean:true number:5 number:1 string:71",
              "string:object boolean:true boolean:false number:1 boolean:false",
              "bigint:3 bigint:6 bigint:-2"])

    def test_boxed_primitives_are_distinguishable_objects(self):
        self.check("""
            const n = new Number(5), s = new String("ab");
            show(n.constructor === Number, n instanceof Number, n instanceof Object, n.toFixed(1));
            show(Object.prototype.toString.call(n), Object.prototype.toString.call(s));
            show(JSON.stringify([n, s, new Boolean(true), new Number(NaN)]));
            show(caught(() => JSON.stringify(Object(1n))), JSON.stringify({a: 1}, null, new Number(1)));
            show(s.length, s[1], Object.keys(s).join(), [...s].join("-"), ({[n]: 1})[5]);
            show(caught(() => new Number(Symbol())), new Number().valueOf(), new String().valueOf());
        """, ["boolean:true boolean:true boolean:true string:5.0",
              "string:[object Number] string:[object String]",
              'string:[5,"ab",true,null]',
              'string:TypeError string:{', ' "a": 1', "}",
              "number:2 string:b string:0,1 string:a-b number:1",
              "string:TypeError number:0 string:"])

    def test_deep_equality_compares_boxed_values(self):
        self.check("""
            const same = (a, b) => caught(() => { assert.deepStrictEqual(a, b); return "same"; });
            show(same(new Number(1), new Number(1)), same(new Number(1), new Number(2)),
                same(new Number(1), 1), same({}, new Boolean(false)));
        """.replace("const same", 'import assert from "node:assert"; const same', 1),
            ["string:same string:AssertionError string:AssertionError string:AssertionError"])

    def test_updates_return_the_converted_value(self):
        self.check("""
            let n = new Number(5); show(n++, n); n = new String("7"); show(--n);
            let b = Object(4n); show(b++, b); let t = "5"; show(t++, t);
            const o = {x: {valueOf() { return 1; }}}; show(o.x++, o.x);
            const a = [new Number(1)]; show(++a[0]);
        """, ["number:5 number:6", "number:6", "bigint:4 bigint:5", "number:5 number:6",
              "number:1 number:2", "number:2"])

    def test_objects_convert_once_in_order(self):
        self.check("""
            const log = [];
            const box = (n, v) => ({[Symbol.toPrimitive](hint) { log.push(n + hint); return v; }});
            show(box("a", 1) - box("b", 2), box("c", 1) < box("d", 2), box("e", 1) == 1, -box("f", 1));
            show(log.join());
            show(+[], -[4], +{}, +function () {}, ({}) < function () {}, caught(() => +Symbol()));
        """, ["number:-1 boolean:true boolean:true number:-1", "string:anumber,bnumber,cnumber,dnumber,edefault,fnumber",
              "number:0 number:-4 number:NaN number:NaN boolean:true string:TypeError"])

    def test_loose_equality_across_kinds(self):
        self.check("""
            show([1] == 1, ({}) == "[object Object]", ({}) == null, [] == ({}), new Number(1) == true);
            show(Symbol() == "a", 1 == Symbol(), Object(2n) == 2n, new String("a") == new String("a"));
        """, ["boolean:true boolean:true boolean:false boolean:false boolean:true",
              "boolean:false boolean:false boolean:true boolean:false"])

    def test_string_operands_use_the_numeric_literal_grammar(self):
        self.check("""
            show(+"0x10", "0b11" * 1, "0o7" - 0, +"-0x1", +"1_0", +"inf", +"nan", +" 5. ", +"Infinity");
        """, ["number:16 number:3 number:7 number:NaN number:NaN number:NaN number:NaN number:5 number:Infinity"])

    def test_primitive_value_methods(self):
        self.check("""
            const s = Symbol("a");
            show("abc".valueOf(), s.valueOf() === s, s.toString(), 5n.toString(), 5n.valueOf());
            show("abc".slice.prototype, "a".concat(new String("b"), 1));
            show(JSON.parse({toString() { return '"s"'; }, valueOf() { return "1"; }}));
        """, ["string:abc boolean:true string:Symbol(a) string:5 bigint:5", "undefined:undefined string:ab1",
              "string:s"])

    ITERABLE = """
        const log = [];
        const upto = n => ({[Symbol.iterator]() { let i = 0; return {
            next() { log.push("n" + i); return {value: i, done: i++ >= n}; },
            return() { log.push("r"); return {}; }}; }});
    """

    def test_object_iterables_close_only_when_unfinished(self):
        self.check(self.ITERABLE + """
            const seen = []; for (const x of upto(2)) seen.push(x);
            show(seen, log.join()); log.length = 0;
            for (const x of upto(3)) if (x === 1) break;
            show(log.join()); log.length = 0;
            const [a, , b = 9] = upto(1); show(a, b, log.join()); log.length = 0;
            const [c] = upto(3); show(c, log.join()); log.length = 0;
            const [] = upto(3); show(log.join()); log.length = 0;
            show([...upto(3)], Math.max(...upto(4))); log.length = 0;
            let d, e; [d, e] = upto(5); show(d, e, log.join());
        """, ["object:[0,1] string:n0,n1,n2", "string:n0,n1,r", "number:0 number:9 string:n0,n1", "number:0 string:n0,r",
              "string:r", "object:[0,1,2] number:3", "number:0 number:1 string:n0,n1,r"])

    def test_iterator_close_error_precedence(self):
        self.check("""
            let closed = 0;
            const make = methods => ({[Symbol.iterator]() {
                return {next() { return {value: 1, done: false}; }, ...methods}; }});
            const bad = {return() { throw new RangeError(); }};
            show(caught(() => { for (const x of make(bad)) throw new SyntaxError(); }),
                caught(() => { for (const x of make(bad)) break; }),
                caught(() => { const [a] = make({return() { return 1; }}); }),
                caught(() => { const [a] = make({next() { throw new ReferenceError(); }, return() { closed++; }}); }),
                caught(() => [...make({next() { return 5; }})]), closed);
        """, ["string:SyntaxError string:RangeError string:TypeError string:ReferenceError string:TypeError number:0"])

    def test_async_callbacks_share_the_protocol(self):
        code = self.ITERABLE + """
            import {test, expect} from "vitest";
            test("async", async () => {
                let sum = 0;
                for (const x of upto(3)) { sum += await x; if (x === 1) break; }
                expect(sum).toBe(1);
                expect(log.join()).toBe("n0,n1,r");
                const [a] = upto(2);
                expect([a, ...upto(2), await 9]).toEqual([0, 0, 1, 9]);
                let n = new Number(4); n++; n += await new Number(1);
                expect([n, -new Number(await 2)]).toEqual([6, -2]);
            });
        """
        for flags in (("--test",), ("--test", "--large")):
            self.assertIn("1 passed, 0 failed", self.execute(BIN, code, *flags, name="case.test.js").stdout)

    def test_unbounded_iterables_keep_their_budget(self):
        source = "const x = {[Symbol.iterator]() { return {next() { return {value: 1, done: false}; }}; }};"
        for use in ("[...x]", "for (const y of x);", "const [...y] = x;"):
            with self.subTest(use=use):
                stderr = self.execute(BIN, source + use, status=1).stderr
                self.assertRegex(stderr, "limit")

    def test_nested_rest_and_assignment_loops(self):
        self.check("""
            const f = ([...[a, b]], ...[c]) => [a, b, c].join(); show(f([1, 2, 3], 4));
            const [x, ...{length}] = [1, 2, 3]; show(x, length);
            let p, q; for ([p, q = 5] of [[1], [2, 3]]) show(p, q);
            for ({p, ...q} of [{p: 1, z: 2}]) show(p, q); let n = 0; for ({} of [0, 1]) n++; show(n);
        """, ["string:1,2,4", "number:1 number:2", "number:1 number:5", "number:2 number:3",
              'number:1 object:{"z":2}', "number:2"])

    def test_identifier_escapes_and_unicode_names(self):
        self.check(r"""
            const \u{61}b = 1, π = 3; show(ab, \u03c0);
            let x; const y = {t\u0068row: x} = {throw: 42}; show(x, y.throw);
            class C { ℘ = 1; a‌b = 2; #\u{6F} = 4; \u0063ontinue() { return this.#o; } }
            const c = new C(); show(c.continue(), Object.keys(c).length);
        """, ["number:1 number:3", "number:42 number:42", "number:4 number:2"])

    def test_early_errors_name_syntax_error(self):
        for code in (
            r"tru\u{65};", r"v\u0061r x;", r"var x = {\u0064o} = {do: 1};", r"let \u{31}a;", "const let = 1;",
            "let a; let a;", "(a, a) => {};", "arguments = 1;", "eval++;", "1 = 2;", "+1 ** 2;", "0 ?? 0 || 1;",
            "null?.f`x`;", "break;", "a: { break b; }", "return;", "try {} finally", "try {}; catch {}", "while 0 break;",
            "do ; while 0;", "if (1) let y;", "if (1) function* g() {}", "for ('' in {} ? 0 : 0; false;);",
            "(function ([...a, b]) {});", "([...a = []]) => {};", "this.#x;", "class A { f() { this.#x; } }",
            "class A { #x; f() { #x in #x in this; } }", "for ({x: {get y() {}}} of []);",
            "0o9n;", "0x0__0;", "'open", "`\\00`;", "/* open",
        ):
            with self.subTest(code=code):
                message = self.rejects(code, "case.mjs:1: SyntaxError: ") if code != "try {} finally" else \
                    self.rejects(code, "case.mjs:1: ")
                self.assertNotIn("Unsupported", message)
                if NODE:
                    self.assertIn("SyntaxError", self.execute(NODE, code, "--check", status=1).stderr)

    def test_repeated_function_declarations(self):
        code = "function f() { function g() {} function g() {} }"
        self.execute(BIN, code, "--check")
        if NODE:
            self.execute(NODE, code, "--check")
        self.check("function f() { function g() { return 1 } function g() { return 2 } return g() } show(f());",
                   ["number:2"])

    def test_parser_limits_do_not_claim_syntax_error(self):
        # This expression is valid JavaScript but exceeds the parser depth budget.
        code = "(" * 140 + "1" + ")" * 140
        self.assertNotIn("SyntaxError", self.rejects(code, "case.mjs:1: "))
        if NODE:
            self.execute(NODE, code, "--check")

    def test_loop_property_targets(self):
        self.check("""
            let o = {};
            for (o.x of [1]) show(o.x);
            for ([o.x] of [[2]]) show(o.x);
            for ([...o.x] of [[3, 4]]) show(o.x);
            function write() { for ([this.x] of [[5]]) show(this.x); }
            write.call(o);
        """, ["number:1", "number:2", "object:[3,4]", "number:5"])

    def test_bundles_preserve_the_new_syntax(self):
        # Both modules declare the same names, so the emitter has to rename.
        with TemporaryDirectory() as tmp:
            Path(tmp, "dep.js").write_text(r"""
                let a = 0, π = 1; const order = [];
                for ({\u0061, ...π} of [{a: 1, z: 2}]) order.push(a, π.z);
                for ([a, ...[π]] of [[3, 4]]) order.push(a, π);
                export {order}; export const read = () => [a, π];
            """, encoding="utf-8")
            Path(tmp, "main.js").write_text(r"""
                import {order, read} from "./dep.js";
                let a = 7, π = 8, k = {t\u0068row: 9};
                console.log(order.join(), read().join(), a, π, k.throw, +new Number(2));
            """, encoding="utf-8")
            run = lambda *args: subprocess.run(args, cwd=tmp, text=True, capture_output=True, timeout=20, check=True)
            run(ROOT / "bloodpack", "main.js", "-o", "out.mjs")
            for binary in (BIN, NODE) if NODE else (BIN,):
                for entry in ("out.mjs",) if binary == NODE else ("main.js", "out.mjs"):
                    self.assertEqual(run(binary, entry).stdout, "1,2,3,4 3,4 7 8 9 2\n")

    def test_in_operator_in_for_initializer(self):
        self.check("""
            for (var i = ("x" in {}) ? 5 : 0; i < 1; i++) show(i);
            for (let k = true ? "a" in {} : 0; k;); for (let o = {in: 1}.in; o; o = 0) show(o);
        """, ["number:0", "number:1"])

    def test_missing_names_report_reference_error(self):
        for code in ("missing;", "switch (0) { default: function* x() {} } x;"):
            stderr = self.execute(BIN, code, status=1).stderr
            self.assertRegex(stderr, r"^bloodjs: ReferenceError: line 1: Undefined name '")
        self.check('show(caught(() => { absent = 1; }), typeof absent);', ["string:ReferenceError string:undefined"])

    def test_sloppy_scripts_create_globals(self):
        self.check("""
            function f() { inner = 2; } f(); outer = inner + 1; outer += 1;
            [a, b] = [5, 6]; ({c, d: e} = {c: 7, d: 8});
            console.log(inner, outer, typeof inner, a, b, c, e);
            try { never += 1; } catch (error) { console.log(error.name, typeof never); }
        """, ["2 4 number 5 6 7 8", "ReferenceError undefined"], name="case.js")

    def test_strict_code_never_creates_globals(self):
        for code in (
            '"use strict"; try { x = 1; } catch (e) { console.log(e.name, typeof x); }',
            'function f() { "use strict"; x = 1; } try { f(); } catch (e) { console.log(e.name, typeof x); }',
            "class A { static f() { x = 1; } } try { A.f(); } catch (e) { console.log(e.name, typeof x); }",
        ):
            with self.subTest(code=code):
                self.check(code, ["ReferenceError undefined"], name="case.js")

    def test_uncalled_strict_function_and_late_string_keep_sloppy_script(self):
        self.check("""
            function f() { "use strict"; x = 1; }
            x = 2;
            console.log(x);
            try {
                function g() { "use strict"; y = 1; }
                g();
            } catch (e) {
                console.log(e.name, typeof y);
            }
        """, ["2", "ReferenceError undefined"], name="case.js")
        self.check('function f() {} "use strict"; x = 1; console.log(x);', ["1"], name="case.js")
        self.check('x = 1; function f() { "use strict"; x = 2; } f(); console.log(x);', ["2"], name="case.js")

    def test_boxed_json_stringify_replacer_array(self):
        self.check("""
            console.log(JSON.stringify({a: 1, 2: "two", true: 3}, [new String("a"), new Number(2), new Boolean(true)]));
        """, ['{"a":1,"2":"two"}'])

    def test_iterator_getter_on_plain_object(self):
        self.check("""
            const withGetter = {
                get label() { return "ok"; },
                [Symbol.iterator]() {
                    let i = 0;
                    return { next() { return i < 2 ? { value: ++i, done: false } : { value: undefined, done: true }; } };
                },
            };
            const defined = Object.defineProperty({}, Symbol.iterator, {
                get() {
                    let i = 2;
                    return () => ({ next() { return i < 4 ? { value: ++i, done: false } : { value: undefined, done: true }; } });
                },
            });
            const out = [];
            for (const v of withGetter) out.push(v);
            const [a, b] = defined;
            console.log(out.join(), [...withGetter].join(), [...defined].join(), a, b);
        """, ["1,2 1,2 3,4 3 4"])

    def test_sloppy_loop_assignments_create_globals(self):
        self.check("""
            for ([x] of [[1]]) {}
            for ({a: y} of [{a: 2}]) {}
            for (k in {z: 3}) {}
            console.log(x, y, k);
        """, ["1 2 z"], name="case.js")

    def test_array_slice_uses_species_through_nested_proxy(self):
        self.check("""
            const array = [1, 2];
            const proxy = new Proxy(new Proxy(array, {}), {});
            const Ctor = function() {};
            array.constructor = function() {};
            array.constructor[Symbol.species] = Ctor;
            const out = Array.prototype.slice.call(proxy, 1);
            show(Object.getPrototypeOf(out) === Ctor.prototype, out[0], out.length);
        """, ["boolean:true number:2 number:1"])

    def test_contextual_identifiers_in_sloppy_and_nested_functions(self):
        self.check("""
            var args;
            var f = function (x = args = arguments) { let arguments; };
            f(undefined, 10);
            var obj = { *g() { (function yield() {}); } };
            var r = obj.g().next();
            class C { static { (() => { function await() { return 7; } })(); } }
            if (false) let
            x = 1;
            console.log(typeof args, args.length, r.done, x);
        """, ["object 2 true 1"], name="case.js")
        self.rejects('"use strict"; let arguments;', "SyntaxError", name="case.js")


if __name__ == "__main__":
    unittest.main()
