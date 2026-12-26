"""Jest's module registry, including hoisting and cache boundaries."""

import json
import select
import subprocess
import unittest
from tempfile import TemporaryDirectory

if __package__:
    from . import jest_native
else:
    import jest_native


class JestModules(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_partial_factory_with_import_alias_and_reexport(self):
        self.write("src/value.ts", """
            export const flag = 'real';
            export function sum(x:number,y:number) {return x+y;}
        """)
        self.write("src/index.ts", "export * from './value';")
        self.write("example.test.ts", """
            import {test, expect, jest as tools} from '@jest/globals';
            import {sum,flag} from './src/index';
            tools.mock('./src/value', () => ({
              ...tools.requireActual('./src/value'),
              sum: tools.fn(() => 8),
            }));
            test('redirect by resolved identity', () => {
              expect(flag).toBe('real');
              expect(sum(3,4)).toBe(8);
              expect(sum).toHaveBeenCalledWith(3,4);
              expect(tools.requireActual('./src/value').sum(3,4)).toBe(7);
              expect(tools.requireMock('./src/value').sum).toBe(sum);
            });
        """)
        for mode in [True, False]:
            for args in [(), ("--stdin",)]:
                self.check(1, args=args, globals=mode)

    def test_cjs_local_reset_and_isolation(self):
        self.write("state.cjs", "module.exports = {count:0};")
        self.write("state.test.cjs", """
            const {test,expect,jest: tool}=require('@jest/globals');
            test('separate registries', async () => {
              const real = require('./state.cjs');
              real.count = 4;
              tool.isolateModules(() => {
                const child = require('./state.cjs');
                expect(child.count).toBe(0);
                child.count++;
              });
              await tool.isolateModulesAsync(async () => {
                const child = await import('./state.cjs');
                expect(child.default.count).toBe(0);
                expect(child.default).toBe(require('./state.cjs'));
              });
              expect(require('./state.cjs')).toBe(real);
              tool.resetModules();
              expect(require('./state.cjs').count).toBe(0);
            });
            test('local mock', () => {
              tool.doMock('./state.cjs', () => ({count:9}));
              expect(require('./state.cjs').count).toBe(9);
              tool.dontMock('./state.cjs');
              expect(require('./state.cjs').count).toBe(0);
            });
        """)
        self.check(2, globals=False)

    def test_automock_and_manual_host_modules(self):
        self.write("jest.config.js", "module.exports = {automock:true};")
        self.write("api.ts", """
            export default class Counter { add(n: number) { return n+1; } }
            export const values = [1,2], name='name';
        """)
        self.write("__mocks__/fs.js", """
            const fs = jest.createMockFromModule('fs');
            fs.readFileSync = jest.fn(() => 'fake');
            module.exports = fs;
        """)
        self.write("check.test.ts", """
            import Counter, {values, name} from './api';
            jest.mock('fs');
            test('module shape', () => {
              expect(name).toBe('name');
              expect(values).toEqual([]);
              Counter.prototype.add.mockReturnValueOnce(7);
              const x = new Counter();
              expect(x.add(3)).toBe(7);
              expect(x.add(3)).toBeUndefined();
              expect(Counter.prototype.add).toHaveBeenCalledTimes(2);
              expect(require('node:fs').readFileSync('unused')).toBe('fake');
              expect(jest.isMockFunction(jest.requireActual('fs').readFileSync)).toBe(false);
            });
        """)
        self.check(1)
        self.check(1, args=("--stdin",))

    def test_esm_factories_are_lazy_awaited_and_cached(self):
        self.write("mod.mjs", "export const version = 1;")
        self.write("load.test.mjs", """
            import {jest,expect,test} from '@jest/globals';
            test('async replacement', async () => {
              let calls = 0;
              jest.unstable_mockModule('./mod.mjs', async () => {
                await Promise.resolve();
                calls++;
                return {version:2,default:() => 3};
              });
              expect(calls).toBe(0);
              const [one,two] = await Promise.all([import('./mod.mjs'),import('./mod.mjs')]);
              expect(calls).toBe(1);
              expect(one).toBe(two);
              expect(one.version).toBe(2);
              expect(one.default()).toBe(3);
              jest.unstable_unmockModule('./mod.mjs');
              expect((await import('./mod.mjs')).version).toBe(1);
            });
        """)
        self.check(1, globals=False)
        self.check(1, args=("--stdin",))

    def test_module_mock_errors_are_final(self):
        self.write("src.ts", "throw Error('real module executed');")
        file = self.write("fail.test.ts", """
            import {test,expect,jest} from '@jest/globals';
            import './src';
            jest.mock('./src', () => { throw Error('factory broke'); });
            test('must not pass', () => expect(true).toBe(true));
        """)
        report = self.check(0, 1)
        self.assertIn("factory broke", report["errors"][0])
        self.assertNotIn("real module executed", report["errors"][0])
        file.write_text(file.read_text().replace("throw Error('factory broke');", "return {};"))
        self.check(1)
        file.write_text("jest.mock('./missing', () => ({}));test('bad', () => {});")
        self.assertIn("Cannot resolve", self.check(0, 1)["errors"][0])
        file.write_text("const id = './src'; jest.mock(id, () => ({})); test('bad', () => {});")
        self.assertIn("literal", self.check(0, 1)["errors"][0])

    def test_local_bindings_and_strings_remain_local(self):
        self.write("case.test.js", """
            const text = "jest.mock('not-real')";
            const values=[];
            function helper(jest) { jest.mock('not-real'); }
            helper({mock: name => values.push(name)});
            test('unchanged', () => expect(values).toEqual(['not-real']));
        """)
        self.check(1)

    def test_watch_tracks_creation_changes_and_removal_of_manual_mocks(self):
        self.write("src/value.ts", "export const read = () => 'real';")
        self.write("case.test.ts", """
            import {read} from './src/value';
            jest.mock('./src/value');
            test('fresh', () => expect(read()).toBe('good'));
        """)
        with TemporaryDirectory() as home, subprocess.Popen(
            [jest_native.BIN, "--native", "--framework=jest", "--watch", "--json"],
            cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as proc:
            try:
                mock = self.root / "src/__mocks__/value.ts"
                mock.parent.mkdir()
                for index, value in enumerate((None, "good", "broken", "good", None)):
                    if value:
                        self.write("next", "export const read = () => '" + value + "';").replace(mock)
                    elif index:
                        mock.unlink()
                    self.assertTrue(select.select([proc.stdout], [], [], 10)[0], proc.poll())
                    report = json.loads(proc.stdout.readline())
                    self.assertEqual(
                        [report[key] for key in ("engine", "passed", "failed", "skipped")],
                        ["blood", int(value == "good"), int(value != "good"), 0], report,
                    )
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
