"""Supply real host facilities without changing the source under test."""
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .test262 import run
else:
    from test262 import run

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class ScriptHosts(unittest.TestCase):
    def test_detach_uses_original_intrinsic(self):
        helper = "function detach(buffer) { return $262.detachArrayBuffer(buffer); }"
        source = """
          const buf = new ArrayBuffer(16);
          const view = new Uint8Array(buf);
          ArrayBuffer.prototype.transfer = () => { throw Error("changed"); };
          if (detach(buf) !== null || detach(buf) !== null || !buf.detached || view.length !== 0) throw Error("still attached");
        """
        case = dict(flags=[], area="host", negative=None, includes=["detachArrayBuffer.js"], source=source)
        data = dict(harness=[], cases={"detach.js":case}, includes={"detachArrayBuffer.js":helper})
        with tempfile.TemporaryDirectory() as tmp:
            for item in run.script_cases(data):
                self.assertEqual(run.evaluate(BINARY, Path(tmp), item), ("pass", ""))

    def test_detach_host_must_work_before_any_assertion_runs(self):
        for replacement in ("undefined", "function () {}"):
            code = f"ArrayBuffer.prototype.transfer = {replacement};\n" + run.DETACH_HOST
            with tempfile.TemporaryDirectory() as tmp:
                result = run.candidate(BINARY, Path(tmp), code, None, "")
                self.assertEqual(result[0], "fail", result)
                self.assertEqual(run.oracle(code, [])["negative"], {"phase": "runtime", "type": "Error"})

    def test_sibling_fixtures_are_isolated_by_directory(self):
        helper = 'function $DONE(e) { print(e ? "failed" : "Test262:AsyncTestComplete"); }'
        source = 'import("./dep_FIXTURE.js").then(ns => $DONE(ns.x !== 42), $DONE);'
        fixtures = {"test/a": {"dep_FIXTURE.js": b"export const x = 42;"},
                    "test/b": {"dep_FIXTURE.js": b"export const x = 3;"}}
        case = dict(flags=["async"], area="host", negative=None, includes=[], source=source)
        for folder, expected in (("a", "pass"), ("b", "fail"), ("c", "fail")):
            path = f"test/{folder}/example.js"
            data = dict(harness=[], cases={path: case}, includes={"doneprintHandle.js": helper})
            for item in run.script_cases(data):
                with self.subTest(case=item[0]), tempfile.TemporaryDirectory() as tmp:
                    directory = Path(tmp)
                    modules = run.stage_fixtures(directory, path, fixtures)
                    status, reason = run.candidate(BINARY, directory, item[5], None, "", is_async=True)
                    self.assertEqual(status, expected, reason)
                    if expected == "pass":
                        self.assertEqual(run.evaluate(BINARY, directory, item, fixtures=modules), ("pass", ""))

    def test_only_sibling_names_are_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("../escape_FIXTURE.js", "dir/file_FIXTURE.js", "case.js"):
                with self.assertRaises(ValueError):
                    run.stage_fixtures(Path(tmp), "test/entry.js", {"test": {name: b""}})

    def test_raw_has_one_unmodified_variant_and_no_harness(self):
        source = "#! /usr/bin/env js\nif (this !== globalThis) throw 1;\n"
        case = dict(flags=["raw"], area="raw", negative=None, includes=[], source=source)
        data = dict(harness=["throw 1;"], cases={"entry.js": case}, includes={})
        original = list(run.script_cases(data))
        self.assertEqual([item[2] for item in original], ["flags", "flags"])
        [item] = run.script_cases(data, script_hosts=True)
        self.assertEqual(item, ("entry.js#raw", "raw", None, source, [], source, False, None))
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self.assertEqual(run.evaluate(BINARY, directory, item, script_hosts=True), ("pass", ""))
            self.assertEqual((directory / "case.js").read_bytes(), source.encode())
            self.assertEqual(run.candidate(BINARY, directory, source + "throw 2;", None, "")[0], "fail")
        case["flags"] = ["module", "raw"]
        self.assertTrue(all(i[2] == "flags" for i in run.script_cases(data, script_hosts=True)))

    def test_host_features_are_opt_in_and_unknown_hooks_stay_skipped(self):
        case = dict(flags=[], area="host", negative=None, includes=[], source="$262.evalScript('1')")
        self.assertEqual(run.skip_reason(case), "host API")
        self.assertIsNone(run.skip_reason(case, script_hosts=True))
        agent = dict(case, source="$262.agent.start('')")
        self.assertEqual(run.skip_reason(agent), "host API")
        self.assertIsNone(run.skip_reason(agent, script_hosts=True))
        extended = dict(agent, source="$262.agent.getReportAsync()")
        self.assertEqual(run.skip_reason(extended, script_hosts=True), "host API")
        extended["includes"] = ["atomicsHelper.js"]
        self.assertIsNone(run.skip_reason(extended, extended["includes"], script_hosts=True))
        for unsupported in ("$262.agent.start2('')", "$262.agent2", "$262.createRealm2()", "$262.evalScript2()"):
            other = dict(case, source=case["source"] + "; " + unsupported)
            self.assertEqual(run.skip_reason(other, script_hosts=True), "host API")
        with tempfile.TemporaryDirectory() as tmp:
            absent = 'console.log(typeof $262, Object.hasOwn(globalThis, "$262"));'
            self.assertEqual(run.candidate(BINARY, Path(tmp), absent, None, "undefined false\n"), ("pass", ""))

    def test_eval_script_shares_bindings_and_preserves_throw(self):
        source = """
            if ($262.global !== globalThis) throw Error("wrong global");
            const state = 4;
            $262.evalScript("let n = state; var x = 20;");
            if ($262.evalScript("++n") !== 5 || this.x !== 20 || n !== 5) throw Error("not shared");
            let threw = false;
            try { $262.evalScript("throw 104"); } catch (value) { threw = value === 104; }
            if (!threw) throw Error("exception lost");
        """
        case = dict(flags=[], area="host", negative=None, includes=[], source=source)
        data = dict(harness=[], cases={"entry.js": case}, includes={})
        with tempfile.TemporaryDirectory() as tmp:
            for item in run.script_cases(data, script_hosts=True):
                result = run.evaluate(BINARY, Path(tmp), item, script_hosts=True)
                self.assertEqual(result, ("pass", ""), item[0])

    def test_declaration_conflicts_precede_execution(self):
        source = """
            var ran = false;
            function blocked(source, expected) {
                try { $262.evalScript("ran = true; " + source); }
                catch (e) { if (e instanceof expected && !ran) return; }
                throw Error("executed invalid script");
            }
            Object.defineProperty(this, "fixed", {value: 1});
            blocked("var first; let fixed;", SyntaxError);
            blocked("function fixed() {}", TypeError);
            if ("first" in this) throw Error("partial declaration");
            Object.preventExtensions(this);
            blocked("var another;", TypeError);
            $262.evalScript("let allowed = 5");
            console.log(allowed, fixed, ran);
        """
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run.candidate(BINARY, Path(tmp), source, None, "5 1 false\n",
                                           script_host=True), ("pass", ""))

    def test_html_dda_is_a_callable_object_but_falsy(self):
        source = """
            const d = $262.IsHTMLDDA;
            if (d || typeof d !== "undefined" || d != null || undefined != d ||
                d === undefined || d === null || (d ?? 1) !== d ||
                !Object.is(d, d) || d() !== null || d("") !== null) throw Error("DDA");
            if ((function (value = 1) { return value; })(d) !== d) throw Error("default");
            d[Symbol.match] = () => 37;
            if ("foo".match(d) !== 37) throw Error("protocol");
        """
        case = dict(flags=[], area="host", negative=None, includes=[], source=source)
        data = dict(harness=[], cases={"entry.js": case}, includes={})
        with tempfile.TemporaryDirectory() as tmp:
            for item in run.script_cases(data, script_hosts=True):
                result = run.candidate(BINARY, Path(tmp), item[5], None, "completed\n", script_host=True)
                self.assertEqual(result, ("pass", ""))
                self.assertEqual(run.evaluate(BINARY, Path(tmp), item, script_hosts=True)[0], "unsupported")

    def test_larger_script_budget_does_not_hide_failures(self):
        source = "let sum = 0; for (let i=0;i<1000000;i++) sum += i; console.log(sum);"
        with tempfile.TemporaryDirectory() as tmp:
            for host in (False, True):
                def check(code, large):
                    return run.candidate(BINARY, Path(tmp), code, None, "499999500000\n",
                                         script_host=host, large=large)
                self.assertIn("execution limit exceeded", check(source, False)[1])
                self.assertEqual(check(source, True), ("pass", ""))
                self.assertEqual(check(source + "throw 1;", True)[0], "fail")

    def test_nonblocking_agent_validates_first(self):
        case = dict(flags=["CanBlockIsFalse"], area="host", negative=None, includes=[], source="")
        self.assertEqual(run.skip_reason(case), "flags")
        self.assertIsNone(run.skip_reason(case, script_hosts=True))
        self.assertEqual(run.skip_reason(dict(case, flags=["CanBlockIsTrue", "CanBlockIsFalse"]),
                                         script_hosts=True), "flags")
        source = """
            const a = new Int32Array(new SharedArrayBuffer(8)), log = [];
            const count = {valueOf() { log.push("value"); return 0; }};
            try { Atomics.wait(a, 0, count, 0); } catch (e) { log.push(e.name); }
            try { Atomics.wait(a, 1, 1); } catch (e) { log.push(e.name); }
            console.log(log.join(), Atomics.waitAsync(a, 0, 1).value);
        """
        with tempfile.TemporaryDirectory() as tmp:
            for large in [False, True]:
                self.assertEqual(run.candidate(BINARY, Path(tmp), source, None,
                                               "value,TypeError,TypeError not-equal\n",
                                               large=large, can_block=False), ("pass", ""))

    def test_runtime_negative_requires_exact_thrown_value_and_phase(self):
        harness = ["function Test262Error(msg) { this.message = msg; }"]
        good = 'throw new Test262Error("expected");'
        for body, setup, status in [
            (good, harness, "pass"),
            ('throw "Test262Error: expected";', harness, "fail"),
            ('throw {name:"Test262Error", message:"expected"};', harness, "fail"),
            ('throw new Error("expected");', harness, "fail"),
            ('console.log("Test262Error: expected");', harness, "fail"),
            ('Promise.reject(new Test262Error("late"));', harness, "fail"),
            ('0;', [*harness, good], "fail"),
            ('const ;', harness, "fail"),
            ('0;', harness, "fail"),
        ]:
            for large in [False, True]:
                with self.subTest(body=body, large=large), tempfile.TemporaryDirectory() as tmp:
                    directory = Path(tmp)
                    result = run.candidate(BINARY, directory, body, dict(type="Test262Error", phase="runtime"),
                                           "", large=large, runtime_harness=setup)
                    self.assertEqual(result[0], status, result)
                    self.assertEqual((directory / "case.js").read_text(), body)
        for body, status in [('throw new SyntaxError("body");', "pass"), ('let ; const ;', "fail"),
                             ('throw "SyntaxError: invalid";', "fail")]:
            with tempfile.TemporaryDirectory() as tmp:
                result = run.candidate(BINARY, Path(tmp), body, dict(type="SyntaxError", phase="runtime"),
                                       "", runtime_harness=harness)
                self.assertEqual(result[0], status, result)

    def test_host_helper_runs_separately_and_preserves_strict_directive(self):
        harness = ["function Test262Error() {}"]
        case = dict(flags=[], area="host", negative=dict(type="Test262Error", phase="runtime"),
                    includes=[], source='if (typeof print === "function") throw new Test262Error();')
        data = dict(harness=harness, cases={"entry.js": case}, includes={})
        for item in run.script_cases(data, script_hosts=True):
            with tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp)
                self.assertEqual(run.evaluate(BINARY, directory, item, script_hosts=True), ("pass", ""))
                self.assertEqual((directory / "case.js").read_text(), item[3])
        case.update(negative=dict(type="ReferenceError", phase="runtime"),
                    source='"use strict"; freshVariable = 1;')
        for item in run.script_cases(data, script_hosts=True):
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(run.evaluate(BINARY, Path(tmp), item, script_hosts=True), ("pass", ""))

    def test_native_realm_and_detachment_coexist(self):
        helper = "function detach(b) { return $262.detachArrayBuffer(b); }"
        source = """
            const other = $262.createRealm();
            if (other.global.Array === Array) throw Error("shared Array");
            const ab = new other.global.ArrayBuffer(8);
            other.global.ArrayBuffer.prototype.transfer = null;
            ArrayBuffer.prototype.transfer = null;
            detach(ab);
            if (!ab.detached || other.evalScript("Array") !== other.global.Array)
                throw Error("lost host");
        """
        case = dict(flags=[], area="host", negative=None, includes=["detachArrayBuffer.js"], source=source)
        data = dict(harness=[], cases={"entry.js": case}, includes={"detachArrayBuffer.js": helper})
        self.assertEqual(run.skip_reason(case, data["includes"]), "host API")
        for item in run.script_cases(data, script_hosts=True):
            self.assertIsNone(item[2])
            self.assertNotIn(run.DETACH_HOST, item[4])
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(run.evaluate(BINARY, Path(tmp), item, script_hosts=True), ("pass", ""))

    def test_standalone_experimental_features_do_not_enable_harness(self):
        script = """
            const ab = new ArrayBuffer(4), dv = new DataView(ab, 1);
            const get = Object.getOwnPropertyDescriptor(DataView.prototype, "byteOffset").get;
            ab.transfer();
            const check = f => { try { return f(); } catch (e) { return e.name; } };
            console.log(typeof ShadowRealm, typeof $262, check(() => dv.byteLength), check(() => get.call(dv)),
                        check(() => dv.getUint8(0)));
        """
        with tempfile.TemporaryDirectory() as tmp:
            for large in [False, True]:
                self.assertEqual(run.candidate(BINARY, Path(tmp), script, None,
                                               "undefined undefined TypeError TypeError TypeError\n",
                                               large=large), ("pass", ""))
                self.assertEqual(run.candidate(BINARY, Path(tmp), script, None,
                                               "function undefined 0 0 TypeError\n",
                                               large=large, experimental=True), ("pass", ""))
