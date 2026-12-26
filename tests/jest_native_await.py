"""Jest collection waits for top-level await, setup and dynamic dependency jobs."""

import unittest

if __package__:
    from . import jest_native
else:
    import jest_native


class JestTopLevelAwait(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_setup_phases_and_async_entry(self):
        self.write("jest.config.ts", """
            export default {
              setupFiles:['<rootDir>/boot.mts', '<rootDir>/thenable.cjs'],
              setupFilesAfterEnv:['<rootDir>/hooks.mts'],
              moduleNameMapper:{'^@code$':'<rootDir>/code.ts'},
            };
        """)
        source = """
            globalThis.steps = ['boot'];
            await new Promise(resolve => setTimeout(resolve,2));
            if (typeof test !== 'undefined') throw Error('hooks exposed early');
            steps.push('before hooks');
        """
        boot = self.write("boot.mts", source)
        self.write("thenable.cjs", """
            module.exports = {then() { throw Error('not a setup job'); }};
        """)
        self.write("hooks.mts", """
            await Promise.resolve();
            steps.push('hooks');
            beforeEach(() => { steps.push('running'); });
        """)
        self.write("code.ts", "export const version = await Promise.resolve(7);")
        self.write("case.test.mts", """
            import {test, expect, jest} from '@jest/globals';
            const code = await import('@code');
            steps.push('loaded');
            test('order', async () => {
              expect(import.meta.jest).toBe(jest);
              expect(steps).toEqual(['boot','before hooks','hooks','loaded','running']);
              expect(code.version).toBe(7);
              await jest.isolateModulesAsync(async () => {
                const child = await import('@code');
                expect(child.version).toBe(7);
                expect(child).not.toBe(code);
              });
              expect(await import('@code')).toBe(code);
            });
        """)
        for args in [(), ("--stdin",)]:
            self.check(1, args=args)
            boot.write_text("await Promise.reject(Error('boot failed'));")
            failed = self.check(0, 1, args=args)
            self.assertIn("boot failed", failed["errors"][0])
            self.assertEqual(failed["logs"], [])
            boot.write_text(source)
            self.check(1, args=args)

    def test_hoisted_mock_and_top_level_import(self):
        self.write("data.ts", "throw Error('real module must not execute');")
        file = self.write("case.test.ts", """
            import {test, jest, expect} from '@jest/globals';
            import {read} from './data';
            jest.mock('./data', () => ({read:jest.fn(() => 8)}));
            const value = await Promise.resolve(read());
            test('mock', () => {
              expect(value).toBe(8);
              expect(read).toHaveBeenCalledTimes(1);
            });
        """)
        for globals in (True, False):
            for args in [(), ("--stdin",)]:
                self.check(1, globals=globals, args=args)
        file.write_text("test('not reached', () => {}); await Promise.reject(Error('bad entry'));")
        for args in [(), ("--stdin",)]:
            self.assertIn("bad entry", self.check(0, 1, args=args)["errors"][0])

    def test_namespace_mock_before_eager_async_dependencies_and_failing_factory(self):
        dependency = self.write("dependency.ts", """
            throw Error("real initializer executed");
            export const value = await Promise.resolve("real");
        """)
        self.write("sibling.ts", "export const sibling=await Promise.resolve('ready');")
        source = """
            import * as api from '@jest/globals';
            import {value} from './dependency';
            import {sibling} from './sibling';
            const __bloodJest = 'application variable';
            api.jest.mock('./dependency', () => ({value:'mocked'}));
            api.test('order', () => {
                api.expect(__bloodJest).toBe('application variable');
                api.expect([value,sibling]).toEqual(['mocked','ready']);
            });
        """
        entry = self.write("case.test.ts", source)
        for mode in [True, False]:
            for args in [(), ("--stdin",)]:
                entry.write_text(source)
                self.check(1, globals=mode, args=args)
                entry.write_text(source.replace("({value:'mocked'})", "{throw Error('factory failed')}"))
                report = self.check(0, 1, globals=mode, args=args)
                self.assertIn("factory failed", report["errors"][0])
                self.assertNotIn("real initializer executed", report["errors"][0])
                entry.write_text(source.replace("api.jest.mock('./dependency', () => ({value:'mocked'}));", ""))
                report = self.check(0, 1, globals=mode, args=args)
                self.assertIn("real initializer executed", report["errors"][0])
        entry.write_text(source)
        dependency.write_text("throw Error('eager synchronous dependency'); export const value=1;")
        self.check(1)

    def test_local_namespace_with_the_same_spelling_does_not_register_a_mock(self):
        self.write("value.ts", "export const value = await Promise.resolve(7);")
        self.write("case.test.ts", """
            import * as api from '@jest/globals';
            import {value} from './value';
            function callLocal(api) { return api.jest.mock('local', () => 11); }
            api.test('shadowed', () => {
                api.expect(callLocal({jest:{mock: (_,f) => f()}})).toBe(11);
                api.expect(value).toBe(7);
            });
        """)
        self.check(1)

    def test_dynamic_mocks_are_installed_when_the_test_runs(self):
        self.write("async.ts", "throw Error('real async ran'); export const n=await Promise.resolve(0);")
        self.write("sync.ts", "throw Error('real sync ran'); export const n=0;")
        self.write("late.ts", "throw Error('requested actual');")
        self.write("sibling.ts", "export const sibling=await Promise.resolve('ready');")
        self.write("case.test.ts", """
            import {test, expect, jest} from '@jest/globals';
            import {sibling} from './sibling';
            test('late factories', async () => {
                expect(sibling).toBe('ready');
                jest.doMock('./sync', () => ({n:1}));
                jest.unstable_mockModule('./async', async () => ({n:2}));
                expect(require('./sync').n).toBe(1);
                expect((await import('./async')).n).toBe(2);
                expect(() => jest.requireActual('./late')).toThrow('requested actual');
            });
        """)
        for mode in [True, False]:
            for args in [(), ("--stdin",)]:
                self.check(1, globals=mode, args=args)


if __name__ == "__main__":
    unittest.main()
