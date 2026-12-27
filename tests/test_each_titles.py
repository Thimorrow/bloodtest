"""Native each titles checked against Vitest 4.1.12."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class EachTitles(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {}")

    def test_object_and_primitive_rows(self):
        self.write("rows.test.ts", """
          import { it, expect } from "vitest"
          it.each(["ok", {message:"oops"}, null, undefined, 0, false, Symbol("error")])
            ("wrap %s", value => expect(value).toBe("ok"))
        """)
        titles = ["{ message: 'oops' }", "null", "undefined", "0", "false", "Symbol(error)"]
        errors = self.cli(passed=1, failed=6)["errors"]
        self.assertEqual(len(errors), len(titles))
        for title, error in zip(titles, errors):
            self.assertIn(f"wrap {title}: ", error)
        self.cli("-t", "wrap { message: 'oops' }", passed=0, failed=1, skipped=6)
        self.cli("-t", "wrap ok", skipped=6)

    def test_string_interpolation_v5(self):
        self.write("node_modules/vitest/package.json", '{"version":"5.1.2"}')
        self.write("rows.test.ts", """
          import { test } from "vitest"
          test.each([{method:"GET", reverse:false}, {method:"x".repeat(38)+"🚀abc", reverse:true}])
            ("$method reverse $reverse", () => { throw Error("check") })
        """)
        first, second = self.cli(passed=0, failed=2)["errors"]
        self.assertIn("GET reverse false: Error: check", first)
        self.assertIn("x"*38 + "… reverse true: Error: check", second)

    def test_fields_and_tuple_arguments(self):
        self.write("node_modules/vitest/package.json", '{"version":"4.1.12"}')
        self.write("rows.test.ts", """
          import { test, it, expect } from "vitest"
          test.each([{name:"O'Brien", info:{ok:false}, count:0}])
            ("row %# %$ $name $info.ok $count $missing", () => { throw Error("check") })
          it.each([[{name:"left"}, 3]])("$name $1 %s %i %p", (a,b) => expect(b).toBe(4))
        """)
        first, second = self.cli(passed=0, failed=2)["errors"]
        self.assertIn(r"row 0 1 'O\'Brien' false +0 undefined: Error: check", first)
        self.assertIn("'left' 3 { name: 'left' } 3 %p: ", second)

    def test_object_formats(self):
        self.write("rows.test.ts", """
          import { test } from "vitest"
          const loop = {a:1}
          loop.self = loop
          const row = {name:"O'Brien", info:{ok:false}, count:0}
          test.each([row, loop, {toString(){return "custom"}}])
            ("$0 | %s", () => { throw Error("check") })
          test.each([[{n:0}, {n:0}, {n:0}, {n:0}]])
            ("%s %o %j %i", () => { throw Error("check") })
        """)
        row, loop, custom, formats = self.cli(passed=0, failed=4)["errors"]
        self.assertIn(r"{ name: 'O\'Brien', …(2) } | { name: 'O\'Brien', info: { ok: false }, count: +0 }", row)
        self.assertIn("{ a: 1, self: [Circular] } | { a: 1, self: [Circular] }", loop)
        self.assertIn("{ toString: [Function toString] } | custom", custom)
        self.assertIn('{ n: +0 } { n: +0 } {"n":0} NaN', formats)

    def test_empty_table_does_not_register_a_case(self):
        self.write("rows.test.ts", """
          import { test, it } from "vitest"
          test.each([])("empty", () => { throw Error("unreachable") })
          it("sibling", () => {})
        """)
        self.cli()
        self.write("rows.test.ts", 'import { it } from "vitest"; it.each([])("empty", () => {})')
        self.assertIn("No tests registered", self.cli(passed=0, failed=1)["errors"][0])


if __name__ == "__main__":
    unittest.main()
