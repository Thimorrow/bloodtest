"""Hoisted var declarations in modules, functions, blocks and loops."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class HoistedVariables(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={**os.environ, "PATH": ""},
            capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout if not status else proc.stderr

    def test_hoisting_initializer_order_and_captured_bindings(self):
        (self.root / "values.mjs").write_text("""
            console.log(value);
            export var value = 2;
            export function next() { value++; }
        """)
        (self.root / "entry.mjs").write_text("""
            import { value, next } from "./values.mjs";
            function read() {
              const get = () => x;
              console.log(typeof x, get());
              x = 5;
              var x;
              var y = x, z = y + 3;
              return function () { x += z; return get(); };
            }
            const f = read();
            const g = () => { var value = 9; return value; };
            console.log(f(), f(), typeof x, value, g());
            next();
            console.log(value);
        """)
        expected = "undefined\nundefined undefined\n13 21 undefined 2 9\n3\n"
        self.assertEqual(self.cli(ROOT / "bloodjs", "entry.mjs"), expected)
        self.cli(ROOT / "bloodpack", "entry.mjs", "-o", "packed.mjs")
        node = shutil.which("node")
        if node:
            self.assertEqual(self.cli(node, "entry.mjs"), expected)
            self.assertEqual(self.cli(node, "packed.mjs"), expected)

    def test_loop_and_block_hoisting(self):
        source = """
            function run() {
                const callbacks = [];
                const before = [i, last, other, skipped];
                if (false) var skipped = 4;
                for (var i = 0, end = 3; i < end; i++) {
                    var last = i;
                    callbacks.push(() => i);
                }
                try { var other = last; } finally { other++; }
                for (var key in {a: 1, b: 2}) { var seen = key; }
                for (var item of [3, 4]) { callbacks.push(() => item); }
                return [before.join(), last, i, callbacks[0](), callbacks[3](), other, seen, key];
            }
            let gram;
            const grams = [];
            const counts = {ab: 2, bc: 3};
            for (gram in counts) { grams.push(gram); }
            let value = [1, 5];
            for (value of value) { grams.push(value); }
        """
        entry = self.root / "example.mjs"
        entry.write_text(source + """
            console.log(run().join("|"), typeof last, grams.join(), gram, value);
        """)
        expected = ",,,|2|3|3|4|3|b|b undefined ab,bc,1,5 bc 5\n"
        self.assertEqual(self.cli(ROOT / "bloodjs", entry), expected)
        self.cli(ROOT / "bloodpack", entry, "-o", "packed.mjs")
        node = shutil.which("node")
        if node:
            self.assertEqual(self.cli(node, entry), expected)
            self.assertEqual(self.cli(node, "packed.mjs"), expected)
        case = self.root / "loop.test.js"
        for end, failed in [("3", 0), ("4", 1), ("3", 0)]:
            case.write_text('import { test, expect } from "vitest";\n' +
                            source.replace("end = 3", "end = " + end) + """
                test("one binding", () => {
                    expect(run()).toEqual([",,,", 2, 3, 3, 4, 3, "b", "b"]);
                    expect(typeof last).toBe("undefined");
                });
                test("existing target", () => {
                    expect(grams).toEqual(["ab", "bc", 1, 5]);
                    expect(gram).toBe("bc");
                    expect(value).toBe(5);
                });
            """)
            result = subprocess.run([ROOT / "bloodjs", "--test", "--json", case],
                                    cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, failed, result)
            report = json.loads(result.stdout)
            self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 1, 2 - failed, failed, 0], report)
            if failed:
                self.assertIn("one binding", report["errors"][0])

    def test_patterns_are_hoisted_but_initializers_run_in_order(self):
        source = """
            var [x] = [1];
            function values() {
                const read = () => x;
                console.log(read(), typeof tail);
                if (false) { var [never] = [10]; }
                if (true) {
                    var {n: [x, y = x + 1], ...tail} = {n: [3], a: 5};
                }
                for (var [a, b] of [[6, 7], [8, 9]]) { x += a; }
                console.log(read(), y, tail.a, a, b, never);
            }
            values();
            console.log(x);
        """
        expected = "undefined undefined\n17 4 5 8 9 undefined\n1\n"
        (self.root / "entry.mjs").write_text(source)
        self.assertEqual(self.cli(ROOT / "bloodjs", "entry.mjs"), expected)
        self.cli(ROOT / "bloodpack", "entry.mjs", "-o", "packed.mjs")
        node = shutil.which("node")
        if node:
            for entry in ("entry.mjs", "packed.mjs"):
                self.assertEqual(self.cli(node, entry), expected)

    def test_repeated_var_shares_one_live_binding(self):
        source = """
            var x = 1; var x = 2;
            function f() {
                const read = () => y;
                var y = x, y = read() + 1, z = y;
                if (true) { var y = y + 1; }
                var y;
                return [read(), z];
            }
            console.log(x, f().join(","));
        """
        entry = self.root / "entry.mjs"
        entry.write_text(source)
        expected = "2 4,3\n"
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(ROOT / tool, entry), expected)
        bundle = self.root / "bundle.mjs"
        self.cli(ROOT / "bloodpack", entry, "-o", bundle)
        if node := shutil.which("node"):
            for path in (entry, bundle):
                self.assertEqual(self.cli(node, path), expected)

    def test_invalid_or_unsupported_vars_cannot_become_lexical(self):
        for source in ["if (true) { let x; { var x = 1; } }", "let x; if (false) var x;",
                       "for (let i = 0; i < 1; i++) { var i; }",
                       "const f = () => { const x = 1; try { var x; } finally {} };",
                       "let x; var [x] = [1];", "var x = 1; var x = 2; let x;",
                       "var x; const x = 2; var x;",
                       "function f(x) { var x; let x; }"]:
            with self.subTest(source=source):
                error = self.cli(ROOT / "bloodjs", "-e", source, status=1)
                self.assertRegex(error, "var|Duplicate declaration")


if __name__ == "__main__":
    unittest.main()
