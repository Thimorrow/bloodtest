"""Receiver semantics shared by ordinary calls and framework callbacks."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class BloodJSFunctions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "PATH": "", "HOME": str(self.root)}

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env=self.env, text=True, capture_output=True,
            check=False, timeout=12,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def test_bind_reads_live_descriptors_in_order(self):
        (self.root / "case.mjs").write_text("""
            function f(a, b, c) { return this.n + a + b + c; }
            const one = f.bind({ n: 1 }, 2);
            const two = one.bind(null, 3);
            console.log(one.name, one.length, two.name, two.length, two(4));
            const log = [];
            Object.defineProperty(f, "length", {get() {
                log.push("length");
                Object.setPrototypeOf(f, null);
                Object.defineProperty(f, "name", {get() {
                    log.push("name");
                    return "changed";
                }});
                return 4.5;
            }});
            const b = f.bind(null, 42);
            console.log(log.join(","), b.name, b.length, Object.getPrototypeOf(b) === Function.prototype);
            console.log(Reflect.ownKeys(b).join(","));
            for (const key of ["name", "length"]) {
                const d = Object.getOwnPropertyDescriptor(b, key);
                console.log(d.writable, d.enumerable, d.configurable);
            }
            function g(x) {}
            delete g.length;
            Object.defineProperty(g, "name", {value: "custom"});
            console.log(g.bind().name, g.bind().length);
        """)
        expected = ("bound f 2 bound bound f 1 10\nlength,name bound changed 3 true\n"
                    "length,name\nfalse false true\nfalse false true\nbound custom 0\n")
        self.assertEqual(self.cli(ROOT / "bloodjs", "case.mjs"), expected)
        if node := shutil.which("node"):
            self.assertEqual(self.cli(node, "case.mjs"), expected)

    def test_receivers_defaults_recursion_and_captured_arrows(self):
        (self.root / "source.mjs").write_text("""
            export const recurse = 17;
            export function get() { return this; }
        """)
        (self.root / "case.mjs").write_text("""
            import { recurse, get } from "./source.mjs";
            const sum = function recurse(n) {
              return n === 0 ? 0 : n + recurse(n - 1);
            };
            const box = {
              n: 3, get,
              add(x = this.n) { this.n += x; return this.n; },
              read: function () { return () => this.n; },
              top: () => this,
            };
            console.log(recurse, sum(4), box.get() === box, get() === undefined);
            console.log(box.add(), box["add"](2), box.top() === undefined);
            const other = { n: 9, add: box.add, read: box.read() };
            console.log(other.add(), other.read(), box.n);
            let calls = 0;
            const key = () => { calls++; return "get"; };
            console.log(box[key()]() === box, box?.get?.() === box, calls);
            console.log((function (x) { return x * 2; })(8));
        """)
        expected = "17 10 true true\n6 8 true\n18 8 8\ntrue true 1\n16\n"
        self.assertEqual(self.cli(ROOT / "bloodjs", "case.mjs"), expected)
        self.cli(ROOT / "bloodpack", "case.mjs", "-o", "packed.mjs")
        node = shutil.which("node")
        if node:
            self.assertEqual(self.cli(node, "case.mjs"), expected)
            self.assertEqual(self.cli(node, "packed.mjs"), expected)

    def test_async_functions_and_invalid_callbacks(self):
        path = self.root / "case.test.ts"
        path.write_text("""
            import * as check from "node:assert/strict";
            const item = { n: 3, f: function (check: number) { return check + this.n; } };
            test("ordinary", function () { check.equal(item.f(2), 5); });
            test("async", async function () {
              check.equal(await Promise.resolve(7), 7);
            });
            test("reject", async function () { await Promise.reject("denied"); });
        """)
        report = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", path, status=1))
        self.assertEqual((report["passed"], report["failed"]), (2, 1), report)
        self.assertIn("denied", report["errors"][0])
        self.assertEqual(self.cli(ROOT / "bloodjs", "-e",
                                  "(async function () { return 4; })().then(n => console.log(n))"), "4\n")
        for bad in ["this = 5", "(async function () { throw Error('detached'); })()",
                    "(function (a) { const a = 3; })(2)",
                    "[2,1].sort(async function (x,y) { return x - y; })"]:
            with self.subTest(bad=bad):
                self.cli(ROOT / "bloodjs", "-e", bad, status=1)


if __name__ == "__main__":
    unittest.main()
