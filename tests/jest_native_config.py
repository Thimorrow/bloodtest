"""Static Jest configuration, setup phases and file graph invalidation."""

import json
import select
import subprocess
import unittest
from tempfile import TemporaryDirectory

if __package__:
    from . import jest_native
else:
    import jest_native


class JestConfig(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_mapper_selects_the_whole_module_and_expands_captures(self):
        self.write("package.json", json.dumps({"jest": {"moduleNameMapper": {
            r"\.css$": "<rootDir>/style.js",
            r"palette/(\w+)": "<rootDir>/colors/$1.js",
            r"^(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)$": "<rootDir>/$10.js",
            r"^palette/": "<rootDir>/unused.js",
        }}}))
        target = self.write("style.js", "module.exports = 'color';")
        self.write("colors/blue.js", "module.exports = 'blue';")
        self.write("j.js", "module.exports = 'last';")
        self.write("map.test.js", """
            test('style', () => expect(require('./nested/app.css')).toBe('color'));
            test('subpath', () => expect(require('prefix/palette/blue.css.js')).toBe('blue'));
            test('priority', () => expect(require('palette/blue')).toBe('blue'));
            test('capture', () => expect(require('abcdefghij')).toBe('last'));
        """)
        for value in ("color", "fault", "color"):
            target.write_text("module.exports = '" + value + "';")
            failed = int(value == "fault")
            result = self.check(4 - failed, failed)
            if failed:
                self.assertIn("style:", result["errors"][0])

    def test_match_lists_and_explicit_default_patterns(self):
        source = "test('selected', () => expect(true).toBe(true));"
        for name in ("src/__tests__/plain.js", "src/a.test.js", "src/b.spec.ts",
                     "src/test.js", "sub/z.testspec.jsx", "src/skip.test.js", "testtest.cjs"):
            self.write(name, source)
        self.write("src/unused.js", "throw Error('helper was selected')")
        self.write("src/unsupported.test.mtsx", "throw Error('unsupported extension')")
        self.check(7, files=7)
        for globs, total in [
            (["**/__tests__/**/*.?([mc])[jt]s?(x)", "**/?(*.)+(spec|test).?([mc])[jt]s?(x)"], 7),
            (["!**/skip.test.js", "**/src/*.test.js"], 2),
            (["**/src/*.test.js", "!**/skip.test.js"], 1),
            (["**/src/*.test.js", "!**/src/**", "**/src/skip.test.js"], 1),
            (["<rootDir>/src/**/+(spec|test).js"], 1),
        ]:
            with self.subTest(globs=globs):
                self.write("package.json", json.dumps({"jest": {"testMatch": globs}}))
                self.check(total, files=total, args=("--stdin",))
        for invalid in ("**/+(test|spec.js", "**/+(abc)[.js", "**/(+test).js"):
            self.write("package.json", json.dumps({"jest": {"testMatch": [invalid]}}))
            self.assertIn("testMatch", self.check(0, 1, files=0)["errors"][0])

    def test_exclusions_alone_do_not_silently_drop_a_selected_empty_suite(self):
        self.write("package.json", json.dumps({"jest": {"testMatch": ["!**/skip.test.js"]}}))
        self.write("skip.test.js", "throw Error('excluded')")
        self.write("ok.test.js", "test('ok', () => expect(1).toBe(1))")
        result = self.check(1, 1, files=2)
        self.assertIn("package.json", result["errors"][0])
        self.assertIn("No tests registered", result["errors"][0])

    def test_setup_order_aliases_and_isolation(self):
        self.write("jest.config.ts", """
            import type {Config} from 'jest';
            const common = { roots: ['<rootDir>/src'], clearMocks: true };
            const config: Config = {
              ...common,
              testMatch: ['**/*.case.ts','!**/ignored/**'],
              setupFiles: ['<rootDir>/early.cjs'],
              setupFilesAfterEnv: ['<rootDir>/later.ts'],
              moduleNameMapper: {'^@lib/(.+)$':'<rootDir>/lib/$1'},
              globals: {work: { events: [] }},
            };
            export default config;
        """)
        self.write("early.cjs", """
            module.exports = async function () {
              await Promise.resolve();
              if (typeof test !== 'undefined') throw Error('early hooks');
              work.events.push('early');
            };
        """)
        self.write("later.ts", """
            import { n } from '@lib/value';
            work.events.push('later');
            beforeEach(() => { work.events.push(n); });
            expect.extend({ toBeOdd: (n:number) => ({pass:n%2===1}) });
        """)
        dep = self.write("lib/value.ts", "export const n: number = 7;")
        source = """
            import { jest as tool, test, expect } from '@jest/globals';
            import { n } from '@lib/value';
            test('load', async () => {
              expect(work.events).toEqual(['early','later',7]);
              expect(n).toBeOdd();
              expect(require('@lib/value').n).toBe(n);
              expect((await import('@lib/value')).n).toBe(n);
              expect(import.meta.jest).toBe(tool);
              expect(import.meta.url).toMatch(/case.ts$/);
              expect(import.meta.filename).toBe(expect.getState().testPath);
              expect(globalThis.jest).toBeUndefined();
            });
        """
        for name in ("one", "two"):
            self.write("src/" + name + ".case.ts", source)
        self.write("src/ignored/broken.case.ts", "throw Error('wrong path')")
        self.write("ignored.test.js", "throw Error('also wrong')")
        for args in [(), ("--stdin",)]:
            self.check(2, files=2, args=args)
            dep.write_text("export const n: number = 8;")
            self.assertIn("load", self.check(0, 2, files=2, args=args)["errors"][0])
            dep.write_text("export const n: number = 7;")
            self.check(2, files=2, args=args)
        self.check(1, args=("src/one.case.ts",))
        self.assertIn("no Jest tests", self.check(
            0, 1, files=0, args=("ignored.test.js",))["errors"][0])

    def test_package_json_injection_and_clock(self):
        self.write("package.json", json.dumps({"jest": {
            "injectGlobals": False, "globals": {"offset": 1},
            "fakeTimers": {"enableGlobally": True, "now": 2000},
        }}))
        self.write("__tests__/clock.mts", """
            import {test as check, expect as verify, jest as tools} from '@jest/globals';
            check('restricted', () => {
              verify([typeof test,typeof expect,typeof jest,typeof vi])
                .toEqual(['undefined','undefined','undefined','undefined']);
              verify(Date.now()).toBe(2000);
              tools.advanceTimersByTime(offset);
              verify(tools.now()).toBe(2001);
              verify(tools).toBe(import.meta.jest);
            });
        """)
        self.check(1)
        self.check(1, args=("--stdin",))

    def test_clear_reset_and_restore_happen_before_hooks(self):
        self.write("jest.config.cjs", """
            module.exports = {restoreMocks:true,clearMocks:true};
        """)
        self.write("a.spec.cjs", """
            const fn = jest.fn(() => 'original');
            const obj = {n: 3, read(){return this.n}};
            beforeEach(() => {
              expect(fn).not.toHaveBeenCalled();
              expect(obj.read()).toBe(3);
              expect(jest.isMockFunction(obj.read)).toBe(false);
            });
            test('first', () => {
              expect(fn()).toBe('original');
              jest.spyOn(obj,'read').mockReturnValue(0);
              jest.replaceProperty(obj,'n',8);
            });
            test('second', () => { expect(fn()).toBe('original'); });
        """)
        self.check(2)
        self.write("jest.config.cjs", "module.exports={resetMocks:true, restoreMocks:true};")
        self.check(0, 2)

    def test_unsupported_config_and_failed_setup_cannot_pass(self):
        self.write("case.test.js", "test('should not run', () => { console.log('ran'); });")
        for config in ["{testEnvironment:'jsdom'}", "{globalSetup:'./global.js'}",
                       "{projects:['.']}", "{setupFiles:['./missing.js']}",
                       "{moduleNameMapper:{'^foo$':['./a.js','./b.js']}}"]:
            self.write("jest.config.js", "module.exports=" + config)
            self.assertEqual(self.check(0, 1, files=0)["logs"], [])
        self.write("jest.config.js", "module.exports={setupFiles:['./setup.cjs']};")
        self.write("setup.cjs", "module.exports = async () => { throw Error('setup error') };")
        report = self.check(0, 1)
        self.assertIn("setup error", report["errors"][0])
        self.assertEqual(report["logs"], [])
        self.write("setup.cjs", "module.exports = () => {};")
        self.check(1)

    def test_watch_reloads_configuration_and_alias(self):
        config = self.write("jest.config.mjs", "export default {moduleNameMapper:{'^lib$':'<rootDir>/a.ts'}};")
        self.write("a.ts", "export const n = 1")
        self.write("b.ts", "export const n = 0")
        self.write("sample.test.ts", """
            import {n} from 'lib';
            test('value', () => expect(n).toBe(1));
        """)
        with TemporaryDirectory() as home, subprocess.Popen(
            [jest_native.BIN, "--native", "--framework=jest", "--watch", "--json"],
            cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as proc:
            try:
                for index, name in enumerate(("a", "b", "a")):
                    if index:
                        self.write("next", "export default {moduleNameMapper:{'^lib$':'<rootDir>/" +
                                   name + ".ts'}};").replace(config)
                    self.assertTrue(select.select([proc.stdout], [], [], 10)[0], proc.poll())
                    report = json.loads(proc.stdout.readline())
                    self.assertEqual(
                        [report[key] for key in ("engine", "passed", "failed", "skipped")],
                        ["blood", int(name == "a"), int(name != "a"), 0], report,
                    )
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
