"""Early errors must precede evaluation, including in uncalled functions."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class EarlyParity(unittest.TestCase):
    def compare(self, source, valid=False, name="case.mjs", output=""):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text('console.log("entered");\n' + source, encoding="utf-8")
            # Force V8 to parse nested functions, including escaped identifiers.
            for binary, flags in ((NODE, ["--no-lazy", "--check"]), (BLOODJS, ["--check"]),
                                  (BLOODJS, []), (NODE, ["--no-lazy"])):
                with self.subTest(source=source, binary=binary, flags=flags):
                    run = subprocess.run([binary, *flags, name], cwd=tmp, text=True, capture_output=True,
                                         env={"PATH": "", "HOME": tmp}, timeout=15)
                    self.assertEqual(run.returncode, 0 if valid else 1, run)
                    self.assertEqual(run.stdout, "entered\n" + output if valid and "--check" not in flags else "", run)
                    if not valid:
                        self.assertIn("SyntaxError:", run.stderr, run)

    def test_duplicate_lexical_bindings(self):
        for clause in ("function f() {}", "function* f() {}", "async function f() {}",
                       "async function* f() {}", "var f;"):
            self.compare("{ function f() {} " + clause + " }")
            self.compare("switch (1) { case 0: function f() {} default: " + clause + " }")
        for source in ("function f([x, x]) {}", "({m({x, y: x}) {}});", "let [x, ...x] = [];",
                       "for (const [x, x] of []) {}", "try {} catch ({x, a: [x]}) {}"):
            self.compare(source)
        self.compare("{ function f() {} } { async function f() {} }", True)

    def test_explicit_strict_directive(self):
        for head in (
            "function f(P) B", "(function(P) B)", "async function f(P) B",
            "(async function(P) B)", "function* f(P) B", "(function*(P) B)",
            "async function* f(P) B", "(async function*(P) B)", "(P) => B", "async (P) => B",
            "({ m(P) B })", "({ *m(P) B })", "({ async [0](P) B })", "({ async *m(P) B })",
            "class C { constructor(P) B }", "class C { static m(P) B }",
            "class C { #m(P) B }", "class C { async #m(P) B }", "class C { *#m(P) B }",
            "class C { static async *[0](P) B }", "export default function(P) B",
            "export default function*(P) B", "export default async function f(P) B",
            "export default async function*(P) B",
        ):
            for params in ("a = 1", "...a", "{a}", "[a]"):
                self.compare(head.replace("P", params).replace("B", """{ "other"
                    'use strict' }"""))
        self.compare("({ set x({a}) { 'use strict'; } })")
        self.compare("class C { set x(a = 0) { 'use strict'; } }")

    def test_default_function_declarations(self):
        self.compare("console.log(f().next().value); export default function* f(x = 8) { yield x; }",
                     True, output="8\n")
        self.compare("console.log(typeof f); export default async function f({x}) {}",
                     True, output="function\n")

    def test_directive_boundaries(self):
        self.compare(r"""
            function f(a = 0) { 'use\x20strict'; }
            function g(...a) { ('use strict'); }
            function h({a}) { 0; 'use strict'; }
            function i([a]) { "use strict"
                + "continued"; }
            function j(x = 0) { "use strict"
                in {}; }
            class C { m(x = 0) {} }
            const arrow = (x = 0) => 'use strict';
            function simple(a, b,) { 'use strict'; }
            console.log(arrow());
        """, True, output="use strict\n")

    def test_contains_arguments(self):
        for expression in ("arguments", "arguments[0]", "() => arguments", "async () => arguments",
                           "(x = arguments) => x", "(() => { return () => arguments; })",
                           "({arguments})", "({[arguments]: 1})", "class { [arguments]() {} }",
                           r"argu\u006dents"):
            for member in ("x = E;", "static #x = E;", "static { void (E); }"):
                self.compare("function f() { class C { " + member.replace("E", expression) + " } }")

    def test_arguments_scope_and_property_names(self):
        self.compare("""
            function f() {
                class C {
                    [arguments[0]] = 3;
                    x = function () { return () => arguments[0]; };
                    y = { arguments: 1, m() { return arguments[0]; } };
                    z = this.y.arguments;
                    static { function g(a = arguments.length) { return a; } }
                    static h = () => eval("2");
                }
                const c = new C();
                console.log(c.k, c.x(4)(), c.y.m(5), c.z);
            }
            f("k");
        """, True, output="3 4 5 1\n")

    def test_formal_parameter_contexts(self):
        for source in (
            "async function f(a = await 1) {}", "async function f(await) {}",
            "async function* f([a = yield 1]) {}", "function* f({[yield 1]: x}) {}",
            "function* f() { yield => 1; }", "function* f(yield) {}", "async (x = await 1) => 0", "async await => 0",
            "({ async f(x = await 1) {} })", "({ *f(x = yield 1) {} })",
            "class C { async *m(a = await 1) {} }", "class C { *#m(a = yield 1) {} }",
            "async function f() { (x = await 1) => x; }", "function* f() { (x = yield 1) => x; }",
            "function f(arguments) { 'use strict'; }", "function f(eval) { 'use strict'; }",
            "function f(yield) { 'use strict'; }", "(function* yield() {})",
            "async function f({await}) {}", "function* f({yield}) {}",
            "function f(...x,) {}", "function f(...x = []) {}",
        ):
            self.compare(source, name="case.js")
        self.compare("""
            async function f(x = async () => await 1) {}
            function* g(x = function* () { yield 1; }) {}
            function* outer() { function inner(yield) { return yield; } }
            async function outer2() { function inner(await) { return await; } }
        """, True, name="case.js")

    def test_class_and_keyword_errors(self):
        for source in (
            "class C { #x; m() { delete this.#x; } }",
            "class C { #x; m(o) { delete (o?.#x); } }",
            "class C { static { await; } }", "class C { x = yield; }",
            "class C { static { return; } }", "class C { constructor() { super(); } }",
            "class C { static { super(); } }", "class C { x = super(); }",
            "class C { m() { function f(x = super.x) {} } }",
            "class C { #x; m() { super.#x; } }", "class C { static prototype; }",
            "class C { constructor() {} constructor() {} }", "function f() { super.x; }",
            "({ m() { super(); } })", "function f() { delete x; }",
            "function f(await) {}", "function f() { yield; }", "async function f() { await; }",
            "function* f() { yield* ; }", "function f() { for await (x of []) {} }",
            "class C { static { for await (x of []) {} } }",
        ):
            self.compare(source)

    def test_dynamic_initializer_context(self):
        self.compare("""
            class C {
                static { try { eval("arguments"); } catch (e) { console.log(e.name); } }
                x = () => eval("arguments");
                y = function () { return eval("arguments[0]"); };
                z = new.target;
                static target = () => new.target;
                m(x = new.target) { return x; }
            }
            const c = new C();
            try { c.x(); } catch (e) { console.log(e.name); }
            console.log(c.y(7), c.z, C.target(), c.m());
            console.log(eval("(function () { return new.target; })()"));
        """, True, output="SyntaxError\nSyntaxError\n7 undefined undefined undefined\nundefined\n")

    def test_dynamic_function_directives(self):
        self.compare(r"""
            try { Function("...xs", "'use strict'"); } catch (e) { console.log(e.name); }
            console.log(Function("x = 3", "'use\\x20strict'; return x")());
            console.log(Function("x = 4", "('use strict'); return x")());
        """, True, output="SyntaxError\n3\n4\n")

    def test_legal_super_and_private_references(self):
        self.compare("""
            class Base { m() { return 7; } }
            class C extends Base {
                #x = { y: 1 };
                constructor() { (() => super())(); }
                m(fn = () => super.m()) { delete this.#x.y; return fn(); }
            }
            const obj = {
                m() { return () => super.value; },
                [1]() { return super.f(); },
                __proto__: { get value() { return this.x; }, f() { return this.x + 1; } },
                x: 8
            };
            const read = obj.m();
            console.log(new C().m(), read(), obj[1]());
            Object.setPrototypeOf(obj, { value: 10 });
            console.log(read());
        """, True, output="7 8 9\n10\n")

    def test_script_goal_is_distinct_from_module_loading(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "case.js")
            for source in ("export {};", "export default 1;", "import.meta;", "import './absent.js';",
                           "throw new Error('must not run');", "const f = () => 1;"):
                with self.subTest(source=source):
                    path.write_text(source, encoding="utf-8")
                    actual = subprocess.run([BLOODJS, "--check-script", path],
                                            capture_output=True, text=True, timeout=10)
                    reference = subprocess.run([NODE, "--input-type=commonjs", "--check"],
                                               input=source, capture_output=True, text=True, timeout=10)
                    self.assertEqual(actual.returncode, reference.returncode, actual)
                    self.assertEqual(actual.stdout, "")
                    if source.startswith(("import", "export")):
                        self.assertEqual(actual.returncode, 1)
                        self.assertIn("SyntaxError:", actual.stderr)
                        self.assertNotIn("cannot resolve", actual.stderr)
                    else:
                        self.assertEqual(actual.returncode, 0)
            path.write_text("export default import.meta;", encoding="utf-8")
            self.assertEqual(subprocess.run([BLOODJS, "--check", path], timeout=10).returncode, 0)

    def test_script_import_call_grammar(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.js"
            for source, code in (("import('unresolved')", 0), ("import(name,)", 0),
                                 ("import()", 1), ("import(...xs)", 1), ("new import('x')", 1),
                                 ("import('x', {}, '')", 1), ("import('x')++", 1),
                                 ("import('x') = y", 1)):
                with self.subTest(source=source):
                    path.write_text(source)
                    for args in ([BLOODJS, "--check-script", path],
                                 [NODE, "--input-type=commonjs", "--check"]):
                        result = subprocess.run(args, input=source, capture_output=True,
                                                text=True, timeout=10)
                        self.assertEqual(result.returncode, code, result)
                        self.assertEqual(result.stdout, "")
                        if code:
                            self.assertIn("SyntaxError", result.stderr)

    def test_object_property_grammar(self):
        for prop in ("x = 1", "0", "'s'", "[x]", "async\nm() {}", "async function m() {}",
                     r"\u0061sync *m() {}", r"g\u0065t x() {}", r"\u0073et x(v) {}",
                     "async async", "*foo", "*[x]", "get [x]", "#x", "async #m() {}",
                     "*#m() {}", "get #m() {}", "set #m(v) {}"):
            self.compare("({" + prop + "});")
        self.compare(r"""
            let x, async = 2;
            ({x = 1} = {});
            const obj = {x, async, \u0067et() {}, set() {}, async *m() {},
                         get 3n() { return 3; }, async 4n() {}, [x]: 5};
            console.log(obj.x, obj.async, obj[3], typeof obj[4], obj[1]);
        """, True, output="1 2 3 function 5\n")

    def test_required_blocks_and_bindings(self):
        for source in ("try", "try (e) {} catch {}", "try {} catch () {}", "try {} catch ('e') {}",
                       "try {} catch (e, f) {}", "try {} catch (e) ;", "try {} finally (e) {}",
                       "try {} catch ({x}) { if (false) { var x; } }",
                       "var x += 1;", "var x in y;", "var x++;", "var --x;", "var x && y;",
                       "for (; {x++;}; ) {}", "for (x in {y;}) {}",
                       "() => {} = 1;", "async () => {} = 1;", "function () {}", "function* () {}",
                       "class {}", "arguments = 1;", "eval++;", "f()`` = 1;", "(obj.f()`a${x}`) = 1;"):
            self.compare(source)
        self.compare("""
            var x = 1, y
            ++x;
            try { throw {x}; } catch ({x}) { function f() { var x; } console.log(x); }
            try {} catch {} finally {}
            const f = () => x = 3;
            console.log(f(), typeof (function* () {}), typeof (class {}));
        """, True, output="2\n3 function function\n")

    def test_statement_context_early_errors(self):
        for head in ("if (true)", "if (false) ; else", "while (false)", "for (;;)",
                     "for (var key in {})", "for (var key of [])", "label:"):
            for fn in ("async function f() {}", "async function* f() {}"):
                self.compare(f"{head} {fn}")
        for script in (
            "try {} catch (e) { let e; }",
            "try {} catch (e) { function e() {} }",
            "try {} catch ({x}) { const x = 1; }",
            "var async; for (async of []) {}",
            "let\nlet;",
            "async function f(){let\nawait 0;}",
            "function* f(){let\nyield 0;}",
        ):
            self.compare(script, name="case.js")
        self.compare("""
            let
            n = 1;
            if (n) { async function f() {} }
            for (const async of [2]) { n += async; }
            try { throw 4; } catch (x) { var x; { let x = 5; n += x; } }
            console.log(n);
        """, True, name="case.js", output="8\n")

if __name__ == "__main__":
    unittest.main()
