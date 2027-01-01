"""Exercise BloodJS hook collection and execution through the compiled CLIs."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class BloodHooks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.case = Path(tmp.name).resolve() / "hooks.test.ts"

    def report(self, passed, failed=0, skipped=0, *, mode="--blood", match=None):
        cli = "bloodjs" if mode == "--test" else "bloodtest"
        args = ["-t", match] if match else []
        result = subprocess.run(
            [ROOT / cli, mode, "--json", *args, self.case],
            cwd=self.case.parent, env={**os.environ, "PATH": ""},
            text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(result.returncode, int(failed > 0), result)
        data = json.loads(result.stdout)
        self.assertEqual((data["passed"], data["failed"], data["skipped"]),
                         (passed, failed, skipped), data)
        self.assertEqual(data["files"], 1)
        self.assertEqual(bool(data["errors"]), bool(failed), data)
        if mode == "--hybrid":
            self.assertEqual(data["engine"], "hybrid")
            self.assertEqual(data.get("bloodjs_files"), [str(self.case)], data)
            self.assertEqual(data.get("jsc_files", []), [])
            self.assertEqual(data["compiled"], 0)
        else:
            self.assertEqual(data["engine"], "bloodjs")
        return data

    def test_late_hooks_nested_order_and_captured_cleanup_state(self):
        self.case.write_text("""
            const log = [];
            test("first", () => log.push("first"));
            describe("group", () => {
                let count = 0;
                describe("inner", () => {
                    it.each([1, 2])("row %i", async (n) => {
                        expect(await Promise.resolve(n)).toBe(count);
                        log.push("body" + n);
                    });
                    beforeEach(() => {
                        count++;
                        const row = {n: count};
                        log.push("inner");
                        return async () => log.push("clean" + await Promise.resolve(row.n));
                    });
                    afterEach(() => log.push("inner end"));
                });
                beforeAll(async () => {
                    const state = [await Promise.resolve("done")];
                    log.push("group");
                    return () => log.push(state[0]);
                });
                beforeEach(() => { log.push("a"); return () => log.push("undo a"); });
                beforeEach(() => { log.push("b"); return () => log.push("undo b"); });
                afterEach(() => log.push("c"));
                afterEach(() => log.push("d"));
                afterAll(() => log.push("group end"));
            });
            test("last", () => log.push("last"));
            beforeAll(() => { log.push("start"); return () => console.log(log.join(",")); });
            beforeEach(() => log.push("outer"));
            afterEach(() => log.push("outer end"));
            afterAll(() => log.push("end"));
        """)
        order = ["start", "outer", "first", "outer end", "group"]
        for n in (1, 2):
            order.extend(["outer", "a", "b", "inner", f"body{n}", "inner end", "c",
                          "d", "outer end", f"clean{n}", "undo b", "undo a"])
        order.extend(["group end", "done", "outer", "last", "outer end", "end"])
        for mode in ("--blood", "--test", "--hybrid"):
            with self.subTest(mode=mode):
                self.assertEqual(self.report(4, mode=mode)["logs"],
                                 [f"{self.case} > {','.join(order)}"])

    def test_framework_aliases_and_repair(self):
        for api in ("bun:test", "vitest", "@jest/globals", "@rstest/core", "bloodtest"):
            with self.subTest(api=api):
                self.case.write_text(f"""
                    import {{beforeAll as begin, afterAll as finish, beforeEach as prep,
                            afterEach as check, test, expect}} from "{api}";
                    import {{value}} from "./input";
                    let read = null;
                    begin(() => {{ const shared = [value]; read = () => shared[0]; }});
                    prep(() => expect(read()).toBe(2));
                    test("sentinel", () => console.log("body"));
                    check(() => console.log("checked"));
                    finish(() => console.log(read()));
                """)
                for value in (2, 3, 2):
                    self.case.with_name("input.ts").write_text(f"export const value = {value};")
                    broken = value != 2
                    data = self.report(int(not broken), int(broken), mode="--hybrid")
                    logs = (["body"] if not broken else []) + ["checked", str(value)]
                    self.assertEqual(data["logs"], [f"{self.case} > {line}" for line in logs])
                    if broken:
                        self.assertIn("sentinel (beforeEach)", data["errors"][0])

    def test_failed_suite_counts_only_selected_descendants(self):
        self.case.write_text("""
            describe("broken", () => {
                test("pick one", () => console.log("unexpected"));
                describe("inner", () => {
                    beforeAll(() => console.log("unexpected"));
                    test.each([1, 2])("pick %d", () => console.log("unexpected"));
                    test("other", () => {});
                });
                test.skip("pick skipped");
                beforeAll(() => () => console.log("clean"));
                beforeAll(async () => { await Promise.reject("blocked"); });
                afterAll(() => { throw "teardown"; });
            });
            describe.skip("pick", () => {
                beforeAll(() => console.log("unexpected"));
                describe("child", () => {
                    test("one", () => {});
                    test.each([1, 2])("row %d", () => {});
                });
            });
            describe("other", () => {
                afterAll(() => console.log("unexpected"));
                test("filtered", () => {});
            });
            test("pick sibling", () => console.log("sibling"));
        """)
        data = self.report(1, 3, 6, match="pick")
        self.assertEqual(len(data["errors"]), 2)
        self.assertIn("broken > beforeAll", data["errors"][0])
        self.assertIn("blocked", data["errors"][0])
        self.assertIn("broken > afterAll", data["errors"][1])
        self.assertEqual(data["logs"], [f"{self.case} > clean", f"{self.case} > sibling"])

    def test_each_error_reported_once_per_case_and_teardown_continues(self):
        self.case.write_text("""
            let n = 0;
            beforeEach(() => { n++; return () => { throw "undo"; }; });
            afterEach(() => { throw "outer"; });
            describe("group", () => {
                beforeEach(() => { if (n === 1) throw "before"; });
                afterEach(async () => { await Promise.reject("inner"); });
                test.each([1, 2])("case %d", () => { throw "body"; });
            });
        """)
        errors = self.report(0, 2)["errors"]
        self.assertEqual(len(errors), 8)
        for i, error in enumerate(errors):
            self.assertIn(f"group > case {1 + i // 4}", error)
            self.assertIn(["before", "inner", "outer", "undo", "body", "inner", "outer", "undo"][i], error)
            if i % 4:
                self.assertIn("(afterEach)", error)

    def test_suite_cleanup_failure_and_late_registration_are_final(self):
        self.case.write_text("""
            test("passes", () => {});
            afterAll(() => afterEach(() => {}));
            beforeAll(() => expect(false).toBeTruthy);
            beforeAll(() => () => { throw "cleanup"; });
        """)
        errors = self.report(1, 1, mode="--hybrid")["errors"]
        self.assertEqual(len(errors), 3)
        self.assertIn("after collection", errors[0])
        self.assertIn("cleanup", errors[1])
        self.assertIn("toBeTruthy", errors[2])

    def test_invalid_callbacks_and_thenables_fail_closed(self):
        for setup, reason in [
            ("beforeEach(1)", "needs a function"),
            ("beforeEach((done) => done())", "not callable"),
            ("beforeAll(() => ({then: () => {}}))", "did not settle"),
            ("beforeEach(() => [2, 1].sort(() => ({})))", "Unsupported conversion"),
            ("beforeEach(() => test('late', () => {}))", "after collection"),
        ]:
            with self.subTest(setup=setup):
                self.case.write_text(setup + '; test("body", () => console.log("unexpected"));')
                data = self.report(0, 1, mode="--hybrid")
                self.assertIn(reason, data["errors"][0])
                self.assertEqual(data["logs"], [])

    def test_callback_limits_do_not_suppress_teardown_or_siblings(self):
        self.case.write_text("""
            let n = 0;
            beforeEach(() => {
                n++;
                if (n === 1) { while (true) continue; }
                if (n === 2) {
                    const kept = Array.from({length: 140000});
                    kept.push(Array.from({length: 140000}));
                }
            });
            afterEach(() => console.log(n));
            test.each([1, 2, 3])("row %d", (row) => expect(row).toBe(3));
        """)
        data = self.report(1, 2, mode="--hybrid")
        self.assertIn("execution limit exceeded", data["errors"][0])
        self.assertIn("limit exceeded", data["errors"][1])
        self.assertEqual(data["logs"], [f"{self.case} > {n}" for n in (1, 2, 3)])

    def test_cleanup_scopes_reclaimed_between_suites_and_escaped_state_survives(self):
        self.case.write_text("""
            let read = null;
            for (let i = 0; i < 12; i++) {
                describe("group", () => {
                    beforeAll(() => {
                        const data = Array.from({length: 25000});
                        data[0] = i;
                        return () => expect(data[0]).toBe(i);
                    });
                    beforeEach(() => {
                        const row = [i];
                        return () => { if (i === 0) read = () => row[0]; };
                    });
                    test("row", () => expect(i).toBeLessThan(12));
                });
            }
            test("saved", () => expect(read()).toBe(0));
        """)
        self.report(13)

    def test_zero_selected_never_runs_hooks(self):
        for source, skipped, reason in [
            ("", 0, "No tests registered"),
            ('describe.skip("group", () => test("pick", () => {}))', 1, "No runnable"),
            ('test.each([1, 2])("other %d", () => {})', 2, "No runnable"),
        ]:
            with self.subTest(source=source):
                self.case.write_text("""
                    beforeAll(() => console.log("unexpected"));
                    afterAll(() => console.log("unexpected"));
                """ + source)
                data = self.report(0, 1, skipped, match="pick")
                self.assertIn(reason, data["errors"][0])
                self.assertEqual(data["logs"], [])


if __name__ == "__main__":
    unittest.main()
