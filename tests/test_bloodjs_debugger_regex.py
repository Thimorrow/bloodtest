"""Differential tests for JS debugger statements, property positions, and regex instruction budgets."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class DebuggerAndRegexBudget(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.entry = self.root / "case.mjs"

    def run_cli(self, tool, *args, status=0):
        proc = sp.run(
            [tool if tool == NODE else ROOT / tool, *args],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, status, (tool, args, proc.stdout[:800], proc.stderr[:800]))
        return proc

    def compare(self, code, *, bundle=True):
        if not NODE:
            self.skipTest("Node required for differential check")
        self.entry.write_text(code)
        expected = self.run_cli(NODE, self.entry).stdout
        self.assertEqual(self.run_cli("bloodrun", self.entry).stdout, expected)
        if bundle:
            self.run_cli("bloodpack", self.entry, "-o", "bundle.mjs")
            self.assertEqual(self.run_cli(NODE, "bundle.mjs").stdout, expected)
        return expected

    def test_debugger_in_all_statement_positions_and_asi(self):
        self.compare(r"""
            debugger;
            const out = [];
            debugger
            out.push("after-asi");

            {
                debugger
                out.push("block");
            }
            { debugger }

            if (true) debugger;
            else out.push("bad-else");
            if (false) out.push("bad-if");
            else debugger
            out.push("after-if");

            let i = 0;
            while (i < 2) { debugger; i++; }
            let w = 0;
            while (w++ < 1) debugger;
            out.push(i, w);

            do debugger; while (false);

            for (let k = 0; k < 2; k++) debugger;
            for (const x of [1, 2]) debugger;
            for (const k in { a: 1 }) debugger;

            switch (2) {
                case 1: debugger; break;
                case 2: debugger; out.push("switch"); break;
                default: debugger
            }

            try { debugger; throw new Error("boom"); }
            catch (e) { debugger; out.push(e.message); }
            finally { debugger; out.push("finally"); }

            function regular(x) {
                debugger;
                return x + 1;
            }
            const arrow = (x) => { debugger; return x * 2; };

            out.push(regular(4), arrow(5));
            console.log(JSON.stringify(out));
            debugger
        """)
        self.compare(r"""
            function* gen() {
                debugger;
                yield 10;
                debugger
                yield 20;
            }
            class Box {
                static { debugger; }
                method(v) { debugger; return v; }
            }
            console.log(JSON.stringify([[...gen()], new Box().method("ok")]));
        """, bundle=False)

    def test_debugger_asi_before_regex_and_template(self):
        self.compare(r"""
            debugger
            const matched = /abc/.test("xxabcyy");
            debugger
            const text = `hi-${1 + 2}`;
            const obj = { debugger: 10 };
            const div = obj.debugger / 2;
            console.log(JSON.stringify([matched, text, div]));
        """)
        self.compare(r"""
            debugger
            const obj = { debugger: (strings, v) => strings[0] + v };
            const tagged = obj.debugger`v=${7}`;
            console.log(JSON.stringify([tagged]));
        """, bundle=False)

    def test_debugger_as_property_name_and_alias(self):
        (self.root / "helper.mjs").write_text("export const value = 99; export { value as debugger };\n")
        self.compare(r"""
            import { debugger as importedDebugger } from "./helper.mjs";
            const obj = {
                debugger: 1,
                method() { return this.debugger; },
            };
            const { debugger: extracted } = obj;
            let assigned = 0;
            ({ debugger: assigned } = obj);
            const maybe = null;
            console.log(JSON.stringify([
                importedDebugger,
                obj.debugger,
                obj?.debugger,
                maybe?.debugger ?? "none",
                obj.method(),
                extracted,
                assigned,
            ]));
        """)
        self.compare(r"""
            class C {
                debugger = 11;
                static debugger() { return 13; }
                read() { return this.debugger; }
            }
            const methods = {
                debugger() { return 2; },
                get debugger() { return this._d; },
                set debugger(v) { this._d = v; },
                _d: 0,
            };
            methods.debugger = 5;
            console.log(JSON.stringify([new C().read(), C.debugger(), methods.debugger]));
        """, bundle=False)

    def test_debugger_remains_reserved_as_identifier_and_binding(self):
        cases = [
            "let debugger = 1;",
            "const debugger = 1;",
            "var debugger = 1;",
            "function debugger() {}",
            "class debugger {}",
            "function f(debugger) {}",
            "const x = debugger;",
            "const { debugger } = { debugger: 1 };",
            "let a; ({ debugger } = { debugger: 1 });",
            "export { debugger };",
            'import { debugger } from "./helper.mjs";',
            "debugger 123;",
        ]
        for snippet in cases:
            with self.subTest(snippet=snippet):
                self.entry.write_text(snippet + "\n")
                self.run_cli("bloodjs", "--check", self.entry, status=1)

    def test_debugger_vitest_failure_and_repair(self):
        template = """
            import { test, expect } from "vitest";
            test("debugger noop", async () => {
                debugger;
                let value = await Promise.resolve(2);
                debugger
                value += 3;
                expect(value).toBe(EXPECTED);
            });
        """
        for expected_val, fail in (("5", 0), ("6", 1), ("5", 0)):
            self.entry.write_text(template.replace("EXPECTED", expected_val))
            for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, expected=expected_val):
                    proc = self.run_cli(tool, mode, "--json", self.entry, status=fail)
                    report = json.loads(proc.stdout)
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1 - fail, fail, 0), report)

    def test_default_regex_instruction_limit_stays_strict(self):
        test_file = self.root / "regex_budget.test.mjs"
        test_file.write_text(
            'import { test, expect } from "vitest";\n'
            'test("default limit", () => {\n'
            '  const re = new RegExp("a{4096}b{4096}".repeat(16));\n'
            '  expect(re.test(("a".repeat(4096) + "b".repeat(4096)).repeat(16))).toBe(true);\n'
            '});\n'
        )
        for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(tool=tool):
                proc = self.run_cli(tool, mode, "--json", test_file, status=1)
                report = json.loads(proc.stdout)
                self.assertIn("Regular expression instruction limit exceeded", report["errors"][0])

    def test_large_regex_instruction_limit(self):
        test_file = self.root / "regex_large.test.mjs"
        test_file.write_text(
            'import { test, expect } from "vitest";\n'
            'test("large limit", () => {\n'
            '  const re = /a{4096}b{4096}/;\n'
            '  expect(re.test("a".repeat(4096) + "b".repeat(4096))).toBe(true);\n'
            '  expect(re.test("a".repeat(4096) + "b".repeat(4095))).toBe(false);\n'
            '});\n'
        )
        for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(tool=tool):
                proc = self.run_cli(tool, mode, "--json", "--large", test_file, status=0)
                report = json.loads(proc.stdout)
                self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1, 0, 0), report)


if __name__ == "__main__":
    unittest.main()
