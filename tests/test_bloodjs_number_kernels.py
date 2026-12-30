"""Numeric loops and helpers run as register code without changing results."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"

EDGES = """
const show = (...v) => console.log(v.map((x) => Object.is(x, -0) ? '-0' : JSON.stringify(x) ?? String(x)).join(' '));
function need(n, name) { if (typeof n !== 'number' || isNaN(n)) throw new TypeError(`${name}: ${n}`) }
function mul(a, b) { need(a, 'a'); need(b, 'b'); return Math.imul(a, b) }
{ let h = 7; for (let i = 0; i < 500; i++) h = mul(h ^ i, 16777619) + i; show('imul', h) }
{ const x = [0xffffffff, -5, 4294967296.5, NaN, Infinity, -0, 65536, 2147483647, -2147483648, 1.9, -1.9, 1e300]
  let sum = 0, last = 1; for (let r = 0; r < 40; r++) for (let i = 0; i < 12; i++) { sum += Math.imul(x[i], x[(i + r) % 12]); last = Math.imul(x[i], -7) }
  show('imul edges', sum, last) }
{ let text = ''; try { for (let i = 0; i < 200; i++) mul(i, i === 150 ? NaN : 2) } catch (e) { text = e.message } show('throw', text) }
{ let i = 0, big = 2 ** 53, neg = -0, inf = 1, nan = 0; while (i < 1100) { i++; big += 1; neg = neg * 1; inf *= 2; nan = inf - inf } show('limits', i, big, neg, inf === Infinity, nan !== nan) }
{ let flag = false, n = 0; for (let i = 0; i < 300; i++) { flag = !flag; n += +flag + (i % 2 === 0) } show('booleans', flag, n) }
{ const read = []; let t = 0; for (let i = 0; i < 100; i++) { t += i; if (i % 40 === 39) read.push(() => i) } show('captured', t, read.map((f) => f())) }
{ let x = 0; const get = () => x; let s = 0; for (let i = 0; i < 100; i++) { x++; s += get() } show('alias', x, s) }
{ let x = 0; const bump = () => { x += 2; return x }; let s = 0; for (let i = 0; i < 100; i++) s += bump(); show('outer write', x, s) }
{ const list = []; let hit = 0; for (let i = 0; i < 1000; i++) { if (i % 97 === 0) { list.push(i); hit++ } else hit += 0.5 } show('rare branch', hit, list.length) }
{ const c = new Int32Array(50); let miss = 0, sum = 0
  const cached = (y) => { if (y >= 0 && y < 50) { const n = c[y]; if (n !== 0) return n; const v = y * 3 + 1; c[y] = v; miss++; return v } return -1 }
  for (let i = 0; i < 2000; i++) sum += cached(i % 60); show('typed cache', miss, sum) }
{ const u = new Uint32Array([4294967295, 1]), f = new Float32Array([1.1, NaN]); let s = 0, nan = 0, out = 0
  for (let i = 0; i < 100; i++) { s += u[i & 1]; if (f[i & 1] !== f[i & 1]) nan++; if (u[i] === undefined) out++ } show('views', s, nan, out) }
{ const a = [1, 2, , 4]; let holes = 0, s = 0; for (let i = 0; i < 100; i++) { const v = a[i & 3]; if (v === undefined) holes++; else s += v } show('hole', holes, s) }
{ let i = 0; const o = { get v() { return ++i } }; let s = 0; for (let k = 0; k < 100; k++) s += o.v; show('getter', s) }
{ const o = new Proxy({}, { get: (t, k) => k.length }); let s = 0; for (let k = 0; k < 100; k++) s += o.four; show('proxy', s) }
{ class A { get n() { return 1 } } const a = new A; let s = 0; for (let k = 0; k < 100; k++) { if (k === 50) Object.setPrototypeOf(a, { n: 5 }); s += a.n } show('prototype', s) }
{ let r = ''; outer: for (let i = 0; i < 90; i++) for (let j = 0; j < 90; j++) if (i * j === 1200) { r = i + ':' + j; break outer } show('label', r) }
{ let i, s = 0; for (i = 0; i < 100; i += 3) { if (i % 2) continue; s += i; if (i > 80) break } show('continue', i, s) }
{ let n = 0; for (let i = 0; i < 100; i++) n = i < 99 ? n + 1 : 'text'; show('kind', n) }
{ const real = Math.imul; let s = 0; for (let i = 0; i < 100; i++) { if (i === 60) Math.imul = () => 1; s += Math.imul(i, 2) } Math.imul = real; show('patched', s) }
{ const isNaN = () => true; let s = 0; for (let k = 0; k < 100; k++) if (isNaN(k)) s++; show('shadowed', s) }
{ const part = (n) => { if (n > 3) return { a: n, b: n > 5 }; return { a: 0, b: false } }
  let s = 0, t = 0; for (let k = 0; k < 100; k++) { const { a, b } = part(k); s += a; if (b) t++ } show('fields', s, t) }
{ const list = [1, 2, 3], add = (...v) => v.length; let n = 0; for (let k = 0; k < 40; k++) { if (k === 20) list[Symbol.iterator] = function* () { yield 1 }; n += add(...list) + [...list].length } show('spread', n) }
{ const o = { a: 1, list: [1, undefined, { b: null }], skip: undefined, 2: 'x', 1: 'y' }; let s = JSON.stringify(o, null, 1)
  o.list[2].toJSON = () => 'own'; s += JSON.stringify(o); Object.prototype.toJSON = function () { return 'all' }; s += JSON.stringify(o); delete Object.prototype.toJSON
  Object.defineProperty(o, 'g', { enumerable: true, get: () => 9 }); show('json', s + JSON.stringify(o)) }
{ const loop = {}; loop.self = loop; let text; try { JSON.stringify(loop) } catch (e) { text = e.name } show('cycle', text, 'x' in { x: undefined }, 'y' in Object.create({ y: 1 }), 'z' in {}) }
{ let x = 0, y = 0, s = 0; const pair = (a, b) => a * 1000 + b; for (let i = 0; i < 200; i++) { s += x + ++x; s -= x++ * 2 + x; s += pair(x, x--); if (++y > 7 && (y = y - 7) < 3) s += y; s += (x += 2) } show('updates', x, y, s) }
{ let a = 0, b = 3, c = 1; for (let i = 0; i < 100; i++) { a -= a++; b ^= Math.ceil(b++); c -= (c = i >>> 1) } show('compound', a, b, c) }
{ let n = 0; const deep = () => { n++; deep() }; for (let k = 0; k < 3; k++) try { deep() } catch (e) { n = n > 100 ? 1000 : 0 }
  for (let k = 0; k < 30000; k++) try { [1].map(() => { throw 1 + (2 * (3 + null.x)) }) } catch { n++ } show('unwound', n) }
"""

# Each case needs far more than two million interpreted steps.
LONG = {
    "checked helpers": """
        function need(n, name) { if (typeof n !== 'number' || isNaN(n)) throw new TypeError(name) }
        function mix(a, b) { need(a, 'a'); need(b, 'b'); return (Math.imul(a, 31) + b) | 0 }
        let h = 1; for (let i = 0; i < 300000; i++) h = mix(h, i); console.log(h);
    """,
    "loop with calls and a cache": """
        const cache = new Int32Array(100), leap = (y) => (1 + y * 7) % 19 < 7;
        const months = (y) => 12 + +leap(y);
        const slow = (y) => { const n = cache[y % 100]; if (n !== 0) return n; cache[y % 100] = y % 100 + 1; return y % 100 + 1 };
        let day = 1, year = 1, sum = 0;
        for (let i = 0; i < 300000; i++) { sum += slow(year); if (++day > months(year)) { day = 1; year++ } }
        console.log(day, year, sum);
    """,
}


class NumberKernels(unittest.TestCase):
    def run_js(self, binary, source, *flags):
        with TemporaryDirectory() as tmp:
            case = Path(tmp) / "case.js"
            case.write_text(source, encoding="utf8")
            return subprocess.run([binary, *flags, case], cwd=tmp, capture_output=True, text=True, timeout=60)

    def test_edge_cases_match_node(self):
        expected = self.run_js("node", EDGES)
        self.assertEqual(expected.returncode, 0, expected.stderr)
        result = self.run_js(BLOODJS, EDGES, "--large")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected.stdout.splitlines())

    def test_long_loops_fit_the_default_budget(self):
        for name, source in LONG.items():
            with self.subTest(name):
                expected = self.run_js("node", source)
                result = self.run_js(BLOODJS, source)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected.stdout)

    def test_modules_with_several_imports_keep_the_fast_path(self):
        files = {
            "one.mjs": "export const step = (x) => (x * 7 + 1) % 1000;",
            "two.mjs": "export let count = 0; export const bump = () => { count++ };",
            "late.mjs": "import { early } from './early.mjs'; export const late = () => early + 1;",
            "early.mjs": "import { late } from './late.mjs'; import { step } from './one.mjs'; export const early = step(1); export const both = () => late();",
            "main.mjs": """
                import { step } from './one.mjs'; import { bump, count } from './two.mjs'; import { both } from './early.mjs';
                const twice = (x) => step(step(x));
                let x = 1; for (let i = 0; i < 300000; i++) x = twice(x);
                bump(); console.log(x, count, both());
            """,
        }
        with TemporaryDirectory() as tmp:
            for name, source in files.items():
                (Path(tmp) / name).write_text(source, encoding="utf8")
            outputs = [subprocess.run([binary, "main.mjs"], cwd=tmp, capture_output=True, text=True, timeout=60) for binary in ("node", BLOODJS)]
        self.assertEqual(outputs[1].returncode, 0, outputs[1].stderr)
        self.assertEqual(outputs[1].stdout, outputs[0].stdout)

    def test_endless_loops_still_end(self):
        for source in ("let i = 0; for (;;) { i = (i + 1) % 7 }",
                       "const f = (x) => (x + 1) % 7; let i = 0; while (true) { i = f(i); if (i < 0) console.log(i) }",
                       "const f = (n) => { while (true) n = (n + 1) % 7 }; f(1)"):
            with self.subTest(source):
                result = self.run_js(BLOODJS, source)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("BloodJS execution limit exceeded", result.stderr)


if __name__ == "__main__":
    unittest.main()
