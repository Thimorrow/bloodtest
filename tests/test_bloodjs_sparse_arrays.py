"""Sparse arrays must preserve observable JS operations under the default budget."""
from pathlib import Path
import subprocess
import unittest


BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class SparseArrays(unittest.TestCase):
    def run_js(self, source, status=0):
        proc = subprocess.run([BINARY, "-e", source], capture_output=True, text=True,
                              timeout=15, env={"PATH": ""})
        self.assertEqual(proc.returncode, status, proc)
        return (proc.stdout + proc.stderr).strip()

    def test_numeric_order_and_boundary(self):
        out = self.run_js("""
            const a = [1,,3];
            a.extra = 4;
            a[4294967295] = 5;
            a[4294967294] = undefined;
            a[9000] = 6;
            Object.defineProperty(a, 8000, {value: 7});
            console.log(a.length, 1 in a, Object.hasOwn(a, 4294967294), a.at(-1));
            console.log(Reflect.ownKeys(a).join());
            console.log(Object.keys({...a}).join());
            console.log(Object.values(a).join());
            console.log(Object.getOwnPropertyDescriptors(a)[8000].value);
            Reflect.defineProperty(a, 'length', {value: 3});
            console.log(a.length, a[4294967295]);
        """)
        self.assertEqual(out.splitlines(), [
            "4294967295 false true undefined",
            "0,2,8000,9000,4294967294,length,extra,4294967295",
            "0,2,9000,4294967294,extra,4294967295", "1,3,6,,4,5", "7", "8001 5"])

    def test_shrink_rollback_and_length_lock(self):
        out = self.run_js("""
            const a = Array(4294967295);
            a[30000] = 1;
            Object.defineProperty(a, 20000, {value: 2, writable:true});
            a[10000] = 3;
            console.log(Reflect.defineProperty(a, "length", {value: 1, writable: false}));
            a[20000] = 4;
            a[7] = 5;
            console.log(a.length, 30000 in a, a[20000], a[10000], a[7]);
            console.log(Reflect.defineProperty(a, 20001, {value: 0}), delete a[7]);
        """)
        self.assertEqual(out.splitlines(), ["false", "20001 false 4 3 5", "false true"])

    def test_live_holes_and_accessors(self):
        out = self.run_js("""
            const a = Array(10000000);
            a[9] = 1;
            a[9999999] = 2;
            const b = a.map((v, i) => {
                if (i === 9) { a[8000] = 3; delete a[9999999]; }
                return v + 1;
            });
            console.log(b.length, Object.keys(b).join(), b.lastIndexOf(4), b.includes(undefined));
            const parent = Object.create(Array.prototype);
            Object.defineProperty(parent, 9999999, {
                get() { return this.saved; }, set(v) { this.saved = v; }
            });
            Object.setPrototypeOf(a, parent);
            a[9999999] = 42;
            console.log(a.at(-1), Object.hasOwn(a, 9999999), a.slice(-2).join());
            const iter = a.values();
            console.log(iter.next().value);
            a.length = 1;
            console.log(iter.next().done);
        """)
        self.assertEqual(out.splitlines(), ["10000000 9,8000 8000 true", "42 false ,42",
                                            "undefined", "true"])

    def test_sparse_results_and_dense_transition(self):
        out = self.run_js("""
            const a = Array(10000000);
            a[9000000] = {n: 7};
            const b = [1].concat(a.slice(), 3);
            const c = structuredClone(b);
            console.log(c.length, c[9000001].n, c[9000001] === a[9000000], c.at(-1));
            console.log(Object.keys(c).join(), c.flat().length);
            a.length = 5;
            a.fill(8);
            a.push(9);
            console.log(a.join(), a.pop(), a.length);
            const d = Array(6000);
            d[5000] = 17;
            const bytes = new Uint8Array(6000);
            bytes.set(d);
            console.log(bytes[5000]);
        """)
        self.assertEqual(out.splitlines(), ["10000002 7 false 3", "0,9000001,10000001 3",
                                            "8,8,8,8,8,9 9 5", "17"])

    def test_sparse_accessor_and_invariants(self):
        out = self.run_js("""
            const a = [];
            Object.defineProperty(a, 100000, {
                get() { return this.saved; }, set(v) { this.saved = v; }, enumerable: true
            });
            a[100000] = 11;
            console.log(a[100000], a.length, a.indexOf(11), Object.values(a).join());
            Object.preventExtensions(a);
            console.log(Reflect.set(a, 5, 1), Reflect.deleteProperty(a, 100000));
            try { Reflect.ownKeys(new Proxy(a, {ownKeys() { return ["length", "saved"]; }})); }
            catch (e) { console.log(e.name); }
            const b = [];
            b[50000] = 2;
            Object.freeze(b);
            console.log(Reflect.set(b, 50000, 4), b[50000], Object.isFrozen(b));
        """)
        self.assertEqual(out.splitlines(), ["11 100001 100000 11,11", "false false",
                                            "TypeError", "false 2 true"])

    def test_retained_values_and_limits(self):
        self.assertEqual(self.run_js("""
            const a = [];
            a[4294967294] = {value: 17};
            let last;
            for (let i = 0; i < 150000; i++) last = {i};
            console.log(a.pop().value, a.length, last.i);
        """), "17 4294967294 149999")
        for code in ("Array(4294967295).fill(1)", "Array(4294967295).find(() => false)"):
            self.assertIn("limit exceeded", self.run_js(code, 1))
        self.assertIn("sentinel", self.run_js("Array(1e8).find(() => {throw Error('sentinel')})", 1))
