"""Shortcuts of the interpreter must stay invisible to scripts."""
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]


def run(source, name="a.test.js"):
    with tempfile.TemporaryDirectory() as folder:
        (pathlib.Path(folder) / name).write_text(source, encoding="utf-8")
        return subprocess.run([ROOT / "bloodtest", "--blood", name], cwd=folder, text=True,
                              encoding="utf-8", capture_output=True, timeout=120)


class FastPaths(unittest.TestCase):
    def check(self, source, passed):
        result = run("import { test, expect, vi } from 'vitest';\n" + source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"{passed} passed, 0 failed", result.stdout + result.stderr)

    def test_property_reads(self):
        self.check(r"""
class A { x = 1; m() { return 'A' + this.x; } get g() { return 'getter' + this.x; } }
class B extends A { m() { return 'B' + super.m(); } }
const read = (o) => o.v, call = (o) => o.m();
test('own, inherited and replaced properties', () => {
    const b = new B(), seen = [];
    for (let i = 0; i < 6; i++) {
        if (i === 2) A.prototype.v = 'proto';
        if (i === 3) b.v = 'own';
        if (i === 4) delete b.v;
        if (i === 5) Object.defineProperty(A.prototype, 'v', { get() { return 'get' + this.x; }, configurable: true });
        seen.push(read(b));
    }
    expect(seen).toEqual([undefined, undefined, 'proto', 'own', 'proto', 'get1']);
    delete A.prototype.v;
    expect([call(b), b.g]).toEqual(['BA1', 'getter1']);
    B.prototype.m = function () { return 'new' + this.x; };
    expect(call(b)).toBe('new1');
    b.m = () => 'own';
    expect(call(b)).toBe('own');
    Object.setPrototypeOf(b, { m: () => 'other', get v() { return 7; } });
    delete b.m;
    expect([call(b), read(b)]).toEqual(['other', 7]);
});
test('proxies, null prototypes and Object.prototype', () => {
    const log = [], proxy = new Proxy({ v: 1 }, { get(t, k) { log.push(String(k)); return 'trap'; } });
    const child = Object.create(proxy);
    expect([read(proxy), read(child), log]).toEqual(['trap', 'trap', ['v', 'v']]);
    const bare = Object.create(null);
    expect([read(bare), bare.toString, bare.__proto__, ({}).constructor === Object]).toEqual([undefined, undefined, undefined, true]);
    Object.prototype.v = 'root';
    try { expect([read({}), read(bare), read(new B())]).toEqual(['root', undefined, 'root']); }
    finally { delete Object.prototype.v; }
    expect(read({})).toBe(undefined);
    function F() {} F.prototype.constructor = 5;
    class G extends F {}
    expect([new F().constructor, new G().constructor === G]).toEqual([5, true]);
});
""", 2)

    def test_builtin_calls(self):
        self.check(r"""
const kinds = (x) => [Array.isArray(x), Object.hasOwn(x, 'a')];
test('results', () => {
    class List extends Array {}
    const revoked = Proxy.revocable([], {});
    expect([Array.isArray(new List()), Array.isArray(new Proxy([], {})), Array.isArray({ length: 0 }), Array.isArray(arguments_())])
        .toEqual([true, true, false, false]);
    revoked.revoke();
    expect(() => Array.isArray(revoked.proxy)).toThrow(TypeError);
    const own = Object.create({ a: 1 });
    expect([kinds({ a: undefined }), kinds(own), kinds([])]).toEqual([[false, true], [false, false], [true, false]]);
    expect(Object.hasOwn(new Proxy({}, { getOwnPropertyDescriptor: () => ({ value: 1, configurable: true }) }), 'a')).toBe(true);
    expect(() => Object.hasOwn(null, 'a')).toThrow(TypeError);
    expect([Object.hasOwn({ 1: 0 }, 1), Object.hasOwn('ab', '1'), Object.hasOwn({ undefined: 1 })]).toEqual([true, true, true]);
    expect(Object.is(Math.floor(-0), -0) && Object.is(Math.ceil(-0.5), -0) && Object.is(Math.min(0, -0), -0) && Object.is(Math.max(-0, 0), 0)).toBe(true);
    expect([Math.max(NaN, 1), Math.min(1, NaN), Math.max(), Math.floor('2.5'), Math.max(1, '7')]).toEqual([NaN, NaN, -Infinity, 2, 7]);
    expect([Number.isFinite('1'), Number.isInteger(5e300), Number.isSafeInteger(2 ** 53), Number.isNaN(undefined)]).toEqual([false, true, false, false]);
    function arguments_() { return arguments; }
});
test('spies and replaced builtins', () => {
    const f = (x) => [Math.floor(x), Number.isFinite(x), Array.isArray(x)];
    expect(f(1.5)).toEqual([1, true, false]);
    const spy = vi.spyOn(Math, 'floor').mockReturnValue(9);
    expect([f(1.5)[0], spy.mock.calls.length]).toEqual([9, 1]);
    spy.mockRestore();
    const keep = Number.isFinite;
    Number.isFinite = () => 'mine';
    try { expect(f(1.5)).toEqual([1, 'mine', false]); } finally { Number.isFinite = keep; }
    expect(f(2.5)).toEqual([2, true, false]);
});
""", 2)

    def test_assignments(self):
        self.check(r"""
test('scopes', () => {
    const out = [];
    for (let i = 0; i < 3; i++) {
        let x = i, y;
        const k = x * 2;
        { let x = 10; x += i; out.push(x); y = x; }
        x = x + k; y += 1; x++;
        out.push(x, y, k);
    }
    expect(out).toEqual([10, 1, 11, 0, 11, 4, 12, 2, 12, 7, 13, 4]);
});
test('temporal dead zone and constants', () => {
    const early = (n) => { if (n) { x = 1; } let x = 2; return x; };
    const typed = (n) => { if (n) { return typeof z; } let z = 2; return typeof z; };
    const fixed = (n) => { const c = 1; if (n) { c = 2; } return c; };
    const bump = (n) => { const c = 1; if (n) { c += 1; } return c; };
    for (const f of [early, typed]) { f(0); f(0); expect(() => f(1)).toThrow(ReferenceError); }
    for (const f of [fixed, bump]) { f(0); f(0); expect(() => f(1)).toThrow(TypeError); }
    expect([typeof missing, typeof early, typeof null, typeof 1n, typeof Symbol(), typeof class {}])
        .toEqual(['undefined', 'function', 'object', 'bigint', 'symbol', 'function']);
});
test('the right side changes the target', () => {
    let a = 1;
    const twice = () => { a = 10; return 5; };
    a += twice();
    expect(a).toBe(6);
    let s = 1;
    s += 'x'; s += 2;
    expect(s).toBe('1x2');
    let big = 1; big = 2n; big *= 3n;
    expect(big).toBe(6n);
    const o = { valueOf: () => 4 };
    let n = 3; n -= o;
    expect(n).toBe(-1);
});
""", 3)


class NumericFunctions(unittest.TestCase):
    """Each function runs often enough to be translated."""
    check = FastPaths.check

    def test_values_match_the_interpreter(self):
        # The void statement keeps the second copy in the interpreter.
        source = r"""
const STEPS = [3, -0, 2.5, 1e9, 40]; let outer = 2;
const div = (a, b) => ~~(a / b), mod = (a, b) => a - ~~(a / b) * b;
const cases = [
    'x = x % y; return x;', 'return -x;', 'return ~~x + (y | 0);', 'return x << y;', 'return x >> y;', 'return x >>> y;', 'return x ^ ~y;', 'return x & y;',
    'return x < y || x === y;', 'return !(x >= y) && x !== 0;', 'return x && y;', 'return x || y;', 'return x > y ? x : -y;',
    'let s = 0; for (let i = 0; i < STEPS.length; i++) { if (STEPS[i] > x) break; if (i === 1) continue; s += STEPS[i]; } return s;',
    'let s = 0, i = 0; while (true) { i++; if (i > 5) return s; s += i % 2 ? x : y; }',
    'let i = 0; do { i++; } while (i < 7 && i < x); return i;',
    'const { a, b: c } = pair(x, y); return a - c;', 'return pair(x, y).b;', 'const r = pair(y, x); return { sum: r.a + r.b, less: r.a < r.b };',
    'return Math.min(x, y) + Math.floor(Math.max(x, -0)) + Math.ceil(x) + Math.trunc(y) + Math.abs(x) + Math.sqrt(y);',
    'return Number.isFinite(x) && Number.isInteger(y) || Number.isNaN(x) || Number.isSafeInteger(x);',
    'let u; if (x > 0) u = y; return u;', 'if (x > y) throw new RangeError("over " + x); return outer * x;',
    'var v = x; if (y > 1) { var v = y; } return v;', 'const x2 = x; x = 5; return x2 + x;', 'let a = x; const b = same(a); a = 9; return b + a;',
    'if (x instanceof Date) return x.getTime(); if (typeof x !== "number") return "no"; return x + 1;', 'return { x, y: mod(x, y), z: div(x, y) };',
];
function pair(x, y) { return { a: x, b: y }; }
function same(x) { return x; }
SOURCE
const inputs = [0, -0, 1, -1, 2.5, -2.5, 33, 2147483647, 2147483648, -2147483649, 4294967296, 1e300, NaN, Infinity, -Infinity];
const text = (f, x, y) => { try { const r = f(x, y); return typeof r + (Object.is(r, -0) ? '-0' : JSON.stringify(r) + String(r)); } catch (e) { return e.name + e.message; } };
test('every operator', () => {
    expect(fast.length).toBe(cases.length);
    for (let i = 0; i < fast.length; i++) {
        for (const x of inputs) for (const y of inputs) {
            const a = text(fast[i], x, y), b = text(slow[i], x, y);
            if (a !== b) throw new Error(`${cases[i]} (${x}, ${y}): ${a} instead of ${b}`);
        }
        for (const [x, y] of [['4', 2], [new Date(3), 1], [undefined, 1], [null, 2], [true, 3], [3n, 2], [{ valueOf: () => 6 }, 4], [5]]) {
            expect(text(fast[i], x, y)).toBe(text(slow[i], x, y));
        }
    }
});
"""
        bodies = re.findall(r"'([^']+)'", source[source.index("const cases"):source.index("];\nfunction pair")])
        copies = [f"const {name} = [{', '.join('(x, y) => { ' + extra + body + ' }' for body in bodies)}];"
                  for name, extra in (("fast", ""), ("slow", "void 0; "))]
        self.check(source.replace("SOURCE", "\n".join(copies)), 1)

    def test_outer_changes_are_seen(self):
        self.check(r"""
let factor = 2, helper = (x) => x + 1;
const table = [1, 2, 3];
const f = (x) => helper(x) * factor + table[1] + Math.floor(1.5);
const warm = () => { for (let i = 0; i < 50; i++) f(i); };
test('bindings, arrays and builtins', () => {
    warm(); expect(f(1)).toBe(7);
    factor = 3; expect(f(1)).toBe(9);
    factor = '3'; expect(f(1)).toBe(9);
    factor = 2; helper = (x) => x + 2; expect(f(1)).toBe(9);
    helper = (x) => 'a'; expect(f(1)).toBe(NaN);
    helper = (x) => x + 1; table[1] = '2'; expect(f(1)).toBe('421');
    Object.defineProperty(table, 1, { get: () => 5 }); expect(f(1)).toBe(10);
    const hole = (i) => list[i], list = [1, , 3];
    for (let i = 0; i < 40; i++) hole(0);
    Array.prototype[1] = 'proto';
    try { expect([hole(0), hole(1), hole(9), hole(-1), hole(0.5)]).toEqual([1, 'proto', undefined, undefined, undefined]); } finally { delete Array.prototype[1]; }
    const spy = vi.spyOn(Math, 'floor').mockReturnValue(100);
    expect(f(1)).toBe(109);
    spy.mockRestore();
});
test('closures of one function keep their own scope', () => {
    const make = (k) => { const g = (x) => x * k; return (x) => g(x) + k; };
    const two = make(2), ten = make(10), text = make('3');
    for (let i = 0; i < 60; i++) expect([two(i), ten(i)]).toEqual([i * 2 + 2, i * 10 + 10]);
    expect(text(2)).toBe('63');
});
test('results are fresh, ordinary objects', () => {
    const point = (x, y) => ({ x, y, inside: x < y });
    let last = null;
    for (let i = 0; i < 50; i++) { const p = point(i, 3); expect(p === last).toBe(false); last = p; }
    last.extra = 1; last.x = 'changed';
    expect([Object.keys(last), last, point(1, 3)]).toEqual([['x', 'y', 'inside', 'extra'], { x: 'changed', y: 3, inside: false, extra: 1 }, { x: 1, y: 3, inside: true }]);
});
test('errors point at the interpreter', () => {
    const inner = (x) => { if (x > 40) throw new RangeError('too large: ' + x); return x; };
    const outerCall = (x) => inner(x) + 1;
    for (let i = 0; i < 40; i++) outerCall(i);
    try { outerCall(41); expect(0).toBe(1); } catch (e) {
        expect(e.message).toBe('too large: 41');
        expect(e.stack).toMatch(/inner[^]*outerCall/);
    }
    const deep = (n) => (n === 0 ? 0 : 1 + deep(n - 1));
    for (let i = 0; i < 40; i++) deep(3);
    expect(deep(1000)).toBe(1000);
    expect(() => deep(1e9)).toThrow(RangeError);
});
""", 4)

    def test_endless_loop_still_reaches_the_step_limit(self):
        result = run("""import { test } from 'vitest';
const spin = (x) => { let i = 0; while (x < 50) { i++; } return i; };
test('endless', () => { for (let i = 0; i < 40; i++) spin(60);
    spin(1); });
""")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("BloodJS execution limit exceeded", result.stdout + result.stderr)
        self.assertIn("line 2", result.stdout + result.stderr)

    def test_long_calculations_fit_the_step_budget(self):
        """The interpreter alone needs more than 400 million steps for this."""
        self.check("""
const div = (a, b) => ~~(a / b);
const digits = (n) => { let s = 0; while (n > 0) { s += n - div(n, 10) * 10; n = div(n, 10); } return s; };
test('digit sums', () => { let s = 0; for (let i = 0; i < 2400000; i++) s += digits(987654321); expect(s).toBe(108000000); });
""", 1)


if __name__ == "__main__":
    unittest.main()
