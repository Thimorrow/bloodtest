"""Assignment and var heads share the async iterator's binding path."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class ForAwaitTargets(unittest.TestCase):
    def compare(self, body, expected):
        with tempfile.TemporaryDirectory() as tmp:
            source = "async function run() {\n" + body + "\n}\nrun().catch(e => console.log(e.name));"
            Path(tmp, "case.mjs").write_text(source, encoding="utf-8")
            for binary in filter(None, [BLOODJS, shutil.which("node")]):
                with self.subTest(binary=binary):
                    result = subprocess.run(
                        [binary, "case.mjs"], cwd=tmp, text=True, capture_output=True,
                        env={"HOME": tmp, "PATH": ""}, timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(result.stdout, expected + "\n")

    def test_assignment_and_hoisted_var(self):
        self.compare("""
            let x = 0;
            const closures = [];
            console.log(value);
            for await (x of [Promise.resolve(1), 2]) closures.push(() => x);
            for await (var value of [3, Promise.resolve(4)]) closures.push(() => value);
            console.log(x, value, closures.map(f => f()).join(","));
        """, "undefined\n2 4 2,2,4,4")

    def test_destructuring(self):
        self.compare("""
            let a, b;
            for await ([a, b = 8] of [[1, 2], [3]]) { await 0; }
            for await (var {x: c} of [{x: 4}]) { break; }
            console.log(a, b, c);
        """, "3 8 4")

    def test_assignment_error_closes_iterator(self):
        self.compare("""
            const x = 0;
            async function* values() {
                try { yield 1; } finally { console.log("closed"); }
            }
            for await (x of values()) { console.log("unreachable"); }
        """, "closed\nTypeError")

    def test_for_await_in_still_fails_to_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "case.mjs").write_text("async function f(){for await (var k in {}) {}}", encoding="utf-8")
            result = subprocess.run([BLOODJS, "--check", "case.mjs"], cwd=tmp, text=True,
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertIn("SyntaxError", result.stderr)

    def test_suspending_defaults_never_trap(self):
        for default in ("yield", "yield 2"):
            with self.subTest(default=default):
                script = """
                let x;
                async function* values() {
                    for await ([x = DEFAULT] of [[]]) { console.log(x); }
                }
                const iter = values();
                iter.next().then(() => iter.next(4));
                """.replace("DEFAULT", default)
                result = subprocess.run([BLOODJS, "-e", script], text=True,
                                        capture_output=True, timeout=10)
                if result.returncode == 0:
                    self.assertEqual(result.stdout, "4\n")
                else:
                    self.assertEqual(result.returncode, 1, result)
                    self.assertIn("Unsupported yield in synchronous expression", result.stderr)
