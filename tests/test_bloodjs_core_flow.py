"""Control flow and exceptions in translated functions, compared with Node.

Each body runs four times, because a function is translated on its second call
at the latest. The argument i is the number of the run."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

SETUP = r"""
let sink = [];
const show = v => typeof v === "string" ? JSON.stringify(v) : typeof v === "bigint" ? v + "n" : typeof v === "symbol" ? "symbol"
    : typeof v === "function" ? "fn:" + v.name : Object.is(v, -0) ? "-0" : v instanceof Error ? v.name
    : Array.isArray(v) ? "[" + Array.from({length: v.length}, (_, i) => i in v ? show(v[i]) : "hole").join() + "]"
    : v && typeof v === "object" ? "{" + Reflect.ownKeys(v).map(k => String(k) + ":" + show(v[k])).join() + "}" : String(v);
const log = (...a) => { sink.push(a.map(show).join()); return a[0]; };
// An iterable that reports every step. An option makes one step fail.
const it = (name, n, opt = {}) => ({ [Symbol.iterator]() {
    let i = 0;
    const self = { next() {
        log(name + ".next");
        if (opt.next === i) throw name + "-next";
        const value = i++;
        return { done: value >= n, get value() { if (opt.value === value) throw name + "-value"; return value; } };
    } };
    if (opt.ret !== "none") self.return = () => { log(name + ".return"); if (opt.ret === "throw") throw name + "-return"; return opt.ret === "primitive" ? 1 : {}; };
    return self;
} });
// An object that reports its conversion.
const conv = (name, v) => ({ [Symbol.toPrimitive](hint) { log(name + ":" + hint); if (v === undefined) throw name; return v; } });
function run(name, f) {
    for (let i = 0; i < 4; i++) {
        sink = [];
        let end;
        try { end = "=" + show(f(i)); } catch (e) { end = "!" + show(e); }
        console.log(name, i, sink.join(" ") + end);
    }
}
"""

JUMPS = {
    "continue leaves try": 'for (const k of it("k", 3)) { try { if (k < 2) continue; log(k); } catch (e) { log("bad", e); } } throw "end";',
    "continue leaves try, for": 'for (let k = 0; k < 3; k++) { try { try { continue; } catch (e) { log("bad"); } } catch (e) { log("bad"); } } throw "end";',
    "continue leaves try, while": 'let k = 0; while (k++ < 3) { try { continue; } catch (e) { log("bad"); } } do { try { if (k) continue; } catch (e) { log("bad"); } } while (k-- > 0); null.x;',
    "continue leaves try, for in": 'for (const k in {a: 1, b: 2}) { try { continue; } catch (e) { log("bad"); } } throw "end";',
    "continue from catch": 'for (let k = 0; k < 3; k++) { try { try { throw k; } catch (e) { if (e < 2) continue; log(e); } } catch (e) { log("bad"); } } throw "end";',
    "continue from switch": 'for (let k = 0; k < 3; k++) { switch (k) { case 1: try { continue; } catch (e) { log("bad"); } default: log(k); } } throw "end";',
    "continue an outer loop": 'o: for (const a of it("a", 2)) { try { for (const b of it("b", 2)) { try { continue o; } catch (e) { log("bad"); } } } catch (e) { log("bad"); } } throw "end";',
    "continue an outer loop, return fails": 'o: for (const a of it("a", 2)) { try { for (const b of it("b", 2, {ret: "throw"})) continue o; } catch (e) { log("mid", e); } } throw "end";',
    "continue through finally": 'o: for (const a of it("a", 2)) { try { for (const b of it("b", 2)) { try { if (a) continue; continue o; } finally { log("f"); } } } catch (e) { log("bad"); } } throw "end";',
    "break leaves try": 'for (;;) { try { break; } catch (e) { log("bad"); } } a: { try { break a; } catch (e) { log("bad"); } } throw "end";',
    "break an outer loop": 'o: for (const a of it("a", 2)) { try { for (const b of it("b", 2)) { try { break o; } catch (e) { log("bad"); } } } catch (e) { log("bad"); } } throw "end";',
    "break through finally": 'o: for (const a of it("a", 2)) { for (const b of it("b", 2)) { try { if (a) break o; continue o; } finally { log("f"); } } } return 1;',
    "return closes inside out": 'try { for (const a of it("a", 3)) for (const b of it("b", 3, {ret: "throw"})) return 1; } catch (e) { return e; }',
    "return through finally": 'for (const a of it("a", 2)) { const k = a; try { return () => k; } finally { log(k); } }',
    "finally replaces": 'let n = 0; for (;;) { try { return 1; } finally { if (n++ > 1) break; continue; } } try { throw 1; } catch (e) { n += e; } finally { n *= 10; } return n;',
    "labels": 'a: b: for (let i = 0; i < 3; i++) { for (let j = 0; j < 3; j++) { if (j == 1) continue a; if (i == 2) break b; log(i, j); } } c: if (1) { log("c"); break c; } d: switch (1) { case 1: for (;;) break d; case 2: log("bad"); } return 1;',
    "scopes after a jump": 'const fs = []; let out = 1; o: for (const a of it("a", 3)) { const q = a; fs.push(() => q + out); for (const b of it("b", 2)) { const z = b; fs.push(() => z + q); try { let w = z; fs.push(() => w); if (b) continue o; } catch (e) { log("bad"); } } } out++; return fs.map(f => f());',
    "scopes after a catch": 'let x = 1; const f = () => x; try { let x = 2; const g = () => x; { let x = 3; const h = () => x; throw [f(), g(), h()]; } } catch (e) { x += 10; return [e, f(), x]; }',
    "switch": 'let s = ""; switch (i) { case 0: s += "a"; default: s += "d"; case 1: s += "b"; break; case 2: s += "c"; } return s;',
    "switch order": 'switch (log(i)) { case log(0): log("A"); case log(1): log("B"); default: log("D"); case log(2): log("C"); } let x = 1; switch (x) { case (x = 5): return "bad"; case 1: return "b"; }',
    "switch names": 'const f = []; switch (i) { case 0: let x = 1; f.push(() => x); case 1: f.push(() => x); break; case 2: return x; default: return g(); case 9: function g() { return "g"; } } return f.map(g => { try { return g(); } catch (e) { return e; } });',
}

ITERATION = {
    "throw closes": 'try { for (const a of it("a", 2, {ret: "throw"})) throw "body"; } catch (e) { log(e); } for (const a of it("b", 2, {ret: "primitive"})) throw "body";',
    "break checks the result": 'try { for (const a of it("a", 2, {ret: "primitive"})) break; } catch (e) { log(e); } for (const a of it("b", 2, {ret: "none"})) break; for (const a of it("c", 2, {ret: "throw"})) break;',
    "a failing step does not close": 'try { for (const a of it("a", 3, {next: 1})) log(a); } catch (e) { log(e); } for (const o of it("o", 2)) for (const a of it("b", 3, {value: 1})) log(a);',
    "generator": 'function* g() { try { yield i; yield 2; } finally { log("f"); } } for (const a of g()) { log(a); break; } { function* h() { yield* g(); } log([...h()]); } for (const a of g()) return a;',
    "targets": 'const o = {}; let n = 0, x = [1, [2, 3]]; for (o.k of [1, 2]) log(o.k); for (o["k" + n++] of [5, 6]); for (x of x) log(x); for ([n, {n: o.z = 8} = {}] of [[1], [2, {n: 3}]]) log(n, o.z); const c = 1; for (c of it("a", 2)) log("bad");',
    "dead zone of the head": 'let f; try { for (const a of [(f = () => a, 1)]) log(a); } catch (e) {} try { f(); } catch (e) { log(e); } for (const a of [a]) log("bad");',
    "changing source": 'const a = [1, 2, 3]; for (const x of a) { log(x); if (a.length < 5) a.push(x * 10); } const o = {b: 1, a: 2, 1: 3}; for (const k in o) { log(k); delete o.a; } for (const k in null) log("bad"); return a;',
    "bindings per round": 'const fs = []; for (let i = 0, j = 9; i < 3; i++, j--) { fs.push(() => [i++, j]); if (i == 1) continue; j -= 2; } for (let i = 0, f = () => i; i < 2; i++) fs.push(f); for (let i = 0; i < 2; fs.push(() => i), i++); return fs.map(f => f());',
    "closing an array pattern": 'const [a] = it("a", 3), [b, c] = it("b", 1), [] = it("c", 1), [, d, ...e] = it("d", 4); log(a, b, c, d, e); try { const [x = (() => { throw "default"; })()] = it("e", 0); } catch (e) { log(e); } const [[y]] = it("f", 2);',
    "failing array patterns": 'for (const opt of [{next: 1}, {value: 1}, {ret: "throw"}, {ret: "primitive"}]) { try { const [a, b] = it("a", 3, opt); } catch (e) { log(e); } } for (const v of [null, undefined, 5, {}]) { try { const [a] = v; } catch (e) { log(e); } } return 1;',
    "spread": 'const f = (...a) => a; log(f(log(1), ...it("a", 1), ...[, 2], log(3)), [...[1, , 2], , ..."ab"], {...null, ..."hi", a: 1, ...{get a() { log("a"); return 2; }}}); try { f(...it("b", 2, {next: 1})); } catch (e) { log(e); } f(...null);',
}

VALUES = {
    "pattern replaces its source": 'const f = x => { var {x, y} = x; return [x, y]; }; const g = o => { var {a, o, b, ...r} = o; return [a, o, b, r]; }; const h = o => { let {a, b = (o = null, 7), c} = o; return [a, b, c, o]; }; return [f({x: 1, y: 2}), g({a: 1, o: 2, b: 3, c: 4}), h({a: 1, c: 2}), f({x: 1, y: 2}), g({a: 1, o: 2, b: 3, c: 4}), h({a: 1, c: 2})];',
    "object patterns": 'const src = {get b() { log("b"); return 1; }, get a() { log("a"); return undefined; }, 0: 5, z: 6}; const {a = log("default"), b, 0: n, ["z"]: z, ...r} = src; log(a, b, n, z, r); const {f = () => {}, length, p: [q, {s = 3} = {}] = "xy"} = {length: 1}; log(f, length, q, s); try { const {} = null; } catch (e) { log(e); } const {t} = {get t() { throw "t"; }};',
    "assignment patterns": 'let a = 1, b = 2; const o = {}; [a, b] = [b, a]; [o.x, o["y"], ...o.z] = [1, 2, 3, 4]; ({a, b: o.w = 5, ...o.r} = {a: 9, k: 1}); return [a, b, o];',
    "dead zone of parameters": 'const fs = [(a = b, b) => [a, b], ({x = b}, b) => [x, b], (a = b, ...b) => [a, b], (a = (() => b)(), b = 1) => [a, b], (a = (b = 3), b) => [a, b], (a = a) => a]; for (const f of fs) for (let k = 0; k < 2; k++) { try { log(f(k ? {x: 1} : undefined, 2)); } catch (e) { log(e); } } const g = (a, b = a + 1, {c, d = b} = {c: a}, ...e) => () => [a, b, c, d, e]; return [g(1)(), g(1, 2, {c: 3}, 4)()];',
    "operand keeps its value": 'let x = 1, t = {v: 1}, u = {v: 2}, p = t, a = [1, 2, 3], k = 0; log((0, x) + (x = 5), (log("s"), x) * (x = 2), (x, x) < (x = 9), x + (x = 1), x++ + x, x - --x, [x, x = 4, x]); (0, p).v = (p = u, 5); (0, p)[(0, k)] = (k = 1, p = t, 6); a[k] = k = 2; a[k] += (a[k] = 9, 1); if ((0, x) < (x = 9)) log("less"); return [t, u, a, k, x];',
    "one conversion per update": 'let x = conv("x", 1), y = conv("y", "5"), z = null, b = 5n, s = Symbol(); const r = [x++, x, --y, y--, z++, b++, b]; const f = () => w; let w = conv("w", 2); r.push(w++, f()); const o = {m: conv("m", 3)}; r.push(o.m++, o.m, o.n++, o); try { s++; } catch (e) { log(e); } return r;',
    "failing conversion": 'let x = conv("x"), s = "s", n = 1; const keep = x; for (let k = 0; k < 6; k++) try { if (k == 0) x++; if (k == 1) x += 1; if (k == 2) s += x; if (k == 3) n = n + x; if (k == 4) s = `${n}${x}${log("bad")}`; if (k == 5) n = [log(1), x < 1]; } catch (e) { log(e); } return [x === keep, s, n];',
    "conversion order": 'const a = conv("a", 1), b = conv("b", 2); return [a + b, a - b, a < b, a > b, a == 1, a ** b, a | b, `${a}-${b}`, a + "s"];',
    "assignment order": 'const o = {a: 1}, t = n => (log("o" + n), o), k = n => (log("k" + n), "a"); t(1)[k(1)] = log(5); t(2)[k(2)] += log(6); t(3).a -= log(1); t(4)[k(4)]++; let n; try { n[log("k")] = log("value"); } catch (e) { log(e); } try { n.x += log("bad"); } catch (e) { log(e); } try { n.f(log("bad")); } catch (e) { log(e); } o.x(log("argument"));',
    "logical assignment": 'let a = null, b = 0, c = 1, d = 1; const k = 1, o = {get p() { log("get"); return 0; }, set p(v) { log("set", v); }}; a ??= () => {}; b ||= 6; c &&= 7; d ??= log("bad"); d ||= log("bad"); k ||= 5; o.p ??= log("bad"); log(o.p ||= 2, o.p &&= 3); try { k &&= log(4); } catch (e) { log(e); } return [a, b, c, d];',
    "optional chains": 'let u; const o = {v: 3, f() { return this?.v; }, g: {h: null}}; log(u?.x, u?.[log("bad")].y(log("bad")), o?.f(), o.f?.(), (o?.f)(), o["f"]?.(), o.g?.h?.(log("bad")), o.g.h?.x.y, delete u?.a.b, delete o?.g.h, o.g); return (u?.a).b;',
    "delete, comma, void and typeof": 'const o = {k: 1, l: 2}, a = [1, 2]; log(delete (log("o"), o)[log("k")], delete a[0], o, a, void log(1), typeof missing, typeof u, typeof null); var u = (log(1), 2); typeof q; let q;',
    "bigint": 'let a = 7n, r = []; for (const f of [() => a + 1, () => +a, () => a / 0n, () => a >>> 0n]) { try { f(); } catch (e) { r.push(e); } } try { a += 1; } catch (e) { r.push(e); } a <<= 2n; a **= 2n; a %= 100n; for (let k = 0n; k < 3n; k++) a += k; return [r, a, -a, ~a, a > 1, a == 87, a === 87, "1" + a];',
    "templates": 'let s = "x", x = 1; s += `${s}${s += "y"}`; log(s, `${x}${x = 2}${x}|${[1, [2]]}|${null}|${1n}|${-0}`); try { s = `a${log(1)}${Symbol()}${log("bad")}`; } catch (e) { log(e); } return s;',
    "errors in an expression": 'const o = {get x() { throw "x"; }}; let n = 1; try { n = log(1) + o.x + log("bad"); } catch (e) { log(e); } try { log(2, o.x, log("bad")); } catch (e) { log(e); } try { n += o.x; } catch (e) { log(e); } try { n = [o.x]; } catch (e) { log(e); } return n;',
    "constructors": 'class A { constructor(x) { for (const k of it("k", 2)) { try { this.v = k; if (k < x) continue; return; } catch (e) { log("bad"); } } } } class B extends A { constructor(x) { if (x == 1) return {own: 1}; if (x == 2) return 5; if (x == 3) return; super(x); } } const r = [new A(1)]; for (let x = 0; x < 4; x++) try { r.push(new B(x)); } catch (e) { r.push(e); } return r;',
}

RECURSION = {
    "call": "const f = n => f(n + 1) + 1; f(0);",
    "getter": "const o = {get x() { return this.x + 1; }}; o.x;",
    "conversion": "const o = {valueOf() { return o + 1; }}; o + 1;",
    "template": "const o = {toString() { return `${o}`; }}; `${o}`;",
    "callback": "const f = x => [x].map(f); f(1);",
    "finally": "const f = () => { for (const a of [1]) { try { f(); } finally { i; } } }; f();",
    "iterator": "const o = {[Symbol.iterator]() { for (const x of o); }}; for (const x of o);",
    "constructor": "class A { constructor() { new B(); } } class B extends A { constructor() { super(); } } new B();",
    "default value": "const f = ({a = f({})}) => a; f({});",
    "proxy": "const p = new Proxy({}, {get(t, k, r) { return r[k]; }}); p.x;",
    "caught at the bottom": "const f = n => { try { return f(n + 1); } catch (e) { if (n) return e; throw e; } }; throw f(0);",
    "deep but finite": "const f = n => { try { return n ? f(n - 1) + 1 : 0; } catch (e) { log(e); throw e; } }; return f(3000);",
}


class CoreFlow(unittest.TestCase):
    def compare(self, cases):
        self.assertIsNotNone(NODE)
        source = SETUP + "".join(f"run({name!r}, i => {{ {body} }});\n" for name, body in cases.items())
        with tempfile.TemporaryDirectory() as root:
            Path(root, "case.mjs").write_text(source, encoding="utf-8")

            def run(binary):
                done = subprocess.run([binary, "case.mjs"], cwd=root, capture_output=True, text=True, timeout=60)
                self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout[-500:])
                return done.stdout.splitlines()

            expected = run(NODE)
            self.assertEqual(len(expected), 4 * len(cases))
            self.assertNotIn('"bad"', "".join(expected))
            self.assertEqual(run(ROOT / "bloodjs"), expected)

    def test_jumps(self):
        self.compare(JUMPS)

    def test_iteration(self):
        self.compare(ITERATION)

    def test_values(self):
        self.compare(VALUES)

    def test_loop_rounds_fit_the_step_limit(self):
        self.compare({"rounds": "let s = 0; for (let k = 0; k < 400000; k++) { if (k % 3 === 0) continue; s += k % 5; } return s;"})

    def test_recursion_limit(self):
        self.compare(RECURSION)


if __name__ == "__main__":
    unittest.main()
