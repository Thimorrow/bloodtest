"""Run language fixtures in the interpreter and in the emitted ES module."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Language(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "source.ts"

    def run_cli(self, command, *args, status=0):
        proc = sp.run(
            [ROOT / command, *args], cwd=self.root, env={**os.environ, "PATH": ""},
            capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, code, output):
        self.entry.write_text(code)
        self.assertEqual(self.run_cli("bloodrun", self.entry), output)
        self.run_cli("bloodpack", self.entry, "-o", "bundle.mjs")
        if NODE:
            self.assertEqual(self.run_cli(NODE, "bundle.mjs"), output)

    def test_loops_and_live_iterator_consumers(self):
        self.compare("""
            const m = new Map([["a", 1], ["b", 2], ["a", 3]]);
            const it = m.values(), snapshots = [];
            for (const n of it) { snapshots.push(() => n); break; }
            m.set("b", 4).set("c", 5);
            console.log(snapshots[0](), Array.from(it, x => x * 2).join(","), [...it].length);
            const pairs = [];
            for (const [k,v] of new Map(m.entries())) {
                if (v === 4) continue;
                pairs.push(k + v);
            }
            console.log(pairs.join(","), [...m.keys()].join(","), [...new Set("aba")].join(""));
            const s = new Set([1, 2]);
            for (const x of s) { if (x === 1) s.add(3); }
            console.log(Array.from(s.entries(), ([a,b]) => a+b).join(","));
        """, "3 8,10 0\na3,c5 a,b,c ab\n2,4,6\n")

    def test_nullish_access_and_short_circuit(self):
        self.compare("""
            const x = null, obj = { key: { read(n = 4) { return n; } } };
            type Key = typeof obj["key"];
            let calls = 0;
            function side() { calls++; return "key"; }
            console.log(x?.[side()].read(1), x?.read(side()), obj.unknown?.(side()), calls);
            console.log(obj?.[side()].read?.(), calls, (false || 0) ?? 9, null ?? (1 && 3));
            console.log(void side(), calls);
        """, "undefined undefined undefined 0\n4 1 0 3\nundefined 2\n")
        for code in (
            "(null?.x).y", "null?.a.b = 1", "a?.b++", "a?.", "true && 1 ?? 2",
            "null ?? true || false", "null ?? 2 && 1", "true || false ?? 3",
        ):
            with self.subTest(code=code):
                self.run_cli("bloodjs", "-e", code, status=1)

    def test_bindings_assignment_and_cleanup(self):
        (self.root / "lib.ts").write_text("export const n = 4, extra = n + 2;")
        self.compare("""
            import { n, extra } from "./lib";
            let calls = 0, events = "";
            const obj = { n, extra };
            function target() { calls++; return obj; }
            target()["n"] += extra;
            const { n: count, other = count } = obj;
            function run({ n: value }, delta = extra) {
                try { throw { value }; }
                catch (err) { events += "c"; return err.value + delta; }
                finally { events += "f"; }
            }
            console.log(calls, count, other, run({ ...obj, n: 1 }), events);
            function pick() { try { return 1; } finally { return 2; } }
            console.log(pick());
        """, "1 10 10 7 cf\n2\n")
        for code in ("const a=1,a=2", "let a=b,b=2", "for(const a of a){}", "const {a,b=a}={a:1}; a=2"):
            with self.subTest(code=code):
                self.run_cli("bloodjs", "-e", code, status=1)

    def test_search_callbacks_stop_and_flat_map_flattens_once(self):
        self.compare("""
            let calls = 0;
            const a = [1,2,3], predicate = x => { calls++; return x === 2; };
            console.log(a.some(predicate), calls, a.find(predicate), calls, a.findIndex(predicate), calls);
            console.log(a.every(predicate), calls, [].every(predicate), [].some(predicate));
            console.log(a.flatMap(x => x === 1 ? [] : [x, x+1]).join(","));
        """, "true 2 2 4 1 6\nfalse 7 true false\n2,3,3,4\n")

    def test_large_scopes_and_objects(self):
        names = [f"name{i}" for i in range(45)]
        decl = ",".join(f"{key}={i}" for i, key in enumerate(names))
        self.compare("let " + decl + "; const obj={" + ",".join(names) + "};" + """
            function inner() { let name0 = name44; name11 += name0; }
            inner();
            obj.name15 += 1;
            console.log(name0, name11, obj.name15, ({...obj}).name44);
        """, "0 55 16 44\n")

    def test_default_parameter_scope(self):
        self.compare("""
            const name = "outside";
            function f(getName = () => name) { const name = "inside"; return getName(); }
            console.log(f());
            const [a, b = 6] = new Set([5]);
            console.log(a, b);
        """, "outside\n5 6\n")
        self.run_cli("bloodjs", "-e", "function f(a = b, b = 1) {} f();", status=1)

    def test_shared_heap_and_comparison_cycles(self):
        self.entry.write_text("""
            const stored = new Map(), handles = [];
            test("save", () => {
                const a = { x: 1 };
                stored.set(a, { n: 4 });
                handles.push(() => stored.get(a).n);
            });
            test("temporary", () => { const temp = [1,2]; expect(temp).toHaveLength(2); });
            test("restore", () => { expect(handles[0]()).toBe(4); });
            test("cycles", () => {
                const x = {}, y = {};
                x.self = x; y.self = y;
                expect(x).toStrictEqual(y);
                expect(x).not.toEqual({ self: x });
                const a = new Map([[x, 1], [y, 2]]), b = new Map([[y, 2], [x, 1]]);
                expect(a).toEqual(b);
                b.set(x, 2);
                expect(a).not.toEqual(b);
                a.set(a, a);
                expect(a).not.toEqual(new Map([[x, 1], [y, 2]]).set(a, a));
            });
            test("runtime fault", () => {
                try { unsupported(); } catch { } finally { return 1; }
            });
        """)
        report = json.loads(self.run_cli("bloodjs", "--test", "--json", self.entry, status=1))
        self.assertEqual((report["passed"], report["failed"]), (4, 1), report)
        self.assertIn("Undefined name 'unsupported'", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
