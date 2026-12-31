"""eval() and the Function constructors run in BloodJS with Node's semantics.

Each parity check is a separate process in both engines, since a BloodJS
capability or resource limit ends the whole script and cannot be caught.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
BLOODJS = ROOT / "bloodjs"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")

SHOW = """
const show = v => typeof v === "function" ? `fn ${v.name}/${v.length}`
    : Array.isArray(v) ? `[${v.map(show).join(",")}]`
    : typeof v === "string" ? JSON.stringify(v) : Object.is(v, -0) ? "-0" : String(v);
const check = f => { let r; try { r = show(f()); } catch (e) { r = "throws " + e.name; } console.log(r); };
"""


def run_script(binary, source, name="case.js", timeout=60):
    with tempfile.TemporaryDirectory(prefix="bloodjs-eval-") as root:
        path = Path(root) / name
        path.write_text(source, encoding="utf-8")
        return subprocess.run([str(binary), name], cwd=root, env={"PATH": "", "HOME": root}, text=True,
                              encoding="utf-8", capture_output=True, timeout=timeout, check=False)


def each(work, items):
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        return list(pool.map(work, items))


class DynamicCode(unittest.TestCase):
    maxDiff = None

    def compare(self, checks, prelude="", name="case.js", script=False):
        """Checks map an expression or function body to its expected output."""
        def one(item):
            body, expected = item
            source = prelude + SHOW + (body if script else f"check(() => {{ {body} }});")
            results = [run_script(BLOODJS, source, name)]
            if NODE:
                results.append(run_script(NODE, source, name))
            return body, expected, results
        for body, expected, results in each(one, checks.items()):
            for engine, result in zip(("bloodjs", "node"), results):
                with self.subTest(engine=engine, code=body):
                    self.assertEqual((result.returncode, result.stdout.strip()), (0, expected), result.stderr[-600:])

    def test_callable_source(self):
        checks = {
            'function /* λ */ f ( x ) { /* body */ } return f.toString()':
                'function /* λ */ f ( x ) { /* body */ }',
            'const f = ( /* outside */ async /* a */ x => (x + 1) /* outside */ ); return String(f)':
                'async /* a */ x => (x + 1)',
            'return (function f() {\r\n  // comment\r\n  return 3;\r\n}).toString()':
                'function f() {\r\n  // comment\r\n  return 3;\r\n}',
            'return (x => `v=${x}`).toString()': 'x => `v=${x}`',
            'return (async function /* a */ * g () { yield 1 }).toString()':
                'async function /* a */ * g () { yield 1 }',
            'return ({ * ["g"] () { yield 3 } }).g.toString()': '* ["g"] () { yield 3 }',
            'return Object.getOwnPropertyDescriptor({get /* a */ x (){}}, "x").get.toString()':
                'get /* a */ x (){}',
            'class C { static /* a */ async m () {} } return C.m.toString()': 'async m () {}',
            'class C { #m /* x */ () {} get() { return this.#m } } return new C().get().toString()':
                '#m /* x */ () {}',
            'class C extends (class {}) { constructor () { super() } } return C.toString()':
                'class C extends (class {}) { constructor () { super() } }',
            'const f = () => 1; return Function("f", "return f.toString()")(f)': '() => 1',
            'return eval("(class /* a */ C { })").toString()': 'class /* a */ C { }',
            'return Function("x = () => 1", "return x")().toString()': '() => 1',
            'return Function("return function /* b */ () {}")().toString()': 'function /* b */ () {}',
            'const f = () => 1; Object.defineProperty(f, "name", {get(){throw 1}}); return f.toString()':
                '() => 1',
            'return (() => 1).bind(null).toString()': 'function () { [native code] }',
            'return Function.prototype.toString.call(new Proxy(() => 1, {}))': 'function () { [native code] }',
        }
        self.compare({body: json.dumps(text, ensure_ascii=False) for body, text in checks.items()})
        self.compare({'return Function.prototype.toString.call({})': 'throws TypeError'})

    def test_imported_callable_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "static.mjs").write_text("export default function /* static */ f () {}", encoding="utf-8")
            (root / "lazy.mjs").write_text("export const g = x /* lazy */ => x;", encoding="utf-8")
            (root / "case.mjs").write_text("""
                import f from "./static.mjs";
                const name = "./lazy.mjs";
                const { g } = await import(name);
                console.log(f.toString(), g.toString());
            """, encoding="utf-8")
            for binary in [BLOODJS] + ([NODE] if NODE else []):
                result = subprocess.run([binary, "case.mjs"], cwd=tmp, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "function /* static */ f () {} x /* lazy */ => x\n")

    def rejects(self, checks):
        """A resource or capability limit must pass through every catch."""
        def one(item):
            body, message = item
            source = f"try {{ {body} }} catch (e) {{ console.log('caught'); }} finally {{ console.log('finally'); }}"
            return body, message, run_script(BLOODJS, source)
        for body, message, result in each(one, checks.items()):
            with self.subTest(body):
                self.assertEqual((result.returncode, result.stdout), (1, ""), result.stderr[-600:])
                self.assertIn(message, result.stderr)

    def run_tests(self, source, *flags, count=1, name="case.test.mjs"):
        with tempfile.TemporaryDirectory(prefix="bloodjs-eval-") as root:
            (Path(root) / name).write_text(source, encoding="utf-8")
            result = subprocess.run([str(BLOODJS), "--test", "--json", *flags, name], cwd=root,
                                    env={"PATH": "", "HOME": root}, text=True, capture_output=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, (result.stdout[-600:], result.stderr[-600:]))
        report = json.loads(result.stdout)
        self.assertEqual((report["passed"], report["failed"]), (count, 0), report["errors"][:3])

    def test_html_comments_are_script_trivia(self):
        cases = [
            ("--> not code\r\nconsole.log(1)", "1"),
            ("/* prefix */ --> ignored\nconsole.log(2)", "2"),
            ("'use strict'; <!-- ignored\u2028console.log(3)", "3"),
            ("let n=4; /*\n*/ --> ignored\u2029console.log(n)", "4"),
            ("let n=2;console.log(n-->0,n)", "true 1"),
            ("console.log('<!--', /-->/.test('-->'))", "<!-- true"),
            (r"console.log(eval('--> ignored\n5'), Function('<!-- skip\nreturn 6')())", "5 6"),
        ]
        for engine in filter(None, (BLOODJS, NODE)):
            for source, expected in cases:
                with self.subTest(engine=engine, source=source):
                    result = run_script(engine, source)
                    self.assertEqual((result.returncode, result.stdout.strip()), (0, expected), result.stderr)
            for name, source in [
                ("case.js", "let x=2; /**/ --> ignored\nconsole.log(x)"),
                ("case.mjs", "<!-- ignored\nconsole.log(1)"),
                ("case.mjs", "export {};\n --> ignored\nconsole.log(1)"),
            ]:
                with self.subTest(engine=engine, source=source):
                    result = run_script(engine, source, name)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    message = ">" if name == "case.js" else "HTML comments"
                    self.assertIn("SyntaxError" if engine == NODE else message, result.stderr)

    # Completion values

    def test_arguments_and_completion_values(self):
        self.compare({
            'return eval("1 + 2")': "3",
            'return eval("let x = 2; x * 3")': "6",
            'return eval("if (true) { 42 }")': "42",
            'return eval("")': "undefined",
            "return eval()": "undefined",
            "const o = {}; return eval(o) === o": "true",
            'return typeof eval(new String("1 + 1"))': '"object"',
            'return eval(...["1 + 1", "ignored"])': "2",
            'return eval("1; if (false) { 2 }")': "undefined",
            'return eval("1; { }")': "1",
            'return eval("1; var q = 5; function f() {} class A {} let z = 1;")': "1",
            'return eval("var n = 5; n++")': "5",
            'return eval("for (var i = 0; i < 3; i++) i * 2")': "4",
            'return eval("9; for (var i = 0; i < 3; i++) {}")': "undefined",
            'return eval("var n = 0; while (n < 3) { n++; \'v\' + n }")': '"v3"',
            'return eval("2; do { 3; break; } while (false)")': "3",
            'return eval("2; do { 3; if (true) { break; } } while (false)")': "undefined",
            'return eval("5; outer: do { for (var b of [0]) { 6; continue outer; } } while (false)")': "6",
            'return eval("2; for (var b in { x: 0 }) { 3; }")': "3",
            'return eval("switch (2) { case 1: 1; case 2: 2; case 3: 3; break; default: 4 }")': "3",
            'return eval("8; switch (2) { case 1: 1 }")': "undefined",
            'return eval("a: { 1; break a; 2 }")': "1",
            'return eval("try { 1 } finally { 2 }")': "1",
            'return eval("try { 1; throw 0 } catch (e) { }")': "undefined",
            'return eval("try { 1; throw 5 } catch (e) { e + 1 }")': "6",
            'return eval("do { 2; try { 39 } finally { 42; break; } } while (false)")': "42",
            'return eval("do { 2; try { 39 } finally { break; } } while (false)")': "undefined",
            'return eval("try { try { 1 } finally { 2 } } finally { try { 3 } finally { 4 } }")': "1",
            'return eval("\\"use strict\\"; var a = 1;")': '"use strict"',
            'return [eval("(function () {})"), eval("(function abc(a, b) {})"), eval("x => x"), eval("(class {})").name]':
                '[fn /0,fn abc/2,fn /1,""]',
        })

    # Scope

    def test_direct_eval_reads_and_writes_the_calling_scope(self):
        self.compare({
            'const a = 4; return eval("a + 1")': "5",
            'let a = 4; eval("a = 9"); return a': "9",
            'const a = 4; eval("a = 9")': "throws TypeError",
            'let z = 1; const f = eval("() => z"); z = 5; return f()': "5",
            'const f = eval("let c = 0; (() => ++c)"); f(); return f()': "2",
            'let k = 3; return eval("let j = 4; eval(\'k * j\')")': "12",
            'return (function () { return (() => eval("arguments[1]"))() })(1, 20)': "20",
            'return ({ v: 3, f() { return eval("this.v") } }).f()': "3",
            'function F() { this.ok = eval("new.target") === F } return new F().ok': "true",
            'class A { m() { return 5 } } class B extends A { m() { return eval("super.m()") + 1 } } return new B().m()': "6",
            'class A { constructor(x) { this.x = x } } class B extends A { constructor() { eval("super(8)") } } return new B().x': "8",
            'class A { #p = 6; m() { eval("this.#p = 7"); return eval("this.#p") } } return new A().m()': "7",
            'return ((a, b = eval("a + 1")) => b)(4)': "5",
        })

    def test_sloppy_declarations_reach_the_enclosing_function(self):
        self.compare({
            'eval("var added = 11"); return added': "11",
            '{ let q = 1; { eval("var added = 12") } } return added': "12",
            'eval("function g(a) { return a * 2 }"); return g(4)': "8",
            'eval("let a = 1; const b = 2; class C {}"); return typeof a + typeof b + typeof C': '"undefinedundefinedundefined"',
            'return (function (a) { eval("var a"); const kept = a; eval("var a = 2"); return [kept, a] })(1)': "[1,2]",
            'return (function (a, b = 2) { eval("var c = a + b"); return c })(4)': "6",
            'eval("eval(\'var deep = 5\')"); return deep': "5",
            'let c = 1; eval("var c = 2")': "throws SyntaxError",
            '{ let c = 1; { eval("var c = 2") } }': "throws SyntaxError",
            'let c = 1; eval("let c = 2"); return c': "1",
            'try { throw 1 } catch (e) { eval("var e = 2"); var kept = e } return [kept, e]': "[2,undefined]",
            'try { throw 1 } catch (e) { let c; eval("var c = 2") }': "throws SyntaxError",
            'eval("implicit = 21"); return [implicit, globalThis.implicit]': "[21,21]",
        })

    def test_eval_in_parameter_initializers(self):
        self.compare({
            'function f(a = eval("var a")) {} return f()': "throws SyntaxError",
            'function f(arguments, b = eval("var arguments")) {} return f(1)': "throws SyntaxError",
            'function f(a = eval("var arguments"), arguments) {} return f()': "throws SyntaxError",
            'const f = (a = eval("function x() {}"), {x} = {}) => a; return f()': "throws SyntaxError",
            'let ran = false; function f(a = eval("ran = true; var b"), b) {} '
            'try { f() } catch (e) { return [e.name, ran] }': '["SyntaxError",false]',
            'function f(a = eval("var x = 1; x")) { let x = 2; return [a,x] } return f()': "[1,2]",
            'function f(a = eval("var x = 1"), b = eval("var x; x")) { return b } return f()': "1",
            'function f(a = eval(\'"use strict"; var a = 3; a\')) { return a } return f()': "3",
            'function f(a = 1) { eval("var a = 2"); return a } return f()': "2",
        })

    def test_global_eval_function_descriptors(self):
        self.compare({
            '(0, eval)("function NaN() {}")': "throws TypeError",
            'Object.defineProperty(globalThis, "fixed", {value: 2}); '
            '(0, eval)("function fixed() {}")': "throws TypeError",
            'Object.defineProperty(globalThis, "replaceMe", {value: 2, configurable: true}); '
            '(0, eval)("function replaceMe() { return 4 }"); '
            'return [replaceMe(), Object.getOwnPropertyDescriptor(globalThis, "replaceMe").writable]': "[4,true]",
        })

    def test_eval_declaration_instantiation(self):
        # Node 24 diverges from Test262 on implicit arguments and on partial
        # global installation. Check those expectations independently.
        result = run_script(BLOODJS, """
            function f(p = eval("var arguments")) {}
            try { f() } catch (e) { console.log(e.name) }
            const arrow = (p = eval("var arguments = 5")) => arguments;
            console.log(arrow());
            try { eval("var first; function second() {} function Infinity() {}") }
            catch (e) { console.log(e.name, "first" in globalThis, "second" in globalThis) }
        """)
        self.assertEqual((result.returncode, result.stdout.strip()),
                         (0, "SyntaxError\n5\nTypeError false false"), result.stderr[-600:])

    def test_eval_in_classic_script(self):
        # Node's file loader wraps CommonJS in a function. Use Script semantics
        # for the reference so top-level lexical declarations are global.
        source = """
        let outer = 7;
        function readOuter() { return outer }
        function probe() {
            let outer = 8, hidden = 1;
            console.log(eval("outer"), (0, eval)("outer"), (0, eval)("readOuter()"),
                        (0, eval)("typeof hidden"));
        }
        probe();
        globalThis.ran = false;
        try { (0, eval)("ran = true; var outer") } catch (e) { console.log(e.name, ran) }
        console.log((0, eval)("let outer = 6; { function outer() {} } outer"));
        console.log(outer, (0, eval)("'use strict'; var outer = 9; outer"));
        eval("var added = 3");
        (0, eval)("var added; { function copied() { return added } }");
        console.log(globalThis.added, globalThis.copied());
        """
        results = [run_script(BLOODJS, source)]
        if NODE:
            results.append(subprocess.run([NODE, "-e", source], capture_output=True, text=True, timeout=60))
        for result in results:
            with self.subTest(engine=result.args[0]):
                self.assertEqual((result.returncode, result.stdout.strip()),
                                 (0, "8 7 7 undefined\nSyntaxError false\n6\n7 9\n3 3"), result.stderr[-600:])

    def test_a_new_variable_shadows_one_that_was_read_before(self):
        # The same syntax tree sees a different binding on every call.
        self.compare({
            """const name = "outer";
            function rec(n) { if (n) eval("var name = 'r' + n"); const inner = n ? rec(n - 1) : ""; return name + "," + inner }
            return rec(3)""": '"r3,r2,r1,outer,"',
            """const name = "outer"; function f(add) { const first = name; if (add) eval("var name = 'x'"); return [first, name] }
            return [f(false), f(true), f(false)]""": '[["outer","outer"],["outer","x"],["outer","outer"]]',
        })

    def test_strict_eval_keeps_its_declarations(self):
        self.compare({
            '"use strict"; eval("var a = 1; function b() {}"); return typeof a + typeof b': '"undefinedundefined"',
            'eval("\'use strict\'; var a = 1"); return typeof a': '"undefined"',
            '"use strict"; return eval("eval(\'var a = 5\'); typeof a")': '"undefined"',
            '"use strict"; return eval("undeclared = 1")': "throws ReferenceError",
            '"use strict"; return eval("(function () { return this })()")': "undefined",
            'class S { m() { eval("var a = 1"); return typeof a } } return new S().m()': '"undefined"',
        })
        # Module code is strict without any directive.
        self.compare({'eval("var a = 1"); return typeof a': '"undefined"'}, name="case.mjs")
        self.compare({'eval("var a = 1"); return typeof a': '"undefined"'}, 'import "node:path";', name="case.mjs")

    def test_indirect_eval_is_global_and_sloppy(self):
        self.compare({
            'globalThis.v = "global"; const v = "local"; return [(0, eval)("v"), globalThis.eval("v"), eval?.("v"), eval("v")]':
                '["global","global","global","local"]',
            'const e = eval, hidden = 1; return e("typeof hidden")': '"undefined"',
            '(0, eval)("var a = 31; function f() { return a + 1 }"); return [a, f(), globalThis.a]': "[31,32,31]",
            '(0, eval)("let a = 1; const b = 2"); return typeof a + typeof b': '"undefinedundefined"',
            '(0, eval)("\'use strict\'; var a = 1"); return typeof a': '"undefined"',
            '"use strict"; (0, eval)("var a = 2"); return a': "2",
            '(0, eval)("eval(\'var a = 3\')"); return globalThis.a': "3",
            'return (0, eval)("this") === globalThis': "true",
            'return ["1", "2 + 3", 4].map(eval)': "[1,5,4]",
        })

    # Errors

    def test_malformed_source_throws_a_catchable_syntax_error(self):
        sources = ["1 +", "let let = 1", "}", "{", "return 1", "break", "continue", "'abc", "/(/", "a b", "if (",
                   "function (", "x = = 1", "import 'x'", "export {}", "import.meta", "let a; let a", "let a; var a",
                   "new.target +", "super.x", "super()", "this.#x", "`${", "/* x", "for (;;", "({a:1", "[1,", "1 = 2",
                   "++1", "class A { constructor() {} constructor() {} }"]
        self.compare({f"eval({json.dumps(source)})": "throws SyntaxError" for source in sources})
        self.compare({
            'try { eval("(") } catch (e) { return [e instanceof SyntaxError, e.constructor === SyntaxError, e.name] }':
                '[true,true,"SyntaxError"]',
            'class A { #p = 1; m() { return eval("this.#q") } } new A().m()': "throws SyntaxError",
            'x: do { eval("break x") } while (false)': "throws SyntaxError",
            'try { eval("throw new TypeError(\'boom\')") } catch (e) { return e.message }': '"boom"',
        })

    def test_function_sources_cannot_break_out(self):
        cases = [["a){", "}"], ["/*", "*/){"], ["", "}, function(){"], ["a a", ""], ["...a, b", ""], ["a", "let a"],
                 ["a = 1", "'use strict'"], ["", "/* x"], ["", "await 1"]]
        self.compare({f"new Function(...{json.dumps(args)})": "throws SyntaxError" for args in cases})
        self.compare({
            'return new Function("a // note", "return a // note")(3)': "3",
            'return new Function("yield", "return yield")(4)': "4",
        })

    def test_limits_cannot_be_caught(self):
        self.rejects({
            'eval("for (;;);")': "execution limit exceeded",
            'for (;;) eval("1")': "execution limit exceeded",
            'new Function("for (;;);")()': "execution limit exceeded",
            'eval("const a = []; for (;;) a.push(\'x\'.repeat(10000))")': "allocation limit exceeded",
            'const keep = []; for (;;) keep.push(new Function("a", "return a + 1"))': "allocation limit exceeded",
            'const keep = []; for (;;) keep.push(eval("() => 1"))': "allocation limit exceeded",
            'eval("x;".repeat(9000000))': "allocation limit exceeded",
            'eval("(".repeat(500) + "1" + ")".repeat(500))': "nesting limit reached",
            'eval("1+".repeat(200000) + "1")': "Program too complex",
            """require("node:vm").runInThisContext(`new Function("return import('./x.js')")`)()""": "Unsupported import() in dynamic code",
        })
        # Recursion is the one limit a script may catch, as in Node.
        for body in ('function f() { return eval("f()") } f()', 'const f = new Function("g", "return g(g)"); f(f)',
                     'const f = new Function("g", "return g()"); const g = () => f(g); g()',
                     'function f() { eval("{".repeat(90) + "f()" + "}".repeat(90)) } f()'):
            with self.subTest(body):
                result = run_script(BLOODJS, f"try {{ {body} }} catch (e) {{ console.log(e instanceof RangeError, e.message); }}")
                self.assertEqual((result.returncode, result.stdout), (0, "true Maximum call stack size exceeded\n"), result.stderr[-600:])
        # Deep syntax and deep calls share one native stack.
        for flags in ([], ["--large"]):
            with self.subTest(flags=flags), tempfile.TemporaryDirectory(prefix="bloodjs-eval-") as root:
                names = []
                for i, run in enumerate(["eval(source)", "new Function('nest', source)(nest)"]):
                    for j, start in enumerate(["if (1) {", "for (const a of [1]) {"]):
                        names.append(f"case{i}{j}.test.mjs")
                        (Path(root) / names[-1]).write_text(f"""import {{ test }} from "vitest";
const source = "{start}".repeat(45) + "nest()" + "}}".repeat(45);
function nest() {{ {run}; }}
test("nested", () => {{ nest(); }});
""", encoding="utf-8")
                result = subprocess.run([str(BLOODJS), "--test", "--json", *flags, *names], cwd=root,
                                        env={"PATH": "", "HOME": root}, text=True, capture_output=True, timeout=60, check=False)
                self.assertEqual(result.returncode, 1, result.stderr[-600:])
                report = json.loads(result.stdout)
                self.assertEqual((report["passed"], report["failed"]), (0, 4))
                self.assertRegex(report["errors"][0], "limit|Maximum call stack size exceeded")

    # Function constructors

    def test_import_resolves_against_the_file_that_created_the_code(self):
        files = {
            "main.mjs": """
                import load, { literal, nested, late } from "./deep/load.cjs";
                const show = async work => { try { console.log((await work()).default); } catch (e) { console.log(e.name, e.code); } };
                await show(() => load("./value.mjs"));
                await show(() => load("node:path").then(m => ({ default: m.basename("a/b") })));
                await show(() => load("pack"));
                await show(() => load("./missing.mjs"));
                await show(literal);
                await show(nested);
                await show(() => late());
                await show(() => eval("import('./value.mjs')"));
                await show(() => (0, eval)("import('./value.mjs')"));
                await show(async () => await new Function("a", "return (async () => ({ default: (await import(a)).default + '!' }))()")("./value.mjs"));
                const twice = new Function("return import('./value.mjs')");
                console.log(await twice() === await import("./value.mjs"));
            """,
            "value.mjs": "export default 'top';",
            "deep/value.mjs": "export default 'deep';",
            "deep/node_modules/pack/package.json": '{ "exports": { "import": "./esm.mjs", "require": "./cjs.cjs" } }',
            "deep/node_modules/pack/esm.mjs": "export default 'pack for import';",
            "deep/node_modules/pack/cjs.cjs": "module.exports = 'pack for require';",
            "deep/load.cjs": """
                module.exports = new Function("path", "return import(path)");
                module.exports.literal = () => eval("import('./value.mjs')");
                module.exports.nested = () => new Function("return new Function('return import(\\"./value.mjs\\")')()")();
                module.exports.late = async () => { await null; return eval("(async () => await import('./value.mjs'))()"); };
            """,
        }
        with tempfile.TemporaryDirectory(prefix="bloodjs-eval-") as root:
            for name, text in files.items():
                path = Path(root) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            results = [subprocess.run([str(binary), "main.mjs"], cwd=root, env={"PATH": "", "HOME": root}, text=True,
                                      capture_output=True, timeout=60, check=False) for binary in (BLOODJS, NODE)]
        for result in results:
            self.assertEqual((result.returncode, result.stdout), (0, "\n".join([
                "deep", "b", "pack for import", "Error ERR_MODULE_NOT_FOUND", "deep", "deep", "deep", "top", "top", "top!", "true", ""])),
                result.stderr[-600:])

    def test_interop_probes_of_built_in_modules(self):
        source = """
            for (const name of ["path", "fs", "fs/promises", "os", "util", "events", "crypto", "child_process", "http", "zlib"]) {
                const m = require(name);
                Promise.resolve(m).then(v => console.log(name, v === m, [m.then, m.__esModule, m.toJSON, m.$$typeof, m.nodeType].join()));
            }
        """
        results = [run_script(binary, source) for binary in filter(None, (BLOODJS, NODE))]
        for result in results:
            self.assertEqual((result.returncode, result.stdout.count(" true ,,,,\n")), (0, 10), result.stderr[-600:])

    def test_output_before_an_uncaught_error_stays(self):
        for binary in filter(None, (BLOODJS, NODE)):
            for body in ("undefined();", "setTimeout(() => { throw new Error('late'); });", "Promise.reject(new Error('lost'));"):
                with self.subTest(binary=binary, body=body):
                    result = run_script(binary, "console.log('first'); " + body)
                    self.assertEqual((result.returncode, result.stdout), (1, "first\n"), result.stderr[-600:])

    def test_computed_import_of_built_in_modules(self):
        # Some names that Node exports for each module.
        names = {"path": ["join", "sep"], "node:fs": ["readFileSync", "promises"], "fs/promises": ["readFile", "mkdir"], "os": ["tmpdir", "EOL"],
                 "util": ["inspect", "promisify"], "events": ["EventEmitter", "once"], "stream": ["Readable", "pipeline"],
                 "url": ["URL", "fileURLToPath"], "assert": ["equal", "deepStrictEqual"], "child_process": ["spawn", "execFileSync"], "module": ["createRequire"],
                 "timers/promises": ["setTimeout", "setImmediate"], "worker_threads": ["Worker", "isMainThread"],
                 "zlib": ["gzipSync", "constants"], "http": ["createServer", "request"], "buffer": ["Buffer", "Blob"],
                 "process": ["cwd", "env"], "vm": ["Script", "runInContext"], "async_hooks": ["AsyncLocalStorage"]}
        source = f"""
            import {{ createRequire }} from "node:module";
            const require = createRequire(import.meta.url);
            for (const [name, exports] of Object.entries({json.dumps(names)})) {{
                const m = await import(name), other = await import(name.startsWith("node:") ? name.slice(5) : "node:" + name);
                console.log(name, m[Symbol.toStringTag], m === other, m.default === require(name),
                    Object.keys(m).every(k => k === "module.exports" || k === "default" || m[k] === m.default[k]),
                    exports.filter(k => !Object.keys(m).includes(k) || m[k] === undefined).join() || "complete");
            }}
            const {{ basename }} = await import(names());
            console.log(basename("a/b"));
            function names() {{ return "node:path"; }}
        """
        for binary in filter(None, (BLOODJS, NODE)):
            result = run_script(binary, source, "case.mjs")
            self.assertEqual((result.returncode, result.stdout), (0, "".join(f"{n} Module true true true complete\n" for n in names) + "b\n"), result.stderr[-600:])

    def test_function_constructor(self):
        self.compare({
            "return new Function()()": "undefined",
            'return new Function("return 42")()': "42",
            'return Function("a", "return a * 2")(4)': "8",
            'return new Function("a, b", "c", "return a + b + c")(1, 2, 3)': "6",
            'return new Function("a = 2", "{ b, c = 3 }", "...rest", "return a + b + c + rest.length")(undefined, { b: 1 }, 1, 2)': "8",
            'return new Function("[a, b]", "return a - b")([5, 3])': "2",
            """const f = new Function("a", "b = 1", "c", "return a");
            return [f.name, f.length, f.prototype.constructor === f, f instanceof Function, f.constructor === Function]""":
                '["anonymous",1,true,true,true]',
            'return new Function("a", "b", "return a").toString()': json.dumps("function anonymous(a,b\n) {\nreturn a\n}"),
            "return String(new Function())": json.dumps("function anonymous(\n) {\n\n}"),
            'const local = 1; return new Function("return typeof local")()': '"undefined"',
            'return new Function("return this")() === globalThis': "true",
            """return new Function("'use strict'; return this")()""": "undefined",
            'const F = new Function("n", "this.n = n"); const o = new F("z"); return [o.n, o instanceof F, "1" instanceof F]':
                '["z",true,false]',
            'return new Function("return arguments.length")(1, 2)': "2",
            'const f = new Function("a", "b", "return this.k + a + b").bind({ k: 1 }, 2); return [f(3), f.name, f.length]':
                '[6,"bound anonymous",1]',
        })

    def test_depd_wrapper(self):
        self.compare({"""
            const log = [], original = function (a, b) { return this.k + a + b };
            const wrapped = new Function("fn", "log", "deprecate", "message", "site",
                '"use strict"\\n' + "return function (" + ["arg0", "arg1"].join(",") + ") {" +
                "log.call(deprecate, message, site)\\n" + "return fn.apply(this, arguments)\\n" + "}")(
                original, function (m, s) { log.push(this.name + m + s) }, { name: "D" }, "M", "S");
            return [wrapped.call({ k: 1 }, 2, 3), wrapped.length, log.join()];
        """: '[6,2,"DMS"]'})

    def test_async_and_generator_constructors(self):
        prelude = """
const AsyncFunction = (async function () {}).constructor;
const GeneratorFunction = Object.getPrototypeOf(function* () {}).constructor;
const AsyncGeneratorFunction = (async function* () {}).constructor;
"""
        self.compare({
            """return [AsyncFunction, GeneratorFunction, AsyncGeneratorFunction, AsyncFunction === Function,
                Object.getPrototypeOf(async () => 1).constructor === AsyncFunction,
                Object.getPrototypeOf(AsyncFunction.prototype) === Function.prototype]""":
                "[fn AsyncFunction/1,fn GeneratorFunction/1,fn AsyncGeneratorFunction/1,false,true,true]",
            'const f = AsyncFunction(""); return [f instanceof AsyncFunction, f instanceof Function, (() => 1) instanceof AsyncFunction]':
                "[true,true,false]",
            'return [...new GeneratorFunction("n", "for (let i = 0; i < n; i++) yield i * i")(4)]': "[0,1,4,9]",
            'return AsyncGeneratorFunction("a", "yield a").toString()':
                json.dumps("async function* anonymous(a\n) {\nyield a\n}"),
        }, prelude)
        self.compare({prelude + """(async () => {
    const log = [await new AsyncFunction("a", "const b = await a; return b + 1")(Promise.resolve(4))];
    for await (const v of new AsyncGeneratorFunction("yield 1; yield await Promise.resolve(2)")()) log.push(v);
    async function late() { await null; eval("var kept = 5"); await null; return kept; }
    async function source(p) { return eval(await p); }
    log.push(await late(), await source(Promise.resolve("typeof p")));
    log.push(await Promise.resolve(2).then(new Function("x", "return x * 5")));
    log.push(await new Promise(done => setTimeout(new Function("done", "done('timer')"), 1, done)));
    try { await new AsyncFunction("await null; throw new RangeError()")(); } catch (e) { log.push(e.name); }
    try { await (async () => eval("await 1"))(); } catch (e) { log.push(e.name); }
    console.log(log.join());
})();""": "5,1,2,5,object,10,timer,RangeError,SyntaxError"}, script=True)

    # Values crossing between programs

    def test_functions_cross_between_programs(self):
        self.compare({
            """return [3, 1, 2].sort(new Function("a", "b", "return a - b")).map(new Function("x", "return x + 1"))""": "[2,3,4]",
            'return new Function("cb", "return [1, 2, 3].map(cb).filter(x => x > 2)")(x => x * 2)': "[4,6]",
            """const f = new Function("g", "n", "return n ? g(n - 1) + 1 : 0"); const g = n => f(g, n); return f(g, 9)""": "9",
            """const A = new Function("return class A { x = 1; #y = 2; static z = 3; get y() { return this.#y } }")();
            class B extends A { v = 5 } const b = new B(); return [b.x, b.y, A.z, b.v, b instanceof A]""": "[1,2,3,5,true]",
            """class R { r = 1; m() { return this.r } } const C = new Function("R", "return class extends R { c = 2 }")(R);
            const c = new C(); return [c.r, c.c, c.m()]""": "[1,2,1]",
            """const A = new Function("this.v = 1"); A.prototype.m = new Function("return this.v");
            class B extends A { m() { return super.m() + 1 } } return new B().m()""": "2",
            """return Array.prototype.sort.call([3, 1, 2], new Function("a", "b", "return b - a"))""": "[3,2,1]",
            """const g = eval("(function* () { const x = yield 1; yield x + 1 })")();
            return [g.next().value, g.next(4).value, g.next().done]""": "[1,5,true]",
            """const o = eval("({ get v() { return 5 }, set v(x) { this.q = x } })"); o.v = 3; return [o.v, o.q]""": "[5,3]",
            """return eval("(t => t`a${1}b`)")((s, v) => s.raw.join("|") + v)""": '"a|b1"',
            """const f = new Function("return 1"); f.x = 2; return [f.x, Object.keys(f).join(), f.hasOwnProperty("name")]""": '[2,"x",true]',
        })

    def test_repeated_calls_do_not_copy_the_root_program(self):
        # A copy per call would exceed the step budget many times over.
        filler = "".join(f"function unused{i}(a, b) {{ return [a + {i}, b * {i}, {{ a, b }}]; }}\n" for i in range(3000))
        result = run_script(BLOODJS, filler + """
const call = new Function("f", "x", "return f(x)");
let sum = 0;
for (let i = 0; i < 5000; i++) sum += call(x => x + 1, i);
console.log(sum);
""", timeout=20)
        self.assertEqual((result.returncode, result.stdout), (0, "12502500\n"), result.stderr[-600:])

    # Collection

    def test_discarded_programs_are_reclaimed(self):
        self.run_tests("""
import { test, expect } from "vitest";
test("eval", () => { let n = 0; for (let i = 0; i < 20000; i++) n += eval("1 + 0*" + i); expect(n).toBe(20000); });
test("functions", () => { let n = 0; for (let i = 0; i < 20000; i++) n = new Function("a", "return a + 1")(n); expect(n).toBe(20000); });
test("closures", () => { let f; for (let i = 0; i < 20000; i++) f = eval("() => i"); expect(f()).toBe(19999); });
""", count=3)

    def test_live_programs_survive_collection(self):
        self.run_tests("""
import { test, expect, vi } from "vitest";
const churn = () => { for (let i = 0; i < 6000; i++) { [i, { i }, "y".repeat(400)]; if (i % 60 === 0) eval("({ a: [i] })"); } };
const add = new Function("a", "b", "return a + b");
const make = eval("k => { const own = { k }; return class { x = own.k; get() { return own.k + this.x } } }");
const kept = [];
for (let t = 0; t < 8; t++) test("round " + t, () => {
    const gen = new (function* () {}).constructor("n", "for (let i = 0; ; i++) yield { i, n }")(t);
    kept.push({ t, f: new Function("n", "return () => n * 2")(t), C: make(t) });
    for (let i = 0; i < 40; i++) { const { value } = gen.next(); if (value.i !== i || value.n !== t) throw new Error("generator"); }
    churn();
    for (const row of kept) { expect(row.f()).toBe(row.t * 2); expect(new row.C().get()).toBe(row.t * 2); }
    expect(add(t, 1)).toBe(t + 1);
    expect(gen.next().value.i).toBe(40);
});
""", count=8)

    # Tests

    def test_dynamic_callbacks_in_every_runner(self):
        self.run_tests("""
import { test, expect, describe, beforeEach, vi } from "vitest";
let hooks = 0;
beforeEach(new Function("bump", "return () => { bump(); }")(() => { hooks++; }));
test("plain", new Function("expect", "return () => expect(1).toBe(1)")(expect));
test("mock", () => {
    const f = vi.fn(new Function("a", "return a + 1")); expect(f(1)).toBe(2); expect(f).toHaveBeenCalledWith(1);
    const g = eval("vi.fn(x => x * 3)"); expect(g(2)).toBe(6);
});
test("throws", () => { expect(() => eval("(")).toThrow(SyntaxError); expect(new Function("throw new Error('x')")).toThrow("x"); });
test.each([[1, 2]])("table %i", new Function("expect", "return (a, b) => { expect(a + 1).toBe(b); }")(expect));
test("hooks", () => { expect(hooks).toBe(5); });
""", count=5)

    def test_hybrid_preflight_keeps_function_on_bloodjs(self):
        if not BLOODTEST.exists():
            self.skipTest("bloodtest binary not built")
        with tempfile.TemporaryDirectory(prefix="bloodjs-eval-") as root:
            path = Path(root) / "function.test.ts"
            path.write_text("""
test("constructors", () => {
    expect(new Function("a", "return a + 1")(1)).toBe(2);
    expect(Function("return 3")()).toBe(3);
});
""", encoding="utf-8")
            result = subprocess.run([str(BLOODTEST), "--json", path.name], cwd=root, env={"PATH": "", "HOME": root},
                                    text=True, capture_output=True, timeout=60, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads(result.stdout)
        self.assertEqual((report["passed"], report["compiled"]), (1, 0), report)
        self.assertNotIn("jsc_files", report)


if __name__ == "__main__":
    unittest.main()
