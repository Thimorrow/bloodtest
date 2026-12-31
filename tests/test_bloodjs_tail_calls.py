"""Tail positions, frame reuse and cleanup in opt-in strict scripts."""

import subprocess
import unittest
import tempfile
from pathlib import Path

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


def check(directory, source, flags, error=None):
    entry = directory / "case.js"
    entry.write_text(source, encoding="utf-8")
    result = subprocess.run([BINARY, *flags, entry], cwd=directory, text=True,
                            capture_output=True, timeout=15)
    if error is None:
        assert (result.returncode, result.stdout) == (0, "ok\n"), result
    else:
        assert result.returncode > 0 and error in result.stderr, result


def main(flags):
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        check(directory, """
            "use strict";
            let saved, calls = 0;
            const obj = {
                value: 42,
                step(n, read) {
                    if (this !== obj || read() !== n + 1) throw "activation";
                    return n ? (calls++, next(n - 1)) : this.value;
                }
            };
            function next(n) {
                if (n === 5001) saved = () => n;
                return null ?? (true && obj.step(n - 1, () => n));
            }
            if (next(10001) !== 42 || saved() !== 5001 || calls !== 5000) throw "result";
            console.log("ok");
        """, flags)
        check(directory, """
            "use strict";
            let order = "";
            function fail() { order += "a"; throw 17; }
            function run(n) {
                if (n) return run(n - 1);
                try { return fail(); }
                catch (e) { order += "b"; return e; }
                finally { order += "c"; }
            }
            function cleanup() {
                try { throw 1; } finally { return run(2000); }
            }
            if (cleanup() !== 17 || order !== "abc") throw "handler";
            console.log("ok");
        """, flags)
        check(directory, """
            "use strict";
            function f(n) { if (!n) throw "tail failure"; return f(n - 1); }
            f(5000);
        """, flags, "tail failure")
        check(directory, """
            "use strict";
            function bounce(n) {
                if (this !== marker) throw "receiver";
                if (!n) return this;
                if (n % 4 === 1) return bound(n - 1);
                if (n % 4 === 2) return bounce.call(this, n - 1);
                if (n % 4 === 3) return bounce.apply(this, [n - 1]);
                return Reflect.apply(bounce, this, [n - 1]);
            }
            const marker = {}, bound = bounce.bind(marker);
            if (bound(4000) !== marker) throw "forwarding";
            console.log("ok");
        """, flags)
        check(directory, """
            "use strict";
            let order = "";
            function mark() { order += "call"; return 3; }
            function run() {
                try { throw 1; }
                catch (e) { return mark(); }
                finally { order += "finally"; }
            }
            if (run() !== 3 || order !== "callfinally") throw "cleanup";
            console.log("ok");
        """, flags)
        for expression in ("1 + f(n-1)", "id(f(n-1))", "(f(n-1), 0)",
                           "f(n-1) || 1", "f(n-1) ? 1 : 0"):
            check(directory, f"""
                "use strict";
                function id(x) {{ return x; }}
                function f(n) {{ if (!n) return 0; return {expression}; }}
                f(100000);
            """, flags, "recursion limit exceeded")
        check(directory, """
            function sloppy(n) { if (!n) return 0; return sloppy(n - 1); }
            sloppy(100000);
        """, flags, "recursion limit exceeded")


class TailCalls(unittest.TestCase):
    def test_strict_tail_calls(self):
        for flags in (["--experimental"], ["--experimental", "--large"]):
            with self.subTest(flags=flags):
                main(flags)

    def test_large_control_frames_fail_cleanly(self):
        for body in ("for (;;) { return run(); }", "while (true) { return run(); }",
                     "do { return run(); } while (true)", "try { return run(); } finally {}"):
            with self.subTest(body=body):
                script = '"use strict"; function run() { ' + body + ' } run();'
                with tempfile.TemporaryDirectory() as tmp:
                    entry = Path(tmp) / "control.js"
                    entry.write_text(script, encoding="utf-8")
                    result = subprocess.run([BINARY, "--large", entry], cwd=tmp,
                                            text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 1, result)
                self.assertIn("recursion limit exceeded", result.stderr)

    def test_default_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            check(Path(tmp), """
                "use strict";
                function run(n) { return n ? run(n - 1) : 1; }
                run(100000);
            """, [], "recursion limit exceeded")


if __name__ == "__main__":
    unittest.main()
