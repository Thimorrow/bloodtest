"""Small functions run from a plan. Every script repeats its calls so that the
plan is in use, then meets something the plan has to hand back."""

from pathlib import Path
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
SETUP = """
    const out = [];
    const show = f => { try { return "" + f(); } catch (e) { return e.name; } };
    const many = (f, ...args) => { let last; for (let i = 0; i < 20; i++) last = show(() => f(...args)); return last; };
"""


class LeafCalls(unittest.TestCase):
    def compare(self, source, expected):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "case.js"
            file.write_text(SETUP + source + "\nconsole.log(out.map(v => `${v}`).join('\\n'));")
            for binary in ("node", BLOODJS):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, file], cwd=root, capture_output=True, text=True, timeout=20)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout.splitlines(), expected)

    def test_variables(self):
        self.compare("""
            function early() { const a = b; const b = 1; return a; }
            function fixed(x) { const c = x; if (x > 5) c = 2; return c; }
            function redeclared(x) { var x; return x; }
            function shadow(x) { var x = x === 1 ? 7 : x; return x; }
            function nested(x) { let y = 1; return x === y ? (y = 5) : y; }
            function order(a) { let b = a; return [b, b = 9, b].length === 3 && b === 9; }
            function operands(a) { return a < (a = 10); }
            function postfix(n) { let k = n; k++; return k === n + 1 ? k++ : k; }
            function missing(a, b) { return b === undefined ? a : b; }
            function hidden(undefined) { return undefined; }
            function loop(n) { let i = 0; while (i < n) i++; return i; }
            function each(n) { var i; for (i = 0; i < n; i++) { if (i === 3) return "three"; } return i; }
            out.push(many(early), many(fixed, 1), show(() => fixed(9)), many(redeclared, 3), many(shadow, 1), shadow(4),
                many(nested, 1), nested(2), many(order, 1), many(operands, 1), many(postfix, 1), many(missing, 1), missing(1, null),
                many(hidden, 4), many(loop, 3), loop(5000), many(each, 2), each(8), many((a, a2) => a === a2, NaN, NaN));
        """, ["ReferenceError", "1", "TypeError",
              "3", "7", "4", "5", "1", "true", "true", "2", "1", "null", "4", "3", "5000", "2", "three", "false"])

    def test_effects_happen_once(self):
        self.compare("""
            let reads = 0, calls = 0;
            const box = { get plain() { return this.inner; }, inner: 4, get counted() { reads++; return reads; } };
            const read = (o, k) => o[k];
            const outer = (o, flag) => flag ? o.counted : o.plain;
            const effect = () => { calls++; return calls; };
            const first = o => o.plain === 4 && effect();
            const deep = (o, n) => n === 0 ? first(o) : deep(o, n - 1);
            for (let i = 0; i < 10; i++) { outer(box, false); read(box, "plain"); }
            for (let i = 0; i < 10; i++) outer(box, true);
            for (let i = 0; i < 10; i++) read(box, "counted");
            for (let i = 0; i < 10; i++) deep(box, 3);
            out.push(reads, calls);
            const thrown = o => o.a.b;
            for (let i = 0; i < 10; i++) thrown({ a: { b: 1 } });
            out.push(show(() => thrown({})), show(() => thrown({ a: { b: 2 } })));
            const inner = v => v.x.y, middle = v => inner(v) === 1, top = v => middle(v);
            for (let i = 0; i < 10; i++) top({ x: { y: 1 } });
            out.push(show(() => top({})), top({ x: { y: 1 } }), top({ x: { get y() { calls++; return 1; } } }), calls);
        """, ["20", "10", "TypeError", "2",
              "TypeError", "true", "true", "11"])

    def test_receivers(self):
        self.compare("""
            function sloppy() { return this; }
            function strict() { "use strict"; return this; }
            function kind() { return typeof this; }
            const o = { sloppy, strict, kind, arrow: () => typeof this, get self() { return this; } };
            Object.defineProperty(Number.prototype, "me", { get() { return typeof this; }, configurable: true });
            const me = v => v.me;
            class K { #p = 1; has(v) { return v === this; } get v() { return this.w; } w = 3; }
            class L extends K { has(v) { return super.has(v); } }
            const k = new K, l = new L;
            const count = function () { return arguments.length; };
            const target = function () { return new.target === undefined; };
            for (let i = 0; i < 5; i++) { sloppy(); strict(); o.sloppy(); kind.call(1); }
            out.push(sloppy() === globalThis, strict() === undefined, o.sloppy() === o, o.strict() === o, kind.call(1),
                strict.call(5), o.arrow(), o.self === o, many(me, 1), many(v => k.has(v), k), many(v => l.has(v), l),
                many(v => v.v, l), many(count, 1, 2, 3), many(target), new target() instanceof target);
        """, ["true", "true", "true", "true", "object", "5", "object", "true", "object", "true", "true", "3", "3", "true", "true"])

    def test_properties(self):
        self.compare("""
            const read = o => o.p, keyed = (o, k) => o[k], has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
            const base = { p: 1 }, child = Object.create(base), bare = Object.create(null), s = Symbol("s");
            base[s] = "sym";
            out.push(many(read, child), many(keyed, child, s), many(read, bare), many(read, {}));
            child.p = 2; out.push(read(child)); delete child.p; out.push(read(child));
            base.p = 3; out.push(read(child));
            Object.setPrototypeOf(child, { p: 4 }); out.push(read(child), keyed(child, s));
            Object.defineProperty(base, "p", { get() { return "got"; }, configurable: true }); out.push(read(base), read(base));
            Object.prototype.p = "polluted"; out.push(read({}), read(bare), read("x")); delete Object.prototype.p;
            out.push(read({}), read(new Proxy({ p: 5 }, { get: (t, k) => "trap " + String(k) })));
            out.push(read(Object.create(new Proxy({}, { get: (t, k) => "above" }))));
            class E extends Error { name = "own"; } const e = new E("text");
            out.push(many(x => x.message, e), many(x => x.name, e), many(x => x.name, new RangeError("r")), many(x => x.message, new Error));
            out.push(many(has, { a: 1 }, "a"), has({ a: 1 }, "b"), has([1], "0"), has([1], "length"), has("ab", 1),
                has(function f() {}, "name"), show(() => has(null, "a")), has(new Proxy({}, { getOwnPropertyDescriptor: () => ({ value: 1, configurable: true }) }), "z"));
            const list = [() => "called", { get g() { return this === list[1]; } }, , 4];
            out.push(many((l, i) => l[i](), list, 0), many((l, i) => l[i].g, list, 1), many((l, i) => l[i], list, 2), list[9],
                many(l => l.length, list), many((l, i) => l[i], [1, 2], -1), many((t, i) => t[i], "ab", 1), many(t => t.length, "abc"));
            out.push(many((o, k) => o[k], { __proto__: base, 1: "one" }, 1), many(o => o.__proto__ === base, Object.create(base)));
        """, ["1", "sym", "undefined", "undefined", "2", "1", "3", "4", "undefined", "got", "got", "polluted", "undefined",
              "polluted", "undefined", "trap p", "above", "text", "own", "RangeError", "", "true", "false", "true", "true", "true", "true",
              "TypeError", "true", "called", "true", "undefined", "undefined", "4", "undefined", "b", "3",
              "one", "true"])

    def test_operators(self):
        self.compare("""
            class A {} class B extends A {} const F = function () {};
            const is = (v, C) => v instanceof C, eq = (a, b) => a === b, loose = (a, b) => a == b, not = v => !v?.x, type = v => typeof v;
            out.push(many(is, new B, A), is(new A, B), is(1, A), many(is, new F, F));
            const f = new F; F.prototype = {}; out.push(is(f, F));
            class Even { static [Symbol.hasInstance](n) { return n % 2 === 0; } } out.push(many(is, 2, Even), is(3, Even), show(() => is({}, {})));
            const o = {}; out.push(many(eq, o, o), eq(o, {}), eq(0, -0), eq(NaN, NaN), eq("a", "a"), eq(1n, 1n), eq(null, undefined), eq(eq, eq));
            out.push(many(loose, 1, "1"), loose(null, undefined), loose(null, 0), loose({ valueOf: () => 3 }, 3), loose("a", "a"));
            out.push(many(not, null), not({ x: 1 }), not({ x: 0 }), not(undefined));
            out.push(...[1, "s", null, undefined, {}, [], () => 1, Symbol(), 1n, true].map(v => many(type, v)), many(() => typeof nowhere));
            out.push(many((a, b) => a < b, 1, 2), many((a, b) => a < b, "b", "a"), many((a, b) => a >= b, NaN, 1), many((a, b) => a ?? b, null, 4),
                many((a, b) => a ?? b, 0, 4), many((a, b) => a || b, 0, "or"), many((a, b) => a && b, 0, "and"));
        """, ["true", "false", "false", "true", "false", "true", "false", "TypeError",
              "true", "false", "true", "false", "true", "true", "false", "true", "true", "true", "false", "true", "true",
              "true", "false", "true", "true", "number", "string", "object", "undefined", "object", "object", "function", "symbol", "bigint",
              "boolean", "undefined", "true", "false", "false", "4", "0", "or", "0"])

    def test_built_in_helpers(self):
        self.compare("""
            const held = { re: /^b(.)t$/i, all: /b/g }, bool = v => Boolean(v), text = v => String(v), inside = (k, o) => k in o;
            const hit = v => held.re.test(v), next = v => held.all.test(v), literal = v => /^x/.test(v);
            class P { #p = 1; static has(o) { return #p in o; } }
            out.push(many(bool, 0), bool({}), bool(""), many(text, "a"), text(5), text(null), many(inside, "a", { a: 0 }), inside("b", { a: 0 }),
                inside("toString", {}), inside("a", Object.create({ a: 1 })), inside(0, [1]), show(() => inside("a", 1)),
                inside("z", new Proxy({}, { has: () => true })), many(o => P.has(o), new P), P.has({}));
            out.push(many(hit, "BIT"), RegExp.$1, hit("cat"), RegExp.$1, many(literal, "xy"), literal("y"), hit({ toString: () => "bat" }), RegExp.$1);
            out.push([1, 2, 3, 4].map(() => next("bb")).join());
            held.re.lastIndex = 7; out.push(hit("bot"), held.re.lastIndex);
            const mixed = v => { const found = held.re.test(v); return found ? RegExp.$1 : RegExp.lastMatch; };
            out.push(many(mixed, "bUt"), mixed("no"));
            held.re.test = () => "own"; out.push(hit("bit")); delete held.re.test;
            const exec = RegExp.prototype.exec; RegExp.prototype.exec = () => null; out.push(hit("bit")); RegExp.prototype.exec = exec;
            const kept = RegExp.prototype.test; RegExp.prototype.test = () => "patched"; out.push(hit("bit"), literal("x")); RegExp.prototype.test = kept;
            out.push(hit("bit"));
            globalThis.String = () => "mine"; out.push(text("a"));
            Object.defineProperty(globalThis, "Boolean", { get: () => () => "accessor", configurable: true }); out.push(bool(1));
        """, ["false", "true", "false", "a", "5", "null", "true", "false", "true", "true", "true", "TypeError", "true", "true", "false",
              "true", "I", "false", "I", "true", "false", "true", "a", "true,true,false,true", "true", "7", "U", "bUt",
              "own", "false", "patched", "patched", "true", "mine", "accessor"])

    def test_arguments_and_lists(self):
        self.compare("""
            const pass = (...list) => list.join("|"), lower = s => s.replace(/[A-Z]/g, c => c.toLowerCase());
            function count() { return arguments.length; }
            function first(a) { return arguments[0]; }
            function beyond(a) { return arguments[1]; }
            function rebound(a) { a = 9; return arguments[0]; }
            function strict(a) { "use strict"; a = 9; return arguments[0]; }
            function written(a) { arguments[0] = 7; return a; }
            function called(a) { return arguments[0](3); }
            function shadowed(arguments) { return arguments.length; }
            out.push(many(count), count(1, 2, 3), many(first, 1), first(), many(beyond, 1), beyond(1, 2), many(rebound, 1), many(strict, 1), many(written, 1),
                many(called, x => x + 1), many(shadowed, "four"), many((...a) => count(...a), 1, 2));
            const inner = (a, b, c) => c === undefined ? b : c;
            const forward = (a, b) => { const list = []; { let c = a; c = String(c); list.push(c); } { let c = b; list.push(c); } return inner(...list); };
            out.push(many(forward, "a", "b"), forward(1, 2));
            const size = v => { const list = []; list.push(v); list.push(list); return list.push(v) + list.length; };
            const fresh = v => { const list = []; list.push(v); return list; };
            out.push(many(size, 1), fresh(1) === fresh(1), many(fresh, 1), many(v => ({ a: v, b: [v, 2] }).b[1], 1), many(v => pass(...v), [1, , 3]));
            const made = v => ({ a: v }); out.push(JSON.stringify([many(v => made(v).a, 1), made(2), made(3)]));
            const option = (v, o = {}, n = 2) => o.x ? "x" : n === 2 ? "two" : v;
            out.push(many(option, 1), option(1, { x: 1 }), option(1, undefined, 3), show(() => option(1, null)), option.length);
            const block = v => { const c = 1; if (v) { const c = 2; if (c !== 2) return "bad"; } return c; };
            const dead = v => { const c = 1; { if (v) return c; let d = 1; const e = c; } return "end"; };
            const early = v => { const c = 1; { const d = c; const c = 2; return d; } };
            const again = n => { let r = ""; while (n > 0) { let seen; if (seen !== undefined) return "kept"; seen = n; n--; } return "fresh"; };
            out.push(many(block, 1), many(dead, 0), dead(1), many(early), many(again, 3));
            const cache = new Map([["a", [1]], [NaN, 2], [0, "zero"]]), get = k => cache.get(k), has = k => cache.has(k);
            out.push(many(get, "a"), get("b"), get(NaN), get(-0), many(has, "a"), has("b")); cache.set("b", 5); out.push(get("b"));
            cache.get = () => "own"; out.push(get("a")); delete cache.get;
            const { get: kept } = Map.prototype; Map.prototype.get = () => "patched"; out.push(get("a")); Map.prototype.get = kept;
            out.push(many(lower, "abc"), lower("aBC"), lower("abc"), many(v => /^null$/.test(v), null), show(() => lower(null)));
            const replace = String.prototype.replace; String.prototype.replace = () => "patched"; out.push(lower("abc")); String.prototype.replace = replace;
            const symbol = RegExp.prototype[Symbol.replace]; RegExp.prototype[Symbol.replace] = () => "symbol"; out.push(lower("abc")); RegExp.prototype[Symbol.replace] = symbol;
            const push = Array.prototype.push; Array.prototype.push = function () { return "patched"; }; const patched = size(1); Array.prototype.push = push; out.push(patched);
            const walk = Array.prototype[Symbol.iterator]; Array.prototype[Symbol.iterator] = function* () { yield "x"; yield "y"; };
            out.push(forward("a", "b")); Array.prototype[Symbol.iterator] = walk; out.push(forward("a", "b"));
        """, ["0", "3", "1", "undefined", "undefined", "2", "9", "1", "7", "4", "4", "2", "b", "2", "6", "false", "1", "2", "1||3",
              '["1",{"a":2},{"a":3}]', "two", "x", "1", "TypeError", "1", "1", "end", "1", "ReferenceError", "fresh",
              "1", "undefined", "2", "zero", "true", "false", "5", "own", "patched", "abc", "abc", "abc", "true", "TypeError",
              "patched", "symbol", "patched0", "y", "b"])

    def test_other_programs(self):
        self.compare("""
            const made = Function("e", "helper", "if (helper(e)) { return e.name === 'a'; } return false;");
            let global = 0;
            globalThis.shared = 1;
            const reads = Function("return shared;");
            const helper = e => typeof e === "object";
            out.push(many(made, { name: "a" }, helper), made({ name: "b" }, helper), made(1, helper), many(reads));
            shared = 2; out.push(reads());
            Object.defineProperty(globalThis, "watched", { get: () => ++global, configurable: true });
            const watch = Function("return watched;"), local = () => watched;
            many(watch); many(local); out.push(global);
            globalThis.late = undefined; const sees = () => late; many(sees); late = 6; out.push(sees());
            const makers = [1, 2].map(n => () => n); out.push(many(makers[0]), many(makers[1]), makers[0]());
            let changing = () => "old"; const calls = () => changing(); many(calls); changing = () => "new"; out.push(calls());
        """, ["true", "false", "false", "1", "2", "40", "6", "1", "2", "1", "new"])

    def test_getters_between_callbacks(self):
        self.compare("""
            class Named { constructor(n) { this.n = n; } get name() { return this.n === "z" ? "z" : this.n === "y" ? "y" : this.n === "a" ? "a" : "b"; } get other() { return this.o; } }
            const e = new Named("a"), f = new Named("b"), log = [], nine = Array.from({ length: 9 }, (_, i) => i);
            const saw = (tag, i) => { log.push(tag + i); };
            const run = (tag, list, make = () => {}) => {
                e.n = "a"; nine.forEach(i => { if (e.name === "z") saw("early", i); });
                list.forEach(i => { if (e.name === "z") saw(tag, i); else if (i === 5) make(); });
            };
            for (let i = 0; i < 9; i++) run("none", nine);
            run("own", nine, () => { e.n = "z"; });
            run("define", nine, () => Object.defineProperty(e, "name", { value: "z", configurable: true })); delete e.name;
            const getter = [...nine]; Object.defineProperty(getter, 4, { get() { e.n = "z"; return 4; } });
            run("index", getter);
            run("proxy", new Proxy(nine, { get(t, k, r) { if (k === "6") e.n = "z"; return Reflect.get(t, k, r); } }));
            run("has", new Proxy(nine, { has(t, k) { if (k === "7") e.n = "z"; return k in t; } }));
            const holes = [0, 1, , 3]; holes.length = 5;
            Object.defineProperty(Array.prototype, 2, { get() { e.n = "z"; return 2; }, configurable: true });
            run("hole", holes); delete Array.prototype[2];
            const both = (x, y) => x.name === "a" && y.name === "b" && x.name === "a" && x.other === undefined && y.name === "b" && x.name !== y.name;
            out.push(many(both, e, f)); e.n = "a"; out.push(many(both, e, f), many(both, f, e));
            let kept = 0; e.n = "a";
            nine.forEach(i => { nine.forEach(j => { if (e.name === "z") kept++; }); if (i === 3) e.n = "z"; });
            const last = i => e.name === "y"; let at = 0;
            nine.forEach(i => { last(i); if (last(i)) at += i; e.n = i === 6 ? "y" : "x"; });
            const probe = () => e.name === "z"; many(probe); e.n = "a";
            nine.forEach(i => { if (i === 5) { probe(); e.n = "z"; } else if (e.name === "z") saw("after", i); });
            out.push(kept, at, log);
        """, ["false", "true", "false", "45", "7",
              "own6,own7,own8,define6,define7,define8,index4,index5,index6,index7,index8,"
              "proxy6,proxy7,proxy8,has7,has8,hole2,hole3,after6,after7,after8"])

    def test_deep_and_endless(self):
        self.compare("""
            const down = n => n === 0 ? "end" : down(n - 1);
            const chain = o => o.next === null ? o.v : chain(o.next);
            let list = { next: null, v: "last" }; for (let i = 0; i < 200; i++) list = { next: list };
            const forever = v => forever(v);
            out.push(many(down, 3), down(300), many(chain, list), show(() => forever(1)));
        """, ["end", "end", "last", "RangeError"])
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "endless.js"
            file.write_text("const spin = v => { while (v === 1) ; return v; }; spin(0); spin(0); spin(0); spin(1);")
            result = subprocess.run([BLOODJS, file], cwd=root, capture_output=True, text=True, timeout=60)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("limit", result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
