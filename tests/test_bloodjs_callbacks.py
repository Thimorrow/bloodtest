"""Callbacks that built-in functions start directly in translated code."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Callbacks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "callbacks.mjs"

    def run_with(self, tool):
        return subprocess.run([tool, self.entry], cwd=self.entry.parent, env={**os.environ, "PATH": ""},
                              capture_output=True, text=True, timeout=30)

    def check(self, source, expected):
        """The expected lines come from Node, which confirms them if present."""
        self.entry.write_text(source)
        for tool in ([NODE] if NODE else []) + [ROOT / "bloodjs", ROOT / "bloodrun"]:
            with self.subTest(tool=str(tool)):
                run = self.run_with(tool)
                self.assertEqual((run.returncode, run.stdout.splitlines()), (0, expected), run.stderr)

    def test_changes_during_iteration(self):
        self.check("""
            const fill = () => Array.from({ length: 6 }, (_, i) => { const n = i + 1; return n; });
            const seen = (name, change, ...rest) => {
                const a = fill(), log = [];
                const out = a[name]((...args) => {
                    const x = args[name === "reduce" ? 1 : 0];
                    log.push(x);
                    if (log.length === 3) change(a);
                    return name === "reduce" ? args[0] + (x ?? 100) : x % 2 === 0 && name !== "some";
                }, ...rest);
                console.log(name, log.join(), JSON.stringify(out), a.join());
            };
            seen("map", a => a.push(7));
            seen("map", a => { a.length = 4; });
            seen("filter", a => { delete a[4]; a[5] = 8; });
            seen("forEach", a => a.shift());
            seen("some", a => a.pop());
            seen("findIndex", a => { a.length = 3; });
            seen("reduce", a => { a[4] = undefined; }, 0);
            const first = [5, 6, 7, 8].find((x, i, all) => { const y = x; all[i] = 0; return y === 7; });
            console.log(first);
        """, [
            "map 1,2,3,4,5,6 [false,true,false,true,false,true] 1,2,3,4,5,6,7",
            "map 1,2,3,4 [false,true,false,true,null,null] 1,2,3,4",
            "filter 1,2,3,4,8 [2,4,8] 1,2,3,4,,8",
            "forEach 1,2,3,5,6 undefined 2,3,4,5,6",
            "some 1,2,3,4,5 false 1,2,3,4,5",
            "findIndex 1,2 1 1,2,3,4,5,6",
            "reduce 1,2,3,4,,6 116 1,2,3,4,,6",
            "7",
        ])

    def test_exceptions_and_reentry(self):
        self.check("""
            const list = [1, 2, 3, 4, 5, 6];
            for (const at of [1, 2, 3, 6]) {
                try { list.map(x => { const y = x; if (y === at) throw new RangeError("at " + y); return y; }); }
                catch (e) { console.log(e.name, e.message); }
            }
            const caught = list.map(x => { try { if (x % 2) throw x; return 0; } catch (e) { return e; } finally { list[0]++; } });
            console.log(caught.join(), list[0]);
            const tree = n => n ? [1, 2, 3].map(x => tree(n - 1)).flat().concat(n) : [0];
            console.log(tree(4).length, tree(3).join(""));
            const deep = n => [1, 2, 3].reduce((sum, x) => { const d = n > 0 ? deep(n - 1) : x; return sum + d; }, 0);
            console.log(deep(5));
            const forever = x => { const y = [1, 2, 3, 4].map(forever); return y; };
            try { forever(0); } catch (e) { console.log(e instanceof RangeError); }
            console.log(list.map(x => { const y = x + 1; return y; }).join());
        """, [
            "RangeError at 1", "RangeError at 2", "RangeError at 3", "RangeError at 6",
            "1,0,3,0,5,0 7", "121 0001000100012000100010001200010001000123", "1458", "true", "8,3,4,5,6,7",
        ])

    def test_receivers_and_parameters(self):
        self.check("""
            const list = ["a", "b", "c", "d"], self = { tag: "t" };
            console.log(list.map(function (x) { const y = this.tag + x; return y; }, self).join());
            console.log(list.map(function () { const y = typeof this; return y; }).join());
            console.log(list.map((...rest) => { const n = rest.length; return n; }).join());
            console.log(list.map((x, i, all, more) => { const y = [x, i, all === list, more]; return y.join("-"); }).join());
            console.log(list.map((x, i = 9, { length } = {}) => { const y = x + i + length; return y; }).join());
            console.log(list.map(x => () => { const y = x; return y; }).map(f => { const y = f(); return y; }).join());
            console.log(Array.from(new Set(list), function (x, i) { const y = this.tag + x + i; return y; }, self).join());
            console.log(Array.from({ length: 4 }, (x, i) => { const y = i * i; return y; }).join());
            const sparse = [1, , 3, , 5], log = [];
            sparse.forEach((x, i) => { const y = i; log.push(y); });
            console.log(log.join(), Object.keys(sparse.map(x => { const y = x; return y; })).join());
            console.log(new Proxy(list, {}).map(x => { const y = x + x; return y; }).join());
            class List extends Array {}
            const own = new List(); own.push(3, 1, 2);
            console.log(own.map(x => { const y = x * 2; return y; }) instanceof List);
        """, [
            "ta,tb,tc,td", "undefined,undefined,undefined,undefined", "3,3,3,3",
            "a-0-true-,b-1-true-,c-2-true-,d-3-true-", "a04,b14,c24,d34", "a,b,c,d", "ta0,tb1,tc2,td3",
            "0,1,4,9", "0,2,4 0,2,4", "aa,bb,cc,dd", "true",
        ])

    def test_collections_during_iteration(self):
        self.check("""
            const m = new Map([["a", 1], ["b", 2], ["c", 3], ["d", 4]]), log = [];
            m.forEach((v, k, all) => {
                log.push(k + v + (all === m));
                if (k === "b") { m.delete("a"); m.delete("c"); m.set("e", 5); }
                if (k === "d") m.forEach((w, j) => { log.push("-" + j + w); });
            });
            console.log(log.join());
            const s = new Set([1, 2, 3, 4, 5, 6, 7, 8]), got = [];
            s.forEach(function (v, k) { got.push(v === k ? v : "?", this.x); if (v === 4) { s.clear(); s.add(9); s.add(10); } }, { x: "x" });
            console.log(got.join(""));
            const keys = [0, -0, NaN, 1.5, -1, 2 ** 53, 1e300, Infinity, "0", "NaN", "", "1.5", null, undefined, true];
            for (const count of [3, 8, 9, 15]) {
                const map = new Map(keys.slice(0, count).map((k, i) => [k, i]));
                console.log(map.size, keys.map(k => { const at = map.get(k); return at ?? "."; }).join(" "), map.has(0), map.has("2"));
            }
        """, [
            "a1true,b2true,d4true,-b2,-d4,-e5,e5true", "1x2x3x4x9x10x",
            "2 1 1 2 . . . . . . . . . . . . true false",
            "7 1 1 2 3 4 5 6 7 . . . . . . . true false",
            "8 1 1 2 3 4 5 6 7 8 . . . . . . true false",
            "14 1 1 2 3 4 5 6 7 8 9 10 11 12 13 14 true false",
        ])

    def test_collections_keep_what_only_the_loop_holds(self):
        """Callbacks allocate enough for collections and empty their source."""
        self.entry = self.entry.with_name("held.test.mjs")
        self.entry.write_text("""
            import { test, expect } from "vitest";
            const junk = n => { let last; for (let i = 0; i < n; i++) last = { i, list: [i, "t" + i] }; return last; };
            const fresh = n => Array.from({ length: n }, (_, i) => ({ id: i, inner: { text: "v" + i } }));
            const texts = list => list.map(o => { const t = o.inner.text; return t; }).join();
            const wanted = (n, keep) => Array.from({ length: n }, (_, i) => i).filter(keep).map(i => "v" + i).join();
            test("filter", () => {
                const kept = fresh(900).filter((o, i, all) => { junk(200); all[i] = null; return o.id % 2 === 0; });
                junk(20000);
                expect(texts(kept)).toBe(wanted(900, i => i % 2 === 0));
            });
            test("reduce", () => {
                const out = fresh(900).reduce((m, o, i, all) => { junk(200); all[i] = 0; return { o, before: m.o }; }, {});
                expect(out.o.inner.text + out.before.inner.text).toBe("v899v898");
            });
            test("sort", () => {
                const list = fresh(150); let calls = 0;
                list.sort((a, b) => { junk(200); if (++calls === 40) list.length = 0; return (b.id % 50) - (a.id % 50) || a.id - b.id; });
                expect([list.length, list[0].inner.text, list[149].inner.text]).toEqual([150, "v49", "v100"]);
            });
            test("forEach", () => {
                const map = new Map(fresh(900).map(o => { const key = o.inner; return [key, o]; })), got = [];
                map.forEach((o, key) => { junk(200); map.delete(key); got.push({ inner: key }); });
                expect([map.size, texts(got)]).toEqual([0, wanted(900, () => true)]);
            });
        """)
        run = subprocess.run([ROOT / "bloodjs", "--test", self.entry], cwd=self.entry.parent,
                             env={**os.environ, "PATH": ""}, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("4 passed", run.stdout + run.stderr)

    def test_dates_that_were_set(self):
        self.check("""
            const days = [3, 1, 2].map(n => new Date(n));
            const held = days.slice();
            days.forEach((d, i) => { const x = i; held[x].setTime(d.getTime() * 10); });
            console.log(days.map(d => { const t = d.getTime(); return t; }).join(), held.map(d => { return +d; }).join());
            console.log(days.sort((a, b) => { const d = a - b; return d; }).map(Number).join());
            console.log(days.filter(d => { const big = d > 15; return big; }).length, days.reduce((n, d) => { const t = n + +d; return t; }, 0));
        """, ["30,10,20 30,10,20", "10,20,30", "2 60"])

    def test_call_position_of_later_elements(self):
        self.check(r"""
function other(x) { return x + 1; }
function place(e) { return e.stack.split("\n").filter(l => l.includes("callbacks.mjs")).map(l => /:(\d+:\d+)\)?$/.exec(l)[1]).join(" "); }
for (const at of [1, 2, 3, 5]) {
  try { [1, 2, 3, 4, 5].map(x => { other(other(x)); if (x === at) throw new Error("x"); return x; }); } catch (e) { console.log(place(e)); }
}
let calls = 0;
try { [3, 1, 2, 5, 4].sort((a, b) => { other(a); if (++calls === 4) throw new Error("x"); return a - b; }); } catch (e) { console.log(place(e)); }
""", ["5:73 5:25"] * 4 + ["8:75 8:23"])

    def test_sort_follows_node(self):
        """Comparator calls are visible, so their number and order count."""
        self.check("""
            let seed = 7;
            const random = n => { seed = (seed * 1103515245 + 12345) % 2147483648; return Math.floor(seed / 65536) % n; };
            const shapes = [(n, i) => random(n), (n, i) => i, (n, i) => n - i, (n, i) => i % 9, (n, i) => i < n * 0.8 ? i : random(n),
                (n, i) => i < n / 2 ? i * 2 : i * 2 - n, () => random(3)];
            const orders = [(a, b) => a.key - b.key, (a, b) => b.key - a.key, (a, b) => a.key < b.key, () => random(3) - 1];
            for (const n of [2, 5, 33, 64, 150]) {
                let calls = 0, hash = 7;
                for (const shape of shapes) for (const order of orders) {
                    const list = Array.from({ length: n }, (_, id) => ({ id, key: shape(n, id) }));
                    list.sort((a, b) => { calls++; hash = (hash * 31 + a.id * 7 + b.id) % 1000000007; return order(a, b); });
                    for (const item of list) hash = (hash * 31 + item.id) % 1000000007;
                }
                console.log(n, calls, hash);
            }
            const mixed = [3, undefined, 1, , "2", undefined, , 0], pairs = [];
            mixed.sort((a, b) => { pairs.push(a + "" + b); return a - b; });
            console.log(pairs.join(), JSON.stringify(mixed), 6 in mixed, 5 in mixed);
            console.log([10, 9, 1, "b", undefined, "a", null, true].sort().join());
        """, [
            "2 28 591316931", "5 153 707074776", "33 2172 383950924", "64 4678 191623630", "150 12922 117561355",
            '13,21,23,21,02,01 [0,1,"2",3,null,null,null,null] false true', "1,10,9,a,b,,true,",
        ])


if __name__ == "__main__":
    unittest.main()
