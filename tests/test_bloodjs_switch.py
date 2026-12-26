"""One lexical environment for all labels and statements of a JS switch."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class SwitchScope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "entry.mjs"
        self.bundle = self.root / "bundle.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, self.entry).stdout, expected)
        self.cli(ROOT / "bloodjs", "--check", self.entry)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(ROOT / tool, self.entry).stdout, expected)
        self.cli(ROOT / "bloodpack", self.entry, "-o", self.bundle)
        if NODE:
            self.assertEqual(self.cli(NODE, self.bundle).stdout, expected)

    def test_contextual_of_as_loop_binding(self):
        self.compare("""
            const of = [1, 2];
            for (const of of [3, 4]) console.log(of);
            console.log(of.length);
        """, "3\n4\n2\n")

    def test_labeled_loop_control_across_switch_and_finally(self):
        self.compare("""
            let result = "";
            outer: for (let i = 0; i < 4; i++) {
                for (const n of [1, 2]) {
                    try {
                        switch (i) {
                            case 0: continue outer;
                            case 2: break outer;
                            default: result += n;
                        }
                    } finally { result += "!"; }
                }
            }
            let j = 0;
            again: do { j++; if (j < 2) continue again; break again; } while (true);
            console.log(result, j);
        """, "!1!2!! 2\n")

    def test_labels_are_local_to_a_loop_and_function(self):
        for source in [
            "a: while (true) { break b; }",
            "a: while (true) { a: for (;;) break; }",
            "a: while (true) { function f() { while (true) break a; } }",
            "a: for (;;) { const f = () => { while (true) continue a; }; }",
        ]:
            with self.subTest(source=source):
                self.entry.write_text(source)
                self.cli(ROOT / "bloodjs", "--check", self.entry, status=1)
                if NODE:
                    self.cli(NODE, "--check", self.entry, status=1)

    def test_outer_discriminant_destructuring_and_fallthrough(self):
        (self.root / "dep.mjs").write_text("export const choice = 1, total = 90;")
        self.compare("""
            import {choice, total} from "./dep.mjs";
            switch (choice) {
                case 1:
                    const {data: {id: choice, values}} = {data: {id: 5, values: [2]}};
                    let [first, second = choice] = values, total = first;
                case 2:
                    total += second;
                    console.log(choice, total, first, second);
                    break;
                default: throw new Error("unreachable");
            }
            console.log(choice, total, typeof first, typeof values);
        """, "5 7 2 5\n1 90 undefined undefined\n")

    def test_label_order_default_and_explicit_blocks(self):
        self.compare("""
            const events = [];
            function label(n) { events.push(n); return n; }
            function run(n) {
                switch (n) {
                    case label(1): { const x = 10; events.push(x); }
                    default: let x = 20; events.push(x);
                    case label(2): { let x = 30; events.push(x); }
                    case label(3): var saved = n;
                }
                return saved;
            }
            switch (1) {}
            console.log(run(1), run(2), run(4), events.join());
            switch (0) { case 1: var skipped = 1; }
            console.log(skipped);
        """, "1 2 4 1,10,20,30,1,2,30,1,2,3,20,30\nundefined\n")

    def test_namespace_shadowed_only_inside_the_switch(self):
        self.compare("""
            import * as path from "node:path";
            switch (path.sep) {
                case "/": const path = {value: 42}; console.log(path.value); break;
            }
            console.log(path.sep);
        """, "42\n/\n")

    def test_tdz_in_labels_skipped_initializers_and_closures(self):
        (self.root / "dep.mjs").write_text("export const x = 1;")
        self.compare("""
            import {x} from "./dep.mjs";
            function run(n) {
                switch (n) {
                    case 0: const {x} = {x: 2}; break;
                    case 1: return x;
                    case 2: return typeof x;
                    case 3: x = 3; break;
                    case 4: x++; break;
                    case 5: return () => x;
                    case 6: let y = y;
                }
            }
            try { switch (x) { case x: break; default: let x; } }
            catch (e) { console.log(e.name); }
            for (let i = 1; i <= 6; i++) {
                try { const f = run(i); if (f) f(); }
                catch (e) { console.log(i, e.name); }
            }
            try { switch (x) { case 1: const x = 2; x = 3; } }
            catch (e) { console.log(e.name, x); }
        """, "ReferenceError\n" + "".join(f"{i} ReferenceError\n" for i in range(1, 7)) + "TypeError 1\n")

    def test_nested_switch_break_continue_return_and_fresh_closures(self):
        self.compare("""
            function run() {
                const fns = [];
                for (let i = 0; i < 4; i++) {
                    switch (i) {
                        case 3: return fns;
                        default:
                            let n = i;
                            fns.push(() => n);
                            switch (n) {
                                case 1: const n = 8; fns.push(() => n); continue;
                                default: break;
                            }
                            n += 10;
                            break;
                    }
                    fns.push(() => -1);
                }
            }
            console.log(run().map(f => f()).join());
        """, "10,-1,1,8,12,-1\n")

    def test_early_errors_even_in_unreached_cases(self):
        for body, error in (
            ("case 1: let x; case 2: const x = 2;", "Duplicate declaration 'x'"),
            ("case 1: const {a: [x]} = obj; default: let [x] = [];", "Duplicate declaration 'x'"),
            ("case 1: {var x;} case 2: const x = 1;", "Duplicate declaration 'x'"),
            ("default: break; default: break;", "Expected case or unique default"),
            ("case 1: if (true) const x = 2;", "Expected a block"),
        ):
            with self.subTest(body=body):
                self.entry.write_text('console.log("ran"); switch (0) {' + body + '}')
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, "--check", self.entry, status=1).stderr)
                for args in (("bloodjs", "--check", self.entry), ("bloodjs", self.entry),
                             ("bloodpack", self.entry, "-o", self.bundle)):
                    result = self.cli(ROOT / args[0], *args[1:], status=1)
                    self.assertIn(error, result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_uncaught_tdz_propagates(self):
        self.entry.write_text("switch (1) { case 0: let x; case 1: console.log(x); }")
        self.cli(ROOT / "bloodjs", "--check", self.entry)
        for tool in ("bloodjs", "bloodrun"):
            result = self.cli(ROOT / tool, self.entry, status=1)
            self.assertIn("before initialization", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_typescript_bindings_and_catchable_tdz(self):
        entry = self.root / "switch.test.ts"
        entry.write_text("""
            import {test, expect} from "vitest";
            function run(n: number) {
                switch (n) {
                    case 1:
                        const {n: value, other = 3}: {n: number, other?: number} = {n};
                        let sum: number = value + other;
                    default: return sum;
                }
            }
            test("fallthrough", () => expect(run(1)).toBe(4));
            test("uninitialized", () => {
                let error;
                try { run(0); } catch (e) { error = e; }
                expect(error instanceof ReferenceError).toBe(true);
            });
        """)
        data = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", entry).stdout)
        self.assertEqual((data["engine"], data["passed"], data["failed"], data["skipped"]),
                         ("bloodjs", 2, 0, 0), data)

    def test_generator_keeps_case_binding(self):
        self.entry.write_text("""
            import {test, expect} from "vitest";
            function* f() { switch (1) { case 1: const x = 2; try { yield x; } finally { yield x + 1; } } }
            test("case binding", () => expect([...f()]).toEqual([2, 3]));
        """)
        data = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", self.entry).stdout)
        self.assertEqual((data["passed"], data["failed"], data["skipped"]), (1, 0, 0), data)

    def test_unsupported_suspension_is_explicit(self):
        for source, message in (
            ("function* f() { switch (1) { case yield 1: break; } }",
             "Unsupported yield inside 'case'"),
            ("""async function f() { switch (1) { case 1: const x = await Promise.resolve(2); } }
                test("async", async () => { await f(); });""", "Unsupported async statement 'switch'"),
        ):
            with self.subTest(source=source):
                self.entry.write_text('import {test} from "vitest";\n' + source)
                proc = self.cli(ROOT / "bloodjs", "--test", "--json", self.entry, status=1)
                data = json.loads(proc.stdout)
                self.assertEqual((data["passed"], data["failed"]), (0, 1), data)
                self.assertIn(message, data["errors"][0])

    def test_package_assertion_failure_and_repair(self):
        package = self.root / "node_modules" / "decode"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"main":"index.cjs"}')
        self.entry.write_text("""
            import {test} from "node:test";
            import assert from "node:assert/strict";
            import decode from "decode";
            test("value", () => assert.equal(decode({kind: 1, value: 42}), 42));
            test("missing", () => assert.equal(decode({kind: 0}), -1));
        """)
        for offset in (0, 1, 0):
            (package / "index.cjs").write_text("""
                module.exports = function decode(token) {
                    switch (token.kind) {
                        case 1: const {value} = token; return value + OFFSET;
                        default: return -1;
                    }
                };
            """.replace("OFFSET", str(offset)))
            if NODE:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", self.entry, status=offset).stdout
                self.assertIn(f"# pass {2 - offset}\n", tap)
                self.assertIn(f"# fail {offset}\n", tap)
            proc = self.cli(ROOT / "bloodjs", "--test", "--json", self.entry, status=offset)
            data = json.loads(proc.stdout)
            self.assertEqual((data["engine"], data["passed"], data["failed"], data["skipped"]),
                             ("bloodjs", 2 - offset, offset, 0), data)
            if offset:
                self.assertIn("value", data["errors"][0])


if __name__ == "__main__":
    unittest.main()
