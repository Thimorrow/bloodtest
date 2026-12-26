"""Static and dynamic JSON import attributes with no external module loader."""

import unittest

if __package__:
    from . import jest_native
else:
    import jest_native


class JestAttributes(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_namespace_identity_and_registry_lifetimes(self):
        self.write("value.json", '{"default": "data", "value":4, "__esModule":true}')
        self.write("case.test.mjs", """
            import data from './value.json' with {type:'json'};
            import {jest, expect, test} from '@jest/globals';
            test('json namespace', async () => {
                const first = await import('./value.json', {with:{type:'json'}});
                expect(first.default).toBe(data);
                expect(data.default).toBe('data');
                expect(Object.keys(first)).toEqual(['default']);
                expect(first[Symbol.toStringTag]).toBe('Module');
                expect(await import('./value.json')).toBe(first);
                await jest.isolateModulesAsync(async () => {
                    const local = await import('./value.json', {with:{type:'json'}});
                    expect(local.default).not.toBe(data);
                    expect(local.default.value).toBe(4);
                });
                expect(await import('./value.json')).toBe(first);
                jest.resetModules();
                expect(await import('./value.json')).not.toBe(first);
            });
        """)
        for args in [(), ("--stdin",)]:
            self.check(1, args=args)

    def test_invalid_attributes_reject_before_execution(self):
        self.write("lib.js", "globalThis.touched = true; export const value=4;")
        self.write("value.json", '{"value":4}')
        self.write("case.test.mjs", """
            test('bad type', async () => {
                await expect(import('./lib.js', {with:{type:'json'}})).rejects
                    .toHaveProperty('code','ERR_IMPORT_ATTRIBUTE_TYPE_INCOMPATIBLE');
                await expect(import('./value.json', {with:{type:'json', extra:'invalid'}}))
                    .rejects.toHaveProperty('code','ERR_IMPORT_ATTRIBUTE_UNSUPPORTED');
                expect(globalThis.touched).toBeUndefined();
                const ok=await import('./value.json', {with:{type:'json'}});
                expect(ok.default).toEqual({value:4});
            });
        """)
        self.check(1)
        self.write("case.test.mjs", """
            import './lib.js' with {type:'json'};
            test('never evaluated', () => { throw Error('reached body'); });
        """)
        report = self.check(0, 1)
        self.assertIn("ERR_IMPORT_ATTRIBUTE_TYPE_INCOMPATIBLE", report["errors"][0])
        self.assertNotIn("reached body", report["errors"][0])

    def test_data_url_has_no_executable_path(self):
        self.write("case.test.mjs", """
            import item from 'data:application/json,%7B%22n%22%3A1%7D' with {type:'json'};
            test('data', async () => {
                const url = 'data:application/json,' + encodeURIComponent(JSON.stringify({n:1}));
                const first=await import(url,{with:{type:'json'}});
                expect(first.default).toEqual({n:1});
                expect(first.default).toBe(item);
                expect(await import(url)).toBe(first);
                const encoded='data:application/json;base64,eyJuIjoyfQ==';
                expect((await import(encoded,{with:{type:'json'}})).default.n).toBe(2);
                const bad = 'data:application/json,'+encodeURIComponent('globalThis.bad = 1');
                await expect(import(bad,{with:{type:'json'}})).rejects.toThrow();
                expect(globalThis.bad).toBeUndefined();
            });
        """)
        self.check(1)


if __name__ == "__main__":
    unittest.main()
