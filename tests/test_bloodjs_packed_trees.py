"""Private arrays can share their trees' layout until a row escapes."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path


BINARY = Path(__file__).resolve().parents[1] / "bloodjs"

FOREST = """
import { heapStats } from "bun:jsc";
import { test, expect } from "bun:test";

function branch(label) {
  return { label, data: null, archived: false, defaults: null, filters: null,
    children: null, first: 0, parent: null, fallback: null, fallbackOptions: null };
}
class Catalog {
  entries = Object.create(null);
  handler;
  enabled = false;
  insert(key, i) {
    const top = this.entries[key] = branch("#");
    const tip = branch("k" + i);
    top.children = [tip];
    top.first = 107;
    tip.data = i;
  }
}
function create(i) {
  const c = new Catalog();
  c.insert("abc", i);
  return c;
}
"""


class PackedTreeTests(unittest.TestCase):
    def run_case(self, source, status=0):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "forest.test.mjs"
            path.write_text(FOREST + source, encoding="utf-8")
            result = subprocess.run(
                [str(BINARY), "--test", "--json", path.name], cwd=work,
                env={"PATH": "", "HOME": work}, capture_output=True, text=True, timeout=60,
            )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["engine"], "bloodjs")
        self.assertEqual((report["passed"], report["failed"]), (1 - status, status), report)
        return report

    def test_retained_forest_and_lazy_row_reads(self):
        self.run_case("""
test("retained forest", () => {
  for (let i = 0; i < 100; ++i) create(i);
  const n = 2000;
  const list = new Array(n);
  Bun.gc(true);
  const a = heapStats();
  for (let i = 0; i < n; ++i) list[i] = create(i);
  Bun.gc(true);
  const b = heapStats();
  const bytes = (b.heapSize - a.heapSize) / n;
  console.log(bytes);
  expect(bytes).toBeLessThan(485);
  expect(list.length).toBe(n);
  const first = list[17];
  expect(first instanceof Catalog).toBe(true);
  expect(Object.getPrototypeOf(first.entries)).toBeNull();
  const tip = first.entries.abc.children[0];
  expect(tip.label).toBe("k17");
  tip.data = -3;
  delete tip.label;
  Bun.gc(true);
  expect(heapStats().objectCount - b.objectCount).toBeLessThan(50);
  expect(list[17]).toBe(first);
  expect(list[18].entries.abc.children[0].data).toBe(18);
  const copy = list.slice();
  expect(copy[17].entries.abc.children[0]).toBe(tip);
  expect(tip.data).toBe(-3);
  expect(Object.hasOwn(tip, "label")).toBe(false);
  expect(copy[1999].entries.abc.children[0].label).toBe("k1999");
});
""")

    def test_aliases_cycles_descriptors_and_weak_keys(self):
        self.run_case("""
test("observable children", () => {
  function rows() { return Array.from({length: 80}, (_, i) => ({child: {i}})); }
  const a = rows();
  const ref = a[79].child;
  Bun.gc(true);
  expect(a[79].child).toBe(ref);
  const b = rows();
  b[70].child = b[2].child;
  Bun.gc(true);
  b[2].child.i = -1;
  expect(b[70].child.i).toBe(-1);
  const c = rows();
  c[77].child = c[77];
  Bun.gc(true);
  expect(c[77].child).toBe(c[77]);
  const d = rows();
  let hits = 0;
  Object.defineProperty(d[79].child, "i", {get() { return ++hits; }});
  Bun.gc(true);
  expect(hits).toBe(0);
  expect(d[79].child.i).toBe(1);
  const e = rows();
  const lookup = new WeakMap([[e[76].child, 12]]);
  Bun.gc(true);
  expect(lookup.get(e[76].child)).toBe(12);
});
""")

    def test_later_aliases_via_closure_eval_and_iterator(self):
        self.run_case("""
test("aliases after collection", () => {
  function hidden() {
    const rows = Array.from({length: 80}, (_, i) => create(i));
    const at = i => rows[i];
    const iter = () => rows.values();
    const lookup = i => eval("rows[i]");
    const before = heapStats().objectCount;
    Bun.gc(true);
    expect(before - heapStats().objectCount).toBeGreaterThan(200);
    return { at, iter, lookup };
  }
  const access = hidden();
  Bun.gc(true);
  const a = access.at(0);
  const weak = new WeakRef(a.entries.abc);
  a.entries.abc.first = -2;
  Bun.gc(true);
  expect(access.lookup(0)).toBe(a);
  expect(access.lookup(0).entries.abc).toBe(weak.deref());
  const second = access.lookup(1);
  const iterator = access.iter();
  expect(iterator.next().value).toBe(a);
  second.entries.abc.first = -3;
  Bun.gc(true);
  expect(iterator.next().value.entries.abc.first).toBe(-3);
  expect(access.at(0).entries.abc.first).toBe(-2);
  expect(access.at(79).entries.abc.first).toBe(107);
});
""")

    def test_iterator_and_weak_reference_created_before_collection(self):
        self.run_case("""
test("existing observers", () => {
  const values = Array.from({length: 64}, (_, i) => create(i));
  const it = values.values();
  Bun.gc(true);
  const row = it.next().value;
  row.entries.abc.first = 87;
  expect(values[0]).toBe(row);
  expect(values[0].entries.abc.first).toBe(87);
  const trees = Array.from({length: 64}, (_, i) => create(i));
  const ref = new WeakRef(trees[51].entries.abc.children[0]);
  Bun.gc(true);
  expect(ref.deref()).toBe(trees[51].entries.abc.children[0]);
});
""")

    def test_failed_assertion_after_read_is_reported(self):
        report = self.run_case("""
test("check restored row", () => {
  const all = Array.from({length: 64}, (_, i) => create(i));
  const read = i => all[i].entries.abc.children[0].data;
  Bun.gc(true);
  expect(read(42)).toBe(42);
  expect(read(42)).toBe(-1);
});
""", status=1)
        self.assertIn("expected 42 toBe -1", report["errors"][0])
