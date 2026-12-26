"""Configuration must control the running tests, including negative cases."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class Options(ViteProject, unittest.TestCase):
    def test_injected_values_are_scoped_to_the_file_and_project(self):
        config = """
          export default {test:{globals:true,provide:{details:{items:[1,2]},flag:true,theme:"base"},projects:[
            {extends:true,test:{name:"child",provide:{theme:"blue",tag:3}}},
            {extends:false,test:{name:"independent"}}
          ]}}
        """
        self.write("vite.config.ts", config)
        for name in ("first", "second"):
            self.write(
                name + ".test.ts",
                """
              import {test, expect, inject} from "vitest"
              const details=inject("details")
              test("injection",()=>{
                expect(typeof globalThis.inject).toBe("undefined")
                expect(inject("details")).toBe(details)
                expect(details.items).toEqual([1,2])
                details.items.push(3)
                expect(inject("theme")).toBe(inject("tag")===3 ? "blue" : "base")
                expect(inject("flag")).toBe(true)
                expect(inject("missing")).toBeUndefined()
                expect(inject("toString")).toBeUndefined()
              })
            """,
            )
        self.cli(passed=4)
        report = self.session()
        report(4)
        report(4)
        self.write("vite.config.ts", config.replace('"blue"', '"changed"'))
        errors = report(2, 2)["errors"]
        self.assertTrue(all("[child]" in err and "changed" in err for err in errors))
        self.write("vite.config.ts", config)
        report(4)

    def test_required_assertions_accept_context_and_imported_expect(self):
        self.write("vitest.config.ts", "export default {test:{expect:{requireAssertions:true}}}")
        self.write(
            "plan.test.ts",
            """
          import {test,expect} from "vitest"
          test("global",()=>expect(1).toBe(1))
          test("local",({expect})=>expect(1).toBe(1))
          test("missing",()=>{})
          test("zero",()=>expect.assertions(0))
          test.skip("later",()=>{})
        """,
        )
        for stdin in (False, True):
            r = self.cli(passed=2, failed=2, skipped=1, stdin=stdin)
            for name in ("missing", "zero"):
                self.assertTrue(any(name in err and "requireAssertions" in err for err in r["errors"]))
        self.write("vitest.config.ts", "export default {test:{expect:{requireAssertions:false}}}")
        self.cli(passed=4, skipped=1)

    def test_nested_focus_and_disabled_only_never_run_an_unselected_hook(self):
        self.write("vitest.config.ts", "export default {test:{globals:true,allowOnly:true}}")
        self.write(
            "focus.test.ts",
            """
          import {describe,test,it} from "vitest"
          const fail=()=>{throw Error("unselected")}
          test("base", fail)
          describe("inactive",()=>{beforeAll(fail);test("skipped",fail)})
          describe.only("one",()=>{
            test("a",fail)
            it.only("b",()=>console.log("b"))
            describe("child",()=>test("child",fail))
          })
          test.only.each([3,5])("%d",n=>console.log(n))
          test.skip("skip",()=>{})
        """,
        )
        for stdin in (False, True):
            result = self.cli(passed=3, skipped=5, stdin=stdin)
            self.assertEqual([x.rsplit(" > ", 1)[1] for x in result["logs"]], ["b", "3", "5"])
        self.cli("-t", "one", passed=1, skipped=7)
        self.write("vitest.config.ts", "export default {test:{globals:true,allowOnly:false}}")
        r = self.cli(passed=0, failed=2, skipped=6)
        self.assertEqual(r["logs"], [])
        self.assertTrue(all("test.allowOnly" in msg for msg in r["errors"]))
        self.write("focus.test.ts", "describe.only('suite',()=>it('no',()=>console.log('no')))")
        r = self.cli(passed=0, failed=1, skipped=1)
        self.assertEqual(r["logs"], [])
        self.assertIn("suite", r["errors"][0])
        self.write("focus.test.ts", "test('no focus',()=>{})")
        self.cli()

    def test_dynamic_values_and_bad_policies_stop_before_execution(self):
        self.write("test.spec.ts", "throw Error('must not execute')")
        for setting, name in [
            ("provide:{value:()=>1}", "provide"),
            ("provide:{...process.env}", "provide"),
            ('allowOnly:"no"', "allowOnly"),
            ('expect:{requireAssertions:"yes"}', "requireAssertions"),
        ]:
            with self.subTest(setting=setting):
                self.write("vite.config.ts", "export default {test:{" + setting + "}}")
                r = self.cli(passed=0, failed=1)
                self.assertEqual(r["files"], 0)
                self.assertIn(name, r["errors"][0])
