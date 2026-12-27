"""Object assignment in BloodJS. Set BLOODTEST_RUNNERS for Vitest comparisons."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")


class ObjectAssignment(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        if RUNNERS and NODE:
            (self.root / "node_modules").symlink_to(Path(RUNNERS).resolve() / "node_modules")

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source, encoding="utf-8")
        for binary in (NODE, ROOT / "bloodjs", ROOT / "bloodrun"):
            if binary:
                with self.subTest(binary=binary):
                    self.assertEqual(self.cli(binary, entry).stdout, expected)

    def check(self, source, passed, errors=()):
        case = self.root / "pattern.test.js"
        case.write_text('import { test, expect } from "vitest";\n' + source, encoding="utf-8")
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = self.cli(ROOT / binary, mode, "--json", case, status=int(bool(errors)))
                report = json.loads(proc.stdout)
                self.assertEqual(
                    [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                    ["bloodjs", 1, passed, len(errors), 0], report,
                )
                self.assertEqual(len(report["errors"]), len(errors), report)
                for message, expected in zip(report["errors"], errors):
                    self.assertIn(expected, message)
        if RUNNERS and NODE:
            proc = subprocess.run(
                [NODE, "node_modules/vitest/vitest.mjs", "run", "--no-cache",
                 "--reporter=json", "--outputFile=report.json", case.name],
                cwd=self.root, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, int(bool(errors)), proc)
            report = json.loads((self.root / "report.json").read_text())
            self.assertEqual(
                [report[k] for k in ("numPassedTests", "numFailedTests", "numPendingTests", "numTodoTests")],
                [passed, len(errors), 0, 0], report,
            )

    def test_existing_bindings_defaults_and_result_identity(self):
        self.compare("""
            let x = 10, y = 11, missing = 12, rest;
            const source = {x: 4, other: 0, child: {n: 9}, extra: "kept"};
            const obj = {};
            function update() {
                const result = ({x, other: y = 42, missing, child: {n: obj.n}, ...rest} = source);
                return result === source;
            }
            console.log(update(), x, y, typeof missing, obj.n, Object.keys(rest).join(), rest.extra);
            ({x, other: x, absent: y = x + 7} = source);
            console.log(x, y);
            let word;
            ({"a-b": word, 2: obj[0]} = {"a-b": "ok", 2: 8});
            console.log(word, obj[0]);
            ({missing = 5, x = 6} = {x: null});
            console.log(missing, x);
            const literal = {x: y = 17};
            const {x: fresh} = literal;
            console.log(y, fresh);
        """, "true 4 0 undefined 9 extra kept\n0 7\nok 8\n5 null\n17 17\n")

    def test_receiver_before_getter_and_sequential_writes(self):
        self.compare("""
            const events = [];
            let i = 0;
            const source = {
                get next() { events.push("get"); return undefined; },
                later: 1
            };
            const box = {set value(v) { events.push("set"); source.later = v; }};
            function rhs() { events.push("rhs"); return source; }
            function key() { events.push("key"); return "next"; }
            function dest() { events.push("dest"); return box; }
            function fallback() { events.push("default"); return 7; }
            const values = [];
            ({[key()]: dest().value = fallback(), later: values[i++], later: values[i++]} = rhs());
            console.log(events.join(), values.join(), i);
        """, "rhs,key,dest,get,default,set 7,7 2\n")

    def test_await_in_helper_returns_source_and_delays_target_evaluation(self):
        self.check("""
            test("suspension", async () => {
                let x, missing = 5;
                const src = {x: 7, y: 8};
                const before = {}, after = {};
                let dest = before;
                const order = [];
                async function fetchPair() {
                    order.push("source");
                    await Promise.resolve();
                    order.push("resume");
                    dest = after;
                    return src;
                }
                function key() { order.push("key"); return "saved"; }
                async function update() {
                    const result = ({x, y: dest[key()], missing} = await fetchPair());
                    order.push("done");
                    return result;
                }
                const pending = update();
                expect(order).toEqual(["source"]);
                expect(missing).toBe(5);
                expect(await pending).toBe(src);
                expect(order).toEqual(["source", "resume", "key", "done"]);
                expect(x).toBe(7);
                expect(missing).toBeUndefined();
                expect(before.saved).toBeUndefined();
                expect(after.saved).toBe(8);
            });
            test("rejection leaves targets untouched", async () => {
                let x = 1, reads = 0;
                const reason = new Error("failed source");
                function dest() { reads++; return {}; }
                async function update() {
                    ({x, y: dest().n} = await Promise.reject(reason));
                }
                await expect(update()).rejects.toBe(reason);
                expect(x).toBe(1);
                expect(reads).toBe(0);
            });
        """, 2)

    def test_awaited_setup_updates_closed_over_bindings(self):
        self.check("""
            import {beforeAll} from "vitest";
            let x, alias, missing = 10;
            const state = {};
            async function helper() {
                await Promise.resolve();
                return {x: 4, original: 8, label: "ready"};
            }
            beforeAll(async () => {
                ({x, original: alias, label: state.name, missing} = await helper());
            });
            test("setup", () => {
                expect([x, alias, state.name]).toEqual([4, 8, "ready"]);
                expect(missing).toBeUndefined();
            });
            test("still shared", () => expect(x + alias).toBe(12));
        """, 2)

    def test_abrupt_completion_preserves_earlier_writes(self):
        self.check("""
            test("const assignment", async () => {
                const fixed = 3;
                let x = 1, last = 0;
                async function update() {
                    ({x, fixed, last} = await Promise.resolve({x: 2, fixed: 4, last: 5}));
                }
                let problem;
                try { await update(); } catch (e) { problem = e; }
                expect(problem instanceof TypeError).toBe(true);
                expect([x, fixed, last]).toEqual([2, 3, 0]);
            });
            test("nullish", () => {
                let x = 1;
                expect(() => ({} = null)).toThrow();
                expect(() => ({x} = undefined)).toThrow();
                expect(x).toBe(1);
            });
            test("uncaught const", () => { const fixed = 1; ({fixed} = {fixed: 2}); });
        """, 2, ("Cannot assign to 'fixed'",))

    def test_awaited_assignment_failure_and_repair(self):
        for value in (42, 43, 42):
            (self.root / "helper.js").write_text(
                "export async function helper() { await Promise.resolve(); return {x: " +
                str(value) + "}; }", encoding="utf-8",
            )
            self.check("""
                import {helper} from "./helper.js";
                let x;
                async function read() { ({ x } = await helper()); }
                test("assigned value", async () => {
                    await read();
                    expect(x).toBe(42);
                });
            """, int(value == 42), () if value == 42 else ("expected 43 toBe 42",))

    def test_invalid_targets_fail_during_parse(self):
        for expression in (
            "({x: 1} = obj)", "({x: get()} = obj)", "({x: a?.b} = obj)",
            "({x() {}} = obj)", "({x: a + b} = obj)", "({x} += obj)",
            "({x}) = obj", "({x = 1})", "({...x, y} = obj)", "({...x,} = obj)",
        ):
            with self.subTest(expression=expression):
                source = "if (false) { " + expression + "; }"
                proc = self.cli(ROOT / "bloodjs", "-e", source, status=1)
                self.assertIn("<eval>:1:", proc.stderr)
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, "--input-type=module", "-e", source, status=1).stderr)


if __name__ == "__main__":
    unittest.main()
