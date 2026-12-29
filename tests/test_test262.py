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
        async_includes = {"doneprintHandle.js": "", "asyncHelpers.js": ""}
        for flags, includes, source, available, reason in [
            (["module"], [], "", async_includes, "flags"),
            (["async"], [], "", {}, "flags"),
            (["async"], [], "", async_includes, None),
            (["async", "module"], [], "", async_includes, "flags"),
            (["async"], ["asyncHelpers.js"], "", {"doneprintHandle.js": ""}, "includes"),
            (["async"], ["asyncHelpers.js"], "", async_includes, None),
            ([], ["helper.js"], "", async_includes, "includes"),
            ([], ["helper.js"], "assert.throws(TypeError, () => {})", async_includes, "includes"),
            ([], [], "$262.createRealm()", async_includes, "host API"),
        ]:
            self.assertEqual(run.skip_reason(dict(flags=flags, includes=includes, source=source),
                                             available), reason)
        self.assertEqual(
            run.skip_reason(dict(flags=["async"], includes=[], source="",
                                 negative=dict(phase="runtime", type="TypeError")),
                            async_includes),
            "flags",
        )
        for source in [
            "assert.throws(TypeError, () => { null.x; })",
            "assert(true); assert.sameValue(1, 1); assert.notSameValue(0, -0);",
            "assert.compareArray([1], [1])",
        ]:
            self.assertIsNone(run.skip_reason(dict(flags=[], includes=[], source=source)))

    def test_oracle_phases(self):
        for source, phase, kind in [
            ("let = ;", "parse", "SyntaxError"),
            ("throw new SyntaxError()", "runtime", "SyntaxError"),
            ("null.x", "runtime", "TypeError"),
        ]:
            self.assertEqual(run.oracle(source, [])["negative"], dict(phase=phase, type=kind))
        with self.assertRaises(subprocess.CalledProcessError):
            run.oracle("void 0", ["throw new TypeError()"])

    def test_strict_update_cannot_recreate_deleted_global(self):
        source = """
            Object.defineProperty(this, "x", {
                configurable: true, get() { delete this.x; return 2; }
            });
            (function() { "use strict"; x++; })();
        """
        self.assertEqual(run.oracle(source, [])["negative"],
                         dict(phase="runtime", type="ReferenceError"))

    def test_pinned_includes_reach_both_engines(self):
        corpus = json.loads(run.CORPUS.read_bytes())
        key = "test/built-ins/Math/round/not-a-constructor.js#sloppy"
        item = next(case for case in run.cases(corpus) if case[0] == key)
        self.assertIsNone(item[2])
        self.assertEqual(item[4][-1], corpus["includes"]["isConstructor.js"])
        self.assertIn(item[4][-1], item[5])
        self.assertEqual(run.skip_reason(dict(flags=[], source="", includes=[
            "isConstructor.js", "unknown.js"]), corpus["includes"]), "includes")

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
        harness = json.loads(run.CORPUS.read_bytes())["harness"]
        helper = "\n".join(harness) + "\n"
        controls = [
            ("assert.sameValue(NaN, NaN)", "pass"),
            ("assert.sameValue(-0, 0)", "fail"),
            ("assert.notSameValue(NaN, NaN)", "fail"),
            ("assert.notSameValue(-0, 0)", "pass"),
            ("assert(1)", "fail"),
            ("assert(true)", "pass"),
            ('throw new Test262Error("bad")', "fail"),
            ('throw Test262Error("bad")', "fail"),
            ('Test262Error.thrower("bad")', "fail"),
            ("assert(true); assert.sameValue(1, 1); assert.notSameValue(0, -0); "
             "assert.throws(TypeError, () => { null.x; })", "pass"),
            ("assert.throws(TypeError, () => { null.x; }); assert(0)", "fail"),
            ("assert(true); assert.sameValue(0, -0)", "fail"),
            ("assert.throws(TypeError, () => { null.x; })", "pass"),
            ('assert.throws(RangeError, () => { throw new RangeError("x"); })', "pass"),
            ('assert.throws(SyntaxError, () => { JSON.parse("{"); })', "pass"),
            ('assert.throws(Test262Error, () => { throw new Test262Error("x"); })', "pass"),
            ("assert.throws(TypeError, () => {})", "fail"),
            ('assert.throws(TypeError, () => { throw new RangeError("x"); })', "fail"),
            ('assert.throws(Error, () => { throw new TypeError("x"); })', "fail"),
            ("class Sub extends TypeError {} "
             "assert.throws(TypeError, () => { throw new Sub(); })", "fail"),
            ('assert.throws(TypeError, () => { throw "boom"; })', "fail"),
            ("assert.throws(TypeError, () => { throw null; })", "fail"),
            ("assert.throws(TypeError, () => { throw Object.create(null); })", "fail"),
            ('assert.throws(TypeError, () => { throw { constructor: { name: "TypeError" } }; })',
             "fail"),
            ("assert.throws(TypeError, 123)", "fail"),
            ("assert.compareArray([1, NaN, -0], [1, NaN, -0])", "pass"),
            ("assert.compareArray([0], [-0])", "fail"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for directive in ("", '"use strict";\n'):
                for assertion, expected in controls:
                    ref = run.oracle(directive + assertion, harness)
                    ref_status = "pass" if ref["negative"] is None else "fail"
                    self.assertEqual(ref_status, expected, (directive, assertion, ref))
                    source = directive + helper + assertion + "\n;" + run.DONE
                    status, reason = run.candidate(binary, Path(tmp), source, None, "completed\n")
                    self.assertEqual(status, expected, (directive, assertion, reason))
            for source in ("", 'console.log("wrong")'):
                self.assertEqual(run.candidate(binary, Path(tmp), source, None, "ok\n")[0], "fail")

    def test_async_completion_and_negative_controls(self):
        corpus = json.loads(run.CORPUS.read_bytes())
        self.assertTrue({"doneprintHandle.js", "asyncHelpers.js"} <= corpus["includes"].keys())
        binary = run.ROOT.parents[1] / "bloodjs"
        private_key = "test/language/expressions/in/private-field-rhs-await-present.js"
        opt_chain_key = "test/language/expressions/optional-chaining/member-expression-async-identifier.js"
        selected = [item for item in run.cases(corpus) if item[0].startswith(private_key + "#")]
        self.assertEqual(len(selected), 2)
        opt_selected = [item for item in run.cases(corpus)
                        if item[0].startswith(opt_chain_key + "#")]
        self.assertEqual(len(opt_selected), 2)
        for item in opt_selected:
            self.assertIsNone(item[2])
            self.assertEqual(item[4][-2:], [corpus["includes"]["doneprintHandle.js"],
                                            corpus["includes"]["asyncHelpers.js"]])
        harness = [*corpus["harness"], corpus["includes"]["doneprintHandle.js"],
                   corpus["includes"]["asyncHelpers.js"]]
        controls = [
            ("asyncTest(async () => { await Promise.resolve(); await Promise.resolve(); "
             "assert.sameValue(1, 1); });", None),
            ("$DONE(0);", None),
            ("Promise.resolve().then(() => {});", "missing $DONE"),
            ("new Promise(() => {});", "missing $DONE"),
            ('console.log("Test262:AsyncTestComplete");', "missing $DONE"),
            ("$DONE(); Promise.resolve().then(() => $DONE());", "expected one $DONE, got 2"),
            ('$DONE(); Promise.resolve().then(() => $DONE(new Error("second")));',
             "expected one $DONE, got 2"),
            ('asyncTest(async () => { await Promise.resolve(); '
             'throw new TypeError("async control"); });', "TypeError: async control"),
            ('asyncTest(async () => { await Promise.resolve(); '
             'assert.sameValue(false, true, "late assertion"); });',
             "Test262Error: Test262Error: late assertion "
             "Expected SameValue(«false», «true») to be true"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for item in selected:
                self.assertEqual(run.evaluate(binary, directory, item), ("pass", ""))
            for directive in ("", '"use strict";\n'):
                for source, expected in controls:
                    with self.subTest(directive=directive, source=source):
                        ref = run.oracle(directive + source, harness, is_async=True)
                        self.assertIsNone(ref["negative"])
                        self.assertEqual(run.async_failure(ref["signals"]), expected)
                        target = "\n".join([directive, run.ASYNC_PRINT, *harness, source])
                        status = run.candidate(binary, directory, target, None, "", is_async=True)
                        self.assertEqual(status, ("fail", expected) if expected else ("pass", ""))
                unhandled = "Promise.reject(undefined); Promise.resolve().then(() => $DONE());"
                with self.subTest(directive=directive, control="unhandled_rejection"):
                    with self.assertRaises(subprocess.CalledProcessError) as ctx:
                        run.oracle(directive + unhandled, harness, is_async=True)
                    self.assertIn("ERR_UNHANDLED_REJECTION", ctx.exception.stderr)
                    with self.assertRaises(subprocess.CalledProcessError):
                        run.evaluate(binary, directory, (
                            "other.js#sloppy", "control", None, directive + unhandled,
                            harness, "", True, None))
                    target = "\n".join([directive, run.ASYNC_PRINT, *harness, unhandled])
                    status, _ = run.candidate(binary, directory, target, None, "", is_async=True)
                    self.assertEqual(status, "fail")
                spoofed = 'console.log("Test262 print: not-json"); $DONE();'
                with self.subTest(directive=directive, control="invalid_async_output"):
                    target = "\n".join([directive, run.ASYNC_PRINT, *harness, spoofed])
                    status, reason = run.candidate(binary, directory, target, None, "",
                                                   is_async=True)
                    self.assertEqual(status, "fail")
                    self.assertIn("invalid async output", reason)

    def test_gate(self):
        self.assertEqual(run.regressions({"a": "fail"}, {"a": "pass"}), [])
        self.assertEqual(run.regressions({"a": "pass", "b": "fail", "c": "skip"},
                                         {"a": "unsupported", "b": "skip", "d": "pass"}),
                         ["a", "b", "c", "d"])
