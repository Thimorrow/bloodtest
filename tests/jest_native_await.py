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


if __name__ == "__main__":
    unittest.main()
