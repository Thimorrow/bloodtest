"""Focus, tables, retry budgets and fixture lifetimes on both BloodJS CLIs."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FrameworkSelection(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.entry = self.root / "sample.test.mjs"

    def run_file(self, expected, flags=(), message=None, exit_code=None):
        for tool, args in (("bloodtest", ["--blood", "--test-ids", "--json"]),
                           ("bloodjs", ["--test", "--vitest-cases"])):
            with self.subTest(tool=tool, flags=flags):
                proc = subprocess.run(
                    [ROOT / tool, *args, *flags, self.entry.name], text=True, cwd=self.root,
                    env={"HOME": str(self.root), "PATH": ""}, capture_output=True, timeout=15,
                )
                counts = [sum(state == key for _, state in expected) for key in ("passed", "failed", "skipped")]
                self.assertEqual(proc.returncode, int(counts[1] > 0) if exit_code is None else exit_code, proc)
                data = json.loads(proc.stdout)
                summary = data.get("summary", data)
                cases = data["reports"][0]["tests"] if "reports" in data else data["tests"]
                self.assertEqual((summary["engine"], summary["files"]), ("bloodjs", 1))
                self.assertEqual([summary[k] for k in ("passed", "failed", "skipped")], counts, data)
                self.assertEqual([(t["titles"], t["status"]) for t in cases], expected)
                self.assertEqual(len(summary["errors"]), counts[1], data)
                if message:
                    self.assertIn(message, summary["errors"][0])

    def test_only_under_skipped_suites_and_across_tables(self):
        for api in ("vitest", "@jest/globals", "@rstest/core"):
            with self.subTest(api=api):
                self.entry.write_text(f'import {{describe, it, test, beforeAll, expect}} from "{api}";\n' + """
                    const blocked = () => { throw Error("not selected") }
                    describe("dropped", () => { beforeAll(blocked); test("unfocused", blocked) })
                    describe.skip("disabled", () => { it.only("ignore", blocked) })
                    describe.only("chosen", () => {
                        it("ordinary", blocked)
                        it.only.each([[1],[1]])("row %i", n => expect(n).toBe(1))
                    })
                    test.only("last", () => expect(true).toBe(true))
                """)
                self.run_file([
                    (["dropped", "unfocused"], "skipped"), (["disabled", "ignore"], "skipped"),
                    (["chosen", "ordinary"], "skipped"), (["chosen", "row 1"], "passed"),
                    (["chosen", "row 1"], "passed"), (["last"], "passed"),
                ])

    def test_inheritance_repair_and_hook_counts(self):
        for api in ("vitest", "@rstest/core"):
            self.entry.write_text(f'import {{describe,test,expect,beforeEach}} from "{api}";\n' + """
                import {price} from "./price.mjs"
                let calls = 0, setups = 0
                describe("order", {retry: 2, repeats: 1}, () => {
                    beforeEach(() => { setups++ })
                    test("total", () => {
                        calls++
                        expect(price(calls)).toBe(6)
                    })
                    test("audit", {retry: 0, repeats: 0}, () => {
                        expect(setups).toBe(calls + 1)
                        expect(calls === 3 || calls === 6).toBe(true)
                    })
                })
            """)
            original = self.entry.read_bytes()
            for value in (6, 7, 6):
                with self.subTest(api=api, value=value):
                    (self.root / "price.mjs").write_text(
                        f"export const price = n => n % 3 === 0 ? {value} : 0"
                    )
                    self.run_file([(["order", "total"], "failed" if value == 7 else "passed"),
                                   (["order", "audit"], "passed")], message="expected 7" if value == 7 else None)
                    self.assertEqual(self.entry.read_bytes(), original)

    def test_fixture_use_is_lazy_and_tears_down_between_attempts(self):
        self.entry.write_text("""
            import {test, expect} from "vitest"
            const events = []
            const scoped = test.extend({
                unused: async ({}, use) => { throw Error("unused") },
                seed: 3,
                price: async ({seed}, use) => {
                    events.push("start")
                    await use(seed * 2)
                    events.push("end")
                }
            })
            let attempts = 0
            scoped("value", {retry: 1}, ({price}) => {
                events.push("body")
                expect(price).toBe(6)
                expect(++attempts).toBe(2)
            })
            test("released", () => {
                expect(events.join(" ")).toBe("start body end start body end")
            })
        """)
        self.run_file([(["value"], "passed"), (["released"], "passed")])

    def test_fixture_lifetimes_and_overrides(self):
        self.entry.write_text("""
            import {test, beforeEach, expect} from "vitest"
            const events = [], ids = []
            const scoped = test.extend({
                db: [async ({}, use) => {
                    events.push("open")
                    await use({count: 0})
                    expect(events.join(" ")).toBe("open auto hook release auto hook release")
                }, {scope: "file"}],
                seed: 2,
                auth: [async ({db}, use) => {
                    events.push("auto"); db.count++
                    await use()
                    events.push("release")
                }, {auto: true}]
            }).extend({seed: async ({seed}, use) => await use(seed * 3)})
            beforeEach(({seed, task}) => {
                expect(seed).toBe(6)
                expect(typeof task.id).toBe("string")
                ids.push(task.id)
                events.push("hook")
            })
            scoped("one", ({db}) => expect(db.count).toBe(1))
            scoped("two", ({db}) => {
                expect(db.count).toBe(2)
                expect(ids[0]).not.toBe(ids[1])
            })
        """)
        self.run_file([(["one"], "passed"), (["two"], "passed")])

    def test_failed_fixture_teardown_and_missing_use(self):
        for provider, reason in [('async ({}, use) => { await use(2); throw Error("release") }', "release"),
                                 ('async ({}, use) => {}', "must call use"),
                                 ('async ({x}, use) => use(x)', "Circular fixture")]:
            with self.subTest(provider=provider):
                self.entry.write_text('import {test} from "vitest"; test.extend({x: ' + provider +
                                      '})("body", ({x}) => {})')
                self.run_file([(["body"], "failed")], message=reason)

    def test_retry_predicates_and_skip(self):
        self.entry.write_text("""
            import {test, expect} from "vitest"
            let n = 0, m = 0
            test("permanent", {retry:{count:3, condition:/transient/}}, () => {
                if (++n === 1) throw Error("permanent error")
            })
            test("transient", {retry:{count:2, condition: e => e.name === "TypeError"}}, () => {
                if (++m === 1) throw TypeError("transient")
            })
            test("control", () => expect([n,m]).toEqual([1,2]))
        """)
        self.run_file([(["permanent"], "failed"), (["transient"], "passed"),
                       (["control"], "passed")], message="permanent error")
        self.entry.write_text('import {test} from "vitest"; test("ignored", ({skip}) => skip())')
        self.run_file([(["ignored"], "skipped")])

    def test_retry_cannot_turn_an_unsupported_matcher_into_a_pass(self):
        self.entry.write_text("""
            import {test, expect} from "vitest"
            let calls = 0
            test("unsupported", {retry: 2}, () => {
                if (++calls === 1) expect(1).toUnknownMethod()
            })
            test("control", () => expect(calls).toBe(1))
        """)
        self.run_file([(["unsupported"], "failed"), (["control"], "passed")], message="toUnknownMethod")

    def test_jest_and_mocha_presets(self):
        self.entry.write_text('test.only("active", () => expect(1).toBe(1)); test("off", () => { throw Error() })')
        self.run_file([(["active"], "passed"), (["off"], "skipped")], ["--framework", "jest"])
        self.entry.write_text('describe("suite", () => { it("active", () => {}); it.skip("off") })')
        self.run_file([(["suite", "active"], "passed"), (["suite", "off"], "skipped")], ["--framework=mocha"])

    def test_mocha_failed_hook_and_exit_count(self):
        self.entry.write_text("""
            import {describe, it, after} from "mocha"
            describe("cart", () => {
                it("amount", () => { throw Error("wrong price") })
                it("empty", () => {})
                after("cleanup", () => { throw Error("close failed") })
            })
        """)
        rows = [(["cart", "amount"], "failed"), (["cart", "empty"], "passed"),
                (["cart", '"after all" hook: cleanup for "empty"'], "failed")]
        self.run_file(rows, ["--framework", "mocha"], "wrong price", exit_code=2)
        self.run_file(rows, message="wrong price")
        self.entry.write_text('for(let i=0;i<257;i++) it("r" + i, () => { throw Error("x") })')
        self.run_file([([f"r{i}"], "failed") for i in range(257)], ["--framework=mocha"], exit_code=255)

    def test_jest_done_hooks_are_isolated_and_fail_the_correct_case(self):
        for preset in (False, True):
            with self.subTest(preset=preset):
                prefix = '' if preset else ('import {test, expect, beforeAll, beforeEach, afterEach, '
                                             'afterAll} from "@jest/globals";')
                self.entry.write_text(prefix + """
                    const events = []
                    let n = 0
                    beforeAll(done => { events.push("start"); done() })
                    beforeEach(done => {
                        setTimeout(() => {
                            events.push("setup")
                            if (++n === 2) done(Error("broken setup"))
                            else done()
                        }, 2)
                    }, 1000)
                    afterEach(done => { events.push("cleanup"); done() })
                    afterAll(done => {
                        expect(events.join(" ")).toBe("start setup run cleanup setup cleanup setup run cleanup")
                        done()
                    })
                    test("first", () => { events.push("run") })
                    test("blocked", () => { throw Error("not called") })
                    test("next", () => { events.push("run") })
                """)
                self.run_file([(["first"], "passed"), (["blocked"], "failed"), (["next"], "passed")],
                              ["--framework", "jest"] if preset else [], message="broken setup")

    def test_jest_hook_errors_cannot_disappear(self):
        for body, error in [
            ("beforeEach(done => {done(); done()})", "Expected done to be called once"),
            ("afterEach(async done => {done()})", "cannot both take"),
            ("beforeEach(done => {})", "was not called"),
            ("beforeEach(() => 123)", "must return a promise"),
        ]:
            with self.subTest(body=body):
                self.entry.write_text(body + ';test("body", () => {})')
                self.run_file([(["body"], "failed")], ["--framework=jest"], message=error)

    def test_jest_tables_preserve_identifiers_and_malformed_rows_fail(self):
        self.entry.write_text("""
            import {test, expect} from "@jest/globals"
            test.each([[{n: {n: 1}}]])("%p", v => expect(v.n.n).toBe(1))
            test.each([{"sum(*)": 2}])("row $sum(*)", v => expect(v["sum(*)"]).toBe(2))
            test.each`a | b
                ${1} | ${1}
                ${2}
            `("incomplete", () => {})
            test("after", () => {})
        """)
        self.run_file([(['{"n": [Object]}'], "passed"), (["row 2"], "passed"),
                       (["incomplete"], "failed"), (["after"], "passed")], message="Missing 1 argument")

    def test_after_each_can_request_a_fixture(self):
        self.entry.write_text("""
            import {test, expect, afterEach} from "vitest"
            const events = []
            const scoped = test.extend({
                db: async ({}, use) => {
                    events.push("start")
                    await use(42)
                    events.push("end")
                }
            })
            afterEach(({db}) => expect(db).toBe(42))
            scoped("lazy", () => expect(events).toEqual([]))
            scoped("clean", () => expect(events).toEqual(["start", "end"]))
        """)
        self.run_file([(["lazy"], "passed"), (["clean"], "passed")])

    def test_deno_ignored_file(self):
        self.entry.write_text('Deno.test.ignore("later", () => { throw Error("ignored") })')
        self.run_file([(["later"], "skipped")])


if __name__ == "__main__":
    unittest.main()
