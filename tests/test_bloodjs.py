"""Black-box checks for BloodJS and the source-based Bloodtest runner."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
CASE = "./case.test.ts"


class BloodJS(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, name, *args, fails=False, cwd=None):
        proc = subprocess.run(
            [ROOT / name, *args],
            cwd=cwd or self.root,
            env={**os.environ, "PATH": ""},
            check=False, capture_output=True,
            text=True,
            timeout=15,
        )
        if fails:
            self.assertGreater(proc.returncode, 0, proc)
        else:
            self.assertEqual(proc.returncode, 0, proc)
        return proc

    def report(self, passed, failed, skipped=None, match=None):
        args = ["--filter", match] if match else []
        proc = self.cli("bloodtest", "--blood", "--json", *args, CASE, fails=failed > 0)
        data = json.loads(proc.stdout)
        keys = ("engine", "files", "passed", "failed")
        self.assertEqual(tuple(data[k] for k in keys), ("bloodjs", 1, passed, failed), data)
        self.assertIsInstance(data["skipped"], int)
        if skipped is not None:
            self.assertEqual(data["skipped"], skipped, data)
        self.assertIsInstance(data["errors"], list)
        self.assertEqual(bool(data["errors"]), failed > 0, data)
        self.assertIsInstance(data["logs"], list)
        return data

    def test_uninitialized_let_and_number_constants(self):
        self.write("entry.ts", """
            let x: number, y = 2;
            console.log(x, y, Number.isNaN(Number.NaN), Number.POSITIVE_INFINITY,
                        Number.NEGATIVE_INFINITY, Number.MIN_VALUE > 0,
                        Number.MAX_VALUE < Infinity, 1 + Number.EPSILON > 1,
                        Number.MIN_SAFE_INTEGER + Number.MAX_SAFE_INTEGER);
            for (let i; i === undefined; i = 3) { x = y + 1; }
            console.log(x);
        """)
        result = self.cli("bloodrun", "./entry.ts")
        self.assertEqual(result.stdout, "undefined 2 true Infinity -Infinity true true true 0\n3\n")
        self.cli("bloodpack", "./entry.ts", "-o", "./bundle.mjs")
        if NODE:
            self.assertEqual(result.stdout, self.cli(NODE, "./bundle.mjs").stdout)
        self.assertIn("before initialization",
                      self.cli("bloodjs", "-e", "console.log(x); let x;", fails=True).stderr)
        self.cli("bloodjs", "-e", "const x;", fails=True)
        self.cli("bloodjs", "-e", "let {x};", fails=True)

    def test_eval_and_node_parity(self):
        code = """
            const row = {label: "sum", items: [2, 3, 5], active: true};
            let total = 0;
            let i = 0;
            while (i < row.items.length) {
                total = total + row.items[i];
                i = i + 1;
            }
            console.log(row.label + "=" + total);
            console.log(row.active);
        """
        result = self.cli("bloodjs", "-e", code)
        self.assertEqual(result.stdout.splitlines(), ["sum=10", "true"])
        if NODE:
            self.assertEqual(result.stdout, self.cli(NODE, "-e", code).stdout)

    def diamond(self):
        self.write("base.ts", 'console.log("init"); export const factor: number = 2;')
        self.write("left.ts", """
            import {factor as scale} from "./base";
            export function left(x: number): number { return x * scale; }
        """)
        self.write("right.ts", """
            import {factor} from "./base";
            export const right = (x: number) => x + factor;
        """)
        return """
            import {left as multiply} from "./left";
            import {right} from "./right";
        """

    def test_run_and_standalone_bundle(self):
        self.write("entry.ts", self.diamond() + """
            const label: string = "answer";
            console.log(label + "=" + multiply(right(19)));
        """)
        result = self.cli("bloodrun", "./entry.ts")
        self.assertEqual(result.stdout.splitlines(), ["init", "answer=42"])
        self.cli("bloodpack", "./entry.ts", "-o", "./bundle.mjs")
        bundle = self.root / "bundle.mjs"
        self.assertTrue(bundle.read_text(encoding="utf-8").strip())
        if NODE:
            with TemporaryDirectory() as isolated:
                shutil.copyfile(bundle, Path(isolated) / bundle.name)
                for source in self.root.glob("*.ts"):
                    source.unlink()
                self.assertEqual(self.cli(NODE, "./bundle.mjs", cwd=isolated).stdout, result.stdout)

    def test_diamond_mutation_and_repair(self):
        self.write(CASE, self.diamond() + """
            import {describe, test, it, expect} from "bun:test";
            describe("math", () => {
                test("product", () => expect(multiply(3)).toBe(6));
                it("sum", () => expect({items: [right(3)]}).toEqual({items: [5]}));
                test("control", () => expect(false).not.toBe(true));
                test.skip("ignored", () => { throw "unexpected"; });
            });
        """)
        for phase, factor, failures in [("baseline", 2, 0), ("fault", 3, 2), ("repair", 2, 0)]:
            with self.subTest(phase=phase):
                self.write("base.ts", f'console.log("init"); export const factor: number = {factor};')
                data = self.report(3 - failures, failures, 1)
                self.assertEqual([line.split(" > ")[-1] for line in data["logs"]], ["init"])

    def test_loop_bindings_survive_registration(self):
        self.write(CASE, """
            import {test, expect} from "vitest";
            let next = -1;
            for (let i = 0; i < 4; i++) {
                test("index " + i, () => {
                    expect(i).toBe(next);
                    next = next + 1;
                });
            }
            next = 0;
        """)
        self.report(4, 0, 0)

    def test_throw_filter_and_no_matches(self):
        self.write(CASE, """
            import {test, expect} from "vitest";
            test("broken", () => { throw "sentinel"; });
            test("healthy", () => {
                const ready: boolean = true;
                expect(ready).toBe(true);
                console.log("ran healthy");
            });
        """)
        self.assertIn("sentinel", " ".join(self.report(1, 1, 0)["errors"]))
        self.assertIn("ran healthy", " ".join(self.report(1, 0, match="healthy")["logs"]))
        self.assertEqual(self.report(0, 1, match="absent")["logs"], [])

    def test_reject_invalid_modules_before_running_tests(self):
        self.write("lib.ts", "export const present = 1;")
        # The first log shows that the module ran at all, the second that its test did.
        passing = """
            import {test} from "bun:test";
            console.log("module");
            test("would pass", () => { console.log("executed"); });
        """
        for source in (
            passing + "class Unsupported { #field = 1; #field; }",
            # Bun removes unused TypeScript bindings. A live import or
            # explicit side-effect import must still fail before test code.
            'import "./missing";' + passing,
            'import {value} from "./missing";' + passing.replace('console.log("exec', 'void value; console.log("exec'),
            'import {absent} from "./lib";' + passing.replace('console.log("exec', 'void absent; console.log("exec'),
        ):
            with self.subTest(source=source):
                self.write(CASE, source)
                self.assertEqual(self.report(0, 1)["logs"], [])

    def test_cli_errors_do_not_fall_through(self):
        bad = 'console.log("executed"); class Unsupported { #field = 1; #field; }'
        self.write("entry.ts", bad)
        for args in (
            ("bloodjs", "-e", bad),
            ("bloodrun", "./entry.ts"),
            ("bloodpack", "./entry.ts", "-o", "./bundle.mjs"),
        ):
            with self.subTest(tool=args[0]):
                result = self.cli(*args, fails=True)
                self.assertNotIn("executed", result.stdout)
                self.assertTrue((result.stderr + result.stdout).strip(), result)

    def test_scopes_and_input_arguments(self):
        self.write("main.ts", """
            const n = Number(process.argv[2]);
            function counter(start: number) {
                let i = start;
                return () => { i += 1; return i; };
            }
            const next = counter(n);
            console.log(next(), next(), process.argv[3]);
            console.log([2, 3, 5].filter(x => x > 2).map(x => x * 2)
                                   .reduce((acc, x) => acc + x, 0));
        """)
        self.assertEqual(self.cli("bloodjs", "--check", "main.ts").stdout, "")
        out = self.cli("bloodrun", "main.ts", "8", "a b").stdout
        self.assertEqual(out, "9 10 a b\n16\n")
        self.assertEqual(self.cli("bloodjs", "-p", "2 * (3 + 4)").stdout, "14\n")

    def test_imports_stay_live_and_read_only(self):
        self.write("state.ts", "export let n = 1; export function inc() { n++; }")
        src = 'import {n as count, inc} from "./state"; console.log(count); inc(); console.log(count);'
        self.write("app.ts", src)
        self.assertEqual(self.cli("bloodrun", "app.ts").stdout, "1\n2\n")
        self.cli("bloodpack", "app.ts", "-o", "app.mjs")
        if NODE:
            self.assertEqual(self.cli(NODE, "app.mjs").stdout, "1\n2\n")
        self.write("app.ts", src + "count++;")
        self.cli("bloodrun", "app.ts", fails=True)
        self.cli("bloodpack", "app.ts", fails=True)

    def test_regexp_set_each_and_exceptions(self):
        self.write(CASE, r"""
            import { it, expect } from "vitest";
            const taken = new Set(["abc", "def", "abc"]);
            function requireCode(input: string) {
                const word = input.replace(/\r?\n$/, "");
                if (!/^[a-z][a-z0-9-]*$/.test(word) || taken.has(word)) {
                    throw new Error("invalid code");
                }
                return word;
            }
            it.each(["abc", "", "2x", "abc!"])("reject %j", (s) => {
                expect(() => requireCode(s)).toThrow("invalid code");
            });
            it("valid", () => expect(requireCode("x-9\r\n")).toBe("x-9"));
            it("unsupported", () => expect(() => unimplemented()).toThrow());
        """)
        data = self.report(5, 1)
        self.assertIn("unimplemented", data["errors"][0])
        self.assertIn("unsupported", data["errors"][0])

    def test_immediate_promises_and_unsupported_thenables(self):
        self.write(CASE, """
            test("value", async () => expect(await Promise.resolve(-4)).toBe(-4));
            test("reject", async () => { await Promise.reject("failure"); });
            test("thenable", () => ({then: () => {}}));
            test("no timer", async () => { await unknownTimer(); });
        """)
        data = self.report(1, 3)
        self.assertIn("failure", data["errors"][0])
        self.assertIn("thenable", data["errors"][1])
        self.assertIn("no timer", data["errors"][2])

    def test_equality_and_isolation(self):
        source = """
            let once = false;
            test("fresh", () => {
                expect(once).toBe(false); once = true;
                expect(0 / 0).toBe(NaN);
                expect(0).not.toBe(-0);
                expect({k: undefined}).toEqual({});
                expect({k: undefined}).not.toStrictEqual({});
                expect(new Set([1, 1, 2])).toEqual(new Set([2, 1]));
                expect([{a: 1}]).not.toEqual([{a: 2}]);
            });
        """
        for name in (CASE, "other.test.ts"):
            self.write(name, source)
        result = json.loads(self.cli("bloodtest", "--blood", "--json", ".").stdout)
        self.assertEqual((result["files"], result["passed"], result["failed"]), (2, 2, 0))

    def test_fail_closed_and_resource_limits(self):
        for code in (
            "while (true) {}",
            "function recur() { return recur(); } recur();",
            "console.log(x); let x = 1;",
            "const n = 1; n += 1;",
            "const n = 1; const n = 2;",
            "const x = 1; -" + "(" * 150 + "x" + ")" * 150,
            "console.log(/abc/gg);",
        ):
            with self.subTest(code=code[:40]):
                r = self.cli("bloodjs", "-e", code, fails=True)
                self.assertIn("bloodjs:", r.stderr)
        missing = self.cli("bloodtest", "--blood", "--json", CASE, fails=True)
        self.assertEqual(json.loads(missing.stdout)["failed"], 1)
        for flag in ("--native", "--hot", "--project", "--no-isolate"):
            self.cli("bloodtest", "--blood", flag, CASE, fails=True)


if __name__ == "__main__":
    unittest.main()
