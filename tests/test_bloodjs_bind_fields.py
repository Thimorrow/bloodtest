"""Bound methods and new fields of instances, compared with Node."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

# Each case runs several times: the first calls are interpreted, later ones translated.
SOURCE = r"""
import { inspect } from "node:util";
const own = f => JSON.stringify(Object.getOwnPropertyDescriptors(f));
const fails = f => { try { return f(); } catch (e) { return e.name + ": " + e.message; } };
const cases = {
    metadata() {
        function plain(a, b, c = 1, ...d) { return [this, a, b]; }
        const named = (x, y) => x, method = { some(a) { return a; }, get g() { return 1; }, ["a" + 1](q, r) {} };
        return [plain.bind(1, 2), plain.bind(), plain.bind(null, 1, 2, 3, 4), named.bind(), method.some.bind(), method.a1.bind(0, 1), (() => {}).bind(), (function () {}).bind(), (async () => {}).bind(), (function* gen(a) {}).bind()]
            .map(f => [f.name, f.length, own(f), "prototype" in f, f.hasOwnProperty("name"), Object.getOwnPropertyNames(f).join(), Object.getPrototypeOf(f) === Function.prototype].join("|"));
    },
    names() { const b = (function foo(a, b) {}).bind(0, 1); return [b.name, Object.keys(b).join(), JSON.stringify({ b }), String(b), b.toString === Function.prototype.toString]; },
    length() { return (function foo(a, b) {}).bind(0, 1).length; },
    describe() { return own((function foo(a, b) {}).bind(0, 1)); },
    inspect() { return inspect({ f: (function foo(a, b) {}).bind(0, 1) }); },
    twice() { const b = function foo(a, b, c) { return [this.v, a, b, c]; }.bind({ v: 1 }, 2).bind({ v: 9 }, 3); return [b.name, b.length, b(4).join()]; },
    changed() {
        function f(a) {}
        const before = f.bind();
        Object.defineProperty(f, "name", { value: "other" });
        Object.defineProperty(f, "length", { value: 7 });
        return [before.name, before.length, f.bind().name, f.bind(0, 1).length];
    },
    own() { const b = (function f(a) {}).bind(); b.extra = 1; b.call = 2; delete b.name; return [Object.keys(b).join(), b.name, b.length, b.call]; },
    parent() { function f() {} Object.setPrototypeOf(f, null); const b = Function.prototype.bind.call(f); return [Object.getPrototypeOf(b), b.length, b.name]; },
    shadowed() { function f() {} f.bind = () => "mine"; const g = Object.assign(() => 1, { bind() { return "assigned"; } }); return [f.bind(), g.bind()]; },
    constructs() { function P(a, b) { this.a = a; this.b = b; } P.prototype.sum = function () { return this.a + this.b; }; const B = P.bind(null, 1); const p = new B(2); return [p.sum(), p instanceof B, p instanceof P, p.constructor === P]; },
    accessor() { const o = {}; Object.defineProperty(o, "x", { get: function get() { return this.v; }.bind({ v: 5 }) }); const d = Object.getOwnPropertyDescriptor(o, "x"); return [o.x, d.get.name, d.get.length]; },
    methods() {
        class A { constructor() { this.run = this.run.bind(this); this.go = this.go.bind(this); this.v = 1; } run() { return this.v; } go(a, b) { return a; } }
        class B extends A { constructor() { super(); this.w = 2; this.extra = this.extra.bind(this); } extra() { return this.w + this.run(); } }
        const b = new B(), { run, extra } = b;
        return [run(), extra(), b.go.name, b.go.length, Object.keys(b).join(), inspect(b, { breakLength: Infinity }), b.run !== A.prototype.run, Object.hasOwn(A.prototype, "run")];
    },
    setters() {
        const seen = [];
        class A { set x(v) { seen.push(["A", v]); } get y() { return 1; } }
        class B extends A { constructor() { super(); this.x = 1; seen.push(fails(() => { this.y = 2; }).split(":")[0]); this.z = 3; } }
        class C extends B { set z(v) { seen.push(["C", v]); } }
        return [Object.keys(new B()).join(), Object.keys(new C()).join(), JSON.stringify(seen)];
    },
    readonly() {
        class A {} Object.defineProperty(A.prototype, "k", { value: 1, writable: false, configurable: true });
        class B extends A { set() { this.k = 2; return Object.keys(this).join(); } }
        const b = new B(), first = fails(() => b.set());
        Object.defineProperty(A.prototype, "k", { value: 1, writable: true });
        return [first, fails(() => b.set()), b.k];
    },
    late() {
        class A { put() { this.q = 1; } } class B extends A {}
        const a = new B(), b = new B(); a.put(); const out = [Object.keys(a).join()];
        Object.defineProperty(A.prototype, "q", { set(v) { out.push("setter" + v); }, configurable: true });
        b.put(); a.put(); return [...out, Object.keys(b).join()];
    },
    everywhere() {
        Object.defineProperty(Object.prototype, "zz", { set(v) { this.caught = v; }, configurable: true });
        try { class A { constructor() { this.zz = 1; } } function F() { this.zz = 2; } return [Object.keys(new A()).join(), Object.keys(new F()).join()]; } finally { delete Object.prototype.zz; }
    },
    functions() {
        function F(a) { this.a = a; this.b = 2; this.a = this.a + 1; } F.prototype.m = function () { this.late = 1; return Object.keys(this).join(); }; F.prototype.b = 9;
        function G() { F.call(this, 3); this.c = 4; } G.prototype = Object.create(F.prototype); G.prototype.constructor = G;
        Object.defineProperty(F.prototype, "c", { set(v) { this.set = v; }, configurable: true });
        const g = new G(); const o = Object.create(g); o.a = 7; o.n = 1;
        return [g.m(), JSON.stringify(g), inspect(g), Object.keys(o).join(), o.b, g.a];
    },
    exotic() {
        const log = [], proxy = new Proxy({}, { set(t, k, v, r) { log.push(String(k)); return Reflect.defineProperty(r, k, { value: v, enumerable: true }); } });
        function P() { this.p = 1; } P.prototype = proxy;
        const q = Object.create(proxy); q.r = 2;
        const empty = Object.create(null); empty.a = 1; empty.__proto__ = 2;
        return [Object.keys(new P()).join(), Object.keys(q).join(), log.join(), Object.keys(empty).join()];
    },
    builtins() {
        class M extends Map { constructor() { super([[1, 2]]); this.tag = 1; } bad() { this.size = 3; } }
        class E extends Error { constructor(m) { super(m); this.code = 4; this.message = m + "!"; this.name = "E"; } }
        class L extends Array { constructor() { super(); this.length = 2; this.note = 1; } }
        class U extends URL { constructor() { super("http://a.b/c"); this.hash = "#x"; this.mine = 1; } }
        const m = new M(), e = new E("m"), l = new L(), u = new U();
        return [m.size, m.tag, fails(() => m.bad()), String(e), e.code, Object.keys(e).join(), l.length, Object.keys(l).join(), u.href, Object.keys(u).join()];
    },
    sealed() { class A { constructor() { this.a = 1; Object.preventExtensions(this); this.a = 2; this.b = fails(() => { this.c = 3; }); } } return fails(() => new A()); },
    wide() { class A { constructor() { for (const k of ["a", "b"]) this[k] = k; this.c = 1; this.d = 1; this.e = 1; this.f = 1; this.g = 1; this.h = 1; this.i = 1; this.j = 1; this.k = 1; this.l = 1; this.m = 1; this.n = 1; this.c = 2; } } const a = new A(); delete a.d; a.d = 3; return Object.entries(a).join("|"); },
    unbindable() { return [fails(() => { const o = {}; o.f.bind(o); }), fails(() => Function.prototype.bind.call(1))]; },
    patched() { const real = Function.prototype.bind; Function.prototype.bind = function () { return "patched"; }; try { return (() => 1).bind(); } finally { Function.prototype.bind = real; } },
    restored() { return (function f() { return this.x; }).bind({ x: 1 })(); },
};
for (const [name, run] of Object.entries(cases)) for (let i = 0; i < 5; i++) console.log(name, i, [].concat(fails(run)).map(String).join("\n  "));
"""


@unittest.skipUnless(NODE and (ROOT / "bloodjs").is_file(), "needs Node and the bloodjs binary")
class BindFieldTests(unittest.TestCase):
    maxDiff = None

    def test_matches_node(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "case.mjs").write_text(SOURCE, encoding="utf-8")
            outputs = []
            for binary in (NODE, ROOT / "bloodjs"):
                done = subprocess.run([binary, "case.mjs"], cwd=folder, capture_output=True, text=True, timeout=60)
                self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout[-500:])
                outputs.append(done.stdout.splitlines())
            self.assertGreater(len(outputs[0]), 100)
            self.assertEqual(outputs[1], outputs[0])


if __name__ == "__main__":
    unittest.main()
