"""Post-test loops in BloodJS and the BloodPack JavaScript emitter."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class DoWhile(unittest.TestCase):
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

    def compare(self, source, expected, *, emit=True):
        self.entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, self.entry).stdout, expected)
        self.cli(ROOT / "bloodjs", "--check", self.entry)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(ROOT / tool, self.entry).stdout, expected)
        if emit:
            self.cli(ROOT / "bloodpack", self.entry, "-o", self.bundle)
            if NODE:
                self.assertEqual(self.cli(NODE, self.bundle).stdout, expected)

    def report(self, source, passed, error=None):
        entry = self.root / "case.test.ts"
        entry.write_text('import {test, expect} from "vitest";\n' + source)
        result = self.cli(ROOT / "bloodjs", "--test", "--json", entry, status=int(error is not None))
        data = json.loads(result.stdout)
        self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, passed, int(error is not None), 0], data)
        if error:
            self.assertIn(error, data["errors"][0], data)

    def test_first_body_empty_body_and_semicolon_insertion(self):
        self.compare("""
            let n = 5, empty = 0;
            do n++; while (n < 2) console.log(n);
            do ; while (++empty < 3)
            if (true) do n++; while (false) else n = 0;
            do do n++; while (false) while (false)
            do { n++ } while (0)
            console.log(n, empty);
            function once() { do return 42; while (false) }
            console.log(once());
        """, "6\n9 3\n42\n")

    def test_condition_runs_on_continue_but_not_break_or_return(self):
        self.compare("""
            const events = [];
            function check(n) { events.push("test" + n); return n < 4; }
            function run(stop) {
                let n = 0;
                do {
                    events.push(++n);
                    if (n < 3) continue;
                    if (stop === "break") break;
                    if (stop === "return") return -n;
                } while (check(n));
                return n;
            }
            console.log(run("break"), run("return"), run("normal"));
            console.log(events.join());
        """, "3 -3 4\n1,test1,2,test2,3,1,test1,2,test2,3,1,test1,2,test2,3,test3,4,test4\n")

    def test_nested_switch_finally_and_per_iteration_scopes(self):
        self.compare("""
            let i = 0;
            const captures = [], events = [];
            do {
                const outer = ++i;
                let j = 0;
                do {
                    const inner = ++j;
                    captures.push(() => outer * 10 + inner);
                    try {
                        switch (inner) {
                            case 1: continue;
                            case 2: break;
                        }
                        break;
                    } finally { events.push(inner); }
                } while (j < 4);
                if (i === 2) break;
            } while (true);
            console.log(captures.map(f => f()).join(), events.join(), i);
        """, "11,12,21,22 1,2,1,2 2\n")

    def test_regex_template_and_property_named_do(self):
        self.compare("""
            let n = 0;
            do /abc/.test("abc") && n++; while (false) /x/.test("x") && n++;
            do `value ${n++}`; while (false);
            const obj = {do: 8, while: () => 10};
            console.log(n, obj.do / 2, obj.while() / 2);
        """, "3 4 5\n")

    def test_scope_and_condition_exceptions(self):
        (self.root / "limit.mjs").write_text("export const limit = 3;")
        self.compare("""
            import {limit} from "./limit.mjs";
            let n = 0;
            do { const limit = 1; n += limit; } while (n < limit);
            function fail() { throw new Error("condition"); }
            try { do { n++; continue; } while (fail()); }
            catch (e) { console.log(n, e.message); }
            do { break; } while (fail());
            do var saved = n; while (false)
            console.log(saved);
        """, "4 condition\n4\n")

    def test_generator_resumes_at_the_condition(self):
        self.compare("""
            function* values() {
                let n = 0, checks = 0;
                do {
                    yield ++n;
                    if (n === 3) break;
                    continue;
                } while (++checks < 5);
                return checks;
            }
            const it = values();
            console.log(it.next().value, it.next().value, it.next().value);
            const end = it.next();
            console.log(end.done, end.value);
        """, "1 2 3\ntrue 2\n", emit=False)
        failed = self.cli(ROOT / "bloodpack", self.entry, "-o", self.bundle, status=1)
        self.assertIn("Generator functions are interpreter-only", failed.stderr)

    def test_async_helper_awaits_body_and_condition(self):
        helper = """
            async function run() {
                let n = 0, checks = 0;
                do {
                    n = await Promise.resolve(n + 1);
                    if (n < 3) continue;
                    break;
                } while (await Promise.resolve(++checks < 5));
                return [n, checks];
            }
        """
        if NODE:
            self.entry.write_text(helper + "console.log((await run()).join());")
            self.assertEqual(self.cli(NODE, self.entry).stdout, "3,2\n")
        self.report(helper + """
            test("resume", async () => { expect(await run()).toEqual([3, 2]); });
        """, 1)

    def test_invalid_syntax_and_unsupported_suspension(self):
        for source, error in (
            ("do {}", "Expected 'while'"),
            ("do {} while ();", "Expected identifier"),
            ("do x++ while (false);", "Expected end of statement"),
            ("do let x = 1; while (false);", "Expected a block"),
            ("do { function f() { continue; } } while (false);", "Loop control outside a loop"),
            ("do {} while (false); break;", "Loop control outside a loop"),
        ):
            with self.subTest(source=source):
                self.entry.write_text(source)
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, "--check", self.entry, status=1).stderr)
                result = self.cli(ROOT / "bloodjs", "--check", self.entry, status=1)
                self.assertIn(error, result.stderr)
        self.report("""
            function* g() { do { try { yield 1; } finally { yield 2; } } while (false); }
            test("cleanup", () => expect([...g()]).toEqual([1, 2]));
        """, 1)
        self.report("do {} while (await Promise.resolve(false));", 0, "direct unconditional top-level await")

    def test_budget_and_assertion_failure_then_repair(self):
        self.report("""
            test("bounded", () => { try { do continue; while (true); } catch (e) {} });
        """, 0, "execution limit exceeded")
        source = """
            import {count} from "./count.js";
            test("initial iteration", () => expect(count(0)).toBe(1));
            test("repeat", () => expect(count(4)).toBe(4));
        """
        for step in (1, 2, 1):
            (self.root / "count.ts").write_text("""
                export function count(limit: number) {
                    let i = 0;
                    do { i += STEP; } while (i < limit);
                    return i;
                }
            """.replace("STEP", str(step)))
            self.report(source, 1 if step == 2 else 2, "initial iteration" if step == 2 else None)

    def test_package_loop_agrees_with_node_on_failure_and_repair(self):
        package = self.root / "node_modules" / "digits"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"main":"index.cjs"}')
        self.entry.write_text("""
            import {test} from "node:test";
            import assert from "node:assert/strict";
            import digits from "digits";
            test("zero", () => assert.equal(digits(0), 1));
            test("three digits", () => assert.equal(digits(120), 3));
        """)
        for divisor in (10, 100, 10):
            (package / "index.cjs").write_text("""
                module.exports = function digits(n) {
                    let total = 0;
                    do { n = Math.floor(n / DIVISOR); total++; } while (n);
                    return total;
                };
            """.replace("DIVISOR", str(divisor)))
            failed = int(divisor == 100)
            if NODE:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", self.entry, status=failed).stdout
                self.assertIn(f"# pass {2 - failed}\n", tap)
                self.assertIn(f"# fail {failed}\n", tap)
            proc = self.cli(ROOT / "bloodjs", "--test", "--json", self.entry, status=failed)
            data = json.loads(proc.stdout)
            self.assertEqual((data["engine"], data["passed"], data["failed"], data["skipped"]),
                             ("bloodjs", 2 - failed, failed, 0), data)
            if failed:
                self.assertIn("three digits", data["errors"][0])


if __name__ == "__main__":
    unittest.main()
