"""Direct calls of small functions and of Math in translated code, compared with Node.

The same functions run as a module, as a sloppy script and as a sloppy module
of a test file. They run often enough to reach every tier of the engine."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

LINES = r"""
function lines() {
const odd = [0, -0, 1.5, -1.5, -0.5, 0.5, NaN, Infinity, -Infinity, 1e300, -2.5, 4503599627370497.5];
const show = x => Object.is(x, -0) ? "-0" : String(x);
const names = ["max", "min", "floor", "ceil", "abs", "sqrt", "trunc", "round", "sign", "pow", "imul", "fround", "clz32"];
function one(f, x) { return f(x); }
function two(f, x, y) { return f(x, y); }
const out = [];
for (const n of names) { let row = n + ":"; for (const x of odd) { row += " " + show(one(Math[n], x)); for (const y of odd) row += "," + show(two(Math[n], x, y)); } out.push(row); }
function direct(x, y) { return [Math.max(x, y), Math.min(x, y), Math.max(x), Math.floor(x), Math.ceil(x), Math.abs(x), Math.sqrt(x), Math.trunc(x), Math.max(x, "3"), Math.max(x, { valueOf() { return 2; } }), Math.max(), Math.max(x, y, 1)].map(show).join(" "); }
for (let k = 0; k < 3; k++) for (const x of odd) for (const y of odd) { const r = direct(x, y); if (k === 2) out.push(r); }
const inc = x => x + 1, unit = () => 1, pair = (a, b) => a * b, none = () => {}, str = s => s + "!", dflt = (a, b = a) => a + b, rest = (...r) => r.length, deep = a => b => a + b;
let total = 0, text = "";
for (let i = 0; i < 100; i++) { total += inc(i) + unit() + pair(i, 2) + dflt(i) + dflt(i, 1) + rest(i, i, i) + deep(i)(1); text = str(text.slice(0, 5)); if (none(i) !== undefined) out.push("none"); }
out.push(total, text, show(inc("a")), show(pair("3", "4")), show(inc()), show(pair(1)));
const loop = n => { let s = 0; for (let i = 0; i < n; i++) s += i; return s; };
let sums = 0; for (let i = 0; i < 100; i++) sums += loop(i); out.push(sums, loop("4"), loop(undefined));
function grow(d) { return d === 0 ? new Error("x").stack.split("\n").slice(1, 4).map(l => l.trim().split(" ")[1]).join() : grow(d - 1); }
for (let i = 0; i < 40; i++) if (i % 13 === 0) out.push(grow(3));
const bad = x => x.y.z; for (let i = 0; i < 50; i++) { try { bad(i % 2 ? null : {}); } catch (e) { if (i > 47) out.push(e.constructor.name + ": " + e.message); } }
const max = Math.max; Math.max = () => 42; for (let i = 0; i < 40; i++) total = Math.max(i, 1); out.push(total); Math.max = max; for (let i = 0; i < 40; i++) total = Math.max(i, 1); out.push(total);
function built(x) { const names = []; for (const make of [() => new Math.abs(x), () => new Math.max(x, 2), () => new parseInt(x), () => new "a".charCodeAt(x)]) try { names.push(make()); } catch (e) { names.push(e.constructor.name); } return names.join(); }
for (let i = 0; i < 4; i++) out.push(built(-1));
let rec = 0; const dive = () => { rec++; dive(); }; try { dive(); } catch (e) { out.push(e.name, rec > 1000); }
function Self(x) { this.x = x; } for (let i = 0; i < 40; i++) total += new Self(i).x; out.push(total, new Self() instanceof Self);
return out.map(String);
}
"""
PRINT = "console.log(JSON.stringify(lines()));"


REPLACED = r"""
const util = require("node:util"), out = [];
const big = () => (1n).toString(), ties = f => { let r; for (let k = 0; k < 1; k++) r = f.bind(null, 1); return typeof r === "string" ? r : typeof r; };
const wrapped = [util.deprecate(() => 1, "old"), () => 1, [].map], calls = () => { const seen = new Set(); for (let i = 0; i < 3; i++) { seen.add(big()); for (const f of wrapped) seen.add(ties(f)); } return [...seen].join(); };
out.push(calls()); const shown = BigInt.prototype.toString; BigInt.prototype.toString = () => "patched"; out.push(calls()); BigInt.prototype.toString = shown;
const binds = Function.prototype.bind; Function.prototype.bind = () => "changed"; out.push(calls()); Function.prototype.bind = binds;
for (const f of wrapped) f.bind = () => "own"; out.push(calls()); delete wrapped[2].bind;
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(NODE and (ROOT / "bloodjs").is_file() and (ROOT / "bloodtest").is_file(), "needs Node, bloodjs and bloodtest")
class CoreCallTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def lines(self, binary, name):
        done = subprocess.run([binary, name], cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout[-500:])
        return json.loads(done.stdout)

    def test_module_and_script(self):
        for name in ("case.mjs", "case.cjs"):
            with self.subTest(name):
                (self.root / name).write_text(LINES + PRINT, encoding="utf-8")
                expected = self.lines(NODE, name)
                self.assertGreater(len(expected), 100)
                self.assertEqual(self.lines(ROOT / "bloodjs", name), expected)

    def test_replaced_methods(self):
        (self.root / "case.cjs").write_text(REPLACED, encoding="utf-8")
        expected = self.lines(NODE, "case.cjs")
        self.assertEqual(expected, ["1,function", "patched,function", "1,changed", "1,own"])
        self.assertEqual(self.lines(ROOT / "bloodjs", "case.cjs"), expected)

    def test_sloppy_module_of_a_test(self):
        (self.root / "calls.js").write_text(LINES + "module.exports = lines;", encoding="utf-8")
        (self.root / "case.cjs").write_text(LINES + PRINT, encoding="utf-8")
        expected = json.dumps(self.lines(NODE, "case.cjs"))
        (self.root / "calls.test.js").write_text(
            f'const lines = require("./calls.js");\ntest("calls", () => {{ expect(lines()).toEqual({expected}); }});\n', encoding="utf-8")
        done = subprocess.run([ROOT / "bloodtest", "--blood", "calls.test.js"], cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, (done.stdout + done.stderr)[-2000:])


if __name__ == "__main__":
    unittest.main()
