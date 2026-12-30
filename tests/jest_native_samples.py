"""Jest asymmetric matchers in the embedded engine and both BloodJS entry points."""

import unittest

if __package__:
    from . import jest_native, jest_native_bloodjs
else:
    import jest_native
    import jest_native_bloodjs


CASES = r"""
    test('nested expressions', () => {
        const send = jest.fn();
        send({code: 'Order-23', names: ['abc', 'xyz']});
        expect(send).toHaveBeenCalledWith(expect.objectContaining({
            code: expect.stringMatching(/^order-[0-9]+$/i),
            names: expect.arrayOf(expect.stringMatching('^(abc|xyz)$')),
        }));
        expect('row/one').toEqual(expect.stringMatching('^row/'));
        expect('new').toEqual(expect.not.stringMatching(/old/));
        expect(123).not.toEqual(expect.stringMatching('123'));
        expect(123).toEqual(expect.not.stringMatching('123'));
    });
    test('object shape', () => {
        expect(null).toEqual(expect.objectContaining({}));
        expect(null).toEqual(expect.not.objectContaining({id: 1}));
        expect([]).not.toEqual(expect.objectContaining({}));
        expect([]).not.toEqual(expect.not.objectContaining({id: 1}));
        expect(2).not.toEqual(expect.not.objectContaining({id: 1}));
        expect({id: 2}).toEqual(expect.not.objectContaining({id: 1}));
        expect('5').not.toEqual(expect.not.closeTo(3));
    });
    test('value mismatch', () => expect('err').toEqual(expect.stringMatching(/^ok$/)));
    test('inverse mismatch', () => expect('err').toEqual(expect.not.stringMatching(/rr/)));
    test('invalid pattern', () => expect('x').not.toEqual(expect.stringMatching('[')));
    test('invalid input', () => expect('x').not.toEqual(expect.stringMatching(3)));
"""

STATEFUL = r"""
    test('independent regex state', () => {
        const pattern = /a/g;
        pattern.lastIndex = 1;
        const same = expect.stringMatching(pattern);
        expect('a').toEqual(same);
        expect('a').not.toEqual(same);
        expect('a').toEqual(same);
        expect(pattern.lastIndex).toBe(1);
    });
    test('sticky regex', () => {
        const same = expect.not.stringMatching(/b/y);
        expect('bb').not.toEqual(same);
        expect('bb').not.toEqual(same);
        expect('bb').toEqual(same);
    });
"""


class JestNativeSamples(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_repeated_matches_and_type_guards(self):
        self.write("case.test.ts", jest_native_bloodjs.HEADER + CASES + STATEFUL)
        for args in [(), ("--stdin",)]:
            errors = self.check(4, 4, globals=False, args=args)["errors"]
            for name, error in zip(("value mismatch", "inverse mismatch", "invalid pattern", "invalid input"), errors):
                self.assertIn(name, error)

    def test_wrappers_symbols_and_inherited_values(self):
        self.write("objects.test.js", """
            test('wrapped primitives', () => {
                expect(new String('id')).toEqual(expect.stringMatching(/id/));
                expect(new String('id')).toEqual(expect.stringContaining('i'));
                expect(new Number(1.01)).toEqual(expect.closeTo(1, 1.5));
            });
            test('object keys', () => {
                const key = Symbol('id');
                const sample = {[key]: 1};
                expect(Object.create(sample)).toEqual(expect.objectContaining(sample));
                expect({}).not.toEqual(expect.objectContaining(sample));
                expect(null).not.toEqual(expect.objectContaining({toString: expect.anything()}));
            });
        """)
        self.check(2)


class JestBloodSamples(unittest.TestCase):
    setUp = jest_native_bloodjs.JestBloodJS.setUp
    check = jest_native_bloodjs.JestBloodJS.check

    def test_nested_expressions_and_mismatches(self):
        for header in (jest_native_bloodjs.HEADER, ""):
            errors = self.check(CASES, 2, 4, header=header)["errors"]
            for name, error in zip(("value mismatch", "inverse mismatch", "invalid pattern", "invalid input"), errors):
                self.assertIn(name, error)

    def test_stateful_patterns_fail_explicitly(self):
        for error in self.check(STATEFUL, 0, 2)["errors"]:
            self.assertIn("Stateful", error)

    def test_repeated_searches_share_the_test_budget(self):
        result = self.check("""
            function check(repetitions) {
                const text = 'a'.repeat(10000);
                const matcher = expect.stringMatching('^' + 'a'.repeat(50) + 'z$');
                for (let i = 0; i < repetitions; i += 1) expect(text).not.toEqual(matcher);
            }
            test('limited', () => check(2000));
            test('independent', () => check(1));
        """, 1, 1)
        self.assertIn("limited: BloodJS execution limit exceeded", result["errors"][0])


if __name__ == "__main__":
    unittest.main()
