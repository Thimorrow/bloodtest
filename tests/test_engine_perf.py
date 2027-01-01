"""Semantic checks for repeated evaluation of the same BloodJS nodes."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class RepeatedEvaluation(unittest.TestCase):
    def compare(self, code, expected):
        for command in [ROOT / "bloodjs", *([NODE] if NODE else [])]:
            with self.subTest(command=command):
                result = subprocess.run([command, "-e", code], capture_output=True, text=True, timeout=10, check=False)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stdout, expected)

    def test_closures_and_nested_defaults(self):
        self.compare("""
            function seed(n) { const extra = n + 1; return extra * 2; }
            function make(n, {a = seed(n), b = a + 1}, [c], d = b + c) {
                const reads = [];
                for (let {x, y = seed(x)} of [{x: n}, {y: 7, x: n + 1}]) {
                    reads.push(() => x + y + d);
                    x++;
                }
                return () => reads[0]() + reads[1]();
            }
            const f = make(1, {}, [5]), g = make(3, {a: 5}, [1]);
            console.log(f(), g(), f());
        """, "36 38 36\n")

    def test_parallel_files_keep_order_and_private_modules(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "counter.ts").write_text("export const state = {count:0};")
            files = [f"case{i:02}.test.ts" for i in range(32)]
            for i, path in enumerate(files):
                (root / path).write_text(
                    'import {state} from "./counter";'
                    f'test("case {i}", () => {{state.count++; console.log("log {i}");'
                    f'expect(state.count).toBe({int(i % 4 != 0)});}});'
                    'test.skip("skipped", () => {});'
                )
            for cli, args, paths in [
                ("bloodjs", ["--test"], files[::-1]),
                ("bloodrun", ["--test"], files),
                ("bloodtest", ["--blood"], ["."]),
            ]:
                with self.subTest(cli=cli):
                    reports = []
                    for flags in ([], ["--serial"]):
                        proc = subprocess.run(
                            [ROOT / cli, *args, *flags, "--json", *paths],
                            cwd=root, capture_output=True, check=False, timeout=15,
                        )
                        self.assertEqual(proc.returncode, 1, proc)
                        reports.append(json.loads(proc.stdout))
                    self.assertEqual(reports[0], reports[1])
                    result = reports[0]
                    self.assertEqual((result["passed"], result["failed"], result["skipped"]), (24, 8, 32))
                    order = list(range(32))
                    if cli == "bloodjs":
                        order.reverse()
                    self.assertEqual([x.split(" > ")[-1] for x in result["logs"]],
                                     [f"log {i}" for i in order])

    def test_serial_bloodjs_runs_files_in_order_with_fresh_globals(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "order").write_text("")
            (root / "state.js").write_text("export const state = {count: 0};")
            for i in range(8):
                previous = "x" * i
                (root / f"{i}.test.js").write_text(f"""
                    import fs from "node:fs";
                    import {{state}} from "./state.js";
                    test("row {i}", () => {{
                        expect(fs.readFileSync("order", "utf8")).toBe("{previous}");
                        fs.appendFileSync("order", "x");
                        expect(++state.count).toBe(1);
                        expect(globalThis.visited).toBe(undefined);
                        globalThis.visited = true;
                        expect({i}).toBe({4 if i == 3 else i});
                    }});
                """)
            proc = subprocess.run(
                [ROOT / "bloodtest", "--blood", "--serial", "--json", "--test-ids", "."],
                cwd=root, capture_output=True, timeout=15,
            )
            self.assertEqual(proc.returncode, 1, proc)
            result = json.loads(proc.stdout)
            self.assertEqual((result["engine"], result["passed"], result["failed"]), ("bloodjs", 7, 1))
            self.assertEqual((root / "order").read_text(), "x" * 8)
            self.assertEqual(
                [(t["titles"], t["status"]) for t in result["tests"]],
                [([f"row {i}"], "failed" if i == 3 else "passed") for i in range(8)],
            )
            self.assertIn("expected 3 toBe 4", result["errors"][0])

    def test_reordered_fields_and_overwrites(self):
        self.compare("""
            let calls = 0;
            function step() { calls++; return calls; }
            function read({x, y = x * 2}) { return x + y; }
            const rows = [{x: 2, y: 1}, {y: 3, x: 4}, {x: 3},
                          {x: step(), x: step(), ...{y: step()}}];
            console.log(rows.map(read).join(","), calls);
            rows[0].x += 7;
            console.log(rows.map(read).join(","));
        """, "3,7,9,5 3\n10,7,9,5\n")

    def test_live_import_and_callback_scope_reuse(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "counter.mjs").write_text("export let n = 0; export function inc() { n++; }")
            (root / "case.mjs").write_text("""
                import {n as count, inc} from "./counter.mjs";
                function run(expected) {
                    const read = () => count;
                    expect(read()).toBe(expected);
                    inc();
                    expect(read()).toBe(expected + 1);
                }
                test("first", () => run(0));
                test("second", () => { const pad = 1; run(pad); });
            """)
            proc = subprocess.run([ROOT / "bloodjs", "--test", "case.mjs"], cwd=root,
                                  capture_output=True, text=True, timeout=10, check=False)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertIn("2 passed", proc.stdout)

    def test_member_hint_rechecks_layout_and_current_value(self):
        self.compare("""
            const get = row => row.n ?? 0;
            const row = {n: 2};
            console.log(get(row), get({x: 1, n: 3}), get({a: 1, b: 2}), get({}));
            row.n = 6;
            console.log(get(row), get({n: 8, x: 1}));
        """, "2 3 0 0\n6 8\n")

    def test_set_growth_preserves_cursor_and_identity(self):
        self.compare("""
            const ref = {}, s = new Set([ref, NaN, -0, 0, NaN]);
            const values = s.values();
            console.log(s.has(ref), s.has({}), s.has(NaN), s.size, values.next().value === ref);
            s.add("a").add("b").add("c").add("d").add(ref).add(-0).add(NaN);
            console.log(s.has(ref), s.has({}), s.has(NaN), s.size, [...values].join(","));
        """, "true false true 3 true\ntrue false true 7 NaN,0,a,b,c,d\n")

    def test_pending_and_immutable_slots(self):
        for code, error in [
            ("function f(a = b, b = 1) {} f(1); f();", "before initialization"),
            ("for (const {x} of [{x: 1}, {x: 2}]) { if (x > 1) x++; }", "Cannot assign"),
        ]:
            with self.subTest(code=code):
                proc = subprocess.run([ROOT / "bloodjs", "-e", code], capture_output=True, text=True, timeout=10, check=False)
                self.assertEqual(proc.returncode, 1, proc)
                self.assertIn(error, proc.stderr)


if __name__ == "__main__":
    unittest.main()
