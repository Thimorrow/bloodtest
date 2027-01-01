"""Engine fast paths preserve JavaScript semantics across cache invalidation."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"


class TempoFastPaths(unittest.TestCase):
    def run_js(self, binary, source, *flags, files=None, entry="main.mjs"):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            if files:
                for name, text in files.items():
                    (root / name).write_text(text, encoding="utf8")
            else:
                (root / entry).write_text(source, encoding="utf8")
            return subprocess.run(
                [str(binary), *flags, str(root / entry)],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=60,
            )

    def assertMatchesNode(self, source, *flags, files=None, entry="main.mjs"):
        expected = self.run_js("node", source, files=files, entry=entry)
        self.assertEqual(expected.returncode, 0, expected.stderr)
        actual = self.run_js(BLOODJS, source, *flags, files=files, entry=entry)
        self.assertEqual(actual.returncode, 0, actual.stderr)
        self.assertEqual(actual.stdout, expected.stdout)

    def test_date_mutation_reads_fresh_values_with_large_heap(self):
        source = """
const junk = [];
for (let i = 0; i < 4000; i++) junk.push({ i, v: i * 2 });
const d = new Date(Date.UTC(2024, 0, 1, 0, 0, 0));
const box = { d };
let last = '';
for (let i = 0; i < 800; i++) {
  d.setUTCDate(1 + (i % 28));
  if (i % 200 === 0) {
    const cloned = structuredClone(box);
    const copy = new Date(d);
    last = JSON.stringify(box) + '|' + cloned.d.getUTCDate() + '|' + copy.getTime();
  }
}
d.setUTCHours(13, 45, 0, 0);
console.log(junk.length, last, JSON.stringify(d), structuredClone(d).getTime(), new Date(d).getUTCHours());
"""
        self.assertMatchesNode(source)

    def test_foreign_kernel_and_guard_cache_invalidation(self):
        files = {
            "calc.mjs": """
const TABLE = [3, 7, 13, 29, 61];
let bias = 1;
export function bumpBias(n) { bias = n; }
export function mutateTable() { TABLE[2] = 100; }
function div(a, b) { return ~~(a / b); }
function mod(a, b) { return a - ~~(a / b) * b; }
export function step(x) {
  if (x < -50 || x > 5000) throw new RangeError('out:' + x);
  let acc = bias;
  for (let i = 0; i < TABLE.length; i++) {
    const t = TABLE[i];
    acc += div(x + t, 5) * 3 + mod(x + t, 5);
  }
  return { acc, even: mod(acc, 2) === 0 };
}
""",
            "main.mjs": """
const mod = await import('./calc.mjs');
const names = ['step'];
let sum = 0;
let evens = 0;
for (let i = 0; i < 120; i++) {
  const fn = mod[names[0]];
  const r = fn(...[i]);
  sum += r.acc;
  if (r.even) evens++;
}
mod.bumpBias(10);
const afterBias = mod.step(10);
mod.mutateTable();
const afterTable = mod.step(10);
let err = '';
try { mod.step(9999); } catch (e) { err = e.name + ':' + e.message; }
const edgeVals = [-7, -1, -0, 0, 1, 7, 2147483647, -2147483648];
const edges = edgeVals.map((a) => {
  const q = ~~(a / 3);
  const rem = a - ~~(a / 3) * 3;
  return [Object.is(q, -0) ? '-0' : q, Object.is(rem, -0) ? '-0' : rem];
});
console.log(sum, evens, JSON.stringify(afterBias), JSON.stringify(afterTable), err, JSON.stringify(edges));
""",
        }
        self.assertMatchesNode("", files=files)

    def test_json_stringify_plain_writer_and_tojson_invalidation(self):
        source = """
class Point {
  x;
  y;
  constructor(x, y) { this.x = x; this.y = y; }
}
const p = new Point(12, -34);
const d = new Date(Date.UTC(2025, 4, 15, 10, 20, 30));
const flat = { a: 1, b: -999999999999, c: 'hi\\n"q"\\\\', d: true, e: null, f: undefined };
const out = [
  JSON.stringify(flat),
  JSON.stringify(p),
  JSON.stringify(d),
  JSON.stringify([p, d, 0, -0, 1.5, NaN, Infinity]),
];
Point.prototype.toJSON = function () { return [this.x, this.y]; };
out.push(JSON.stringify(p));
delete Point.prototype.toJSON;
p.toJSON = function () { return 'own-tojson'; };
out.push(JSON.stringify(p));
delete p.toJSON;
out.push(JSON.stringify(p));
d.extra = 7;
out.push(JSON.stringify(d));
Object.prototype.toJSON = function () { return 'obj-proto'; };
out.push(JSON.stringify({ k: 1 }));
delete Object.prototype.toJSON;
console.log(out.join('\\n'));
"""
        self.assertMatchesNode(source)

    def test_class_caches_getters_and_member_writes_invalidate(self):
        source = """
class Box {
  v;
  cached;
  constructor(v) {
    this.v = v;
  }
  getV() { return this.v; }
  lazy() {
    if (!this.cached) {
      this.cached = this.v * 10 + 1;
    }
    return this.cached;
  }
  bump(n) {
    this.v = n;
    return this.getV();
  }
}
const items = [];
let total = 0;
for (let i = 1; i <= 80; i++) {
  const b = new Box(i);
  total += b.getV() + b.lazy() + b.lazy() + b.bump(i + 1);
  if (i <= 5) items.push(b);
}
const b0 = items[0];
b0.getV = () => 999;
const shadowed = b0.getV();
const b1 = items[1];
Box.prototype.getV = function () { return this.v + 500; };
const protoMutated = b1.getV();
const b2 = items[2];
let getterCalls = 0;
Object.defineProperty(b2, 'v', { get() { getterCalls++; return 77; }, set(x) { this._set = x; } });
const viaGetter = b2.getV();
b2.v = 123;
const b3 = items[3];
Object.freeze(b3);
let frozenErr = '';
try { b3.v = 5; } catch (e) { frozenErr = e.name; }
console.log(total, shadowed, protoMutated, viaGetter, getterCalls, b2._set, frozenErr);
"""
        self.assertMatchesNode(source)

    def test_recursive_callbacks_do_not_keep_unreferenced_calls_alive(self):
        # The callbacks fit in the standalone allocation budget. Keeping
        # the parameters and locals of every recursive call does not.
        self.assertMatchesNode("""
const scalar = v => typeof v === "number" || typeof v === "string";
function collect(checks, depth) {
  const remaining = depth - 1;
  const check = value => scalar(value);
  checks.push(check);
  if (depth > 0) collect(checks, remaining);
}
const checks = [];
for (let i = 0; i < 1000; i++) collect(checks, 39);
console.log(checks.length, checks[0] !== checks[39999], checks[0]("a"), checks[39999](null));
""")

    def test_callbacks_keep_referenced_call_bindings(self):
        self.assertMatchesNode("""
function make(start) {
  const read = () => () => count++;
  let count = start;
  return [read(), () => start, () => this.tag, () => arguments[1]];
}
const a = make.call({tag: "first"}, 2, 3);
const b = make.call({tag: "second"}, 7, 8);
console.log(a[0](), b[0](), a[0](), a[1](), b[2](), a[3]());
const label = "outer";
function late(value) {
  const read = () => label;
  eval("var label = value");
  return read;
}
console.log(late("inner")(), label);
""", entry="main.js")

    def test_loop_closures_arguments_length_and_empty_array_fast_paths(self):
        source = """
const limit = 2;
const captured = [];
let filtered = 0;
let iterated = 0;
let keysCount = 0;
const empty = [];
const emptyObj = {};
for (let i = 0; i < 600; i++) {
  const src = i % 50 === 0 ? [1, 2, 3, 4] : empty;
  const keep = src.filter((ev) => ev > limit);
  filtered += keep.length;
  for (const x of keep) iterated += x;
  keysCount += Object.keys(emptyObj).length;
  if (i === 5 || i === 595) captured.push(() => i);
}
function argLen(a, b) {
  return arguments.length * 10 + (a ?? 0) + (b ?? 0);
}
function argMutate(a) {
  arguments.length = 99;
  return arguments.length + a;
}
function argArrow(a) {
  return (() => arguments.length)() + a;
}
function argShadow(a) {
  const arguments_alias = { length: 42 };
  return arguments.length + arguments_alias.length + a;
}
const arr = [];
let customIter = 0;
for (let k = 0; k < 20; k++) {
  if (k === 10) {
    arr[Symbol.iterator] = function* () { yield 7; };
  }
  for (const x of arr) customIter += x;
}
console.log(
  filtered,
  iterated,
  keysCount,
  captured.map((f) => f()).join(','),
  argLen(),
  argLen(3),
  argLen(3, 4, 5),
  argMutate(1),
  argArrow(2, 3, 4),
  argShadow(1),
  customIter,
);
"""
        self.assertMatchesNode(source)


if __name__ == "__main__":
    unittest.main()
