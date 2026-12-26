"""Scope reuse must preserve bindings captured by live closures."""

import json
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodjs"


class Frames(unittest.TestCase):
    def evaluate(self, code, expected):
        p = sp.run([BIN, "-e", code], capture_output=True, text=True, check=False, timeout=15)
        self.assertEqual(p.returncode, 0, p)
        self.assertEqual(p.stdout, expected)

    def test_numeric_loop_and_short_lived_calls(self):
        self.evaluate("""
            function next(i) { const j = i + 1; return j; }
            let n = 0;
            for (let i = 0; i < 80000; i++) {
                const value = next(i);
                n += value;
            }
            console.log(n);
        """, "3200040000\n")

    def test_capture_survives_reuse_and_exceptions(self):
        self.evaluate("""
            const all = [];
            function save(n) {
                let v = n;
                if (n % 1000 === 0) all.push(() => { v++; return v; });
                if (n % 2 === 0) throw n;
            }
            for (let i = 0; i < 5000; i++) {
                try { save(i); } catch (e) { if (e !== i) throw "wrong"; }
            }
            for (const n of [6,7,8]) {
                let k = n * 2;
                all.push(() => k);
            }
            console.log(all.map(f => f()).join(","));
            console.log(all.map(f => f()).join(","));
        """, "1,1001,2001,3001,4001,12,14,16\n2,1002,2002,3002,4002,12,14,16\n")

    def test_old_for_let_bindings(self):
        self.evaluate("""
            const terms = [];
            for (let i = 0; i < 6; i++) {
                if (i === 3) continue;
                if (i % 2 === 0) terms.push(() => i);
            }
            function keep(fn) { terms.push(fn); return 42; }
            for (let j = keep(() => j); j === 42; j++) { j += 3; }
            console.log(terms.map(f => f()).join(","));
        """, "0,2,4,42\n")

    def test_across_test_boundaries_and_budget(self):
        with TemporaryDirectory() as root:
            entry = Path(root) / "scope.test.js"
            entry.write_text("""
                const readers = [];
                test("remember", () => {
                    let x = 1;
                    readers.push(() => { x += 2; return x; });
                });
                test("spin", () => { while (true) {} });
                test("remembered", () => expect(readers[0]()).toBe(3));
            """)
            p = sp.run([BIN, "--test", "--json", entry], capture_output=True,
                       text=True, check=False, timeout=15)
            self.assertEqual(p.returncode, 1, p)
            r = json.loads(p.stdout)
            self.assertEqual((r["passed"], r["failed"], r["skipped"]), (2, 1, 0), r)
            self.assertIn("execution limit", r["errors"][0])


if __name__ == "__main__":
    unittest.main()
