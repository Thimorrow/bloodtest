"""Module identities in Jest's ESM and CommonJS registries."""

import unittest

if __package__:
    from . import jest_native
else:
    import jest_native


class JestESM(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_virtual_module_identity_survives_reexport_and_unmock(self):
        self.write("lib/reexport.mjs", "export {token} from './missing.mjs';")
        self.write("tests/virtual.test.mjs", """
            import {jest as tool, test, expect} from '@jest/globals';
            test('virtual module', async () => {
                tool.unstable_mockModule('../lib/missing.mjs', () => ({token:{}}), {virtual:true});
                const first = await import('../lib/missing.mjs');
                const second = await import('../lib/reexport.mjs');
                expect(second.token).toBe(first.token);
                expect(await import('../lib/missing.mjs')).toBe(first);
                tool.unstable_unmockModule('../lib/missing.mjs');
                await expect(import('../lib/missing.mjs')).rejects.toHaveProperty('code','ERR_MODULE_NOT_FOUND');
            });
        """)
        self.write("tests/other.test.mjs", """
            test('not shared', async () => {
                await expect(import('../lib/missing.mjs')).rejects.toHaveProperty('code','ERR_MODULE_NOT_FOUND');
            });
        """)
        for args in [(), ("--stdin",)]:
            self.check(2, files=2, args=args)

    def test_virtual_package_with_direct_import_and_local_binding(self):
        self.write("case.test.ts", """
            import {jest as j, expect, test} from '@jest/globals';
            import {read} from 'not-installed';
            j.mock('not-installed', () => ({read: () => 3}), {"virtual": true});
            test('one registration', () => {
                expect(require('not-installed').read).toBe(read);
                expect(read()).toBe(3);
                expect(j.requireMock('not-installed').read).toBe(read);
                function other(require) { return require('not-installed'); }
                expect(other(x => x)).toBe('not-installed');
                expect("require('not-installed')").toBe("require('not-installed')");
            });
        """)
        for mode in [True, False]:
            self.check(1, globals=mode)

    def test_options_are_checked_and_real_files_still_resolve(self):
        self.write("real.js", "exports.value = 'real';")
        file = self.write("case.test.js", """
            jest.mock('./real', () => ({value:'mock'}), {virtual:true});
            test('real', () => {
                expect(require('./real').value).toBe('mock');
                expect(jest.requireActual('./real').value).toBe('real');
            });
        """)
        self.check(1)
        file.write_text("jest.mock('absent', () => ({}), {virtual:true, unknown:true}); test('invalid', () => {});")
        self.assertIn("unsupported jest.mock", self.check(0, 1)["errors"][0])
        file.write_text("""
            function f(jest) { jest.mock('./absent',()=>({n:1}),{virtual:true}); }
            import {n} from './absent';
            test('no registration', () => expect(n).toBe(1));
        """)
        self.assertIn("Cannot resolve", self.check(0, 1)["errors"][0])

    def test_commonjs_default_is_whole_exports_in_native_esm(self):
        self.write("package.json", '{"type":"module","jest":{"extensionsToTreatAsEsm":[".ts"]}}')
        self.write("dep.cjs", """
            Object.defineProperty(exports, '__esModule', {value:true});
            exports.default = 6;
            exports.extra = 7;
        """)
        for ext in ["js", "mjs", "ts"]:
            self.write("case.test." + ext, """
                import obj,{extra} from './dep.cjs';
                import {createRequire, isBuiltin} from 'node:module';
                const local = createRequire(import.meta.url);
                test('CJS and ESM caches have distinct shapes', async () => {
                    expect(isBuiltin('fs')).toBe(true);
                    expect(local.resolve('node:fs')).toBe('node:fs');
                    expect(local('node:path').basename('/a/b')).toBe('b');
                    const actual = local('./dep.cjs');
                    expect(actual).toBe(obj);
                    expect(extra).toBe(7);
                    expect(obj.default).toBe(6);
                    const ns = await import('./dep.cjs');
                    expect(ns).not.toBe(actual);
                    expect(ns.__esModule).toBe(true);
                    expect(ns.default).toBe(actual);
                    expect(ns).toBe(await import('./dep.cjs'));
                });
            """)
        self.check(3, files=3)

    def test_create_require_edges_are_relative_and_respect_scope(self):
        self.write("src/value.cjs", "module.exports = 7;")
        self.write("src/bound.test.mjs", """
            import {createRequire as factory} from 'module';
            const local = factory(import.meta.url);
            const other = factory('file:///other/path.mjs');
            test('local edge', () => {
                expect(local('./value.cjs')).toBe(7);
                function shadow(local) { return local('./value.cjs'); }
                expect(shadow(x => x)).toBe('./value.cjs');
                expect(() => other('./value.cjs')).toThrow(/Cannot find module '.\/value.cjs'/);
            });
        """)
        self.check(1)


if __name__ == "__main__":
    unittest.main()
