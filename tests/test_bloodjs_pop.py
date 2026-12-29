"""Dense arrays can shrink in a callback. Check aliases and iteration boundaries."""
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ArrayPop(unittest.TestCase):
    def run_js(self, source, success=True):
        result = subprocess.run(
            [ROOT / "bloodjs", "-e", source], check=False, capture_output=True, text=True, timeout=10,
            env={**os.environ, "PATH": ""},
        )
        self.assertEqual(result.returncode, 0 if success else 1, result)
        return result.stdout if success else result.stderr + result.stdout

    def test_return_and_identity(self):
        self.assertEqual(self.run_js("""
            const last = {id: 1};
            const data = [1, last];
            const alias = data;
            console.log(alias.pop() === last, data.length, data.pop(33), alias.pop());
            console.log(data.push(last), alias.pop() === last);
        """), "true 1 1 undefined\n1 true\n")

    def test_callbacks_use_live_length_and_original_iteration_limit(self):
        self.assertEqual(self.run_js("""
            const a = [1, 2, 3, 4];
            console.log(a.reduce((n, value) => { a.pop(); return n + value; }, 0));
            const b = [1, 2, 3, 4];
            console.log(b.filter(value => { b.pop(); return true; }).join(","));
            const c = [1, 2, 3, 4];
            console.log(c.findIndex(value => { c.pop(); return value === undefined; }));
            const d = [1, 2, 3];
            console.log(d.map(value => { d.pop(); d.push(5); return value; }).join(","));
        """), "3\n1,2\n2\n1,2,5\n")
        self.assertEqual(self.run_js("""
            const a = [1, 2, 3];
            const out = a.map(x => a.pop());
            console.log(out.length, out[0], out[1], 2 in out, a.length, a[0]);
        """), "3 3 2 false 1 1\n")

    def test_mutating_comparator_restores_snapshot_and_keeps_appends(self):
        self.assertEqual(self.run_js("""
            const a = [9, 3, 8, 2, 7, 1, 0];
            a.sort((x, y) => { a.pop(); a.pop(); return x - y; });
            console.log(a.join(","));
            const b = [9, 3];
            b.sort((x, y) => { b.pop(); b.push(5, 6); return x - y; });
            console.log(b.join(","));
        """), "0,1,2,3,7,8,9\n3,9,6\n")

    def test_iterators_stop_at_the_live_length(self):
        self.assertEqual(self.run_js("""
            const a = [1, 2, 3];
            const it = a.values();
            console.log(it.next().value);
            a.pop();
            a.pop();
            console.log(it.next().done);
            a.push(9);
            console.log(it.next().done);
            const b = [1, 2, 3, 4];
            for (const n of b) { console.log(n); b.pop(); }
        """), "1\ntrue\ntrue\n1\n2\n")
