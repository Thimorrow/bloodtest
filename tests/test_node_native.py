"""Exercise the compiled CLI, including differential assertion checks with Node."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
NODE = shutil.which("node")
IMPORTS = """
const test = require("node:test");
const { describe, it, before, after, beforeEach, afterEach } = test;
const assert = require("node:assert/strict");
"""


class NodeNative(unittest.TestCase):
    def execute(self, *sources, match="", ext="js"):
        with TemporaryDirectory() as tmp:
            for i, source in enumerate(sources):
                Path(tmp, f"{i}.test.{ext}").write_text(source)
            args = [BIN, "--native", "--json", "--serial", "--no-isolate"]
            if match:
                args.extend(["-t", match])
            env = {**os.environ, "PATH": "", "HOME": tmp, "XDG_CACHE_HOME": tmp,
                   "BLOODTEST_NO_CACHE": "1"}
            proc = subprocess.run(args, cwd=tmp, env=env, capture_output=True, text=True,
                                  timeout=30, check=False)
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, int(report["failed"] > 0), proc)
        self.assertEqual(report["engine"], "blood")
        for key in ["logs", "errors"]:
            report[key] = [line.partition(" > ")[2] for line in report[key]]
        return report

    def check(self, source, *, passed=0, failed=0, skipped=0, match="", imports=IMPORTS):
        report = self.execute(imports + source, match=match)
        counts = report["passed"], report["failed"], report["skipped"]
        self.assertEqual(counts, (passed, failed, skipped), report)
        self.assertEqual(bool(report["errors"]), bool(failed), report)
        self.logs = report["logs"]
        return report["errors"]

    def test_registration_forms(self):
        self.check(
            """
            test("name", () => console.log("name"));
            test(function named() { console.log("named"); });
            test("null options", null, () => {});
            test("no skip", { skip: false, todo: undefined }, async () => {});
            test("unused context", (t) => {});
            test("returned function", () => () => { throw Error("not a cleanup") });
            describe("suite", () => it("arrow", () => {}));
            test.suite("alias", () => { test.it("nested", () => {}); });
            """,
            passed=8,
        )
        self.assertEqual(self.logs, ["name", "named"])
        self.check(
            'test(function named() {}); test("x", () => {});', passed=1, skipped=1, match="named"
        )

    def test_skip_and_todo_never_run_or_pass(self):
        self.check(
            """
            test("sentinel", () => {});
            const bad = () => { throw Error("must not run") };
            test.skip("a", bad); test.todo("b", bad); test.todo("c");
            test("d", { skip: true }, bad); test("e", { todo: "later" }, bad);
            test("f", { skip: "" }, bad); test.skip("g", { skip: false }, bad);
            describe.skip("h", bad); describe.todo("i", bad);
            describe("j", { skip: "why" }, bad);
            """,
            skipped=10, passed=1,
        )

    def test_hooks_run_in_the_order_of_node(self):
        source = """
            const log = (text) => () => console.log("#" + text);
            before(log("before")); after(log("after"));
            beforeEach(async () => { await 0; log("each")(); });
            afterEach(log("end"));
            describe("suite", () => {
              it("a", log("a"));
              beforeEach(log("inner each")); before(log("inner before"));
              afterEach(log("inner end 1")); afterEach(log("inner end 2"));
              after(log("inner after"));
              describe("deep", () => { it("b", log("b")); });
              it.skip("c", log("c"));
            });
            test("d", log("d"));
            before(() => log("returned function"));
        """
        self.check(source, passed=3, skipped=1)
        if NODE:
            args = [NODE, "--test-reporter=tap", "--input-type=commonjs", "-e", IMPORTS + source]
            out = subprocess.run(args, capture_output=True, text=True, timeout=30, check=True)
            expected = [line for line in out.stdout.splitlines() if line.startswith("#")]
            expected = [line for line in expected if not line.startswith("# ")]
            self.assertEqual(self.logs, expected)

    def test_failures_keep_the_original_error(self):
        errors = self.check(
            """
            test("sync", () => { throw RangeError("one") });
            test("async", async () => { await 0; throw Error("two") });
            test("falsy", () => { throw undefined });
            test("assert", () => assert.equal(1, 2));
            test("own error", () => assert.ok(false, RangeError("three")));
            test("own text", () => assert.ok(false, "four"));
            test("rejects", async () => assert.rejects(Promise.reject(Error("five")), TypeError));
            describe("suite", () => {
              beforeEach(() => { throw Error("six") });
              it("body", () => console.log("must not run"));
            });
            describe("other", () => {
              before(async () => { throw Error("seven") });
              it("a", () => {}); it("b", () => {});
            });
            test("passes", () => {});
            """,
            passed=1,
            failed=10,
        )
        self.assertEqual(self.logs, [])
        for error, text in zip(
            errors,
            [
                "sync: RangeError: one",
                "async: Error: two",
                "falsy: undefined",
                "AssertionError [ERR_ASSERTION]: Expected 1 to strictly equal 2",
                "own error: RangeError: three",
                "own text: AssertionError [ERR_ASSERTION]: four",
                "Error: five",
                "Error: six",
                "Error: seven",
            ],
        ):
            self.assertIn(text, error)

    def test_stack_starts_at_the_assertion(self):
        for call in ["equal(1, 2)", "ok(0)", "throws(() => {})", "fail()", "ifError(1)"]:
            with self.subTest(call):
                source = f'test("x", function caller() {{ assert.{call}; }});'
                (error,) = self.check(source, failed=1)
                self.assertTrue(error.split("\n")[-3].startswith("caller@"), error)

    def test_unsupported_use_in_a_test_fails_even_if_caught(self):
        for use in [
            't.test("child", () => {})',
            "t.mock",
            "t.name = 1",
            '"after" in t',
            'test("child", () => {})',
            'describe("child", () => {})',
            "after(() => {})",
            "test.mock.fn()",
            "test.run()",
            "new assert.CallTracker()",
        ]:
            for source in [
                f'test("x", (t) => {{ {use} }});',
                f'test("x", (t) => {{ try {{ {use} }} catch {{}} }});',
                f'test("x", async (t) => {{ await 0; assert.throws(() => {{ {use} }}) }});',
                f'beforeEach((t) => {{ try {{ {use} }} catch {{}} }}); test("x", () => {{}});',
            ]:
                with self.subTest(source):
                    (error,) = self.check(source, failed=1)
                    self.assertIn("nsupported", error)

    def test_unsupported_registration_fails_the_file(self):
        for use in [
            'test("x", { timeout: 5 }, () => {})',
            'test("x", { only: true }, () => {})',
            'test("x", { concurrency: false }, () => {})',
            'test("x", { skip: 1 }, () => {})',
            'test("x", () => {}, 5000)',
            'test("x", (t, done) => done())',
            'test("x", function* () {})',
            'test("x", async function* () {})',
            'test("x")',
            'test(5, () => {})',
            'test.only("x", () => {})',
            'describe.only("x", () => {})',
            'describe("x", { concurrency: true }, () => {})',
            'describe("x", async () => {})',
            'describe("x", async () => { throw 1 })',
            'describe("x", (s) => { s.name })',
            "before(() => {}, { timeout: 5 })",
            "before((t, done) => done())",
            "beforeEach(null)",
            "test.mock.method({}, 'x')",
            "test.snapshot.setResolveSnapshotPath(() => {})",
        ]:
            with self.subTest(use):
                errors = self.check(f'test("ok", () => {{}}); {use}', failed=1)
                self.assertIn("nsupported", errors[0])
                # An import guard cannot hide it either.
                source = f'test("ok", () => {{}}); try {{ {use} }} catch {{}}'
                errors = self.check(source, passed=1, failed=1)
                self.assertIn("nsupported", errors[0])

    def test_detached_failures_reach_the_host(self):
        for source in [
            'test("x", () => { assert.rejects(Promise.resolve()) });',
            '(async () => { await test("a", () => {}); test("lost", () => {}) })();',
        ]:
            with self.subTest(source):
                result = self.execute(IMPORTS + source)
                self.assertIn("Unhandled promise rejection", result["errors"][0])

    def test_shared_files_do_not_leak_failures(self):
        reports = self.execute(
            IMPORTS + 'test("a", () => {}); test("b", { timeout: 1 }, () => {});',
            IMPORTS + 'test("c", (t) => { try { t.mock } catch {} });',
            IMPORTS + 'test("d", () => {});',
        )
        self.assertEqual((reports["passed"], reports["failed"]), (1, 2), reports)
        self.assertIn("c: ", reports["errors"][1])

    def test_node_deep_comparisons_and_assert_instances(self):
        self.check(
            """
            const legacy = require("node:assert");
            class A { constructor(n = 1) { this.n = n } }
            class B extends A {}
            test("reference cycles", () => {
              const a = new Map(), b = new Map();
              a.set(1, a); b.set(1, b);
              assert.deepEqual(a, b);
              assert.throws(() => assert.deepEqual(a, new Map()), assert.AssertionError);
              const x = {}, y = {};
              x.next = x; y.next = y;
              assert.deepStrictEqual(x, y);
              assert.notDeepStrictEqual(x, { next: {} });
            });
            test("prototypes and getters", () => {
              let calls = 0;
              const obj = { get n() { return ++calls; } };
              assert.deepStrictEqual(obj, { n: 1 });
              assert.strictEqual(calls, 1);
              assert.deepEqual(new A(), new A());
              assert.throws(() => assert.notDeepEqual(new A(), new A()), { code: "ERR_ASSERTION" });
              assert.notDeepStrictEqual(new A(), new B());
              new assert.Assert({ skipPrototype: true }).deepStrictEqual(new A(), new B());
              const loose = new legacy.Assert({ strict: false });
              loose.deepEqual({ n: 1 }, { n: "1" });
              legacy.deepEqual(1, "1");
              legacy.notDeepEqual([1], [2]);
              assert.throws(() => loose.deepStrictEqual(1, "1"), { operator: "deepStrictEqual" });
            });
            test("ordered partial match", () => {
              assert.partialDeepStrictEqual({}, {});
              assert.partialDeepStrictEqual({rows:[1, 2, {x: 2, y: 3}]}, {rows:[1, {x: 2}]});
              assert.throws(() => assert.partialDeepStrictEqual([1, 2], [2, 1]),
                { code: "ERR_ASSERTION", operator: "partialDeepStrictEqual" });
              assert.throws(() => assert.partialDeepStrictEqual([1, 2], [1, 1]),
                { code: "ERR_ASSERTION" });
            });
            """,
            passed=3,
        )

    def test_module_shapes(self):
        self.check(
            """
            test("shapes", () => {
              const legacy = require("node:assert");
              assert.equal(require("assert/strict"), assert);
              assert.equal(legacy.strict, assert);
              assert.equal(assert.strict, assert);
              assert.equal(test.test, test);
              assert.equal(test.default, undefined);
              assert(true);
              legacy.equal(1, "1");
              legacy.notEqual(1, 2);
              legacy.equal(NaN, NaN);
              assert.throws(() => legacy.equal(1, 2), assert.AssertionError);
              assert.throws(() => legacy.strictEqual(1, "1"), { code: "ERR_ASSERTION" });
            });
            """,
            passed=1,
        )

    def test_bundled_imports(self):
        for name, source in {
            "default": """
                import test from "node:test"; import assert from "node:assert/strict";
                test("x", () => assert.equal(1, 1)); test("y", () => assert(false));""",
            "named": """
                import { test, describe, mock } from "node:test";
                import { equal, strict as assert } from "node:assert";
                describe("s", () => { test("x", () => equal(1, "1")); });
                test("y", () => assert.equal(1, "1"));""",
            "namespace": """
                import * as nt from "node:test"; import * as assert from "assert/strict";
                nt.it("x", () => assert.ok(1)); nt.default("y", () => assert.default(0));""",
            "require": """
                const test = require("node:test"); const { ok } = require("node:assert/strict");
                test("x", () => ok(1)); test("y", () => ok(0));""",
        }.items():
            for loader in ["js", "ts"]:
                with self.subTest(name=name, loader=loader):
                    report = self.execute(source, ext=loader)
                    self.assertEqual((report["passed"], report["failed"]), (1, 1), report)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_assertions_agree_with_node(self):
        script = f"""
            const run = async (assert, legacy) => {{
              const boom = () => {{ throw new TypeError("boom") }};
              const args = function () {{ return arguments }};
              const results = {{}};
              for (const source of {json.dumps(CASES)}) {{
                let result = "ok";
                try {{
                  await eval(source);
                }} catch (e) {{
                  result = [e?.name, e?.code, e?.operator, e?.generatedMessage].join();
                }}
                results[source] = result;
              }}
              return JSON.stringify(results);
            }};
        """
        node = f'{script} run(require("assert/strict"), require("assert")).then(console.log)'
        out = subprocess.run(
            [NODE, "-"], input=node, capture_output=True, text=True, timeout=30, check=True
        )
        result = self.execute(script + """
          test("compare", async () => {
            console.log(await run(require("node:assert/strict"), require("node:assert")));
          });
        """)
        self.assertEqual((result["passed"], result["failed"]), (1, 0), result)
        actual = json.loads(result["logs"][0])
        expected = json.loads(out.stdout)
        self.assertEqual(len(expected), len(set(CASES)))
        self.assertIn("ok", expected.values())
        for source, result in expected.items():
            with self.subTest(source):
                self.assertEqual(actual[source], result)


VALUES = """
0 | -0 | NaN | 1 | 1n | "1" | "" | null | undefined | true | Symbol.iterator | boom
{} | [] | [1] | [,] | [undefined] | {0: 1} | {a: undefined} | {a: 1, b: 2} | {b: 2, a: 1}
{a: NaN} | {a: -0} | {a: 0} | {a: {b: [1]}} | {a: {b: [2]}} | {[Symbol.iterator]: 1}
Object.create(null) | Object.assign([1], {x: 1}) | {get a() { return 1 }, b: 2}
new Map() | new Set() | new Map([[1, {a: 1}]]) | new Map([[1, {a: 2}]]) | new Map([[1, undefined]])
new Map([[2, undefined]]) | new Map([[{a: 1}, 1]]) | new Set([1, {a: 1}]) | new Set([{a: 1}, 1])
new Set([{a: 1}, {a: 1}]) | new Set([{a: 1}, {a: 2}]) | new Set([NaN]) | new Set([-0]) | new Set([0])
new Date(0) | new Date(1) | new Date(NaN) | /a/ | /a/g | /b/ | {[Symbol.toStringTag]: "x"}
"""
VALUES = [value for line in VALUES.strip().split("\n") for value in line.split(" | ")]
CASES = [
    f"assert.{method}({a}, {b})"
    for method in ["deepStrictEqual", "notDeepStrictEqual"]
    for a in VALUES
    for b in VALUES
]
CASES += [
    f"{call}({a}, {b})"
    for call in ["assert.equal", "assert.notStrictEqual", "legacy.equal", "legacy.notEqual"]
    for a in VALUES[:13]
    for b in VALUES[:13]
]
CASES += [f"assert.ok({value})" for value in VALUES[:13]]
EXPECTED = """
undefined | null | Error | TypeError | RangeError | /boom/ | /^TypeError: boom$/ | /other/ | "boom"
"other" | {} | {message: "boom"} | {message: /oo/} | {message: /x/} | {name: "TypeError"} | {code: 1}
{code: undefined} | new TypeError("boom") | new TypeError("x") | new Error("boom") | 5 | [1]
() => true | () => false | () => 1 | () => {} | (e) => e.message === "boom" | () => { throw 1 }
undefined, "text" | RangeError, "text" | "text", "text" | RangeError, new Error("mine")
"""
for value in [v for line in EXPECTED.strip().split("\n") for v in line.split(" | ")]:
    CASES += [f"assert.throws({fn}, {value})" for fn in ["boom", "() => {}", "() => { throw null }"]]
    CASES += [f"assert.doesNotThrow({fn}, {value})" for fn in ["boom", "() => {}"]]
    CASES += [
        f"assert.{method}({input}, {value})"
        for method in ["rejects", "doesNotReject"]
        for input in ["async () => boom()", "async () => {}", "Promise.reject('boom')"]
    ]
CASES += """
assert() | assert.ok() | assert(0, "text") | assert(0, new RangeError("mine")) | assert.equal(1)
assert.equal() | assert.equal(1, 2, "text") | assert.equal(1, 2, new RangeError("mine"))
assert.equal(1, 2, null) | assert.equal(1, 1, "text") | assert.deepEqual({}, {a: 1}, "text")
assert.fail() | assert.fail("text") | assert.fail(null) | assert.fail(new RangeError("mine"))
assert.ifError() | assert.ifError(null) | assert.ifError(0) | assert.ifError(new Error("x"))
assert.match("abc", /b/) | assert.match("abc", /x/) | assert.match(5, /5/) | assert.match("a", "a")
assert.match("abc", /x/, "text") | assert.doesNotMatch("abc", /b/) | assert.doesNotMatch("abc", /x/)
assert.doesNotMatch(5, /x/) | assert.doesNotMatch("a", "a") | assert.throws() | assert.throws(5)
assert.throws(Promise.resolve()) | assert.throws(async () => {}) | assert.doesNotThrow(5)
assert.rejects() | assert.rejects(5) | assert.rejects(boom) | assert.rejects(() => 5)
assert.rejects({then() {}}) | assert.rejects({then(a, b) { b(1) }, catch() {}})
assert.doesNotReject(boom) | assert.doesNotReject(() => 5) | assert.doesNotReject(5)
""".strip().replace("\n", " | ").split(" | ")

# The legacy comparison ignores prototypes and uses loose primitive equality.
# A partial comparison accepts only an ordered subsequence and distinct entries.
PAIRS = [
    ("1", '"1"'), ("NaN", "NaN"), ("-0", "0"), ("1n", "1"), ("null", "undefined"),
    ("new Number(1)", "1"), ("new Number(-0)", "new Number(0)"),
    ("{x:1}", '{x:"1"}'), ("{x:undefined}", "{}"), ("Object.create(null)", "{}"),
    ("{[Symbol.iterator]:1}", "{[Symbol.iterator]:2}"),
    ("[{x:1,y:2}]", "[{x:1}]"), ("[1,2,3]", "[1,3]"), ("[1,2,3]", "[3,1]"),
    ("[,1]", "[1,,]"), ("[1,2,3]", "[1,1]"), ("[,]", "[undefined]"), ("[1,2]", "[,2]"),
    ("new Map([[{x:1,y:2},3]])", "new Map([[{x:1},3]])"),
    ("new Map([[1,0]])", 'new Map([["1","0"]])'),
    ("new Set([1,2])", 'new Set(["2",1])'), ("new Set([{n:1},{n:2}])", "new Set([{n:1},{n:1}])"),
    ("new Set([{n:1, k:1}])", "new Set([{n:1}])"),
    ("new Date(NaN)", "new Date(NaN)"), ("new Date(5)", "new Date(6)"),
    ("new TypeError('a')", "new Error('a')"),
    ("new Error('a',{cause:1})", "new Error('a')"),
    ("Object.assign(/x/g,{lastIndex:1})", "/x/g"),
    ("new Uint8Array([1,2,3])", "new Uint8Array([1,3])"),
    ("new Uint8Array([1,2])", "new Int8Array([1,2])"),
    ("new DataView(Uint8Array.of(1,2).buffer,1)", "new DataView(Uint8Array.of(2).buffer)"),
    ("new Float64Array([NaN])", "new Float64Array([NaN])"),
    ("new WeakSet()", "new WeakSet()"), ("Promise.resolve(1)", "Promise.resolve(1)"),
]
CASES += [
    f"{call}({left}, {right})"
    for call in ("legacy.deepEqual", "legacy.notDeepEqual", "assert.deepStrictEqual",
                 "assert.partialDeepStrictEqual")
    for a, b in PAIRS
    for left, right in dict.fromkeys(((a, b), (b, a)))
]
CASES += [
    'new assert.Assert({diff:"bad"})', "assert.partialDeepStrictEqual()",
    'new assert.Assert({strict:false}).equal(1,"1")', 'new assert.Assert().equal(1,"1")',
    "assert.fail(1, 2)", "assert.fail(1, 2, 'bad')", "assert.fail(1, 2, null, 'op')",
]


if __name__ == "__main__":
    unittest.main()
