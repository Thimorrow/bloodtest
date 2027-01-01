"""node:vm in pure BloodJS: contexts, scripts, limits and parity with Node.

Each context has intrinsics of its own, so an array or error made in a context
fails an outer instanceof check.
"""

import json
import unittest

if __package__:
    from . import test_bloodjs_commonjs as cjs
else:
    import test_bloodjs_commonjs as cjs

SHOW = """
    const show = value => {
        if (typeof value === "function") return "function " + value.name;
        if (typeof value === "object" && value !== null) return JSON.stringify(value);
        return typeof value + " " + String(value);
    };
    const attempt = run => {
        try { return show(run()); }
        catch (error) {
            if (typeof error !== "object") return "threw " + show(error);
            // Engines word their own syntax errors differently.
            return ["threw", error.name, error.code, error.name === "SyntaxError" ? "" : error.message].join(" ");
        }
    };
"""

# Every script runs in a fresh context. The completion value is compared.
SCRIPTS = r"""
1; var x = 2
1; var x = 2; var x = 3
1; if (false) {}
1; if (true) { var y = 5 }
1; {}
2; for (;;) { break }
do { 2; break } while (0)
try { 1 } finally { 2 }
1; try { 2; throw 3 } catch (e) { 4 }
1; try { throw 3 } catch (e) {}
switch (3) { case 1: 1; default: 8; case 9: 10 }
a: { 5; break a }
1; function f() {}
1; let z = 3
class A {}
1;;
"use strict"
for (var i = 0; i < 3; i++) { i }
1; while (false);
5; a: for (;;) { 6; break a }
if (1) { let a = 1; a + 1 } else { 3 }
let n = 0; n++
{ let q = 1; { let q = 2; q } }
for (const k in {a: 1, b: 2}) k
var {a: b} = {a: 4}; b
for (k of [1, 2]) { k * 2 }
a: for (var i = 0; i < 3; i++) { for (;;) { continue a } }
void 0
null
(() => {}).name
(function () {}).name
var f = function () {}; f.name
g = () => {}; g.name
x = 5; delete x; typeof x
x = 1; x += 2; x++; x
x += 1
missing
typeof missing
"use strict"; x = 1
var u; u
x; var x = 1
fact(4); function fact(n) { return n ? n * fact(n - 1) : 1 }
later; let later = 1
throw 5
this === globalThis
(function () { return this })() === globalThis
(function () { "use strict"; return this })()
Object.prototype.toString.call(this)
typeof hasOwnProperty
var a = 1; "a" in globalThis
x = 1; Object.keys(globalThis).join()
globalThis.x = 4; x
this.x = 4; x
globalThis.Array === Array && "Array" in globalThis
({}) instanceof Object && [] instanceof Array && new Error("x") instanceof Error
typeof process + typeof require + typeof setTimeout + typeof Buffer + typeof URL + typeof test
typeof console
[...function* () { yield 1; yield 2 }()].join()
var list = []; for (let i of [1, 2]) list.push(() => i); list[0]()
class B { static s = 3; #p = 4; get p() { return this.#p } } B.s + new B().p
var = 1
let = ;
return 1
await 1
import x from "y"
export default 1
import.meta
let a; let a
""".strip().split("\n")


class NodeVM(unittest.TestCase):
    setUp = cjs.CommonJS.setUp
    write = cjs.CommonJS.write
    cli = cjs.CommonJS.cli
    check = cjs.CommonJS.check
    compare = cjs.CommonJS.compare

    def parity(self, source):
        """Both engines must print the same, and must print something."""
        path = self.write("probe.mjs", 'import vm from "node:vm";' + SHOW + source)
        actual = self.cli(cjs.ROOT / "bloodjs", path).stdout
        self.assertTrue(actual.strip())
        if cjs.NODE:
            self.assertEqual(actual.splitlines(), self.cli(cjs.NODE, path).stdout.splitlines())

    # Modules

    def test_every_import_form_is_one_module(self):
        self.write("dep.cjs", """
            const vm = require("node:vm");
            const {Script} = require("vm");
            module.exports = {vm, same: vm === require("vm") && Script === vm.Script};
        """)
        self.compare("""
            import vm, {createContext, runInContext, runInNewContext, runInThisContext, Script, isContext,
                compileFunction, constants} from "node:vm";
            import bare from "vm";
            import * as space from "node:vm";
            import dep from "./dep.cjs";
            console.log(vm === bare, space.default === vm, dep.vm === vm, dep.same);
            console.log(space.Script === Script, vm.runInContext === runInContext, vm.constants === constants);
            console.log(isContext(createContext({})), runInNewContext("1 + 1"), runInThisContext("2 + 2"));
            console.log(typeof Script, typeof compileFunction, Object.isFrozen(constants));
            console.log(Object.keys(vm).join());
        """, "true true true true\ntrue true true\ntrue 2 4\nfunction function true\n"
             "Script,createContext,createScript,runInContext,runInNewContext,runInThisContext,"
             "isContext,compileFunction,measureMemory,constants\n")

    def test_vitest_and_node_test_files(self):
        self.check("""
            import vm from "node:vm";
            test("vm", () => {
                expect(vm.runInNewContext("({a: [1, n]})", {n: 2})).toEqual({a: [1, 2]});
                expect(() => vm.runInNewContext("throw new RangeError('no')")).toThrow("no");
                expect(() => vm.runInNewContext("throw new RangeError('no')")).not.toThrow(RangeError);
                expect(() => new vm.Script("var = 1")).toThrow(SyntaxError);
            });
        """)

    # Parity

    def test_contexts_have_their_own_intrinsics(self):
        self.parity("""
            const box = vm.createContext({host: [1]});
            const run = code => vm.runInContext(code, box);
            console.log(run("Array") === Array, run("Array") === run("Array"), run("[]") instanceof Array, run("[]") instanceof run("Array"));
            console.log(run("host instanceof Array"), run("new TypeError('x')") instanceof Error, Array.isArray(run("[]")));
            run("Array.prototype.extra = 1");
            console.log([].extra, run("[].extra"), run("(function (x) { return x instanceof Array })")([]));
            (async () => {
                const Foreign = vm.runInNewContext("Promise");
                const promise = Foreign.resolve(1);
                console.log(promise instanceof Promise, promise instanceof Foreign, promise.then(x => x) instanceof Foreign, await promise);
                console.log(await new Foreign(resolve => resolve(2)), Object.getPrototypeOf(promise) === Foreign.prototype);
            })();
        """)

    def test_completion_values_and_scoping_match_node(self):
        self.parity("for (const code of " + json.dumps(SCRIPTS) +
                    ") console.log(code, '=>', attempt(() => vm.runInNewContext(code)));")

    def test_scripts_share_one_context(self):
        self.parity("""
            const context = vm.createContext({});
            for (const code of [
                "let a = 1; const b = 2; function read() { return later }", "a += 1; a + b",
                "let a = 5", "var a = 5", "function a() {}", "a",
                "let later = 9; read()", "later = 10; read()", "typeof later",
                "class K {}; typeof K", "K.name", "'use strict'; function strict() { return this }", "strict()",
                "function sloppy() { return this === globalThis }", "sloppy()",
                "var v = 1", "var v; v", "'use strict'; undeclared = 3", "typeof undeclared",
            ]) console.log(code, "=>", attempt(() => vm.runInContext(code, context)));
            console.log(Object.keys(context).join(), "a" in context, "later" in context);
            console.log(attempt(() => vm.runInContext("typeof a", vm.createContext({}))));
        """)

    def test_context_object_is_live_in_both_directions(self):
        self.parity("""
            const box = {n: 1, list: [1]};
            console.log(vm.createContext(box) === box, vm.createContext(box) === box, vm.isContext(box));
            vm.runInContext("n++; list.push(n); made = {n}; var d = n; function get() { return n } var empty", box);
            console.log(JSON.stringify(box), box.get(), Object.keys(box).join(), "empty" in box);
            box.n = 40;
            console.log(box.get(), vm.runInContext("n + 2", box));
            const read = vm.runInNewContext("bump = () => ++n; () => n", box);
            box.bump();
            console.log(read(), box.n);
            let got;
            vm.runInNewContext("s = 5", {set s(value) { got = value; }});
            console.log(got, vm.runInNewContext("g + g", {n: 0, get g() { return ++this.n; }}));
            console.log(vm.runInNewContext("inherited", Object.create({inherited: 7})));
            class Box { constructor() { this.own = 1; } method() { return this.own; } }
            console.log(vm.runInNewContext("own = 2; typeof method", new Box()));
            const log = [];
            vm.runInNewContext("z = 1; z", new Proxy({}, {
                get(t, k) { if (typeof k === "string") log.push("get " + k); return t[k]; },
                set(t, k, v) { log.push("set " + k); t[k] = v; return true; },
            }));
            console.log(log.includes("set z"), log.at(-1));
        """)

    def test_script_objects(self):
        self.parity("""
            const script = new vm.Script("n = n + 1");
            const a = vm.createContext({n: 1}), b = vm.createContext({n: 10});
            console.log(script.runInContext(a), script.runInContext(a), script.runInContext(b), a.n, b.n);
            console.log(script.runInNewContext({n: 5}), script instanceof vm.Script);
            globalThis.n = 20;
            console.log(script.runInThisContext(), n);
            console.log(attempt(() => script.runInContext({})));
            console.log(attempt(() => vm.Script("1")));
            let ran = false;
            console.log(attempt(() => new vm.Script("ran(); let = ;")), ran);
            console.log(vm.createScript("6 * 7").runInThisContext());
        """)

    def test_this_context_ignores_caller_locals(self):
        self.parity("""
            const local = 1;
            console.log(vm.runInThisContext("typeof local"), vm.runInThisContext("this === globalThis"));
            vm.runInThisContext("var declared = 1; implicit = 2; let lexical = 3; function fn() { return lexical }");
            console.log(globalThis.declared, globalThis.implicit, typeof globalThis.lexical, fn());
            console.log(vm.runInThisContext("lexical += 1; fn()"), vm.runInThisContext("delete implicit; typeof implicit"));
            console.log(vm.runInThisContext("[]") instanceof Array, vm.runInThisContext("(function () { return this })()") === globalThis);
            console.log(attempt(() => vm.runInThisContext("let lexical = 5")));
        """)

    def test_argument_validation(self):
        self.parity("""
            const cases = {
                number: () => vm.isContext(5), missing: () => vm.isContext(), nothing: () => vm.isContext(null),
                array: () => vm.isContext([]), object: () => vm.isContext({}),
                create: () => vm.createContext(5), createNull: () => vm.createContext(null),
                plain: () => vm.runInContext("1", {}), absent: () => vm.runInContext("1"),
                zero: () => vm.runInNewContext("1", {}, {timeout: 0}),
                text: () => vm.runInNewContext("1", {}, {timeout: "1"}),
                fraction: () => vm.runInNewContext("1", {}, {timeout: 1.5}),
                filename: () => new vm.Script("1", {filename: 5}), options: () => new vm.Script("1", 5),
                line: () => new vm.Script("1", {lineOffset: "a"}),
                display: () => vm.runInNewContext("1", {}, {displayErrors: 1}),
                coerced: () => vm.runInNewContext({toString: () => "40 + 2"}), digits: () => vm.runInNewContext(12),
            };
            for (const name in cases) console.log(name, attempt(cases[name]));
        """)

    def test_uncontextified_global(self):
        self.parity("""
            const global = vm.createContext(vm.constants.DONT_CONTEXTIFY);
            console.log(vm.isContext(global), vm.runInContext("globalThis", global) === global);
            console.log(vm.runInContext("var v = 1; v", global), global.v, typeof global.Array);
            const box = vm.createContext({});
            console.log(vm.runInContext("globalThis", box) === box, vm.isContext(vm.runInContext("globalThis", box)));
        """)

    def test_compile_function(self):
        self.parity("""
            const parsingContext = vm.createContext({g: 1});
            console.log(vm.compileFunction("return a + b + typeof g", ["a", "b"], {parsingContext})(1, 2));
            const plain = vm.compileFunction("return arguments.length // comment", ["a", "b"]);
            console.log(plain(1, 2, 3), JSON.stringify(plain.name), plain.length);
            for (const code of ["});(function(){", "}, function () {", "}", "return ("])
                console.log(attempt(() => vm.compileFunction(code)));
            console.log(attempt(() => vm.compileFunction(5)), attempt(() => vm.compileFunction("1", [5])));
            console.log(attempt(() => vm.compileFunction("1", "a")));
            console.log(attempt(() => vm.compileFunction("1", [], {parsingContext: {}})));
        """)

    # Values crossing between programs

    def test_values_work_on_the_other_side(self):
        self.parity("""
            const run = vm.runInNewContext;
            console.log([3, 1, 2].sort(run("(a, b) => a - b")).join(), [1, 2].map(run("x => x * 2")).join());
            console.log([...run("(function* () { for (let i = 0; i < 3; i++) yield i })()")].join());
            const generator = run("(function* () { try { yield 1; yield 2 } finally { done() } })", {done() { console.log("closed"); }})();
            for (const value of generator) { console.log(value); break; }
            console.log(run("(function (a, b) { return this.x + a + b })").bind({x: 1}, 2)(3));
            const F = run("(function F(x) { this.x = x })");
            console.log(new F(4).x, new F(1) instanceof F, F.length, F.name);
            const K = run("(class K { a = 1; #p = 2; get p() { return this.#p } static s() { return 5 } })");
            class L extends K { b = 3; }
            const item = new L();
            console.log(item.a, item.b, item.p, L.s(), K.name);
            class Host { h = 6; }
            console.log(new (run("(class extends Host { v = this.h + 1 })", {Host}))().v);
            console.log(run("run('x + 1', {x: 1})", {run}), run("t`a${1}b`", {t: (s, v) => s.raw.join("|") + v}));
            console.log(run("f(() => g(2))", {f: call => call() + 1, g: x => x * 10}));
            const mine = {};
            try { run("throw mine", {mine}); } catch (error) { console.log(error === mine); }
            console.log(run("try { fail() } catch (e) { e.message }", {fail() { throw new Error("host"); }}));
        """)

    def test_promises_and_async_iteration(self):
        self.parity("""
            const run = vm.runInNewContext;
            console.log(await run("(async () => { await null; return v })()", {v: 8}));
            const box = vm.createContext({});
            await vm.runInContext("Promise.resolve().then(() => { later = 1 })", box);
            console.log(box.later);
            const seen = [];
            for await (const x of run("(async function* () { yield 1; await 0; yield 2 })()")) seen.push(x);
            console.log(seen.join());
            const source = run("({async *[Symbol.asyncIterator]() { yield 3; yield 4 }})");
            for await (const x of source) seen.push(x);
            console.log(seen.join());
            const failed = run("Promise.reject(new Error('foreign'))");
            console.log(await failed.catch(error => error.message));
            console.log((await Promise.all([run("Promise.resolve(1)"), run("2")])).join());
        """)

    def test_mapping_over_foreign_iterables(self):
        # The way promise helpers such as p-map exercise other realms.
        self.check("""
            import {runInNewContext} from "node:vm";
            async function pMap(items, mapper) {
                const out = [];
                for await (const item of items) out.push(await mapper(item));
                return out;
            }
            test("map", async () => {
                const items = runInNewContext("[1, Promise.resolve(2), 3]");
                expect(await pMap(items, async x => x * 2)).toEqual([2, 4, 6]);
                const error = runInNewContext('new Error("foreign")');
                await expect(pMap([1], () => { throw error; })).rejects.toBe(error);
                expect(Object.prototype.toString.call(error)).toBe("[object Error]");
                expect(await pMap([1, 2], runInNewContext("async x => x + 1"))).toEqual([2, 3]);
            });
        """)

    # Errors

    def test_file_names_and_line_offsets(self):
        self.parity(r"""
            const frames = run => {
                try { run(); return "no error"; }
                // BloodJS frames have no column.
                catch (error) { return error.stack.split("\n").filter(l => /^ +at .*(my\.js|<anonymous>):\d+:\d+\)?$/.test(l) && !l.includes("Object.<anonymous>"))
                    .map(l => l.trim().replace(/:\d+(\)?)$/, "$1")).join("; "); }
            };
            const code = "\n\nfunction foo() { throw new Error('bang') }\nfoo()";
            console.log(frames(() => vm.runInNewContext(code, {}, {filename: "my.js"})));
            console.log(frames(() => vm.runInNewContext(code, {}, {filename: "my.js", lineOffset: 10})));
            console.log(frames(() => vm.runInNewContext(code, {}, "my.js")));
            console.log(frames(() => vm.runInNewContext("null.x")));
            console.log(frames(() => new vm.Script(code, {filename: "my.js"}).runInThisContext()));
            try { new vm.Script("\nlet = ;", {filename: "bad.js", lineOffset: 3}); }
            catch (error) { console.log(error instanceof SyntaxError, error.stack.startsWith("bad.js:5\nlet = ;")); }
        """)

    def test_unsupported_features_fail_explicitly(self):
        path = self.write("gaps.mjs", """
            import vm from "node:vm";
            const code = run => { try { run(); return "no error"; } catch (error) { return error.code; } };
            console.log(code(() => vm.createContext({}, {microtaskMode: "afterEvaluate"})));
            console.log(code(() => vm.compileFunction("return x", [], {contextExtensions: [{x: 1}]})));
            console.log(code(() => new vm.Script("1").createCachedData()));
            console.log(code(() => vm.measureMemory()));
        """)
        self.assertEqual(self.cli(cjs.ROOT / "bloodjs", path).stdout, "ERR_NOT_IMPLEMENTED\n" * 4)

    def test_parser_gaps_are_not_syntax_errors(self):
        # Code the parser cannot read may be valid, so no catch may hide it.
        self.check("""
            import vm from "node:vm";
            test("deep", () => {
                try { vm.runInNewContext("(".repeat(400) + "1" + ")".repeat(400)); } catch {}
            });
        """, passed=0, error="limit reached")

    # Limits

    def test_timeout_reaches_the_caller_only(self):
        self.parity("""
            const run = (code, timeout) => attempt(() => vm.runInNewContext(code, {}, {timeout}));
            console.log(run("while (true) {}", 5));
            console.log(run("try { while (true) {} } catch (e) { 1 } finally { 2 }", 5));
            console.log(run("for (;;) { try { throw 1 } catch {} }", 5));
            console.log(run("let n = 0; for (let i = 0; i < 100; i++) n += i; n", 5000));
            console.log(attempt(() => new vm.Script("while (true) {}").runInThisContext({timeout: 5})));
        """)

    def test_timeout_ends_a_long_stringify(self):
        # The loop stops just before the limit, so that it passes in stringify.
        self.check("""
            import vm from "node:vm";
            test("stringify", () => {
                let g = 0;
                for (let i = 0; i < 8; i++) g = Array(4).fill(g);
                const code = "const start = Date.now(); while (Date.now() - start < 7) {} JSON.stringify(g).length";
                const run = timeout => vm.runInNewContext(code, {g, Date, JSON}, {timeout});
                expect(run(60000)).toBe(174761);
                let error;
                try { run(8); } catch (e) { error = e; }
                expect(error?.code).toBe("ERR_SCRIPT_EXECUTION_TIMEOUT");
            });
        """)

    def test_timeout_leaves_steps_for_the_caller(self):
        self.check("""
            import vm from "node:vm";
            test("starved", () => {
                // Far more work than the step budget allows within a minute.
                let error;
                try { vm.runInNewContext("while (true) {}", {}, {timeout: 60000}); } catch (e) { error = e; }
                expect(error.code).toBe("ERR_SCRIPT_EXECUTION_TIMEOUT");
                expect(error.cause).toBe("BloodJS execution limit exceeded");
                let n = 0;
                for (let i = 0; i < 10000; i++) n += i;
                expect(n).toBe(49995000);
            });
        """)

    def test_budgets_cannot_be_caught(self):
        limits = {
            "execution limit exceeded": "while (true) {}",
            "allocation limit exceeded": "const a = []; for (;;) a.push('x'.repeat(100000) + a.length)",
        }
        for limit, code in limits.items():
            with self.subTest(limit):
                self.check("""
                    import vm from "node:vm";
                    test("limit", () => {
                        try { vm.runInNewContext(`try { %s } catch {}`); } catch {}
                    });
                """ % code, passed=0, error=limit)
        self.check("""
            import vm from "node:vm";
            test("caught", () => {
                expect(vm.runInNewContext("try { (function f() { return f() })() } catch (e) { e instanceof RangeError }")).toBe(true);
            });
            test("uncaught", () => { vm.runInNewContext("(function f() { return f() })()"); });
        """, error="uncaught: line 1: BloodJS recursion limit exceeded")

    def test_nested_contexts_hit_the_recursion_limit(self):
        self.check("""
            import vm from "node:vm";
            test("nested", () => {
                const box = {go() { return vm.runInNewContext("go()", box); }};
                box.go();
            });
        """, passed=0, error="recursion limit exceeded")

    # Memory

    def test_contexts_survive_and_die_with_their_objects(self):
        self.check("""
            import vm from "node:vm";
            const early = vm.createContext({tag: "early"});
            vm.runInContext("let hidden = 'kept'", early);
            const churn = () => { let last; for (let i = 0; i < 60000; i++) last = {i, list: [i]}; return last.i; };
            test("live", () => {
                const reads = [];
                for (let i = 0; i < 40; i++) reads.push(vm.runInNewContext("let own = {i: value.i}; () => own.i", {value: {i}}));
                expect(churn()).toBe(59999);
                expect(reads.map(read => read())).toEqual(reads.map((_, i) => i));
                expect(vm.runInContext("tag + hidden", early)).toBe("earlykept");
            });
            test("next callback", () => {
                expect(vm.isContext(early)).toBe(true);
                expect(vm.runInContext("hidden = 'changed'; hidden", early)).toBe("changed");
            });
            test("reused slots are not contexts", () => {
                for (let i = 0; i < 6000; i++) vm.runInNewContext("made = [n]", {n: i});
                for (let i = 0; i < 3000; i++) if (vm.isContext({i})) throw new Error("stale context " + i);
                expect(vm.runInContext("hidden", early)).toBe("changed");
            });
        """, passed=3)

    def test_collection_inside_a_script(self):
        self.check("""
            import vm from "node:vm";
            test("script loop", () => {
                const box = {};
                vm.runInNewContext(`
                    let keep = {n: 1};
                    let last;
                    for (let i = 0; i < 60000; i++) last = {i, list: [i]};
                    result = [keep.n, last.i];
                `, box);
                expect(box.result).toEqual([1, 59999]);
            });
        """)

    def test_eval_global_lexicals_and_declaration_targets(self):
        self.parity(r"""
            const log = [];
            for (const local of [false, true]) {
                const context = local ? vm.createContext({}) : null;
                function run(source) {
                    try {
                        return local ? vm.runInContext(source, context) : vm.runInThisContext(source);
                    } catch (e) { return e.name; }
                }
                log.push(run('let occupied = 9; eval("var occupied;");'));
                log.push(run('eval("function occupied(){}");'));
                log.push(run('(0, eval)("var occupied;")'));
                log.push(run('eval("var vmAdded = 7;"); this.vmAdded'));
                log.push(run('vmAdded + (0,eval)("occupied")'));
                log.push(run('function f(){ eval("var occupied=2"); return occupied; } f()'));
                log.push(run('function g(){ let x=2; eval("var x;"); } g()'));
                log.push(run('"use strict"; eval("var vmHidden=3"); typeof vmHidden'));
                log.push(run('eval("let occupied=0;"); occupied'));
            }
            console.log(JSON.stringify(log));
        """)

    def test_direct_eval_retains_context_name_resolution(self):
        self.parity("""
            const a = vm.runInNewContext('eval("x")', {x: 42});
            const box = {x: 10};
            const b = vm.runInNewContext('const local = 5; eval("local + x")', box);
            const c = vm.runInNewContext('eval("x = 99"); x', box);
            const fn = vm.runInNewContext('eval("() => x + 1")', box);
            const d = vm.runInNewContext('Function("return x")()', {x: 7});
            const e = vm.runInNewContext('(() => { const inner = 1; return [Function("return x")(), Function("return typeof inner")(), Function("return this === globalThis")()]; })()', {x: 8});
            const fbox = {x: 11};
            const f = vm.runInNewContext('[(0, eval)("x"), (0, eval)("this === globalThis"), ((0, eval)("var y = 12"), y)]', fbox);
            const g = vm.runInNewContext('(0, eval)("var Array"); [typeof Array, (0, eval)("var z"), "z" in this, delete z]');
            console.log(JSON.stringify([a, b, c, box.x, fn(), d, e, f, fbox.y, g]));
        """)

    def test_finally_completion_and_deleted_globals_match_node(self):
        self.parity("""
            const f1 = vm.runInNewContext("try { 39 } finally { 42 }");
            const f2 = vm.runInNewContext("do { try { 39 } finally { 42; break; } } while (false)");
            const f3 = vm.runInNewContext("do { try { 39 } finally { break; } } while (false)");
            const f4 = vm.runInNewContext("let i = 0; while (i++ < 1) { try { 39 } finally { 42; continue; } }");
            const d1 = vm.runInNewContext('[delete Array, typeof Array, "Array" in globalThis]');
            const d2 = vm.runInNewContext('[delete globalThis.Map, typeof Map, "Map" in globalThis]');
            const d3 = vm.runInNewContext('[delete undefined, delete NaN, delete Infinity]');
            const d4 = vm.runInNewContext('[delete x, typeof x, "x" in this]', {x: 1});
            const d5 = vm.runInNewContext('var v = 1; [delete v, v]', {});
            console.log(JSON.stringify([f1, f2, f3 === undefined, f4, d1, d2, d3, d4, d5]));
        """)

    def test_prior_global_declarations_conflict_with_lexical_bindings(self):
        self.parity("""
            const check = (fn) => { try { return ["ok", fn()]; } catch (e) { return [e.name]; } };
            const c1 = vm.createContext({});
            vm.runInContext("var x = 1", c1);
            const r1 = check(() => vm.runInContext("ran = 1; let x = 2; x", c1));
            const c2 = vm.createContext({});
            vm.runInContext("function f() { return 1; }", c2);
            const r2 = check(() => vm.runInContext("let f = 2; f", c2));
            const c3 = vm.createContext({x: 1});
            const r3 = check(() => vm.runInContext("let x = 2; x", c3));
            const c4 = vm.createContext({x: 1});
            vm.runInContext("var x = 1", c4);
            const r4 = check(() => vm.runInContext("let x = 2; x", c4));
            const c5 = vm.createContext({});
            vm.runInContext("var x = 1", c5);
            const r5 = check(() => vm.runInContext("var x = 2; x", c5));
            vm.runInThisContext("var __vm_prior_global_decl = 1");
            const r6 = check(() => vm.runInThisContext("let __vm_prior_global_decl = 2"));
            console.log(JSON.stringify([r1, c1.ran === undefined, r2, r3, r4, r5, r6]));
        """)


if __name__ == "__main__":
    unittest.main()
