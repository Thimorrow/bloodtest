"""Asymmetric matcher regressions for the native CLI."""

import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeAsymmetric(unittest.TestCase):
    check = test_runtime.NativeRuntime.check
    check_type_errors = test_runtime.NativeRuntime.check_type_errors

    def test_nested_matchers_across_imports(self):
        for module in ("vitest", "@jest/globals", "bun:test"):
            with self.subTest(module=module):
                errors = self.check(
                    f'import {{ expect, test }} from "{module}";'
                    """
                    const rows = [{id: 1, name: "Ada", extra: true}, {id: 2}];
                    const subset = expect.arrayContaining([
                      {id: 2},
                      expect.objectContaining({
                        id: expect.any(Number),
                        name: expect.stringMatching("^Ad"),
                      }),
                    ]);
                    test("nested", async () => {
                      expect({rows}).toStrictEqual({rows: subset});
                      expect({rows}).toMatchObject({rows: subset});
                      expect({rows}).toHaveProperty("rows[0].name", expect.stringContaining("da"));
                      await expect(Promise.resolve({rows})).resolves.toEqual({rows: subset});
                    });
                    test("wrong id", () => expect(rows).toEqual(expect.arrayContaining([
                      expect.objectContaining({id: 2, name: expect.anything()}),
                    ])));
                    """,
                    passed=1,
                    failed=1,
                )
                self.assertIn("wrong id: Error: expected", errors[0])

    def test_values_and_negation(self):
        self.check(
            """
            test("types", () => {
              class Row { constructor() { throw Error("do not call") } }
              const row = Object.create(Row.prototype);
              expect(row).toEqual(expect.any(Row));
              expect({}).toEqual(expect.not.any(Row));
              expect([0, "", false, 1n, Symbol(), () => {}, [], new Number(1)])
                .toEqual([Number, String, Boolean, BigInt, Symbol, Function, Object, Number]
                  .map(type => expect.any(type)));
              expect(null).not.toEqual(expect.any(Object));
              expect({n: 0}).toStrictEqual({n: expect.any(Number)});
              expect([0, false, ""]).toEqual(Array(3).fill(expect.anything()));
              expect([null, undefined]).toEqual(Array(2).fill(expect.not.anything()));
              expect(expect.any(Number)).toEqual(2);
            });
            test("properties", () => {
              const key = Symbol();
              const row = Object.create({id: 1});
              row[key] = undefined;
              expect(row).toEqual(expect.objectContaining({id: 1, [key]: undefined}));
              expect(row).toEqual(expect.not.objectContaining({missing: undefined}));
              expect({}).not.toEqual(expect.objectContaining({missing: expect.not.anything()}));
              expect([{id: 1, extra: 2}]).toEqual(expect.not.arrayContaining([{id: 1}]));
              expect(Object.assign([1], {some: () => true})).not.toEqual(expect.arrayContaining([2]));
              expect({a: {x: 1, y: 2}}).not.toEqual(expect.objectContaining({a: {x: 1}}));
              expect({asymmetricMatch: () => true}).not.toEqual(1);
            });
            test("patterns", () => {
              const regex = /ada/gi;
              regex.lastIndex = 2;
              const name = expect.stringMatching(regex);
              expect(["Ada", "ADA"]).toEqual([name, name]);
              expect(regex.lastIndex).toBe(2);
              expect("Ada").toEqual(expect.not.stringContaining("."));
              expect("Ada").toEqual(expect.not.stringMatching("^da"));
              expect(123).not.toEqual(expect.stringMatching(/123/));
              expect("Ada").not.toEqual(expect.not.stringContaining("da"));
            });
            """,
            passed=3,
        )

    def test_mismatches_are_assertion_failures(self):
        errors = self.check(
            """
            test("empty", () => expect({}).toEqual(expect.any(String)));
            test("null", () => expect([null]).toEqual([expect.anything()]));
            test("missing", () => expect({}).toEqual(expect.objectContaining({x: undefined})));
            test("symbol", () => expect({}).toEqual(expect.objectContaining({[Symbol()]: 1})));
            test("not", () => expect([1]).toEqual(expect.not.arrayContaining([1])));
            test("literal", () => expect("abc").toEqual(expect.stringContaining("a.c")));
            test("pattern", () => expect({s: "abc"}).toEqual({s: expect.not.stringMatching("^a")}));
            """,
            failed=7,
        )
        self.assertEqual(len(errors), 7)
        for error in errors:
            self.assertIn("Error: expected", error)

    def test_invalid_samples_fail_before_negation(self):
        self.check_type_errors(
            [
                "expect.any()",
                "expect.not.any(() => {})",
                "expect.not.objectContaining(null)",
                "expect.arrayContaining({})",
                "expect.not.stringContaining(/x/)",
                "expect.stringMatching(1)",
            ]
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
