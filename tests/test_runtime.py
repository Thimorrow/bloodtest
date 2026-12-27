"""Native runtime regressions. Run python3 tests/test_runtime.py after make."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class NativeRuntime(unittest.TestCase):
    def check(self, source, *, passed=0, failed=0, skipped=0, match=None, timeout=12):
        with TemporaryDirectory() as root:
            Path(root, "case.test.js").write_text(source)
            args = [BIN, "--native", "--json"]
            if match is not None:
                args.extend(["-t", match])
            proc = subprocess.run(
                args, cwd=root, capture_output=True, text=True, timeout=timeout, check=False
            )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "blood", report)
        self.assertEqual(
            (report["passed"], report["failed"], report["skipped"]),
            (passed, failed, skipped),
            report,
        )
        self.assertEqual(bool(report["errors"]), bool(failed), report)
        return report["errors"]

    def test_plain_equality_keeps_its_edge_cases(self):
        self.check(
            """
            const differ = (a, b) => {
              expect(a).not.toEqual(b);
              expect(a).not.toStrictEqual(b);
              expect({ deep: [a] }).not.toEqual({ deep: [b] });
            };
            test("different", () => {
              differ({ n: 0 }, { n: -0 });
              differ([1, 2], [1, 2, 3]);
              differ({ a: 1 }, { b: 1 });
              differ({ a: null }, { a: {} });
              differ({ 0: 1 }, [1]);
              differ({ [Symbol.for("s")]: 1 }, { [Symbol.for("s")]: 2 });
              differ(Object.assign([1], { extra: 1 }), Object.assign([1], { extra: 2 }));
            });
            test("same", () => {
              expect({ a: NaN, b: [undefined] }).toStrictEqual({ a: NaN, b: [undefined] });
              expect({ a: 1, b: 2 }).toStrictEqual({ b: 2, a: 1 });
              expect({ a: 1, b: undefined }).toEqual({ a: 1 });
              expect({ a: 1, b: undefined }).not.toStrictEqual({ a: 1 });
              expect([, 1]).toEqual([undefined, 1]);
              expect([, 1]).not.toStrictEqual([undefined, 1]);
              const a = { n: 1 }, b = { n: 1 };
              a.self = a;
              b.self = b;
              expect(a).toEqual(b);
            });
            """,
            passed=2,
        )

    def test_deep_recursion(self):
        self.check(
            """
            const depth = n => n ? 1 + depth(n - 1) : 0;
            test("deep", () => { expect(depth(20000)).toBe(20000) });
            """,
            passed=1,
        )

    def test_time_limit_stops_compiled_loops(self):
        # Warm functions run as JIT code, which JavaScriptCore stops differently.
        errors = self.check(
            """
            const spin = n => { let x = 0; for (let i = 0; i < n; i++) x = (x + i) | 0; return x };
            for (let i = 0; i < 2000; i++) spin(1000);
            test("endless", () => { while (true) spin(10) });
            """,
            failed=1,
            # JSC counts five seconds of thread CPU. A heavily shared host
            # can need more wall time before that clock reaches the limit.
            timeout=30,
        )
        self.assertRegex(errors[0], "terminated|timeout")

    @unittest.skipUnless(sys.platform == "darwin", "macOS code signature")
    def test_signature_allows_jit(self):
        proc = subprocess.run(
            ["codesign", "-d", "--entitlements", "-", BIN],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("com.apple.security.cs.allow-jit", proc.stdout)

    def test_async_hooks_count_cases_and_keep_all_errors(self):
        errors = self.check(
            """
            let n = 0;
            beforeEach(async () => { await 0; if (++n === 1) throw Error("setup") });
            afterEach(async () => { await 0; if (n < 4) throw Error("outer " + n) });
            describe("nested", () => {
              afterEach(() => { if (n < 3) throw Error("inner " + n) });
              test.each([1, 2, 3, 4])("row %d", async row => {
                await Promise.resolve();
                expect(row).toBe(n);
                if (row <= 2) throw Error("body " + row);
              });
            });
            """,
            passed=1,
            failed=3,
        )
        expected = [
            "row 1 (beforeEach): Error: setup",
            "row 1 (afterEach): Error: inner 1",
            "row 1 (afterEach): Error: outer 1",
            "row 2: Error: body 2",
            "row 2 (afterEach): Error: inner 2",
            "row 2 (afterEach): Error: outer 2",
            "row 3 (afterEach): Error: outer 3",
        ]
        self.assertEqual(len(errors), len(expected), errors)
        for error, text in zip(errors, expected):
            self.assertIn("nested > " + text, error)

    def test_failed_setup_blocks_only_selected_descendants(self):
        errors = self.check(
            """
            let ran = false;
            describe("broken", () => {
              beforeAll(async () => { await 0; throw Error("setup") });
              afterAll(async () => { await 0; throw Error("cleanup") });
              test("pick first", () => { ran = true });
              test.skip("pick skipped");
              describe("child", () => {
                beforeAll(() => { ran = true });
                test.each([2, 3])("pick %d", () => { ran = true });
                test("filtered", () => { ran = true });
              });
            });
            test("pick sibling", () => expect(ran).toBe(false));
            """,
            passed=1,
            failed=3,
            skipped=2,
            match="pick",
        )
        self.assertEqual(len(errors), 2)
        self.assertIn("broken > beforeAll: Error: setup", errors[0])
        self.assertIn("broken > afterAll: Error: cleanup", errors[1])

    def test_suite_cleanup_alone_fails_the_run(self):
        errors = self.check(
            """
            test("ok", () => {});
            afterAll(() => { throw Error("first") });
            afterAll(async () => { await 0; throw Error("second") });
            """,
            passed=1,
            failed=1,
        )
        self.assertEqual(len(errors), 2)
        self.assertIn("afterAll: Error: first", errors[0])
        self.assertIn("afterAll: Error: second", errors[1])

    def test_late_registration_from_async_tests(self):
        errors = self.check(
            """
            test("direct", async () => { await 0; test("late", () => {}) });
            test("skip", async () => { await 0; test.skip("late") });
            test("table", async () => { await 0; it.skip.each([1])("late", () => {}) });
            test("hook", async () => { await 0; afterEach(() => {}) });
            test("sibling", () => {});
            """,
            passed=1,
            failed=4,
        )
        for error in errors:
            self.assertIn("after collection", error)

    def test_returned_thenable_and_unprintable_error_do_not_hide_failures(self):
        errors = self.check(
            """
            let reads = 0;
            describe("inner", () => {
              test("thenable", () => ({
                get then() {
                  if (++reads === 1) return (_, reject) => reject(Error("lost"));
                }
              }));
              test("opaque", () => { throw Object.create(null) });
            });
            test("sibling", () => expect(reads).toBe(1));
            """,
            passed=1,
            failed=2,
        )
        self.assertIn("inner > thenable: Error: lost", errors[0])
        self.assertIn("inner > opaque: Unprintable thrown value", errors[1])

    def test_invalid_registration_cannot_hide_behind_a_passing_test(self):
        for registration, message in [
            ('test.each([[1, 2], [3]])("row", (x, done) => {})', "more arguments"),
            ('describe.each([1])("group", (x, done) => {})', "more arguments"),
            ('test.each([])("row", () => {})', "non-empty array"),
            ('test.each`x\n${1}`("row", () => {})', "non-empty array"),
            ('test("lazy", function* () { throw Error() })', "Generator"),
            ('test.each([1])("row", async function* (x) {})', "Generator"),
            ("beforeEach(function* () { throw Error() })", "Generator"),
            ('describe("async", async () => { throw Error("collection failed") })', "collection failed"),
        ]:
            with self.subTest(registration=registration):
                errors = self.check('test("ok", () => {});' + registration, failed=1)
                self.assertIn(message, errors[0])

    def check_type_errors(self, assertions):
        source = "\n".join(
            f'test("bad {i}", () => {x});' for i, x in enumerate(assertions)
        )
        errors = self.check(source, failed=len(assertions))
        self.assertEqual(len(errors), len(assertions))
        for i, error in enumerate(errors):
            self.assertIn(f"bad {i}: TypeError", error)

    def test_numeric_matchers_validate_both_operands_before_negation(self):
        self.check_type_errors(
            [
                'expect("10").toBeGreaterThan(2)',
                'expect(10).toBeGreaterThan("2")',
                'expect("10").not.toBeLessThan(2)',
                "expect(10).not.toBeLessThan(null)",
                "expect(true).toBeGreaterThanOrEqual(1)",
                'expect(2n).not.toBeGreaterThanOrEqual("3")',
                "expect(0).toBeLessThanOrEqual(false)",
                "expect(null).not.toBeLessThanOrEqual(-1)",
                'expect("2").toBeCloseTo(2)',
                'expect(2).not.toBeCloseTo("3")',
                "expect(2n).toBeCloseTo(2n)",
                "expect(2n).not.toBeCloseTo(3n)",
                'expect(2).toBeCloseTo(2, "2")',
            ]
        )
        errors = self.check(
            """
            test("numbers and bigints", () => {
              expect(10n).toBeGreaterThan(2n);
              expect(10n).toBeGreaterThanOrEqual(10);
              expect(9).toBeLessThan(10n);
              expect(-4n).toBeLessThanOrEqual(-4n);
              expect(-1n).not.toBeGreaterThan(2n);
              expect(0.1 + 0.2).toBeCloseTo(0.3);
              expect(1).not.toBeCloseTo(1.1, 2);
              expect(Infinity).toBeCloseTo(Infinity);
            });
            test("wrong order", () => expect(1n).toBeGreaterThan(2n));
            test("wrong negation", () => expect(1).not.toBeCloseTo(1));
            """,
            passed=1,
            failed=2,
        )
        self.assertIn("wrong order: Error: expected 1n > 2n", errors[0])
        self.assertIn(
            "wrong negation: Error: expected 1 not to be close to 1", errors[1]
        )

    def test_invalid_matcher_inputs_fail_even_when_negated(self):
        self.check_type_errors(
            [
                "expect({}).toHaveLength(undefined)",
                "expect([]).not.toHaveLength(-1)",
                "expect(12).toMatch(/12/)",
                'expect("12").toContain(1)',
                "expect(() => {}).not.toThrow({})",
                "expect({}).toHaveProperty([])",
                "expect({}).toHaveProperty(new Array(1))",
                "expect(5).toMatchObject(5)",
            ]
        )

    def test_repeated_regex_and_supported_matcher_inputs(self):
        self.check(
            """
            test("values", () => {
              const p = /abc/g;
              p.lastIndex = 1;
              expect("abc").toMatch(p);
              expect("abc").toMatch(p);
              const fail = () => { throw TypeError("abc") };
              expect(fail).toThrow(p);
              expect(fail).toThrow(new TypeError("abc"));
              expect(fail).not.toThrow(new TypeError("ab"));
              expect(p.lastIndex).toBe(1);
              expect([{n: 1}]).toHaveProperty("[0].n", 1);
              let reads = 0;
              expect({get length() { return ++reads }}).toHaveLength(1);
            });
            """,
            passed=1,
        )

    def test_deep_equality_property_order_and_single_read(self):
        self.check(
            """
            test("enumerable keys", () => {
              const key = Symbol("id");
              const a = {x: 1, y: 2, [key]: 3, unused: undefined};
              const b = {y: 2, [key]: 3, x: 1};
              Object.defineProperty(b, "hidden", {value: 4});
              expect(a).toEqual(b);
              expect(a).not.toStrictEqual(b);
              expect(a).not.toEqual({...b, [key]: 4});
              expect(a).not.toEqual({...b, extra: 0});
              expect({x: undefined, y: 2}).not.toEqual({y: 2, z: 1});
              expect({x: -0}).not.toEqual({x: 0});
              expect({x: NaN}).toStrictEqual({x: NaN});
              const left = [1,,3], right = [1,undefined,3];
              left.note = 7; right.note = 7;
              expect(left).toEqual(right);
              expect(left).not.toStrictEqual(right);
              right.note = 8;
              expect(left).not.toEqual(right);
            });
            test("each getter is read once", () => {
              let reads = 0;
              const a = {x: {n: 1}};
              const b = {get x() { if (++reads > 1) throw Error("double read"); return {n: 1}; }};
              expect(a).toEqual(b);
              expect(reads).toBe(1);
            });
            """,
            passed=2,
        )

    def test_collections_cycles_and_symbol_keys(self):
        errors = self.check(
            """
            const a = new Set(), b = new Set(), alias = new Set([a]);
            a.add(a); b.add(b);
            const key = Symbol("key");
            test("collections", () => {
              expect(a).toEqual(b);
              expect(alias).not.toStrictEqual(a);
              expect(alias).toContain(a);
              expect(alias).not.toContain(b);
              const x = Error("x"), y = Error("y");
              expect(new Set([x, y])).toEqual(new Set([y, x]));
              const byRef = new Map([[x, 1], [y, 2]]);
              expect(byRef).toEqual(new Map([[y, 2], [x, 1]]));
              const map = new Map([[{id: 1}, 2], [{id: 1}, 3]]);
              expect(map).toEqual(new Map([[{id: 1}, 3], [{id: 1}, 2]]));
              expect(map).not.toEqual(new Map([[{id: 1}, 2], [{id: 1}, 2]]));
              const copy = new Map(map);
              copy[key] = "metadata";
              expect(map).not.toStrictEqual(copy);
              const obj = {extra: 1, [key]: a}, part = {[key]: b};
              obj.self = obj; part.self = part;
              expect(obj).toMatchObject(part);
            });
            test("alias", () => expect(a).toEqual(alias));
            test("symbol", () => expect({[key]: 1}).toMatchObject({[key]: 2}));
            """,
            passed=1,
            failed=2,
        )
        self.assertIn("alias: Error: expected", errors[0])
        self.assertIn("symbol: Error: expected", errors[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
