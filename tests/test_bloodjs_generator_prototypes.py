"""Generator intrinsic identity, descriptors and receiver checks against Node."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GeneratorPrototypes(unittest.TestCase):
    def compare(self, source, failure=False):
        with tempfile.TemporaryDirectory() as tmp:
            entry = Path(tmp) / "case.mjs"
            entry.write_text(source)
            outputs = []
            for executable in (shutil.which("node"), ROOT / "bloodjs"):
                proc = subprocess.run([executable, entry], cwd=tmp, env={"PATH": "", "HOME": tmp},
                                      capture_output=True, text=True, timeout=10)
                if failure:
                    self.assertNotEqual(proc.returncode, 0, proc)
                    self.assertIn("TypeError", proc.stderr, proc)
                else:
                    self.assertEqual(proc.returncode, 0, proc)
                    self.assertTrue(proc.stdout, proc)
                    outputs.append(proc.stdout)
            if not failure:
                self.assertEqual(*outputs)

    def test_intrinsics(self):
        self.compare("""
            function* sync() { yield 1 }
            async function* deferred() { yield 2 }
            const parent = Object.getPrototypeOf;
            function describe(obj, key) {
                const d = Object.getOwnPropertyDescriptor(obj, key);
                console.log(typeof d.value, d.writable, d.enumerable, d.configurable);
            }
            for (const f of [sync, deferred]) {
                const fp = parent(f), ctor = fp.constructor, gp = fp.prototype;
                const iter = f();
                console.log(parent(ctor) === Function, ctor.prototype === fp,
                            parent(fp) === Function.prototype, gp.constructor === fp,
                            parent(iter) === f.prototype, parent(f.prototype) === gp,
                            iter instanceof f, f instanceof ctor);
                console.log(f[Symbol.toStringTag], iter[Symbol.toStringTag],
                            Object.prototype.toString.call(f), Object.prototype.toString.call(iter));
                describe(f, 'prototype');
                describe(fp, 'prototype');
                for (const proto of [fp, gp]) {
                    describe(proto, 'constructor');
                    describe(proto, Symbol.toStringTag);
                }
                for (const key of ['next', 'return', 'throw']) {
                    describe(gp, key);
                    console.log(iter[key] === gp[key], gp[key].name, gp[key].length);
                }
            }
        """)

    def test_dispatch(self):
        self.compare("""
            function* gen() { yield 4 }
            async function* agen() { yield 5 }
            for (const f of [gen, agen]) {
                const a = f(), b = f(), next = a.next;
                f.prototype.next = function() { return this === a ? 7 : 8 };
                console.log(a.next(), b.next(), (await next.call(a)).value);
                delete f.prototype.next;
                console.log((await b.next()).value);
                f.prototype = null;
                console.log(Object.getPrototypeOf(f()) === Object.getPrototypeOf(f).prototype);
            }
        """)

    def test_invalid_receivers(self):
        self.compare("""
            function* gen() {}
            async function* agen() {}
            for (const key of ['next', 'return', 'throw']) {
                try { gen()[key].call(agen()) } catch (e) { console.log(key, e.name) }
                const result = agen()[key].call(gen());
                console.log(result instanceof Promise);
                try { await result } catch (e) { console.log(key, e.name) }
            }
        """)
        self.compare("function* gen() {}\ngen().next.call({});", failure=True)
        self.compare("async function* gen() {}\nawait gen().next.call({});", failure=True)


if __name__ == "__main__":
    unittest.main()
