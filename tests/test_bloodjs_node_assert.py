"""Standalone Node assertion imports, CommonJS wrappers and thrown values."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class NodeAssert(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, source):
        path = self.root / name
        path.write_text(source)
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected, name="main.mjs"):
        entry = self.write(name, source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        for binary in ("bloodjs", "bloodrun"):
            with self.subTest(binary=binary, name=name):
                self.assertEqual(self.cli(ROOT / binary, entry).stdout, expected)

    def test_callable_default_named_and_namespace_aliases(self):
        self.compare("""
            import a, {strict, ok, equal, deepEqual, AssertionError} from "node:assert";
            import * as legacy from "assert";
            import check, {equal as strictEqual} from "assert/strict";
            import * as strictNS from "node:assert/strict";
            a(true);
            strict(1);
            ok("yes");
            legacy.default([]);
            equal(2, "2");
            deepEqual({n:1}, {n:"1"});
            console.log(typeof a, a === ok, a === legacy.default, a !== strict, strict.ok === a);
            console.log(check === strict, strict.strict === strict, strictNS.default === strict);
            console.log(a.strictEqual === strictEqual, a.deepStrictEqual === strict.deepEqual,
                        strict.notEqual === a.notStrictEqual, strict.notDeepEqual === a.notDeepStrictEqual);
            console.log(a.equal === legacy.equal, equal !== strictEqual, a.AssertionError === AssertionError);
            strictNS.throws(()=>strictEqual(2,"2"), AssertionError);
        """, "function true true true true\ntrue true true\ntrue true true true\ntrue true true\n")

    def test_commonjs_and_esm_share_host_values_without_leaking_require(self):
        self.write("helper.cjs", """
            const a = require("node:assert");
            const {equal, deepEqual, strict} = require("assert");
            equal(true, "1");
            deepEqual([{x:null}], [{x:undefined}]);
            module.exports = {a, equal, strict, check:require("node:assert/strict")};
        """)
        source = """
            const a = require("assert");
            const h = require("./helper.cjs");
            const check = require("assert/strict");
            a(h.a === a);
            check.throws(()=>check.equal(null,undefined), {code:"ERR_ASSERTION"});
            console.log(h.equal===a.equal, h.strict===check, h.check===check);
        """
        for name in ("main.cjs", "main.js"):
            self.compare(source, "true true true\n", name)
        self.compare("""
            import h from "./helper.cjs";
            import a from "assert";
            console.log(h.a===a, h.strict===a.strict, typeof require);
        """, "true true undefined\n")
        self.write("package.json", '{"type":"module"}')
        self.compare('console.log(typeof require);', "undefined\n", "entry.js")
        self.compare(source, "true true true\n", "main.cjs")
        self.assertEqual(self.cli(ROOT / "bloodjs", "-e",
                                  'require("assert").equal(2,"2");console.log("done")').stdout, "done\n")

    def test_loose_and_strict_primitives_and_objects(self):
        self.compare("""
            import a from "assert";
            function verdict(fn, x, y) {
                try { fn(x,y); return "1"; }
                catch(e) { if (!(e instanceof a.AssertionError)) throw e; return "0"; }
            }
            function run(x,y) {
                let out = "";
                for (const fn of [a.equal, a.deepEqual, a.strict.equal, a.strict.deepEqual,
                                  a.notEqual, a.notDeepEqual, a.strict.notEqual, a.strict.notDeepEqual]) {
                    out += verdict(fn, x, y);
                }
                console.log(out);
            }
            run(NaN, NaN); run(-0, 0); run(null, undefined); run(false, "  ");
            run(true, "0x1"); run(1, "1e0"); run("0", "00"); run(null, 0);
            run("NaN", NaN); run(BigInt("12345678901234567890"), "012345678901234567890");
            run([1], true); run([], 0); run({valueOf(){return 2;}}, "2");
            run({}, {}); run([1], ["1"]); run({missing:undefined}, {}); run(new Array(1), [undefined]);
            run(Object.create(null), {}); run({[Symbol("k")]:1}, {});
            run(new Set([1]),new Set(["1"])); run(new Map([[1,"2"]]), new Map([["1",2]]));
            const x = {n:1}; x.self = x;
            const y = {n:"1"}; y.self = y;
            run(x,y);
        """, "11110000\n" + "11000011\n"*5 + "00001111\n"*3 + "11000011\n"
             + "10000111\n"*3 + "01011010\n01001011\n" + "00001111\n"*2 + "01001011\n"*5)

    def test_competing_primitive_collection_keys(self):
        self.compare("""
            import a from "assert";
            a.notDeepEqual(new Set(["1","01"]), new Set(["1",1]));
            a.deepEqual(new Set([1,"1"]), new Set(["1","01"]));
            a.deepEqual(new Set(["1","01","z"]), new Set([1,"1","z"]));
            a.notDeepEqual(new Set(["1",1,"z"]), new Set(["01",1,"z"]));
            a.deepEqual(new Map([["1",1],["01",2]]),new Map([[1,"2"],["1","1"]]));
            a.notDeepEqual(new Map([["1",1],[1,1]]),new Map([["01",1],[1,1]]));
            a.strict.notDeepEqual(new Set([1]),new Set(["1"]));
            console.log("ok");
        """, "ok\n")

    def test_node_24_legacy_array_null_is_directional(self):
        self.compare("""
            import a from "assert";
            a.deepEqual([1], [null]);
            a.notDeepEqual([null], [1]);
            a.notDeepEqual({n:1}, {n:null});
            const x = new Array(2), y = new Array(2);
            x[1] = 1; y[1] = null;
            a.notDeepEqual(x, y);
            a.notDeepStrictEqual([1], [null]);
            a.strict.notDeepEqual([1], [null]);
            console.log("ok");
        """, "ok\n")

    def test_catchable_assertion_errors_and_actual_throws(self):
        self.compare("""
            import a, {throws, doesNotThrow, ifError, AssertionError} from "node:assert";
            const actual = {value:1};
            const expected = {value:2};
            try { a.deepEqual(actual, expected, "different"); }
            catch(e) {
                console.log(e instanceof Error, e instanceof AssertionError, e.constructor===AssertionError,
                            e.name, e.code, e.message, e.operator, e.generatedMessage);
                console.log(e.actual===actual, e.expected===expected);
            }
            throws(()=>a(false), {operator:"==", actual:false, expected:true});
            throws(()=>a.strict.equal(1,"1"), {name:"AssertionError", code:"ERR_ASSERTION", operator:"strictEqual"});
            throws(()=>a.fail("marker"), /marker/);
            throws(()=>a.ifError(0), AssertionError);
            ifError(null); ifError(undefined);
            const original = new TypeError("broken");
            const boom = () => { throw original; };
            throws(boom, TypeError);
            throws(boom, {name:"TypeError", message:/rok/});
            throws(boom, e=>e===original);
            throws(()=>{throw undefined;});
            throws(()=>{throw "sentinel";}, /sentinel/);
            throws(()=>{throw {detail:{id:4}};}, {detail:{id:4}});
            throws(()=>throws(boom, RangeError), AssertionError);
            throws(()=>throws(boom, /other/), AssertionError);
            throws(()=>throws(boom, ()=>1), AssertionError);
            throws(()=>throws(()=>false), AssertionError);
            throws(()=>doesNotThrow(boom, TypeError), AssertionError);
            doesNotThrow(()=>a.equal(7, "7"));
            try { doesNotThrow(boom, RangeError); } catch(e) { console.log(e===original); }
            try { a.strictEqual(0, -0, original); } catch(e) { console.log(e===original); }
            console.log("done");
        """, "true true true AssertionError ERR_ASSERTION different deepEqual false\ntrue true\ntrue\ntrue\ndone\n")

    def test_regexp_state_and_comparison_failures(self):
        self.compare("""
            import a from "assert";
            const re = /foo/g;
            a.match("foo",re);
            console.log(re.lastIndex);
            a.doesNotMatch("foo",re);
            console.log(re.lastIndex);
            a.throws(()=>a.match(1,/1/), a.AssertionError);
            a.throws(()=>a.doesNotMatch("yes",/yes/), a.AssertionError);
            a.throws(()=>a.strictEqual(1), {code:"ERR_MISSING_ARGS"});
            a.throws(()=>a.throws(1), {code:"ERR_INVALID_ARG_TYPE"});
            a.throws(()=>a.throws(()=>{throw Error("x");},"x"), {code:"ERR_AMBIGUOUS_ARGUMENT"});
            a.throws(()=>a.equal({valueOf(){throw Error("coercion");}},1), /coercion/);
            console.log("ok");
        """, "3\n0\nok\n")

    def test_unsupported_features_never_count_as_throws(self):
        for expr, message in (
            ('a.throws(()=>missingName())', "Undefined name"),
            ('function f(){a.doesNotThrow(f);} f()', "allocation limit"),
            ('const x={valueOf(){return a.equal(x,1);}}; a.equal(x,1)', "Maximum call stack size exceeded"),
            ('a.throws(()=>a.deepEqual({get x(){return 1;}},{x:1}))', "Unsupported getter"),
            ('a.throws(()=>a.partialDeepStrictEqual({},{}))', "partialDeepStrictEqual"),
            ('a.throws(()=>a.equal(BigInt("16"),"0x10"))', "nondecimal BigInt"),
            ('a.throws(()=>require("node:not-a-real-module"))', "require('node:not-a-real-module')"),
            ('const spec="node:inspector"; a.throws(()=>require(spec))', "node:inspector"),
        ):
            with self.subTest(expr=expr):
                # Only a recursion error may be caught, so any other limit must not print the marker.
                handler = "if (e instanceof RangeError) throw e;" if "call stack" in message else 'console.log("hidden");'
                path = self.write("bad.cjs", 'const a=require("assert");try {'+expr+'}catch(e){'+handler+'}')
                result = self.cli(ROOT / "bloodjs", path, status=1)
                self.assertIn(message, result.stderr)
                self.assertNotIn("hidden", result.stdout)
        path = self.write("deep.cjs", 'require("assert").throws(function f(){f();}, RangeError)')
        self.cli(ROOT / "bloodjs", path)

    def test_rejects_never_counts_as_a_synchronous_throw(self):
        path = self.write("bad.cjs", 'const a=require("assert"); a.throws(()=>a.rejects(()=>42));')
        result = self.cli(ROOT / "bloodjs", path, status=1)
        self.assertIn("Missing expected exception", result.stderr)

    def test_fail_and_repair_in_both_module_formats(self):
        for name, header in (
            ("case.test.mjs", 'import test from "node:test"; import a from "node:assert";'),
            ("case.test.cjs", 'const {test}=require("node:test"); const a=require("assert");'),
        ):
            source = header + """
                const read = () => "4";
                test("loose", () => a.deepEqual([read()], [4], "bad reading"));
                test("strict", () => a.throws(()=>a.strict.equal(4,"4"), a.AssertionError));
            """
            for failed in (0, 1, 0):
                path = self.write(name, source.replace('=> "4"', '=> "5"') if failed else source)
                for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                    with self.subTest(binary=binary, name=name, failed=failed):
                        result = self.cli(ROOT / binary, mode, "--json", path, status=failed)
                        report = json.loads(result.stdout)
                        self.assertEqual(
                            [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                            ["bloodjs", 1, 2-failed, failed, 0], report,
                        )
                        self.assertEqual(len(report["errors"]), failed, report)
                        if failed:
                            self.assertIn("bad reading", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
