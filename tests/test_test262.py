"""Small offline controls for the Test262 and differential harness."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

if __package__:
    from .test262 import run
else:
    from test262 import run


class Test262Harness(unittest.TestCase):
    def test_selection(self):
        corpus = json.loads(run.CORPUS.read_bytes())
        baseline = json.loads(run.BASELINE.read_bytes())
        keys = [item[0] for item in run.cases(corpus)]
        self.assertCountEqual(keys, baseline["statuses"])
        self.assertEqual(corpus["revision"], baseline["revision"])
        self.assertEqual(list(run.variants({"flags": ["noStrict"]})), [("sloppy", "")])
        self.assertEqual(list(run.variants({"flags": ["onlyStrict"]})),
                         [("strict", '"use strict";\n')])
        for flags, includes, source in [(["module"], [], ""), (["async"], [], ""),
                                        ([], ["helper.js"], ""), ([], [], "assert.throws()")]:
            self.assertIsNone(run.adapter(dict(flags=flags, includes=includes, source=source))[0])

    def test_oracle_phases(self):
        for source, phase, kind in [
            ("let = ;", "parse", "SyntaxError"),
            ("throw new SyntaxError()", "runtime", "SyntaxError"),
            ("null.x", "runtime", "TypeError"),
        ]:
            self.assertEqual(run.oracle(source, [])["negative"], dict(phase=phase, type=kind))
        with self.assertRaises(subprocess.CalledProcessError):
            run.oracle("void 0", ["throw new TypeError()"])

    def test_negative_requires_phase_and_type(self):
        def classify(code, message, phase="parse", check=True):
            proc = subprocess.CompletedProcess([], code, "", "bloodjs: " + message)
            return run.classify(proc, dict(phase=phase, type="SyntaxError"), check, "")[0]

        self.assertEqual(classify(0, ""), "fail")
        self.assertEqual(classify(1, "Expected identifier"), "unsupported")
        self.assertEqual(classify(1, "Unsupported feature"), "unsupported")
        self.assertEqual(classify(1, "SyntaxError: invalid"), "pass")
        self.assertEqual(classify(1, "SyntaxError: invalid", "runtime"), "fail")
        self.assertEqual(classify(1, "TypeError: wrong", "runtime", False), "fail")
        self.assertEqual(classify(1, "SyntaxError: invalid", "runtime", False), "pass")
        self.assertEqual(classify(-11, "SyntaxError: invalid"), "error")

    def test_assertion_and_output_failures_propagate(self):
        binary = run.ROOT.parents[1] / "bloodjs"
        with tempfile.TemporaryDirectory() as tmp:
            for helper, assertion, expected in [
                (run.METHODS, "assert.sameValue(NaN,NaN)", "pass"),
                (run.METHODS, "assert.sameValue(-0,0)", "fail"),
                (run.METHODS, "assert.notSameValue(NaN,NaN)", "fail"),
                (run.CALL, "assert(1)", "fail"),
                (run.CALL, "assert(true)", "pass"),
                (run.CALL, 'throw new Test262Error("bad")', "fail"),
            ]:
                source = run.COMMON + helper + assertion + ";" + run.DONE
                status, reason = run.candidate(binary, Path(tmp), source, None, "completed\n")
                self.assertEqual(status, expected, reason)
            for source in ("", 'console.log("wrong")'):
                self.assertEqual(run.candidate(binary, Path(tmp), source, None, "ok\n")[0], "fail")

    def test_gate(self):
        self.assertEqual(run.regressions({"a": "fail"}, {"a": "pass"}), [])
        self.assertEqual(run.regressions({"a": "pass", "b": "fail", "c": "skip"},
                                         {"a": "unsupported", "b": "skip", "d": "pass"}),
                         ["a", "b", "c", "d"])
