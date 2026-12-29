"""Static Jest JSON configuration with the pure --blood runner."""
import json
import os
import select
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.environ.get("BLOODTEST_BIN") or ROOT / "bloodtest").resolve()
MATCH = {"testMatch": ["**/*.test.js"]}


class BloodjsJestConfig(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if isinstance(text, str) else json.dumps(text))

    def command(self, *args, config="jest.config.json"):
        return [str(BIN), "--blood", "--framework", "jest", "--config", config, "--json", *args]

    def options(self):
        # An empty PATH proves that no Node, Jest or Bun process can start.
        return {"cwd": self.root, "env": {"PATH": "", "HOME": str(self.root)}, "text": True}

    def run_jest(self, *args, status=0, config="jest.config.json"):
        proc = subprocess.run(self.command(*args, config=config), capture_output=True, timeout=15, **self.options())
        self.assertEqual(proc.returncode, status, proc)
        return json.loads(proc.stdout)

    def assert_counts(self, data, files, passed, failed):
        self.assertEqual(data["engine"], "bloodjs", data)
        self.assertEqual((data["files"], data["passed"], data["failed"]), (files, passed, failed), data)

    def test_discovery_globals_and_mocks(self):
        self.write("jest.config.json", {
            "testEnvironment": "node",
            "testMatch": ["<rootDir>/unit/**/*.{test,spec}.js", "<rootDir>/top.js"],
        })
        self.write("sum.js", "module.exports = (a, b) => a + b;")
        self.write("unit/deep/sum.test.js", """
            const sum = require('../../sum');
            describe('sum', () => {
                test('adds', () => {
                    const seen = jest.fn();
                    seen(sum(2, 3));
                    expect(seen).toHaveBeenCalledWith(5);
                });
            });
        """)
        self.write("unit/import.spec.js", """
            import { expect, test } from '@jest/globals';
            test('imported API', () => expect(1).toBe(1));
        """)
        self.write("top.js", "test('top', () => expect(typeof document).toBe('undefined'));")
        for skipped in ("other/a.test.js", "unit/helper.js", "unit/top.js", "unit/node_modules/x/a.test.js"):
            self.write(skipped, "throw new Error('must not run');")
        self.assert_counts(self.run_jest(), 3, 3, 0)

    def test_vite_environment_stays_unavailable(self):
        self.write("jest.config.json", MATCH)
        self.write("vitest.config.js", "export default { test: { globals: true } };")
        self.write("env.test.js", "test('env', () => expect(import.meta.env.MODE).toBe('test'));")

        def run(*args, status):
            proc = subprocess.run([str(BIN), "--blood", "--json", *args], capture_output=True, timeout=15, **self.options())
            self.assertEqual(proc.returncode, status, proc)
            return json.loads(proc.stdout)

        # The same file works with Vitest, so only a leak could make Jest pass.
        self.assert_counts(run("--config", "vitest.config.js", status=0), 1, 1, 0)
        plain = run("--framework", "jest", "env.test.js", status=1)
        configured = self.run_jest(status=1)
        for data in (plain, configured):
            self.assert_counts(data, 1, 0, 1)
            self.assertIn("Unsupported import.meta.env", data["errors"][0])

    def test_root_is_the_configuration_directory(self):
        self.write("pkg/jest.config.json", MATCH)
        self.write("pkg/a.test.js", "test('inside', () => {});")
        self.write("outside.test.js", "throw new Error('must not run');")
        self.assert_counts(self.run_jest(config="pkg/jest.config.json"), 1, 1, 0)

    def test_failure_and_repair(self):
        self.write("jest.config.json", MATCH)
        self.write("value.js", "module.exports = 41;")
        self.write("a.test.js", "test('value', () => expect(require('./value')).toBe(42));")
        self.write("b.test.js", "test('other', () => {});")
        data = self.run_jest(status=1)
        self.assert_counts(data, 2, 1, 1)
        self.assertIn("value", data["errors"][0])
        self.write("value.js", "module.exports = 42;")
        self.assert_counts(self.run_jest(), 2, 2, 0)

    def test_related_follows_package_mocks(self):
        self.write("jest.config.json", MATCH)
        self.write("node_modules/lib/package.json", {"name": "lib", "main": "index.js"})
        self.write("node_modules/lib/index.js", "module.exports = 0;")
        self.write("shared.js", "module.exports = 42;")
        self.write("__mocks__/lib.js", "module.exports = require('../shared');")
        self.write("direct.test.js", "test('direct', () => expect(require('./shared')).toBe(42));")
        self.write("mock.test.js", "test('mock', () => expect(require('lib')).toBe(42));")
        self.write("other.test.js", "test('other', () => {});")
        self.assert_counts(self.run_jest("--related", "shared.js"), 2, 2, 0)
        self.assert_counts(self.run_jest("--related", "__mocks__/lib.js"), 1, 1, 0)
        self.write("shared.js", "module.exports = 1;")
        self.assert_counts(self.run_jest("--related", "shared.js", status=1), 2, 0, 2)

    def test_filter_test_ids_and_selection(self):
        self.write("jest.config.json", MATCH)
        self.write("value.js", "module.exports = 1;")
        self.write("a.test.js", "const v = require('./value'); test('one', () => expect(v).toBe(1)); test('two', () => {});")
        self.write("b.test.js", "test('three', () => {});")
        self.assertEqual(self.run_jest("-t", "one")["passed"], 1)
        self.assertEqual(len(self.run_jest("--test-ids")["tests"]), 3)
        self.assertEqual(self.run_jest("--related", "value.js")["passed"], 2)
        cases = self.run_jest("--vitest-cases")
        self.assertEqual(cases["summary"]["passed"], 3, cases)

    def test_session_rereads_configuration(self):
        self.write("jest.config.json", MATCH)
        self.write("a.test.js", "test('a', () => {});")
        self.write("b.check.js", "test('b', () => {});")
        proc = subprocess.Popen(self.command("--stdin"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, **self.options())
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)

        def step():
            proc.stdin.write("\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        self.assert_counts(step(), 1, 1, 0)
        self.write("jest.config.json", {"testMatch": ["**/*.{test,check}.js"]})
        self.assert_counts(step(), 2, 2, 0)
        self.write("jest.config.json", {**MATCH, "bail": 1})
        data = step()
        self.assertEqual(data["failed"], 1, data)
        self.assertIn("'bail'", data["errors"][0])
        self.write("jest.config.json", MATCH)
        self.assert_counts(step(), 1, 1, 0)
        proc.stdin.close()
        self.assertEqual(proc.wait(10), 0)

    def test_rejects_everything_else(self):
        self.write("a.test.js", "throw new Error('must not run');")
        for config, message in [
            ({**MATCH, "preset": "ts-jest"}, "'preset'"),
            ({**MATCH, "transform": {}}, "'transform'"),
            ({**MATCH, "setupFilesAfterEnv": ["./setup.js"]}, "'setupFilesAfterEnv'"),
            ({**MATCH, "verbose": True}, "'verbose'"),
            ({**MATCH, "testEnvironment": "jsdom"}, "testEnvironment"),
            ({**MATCH, "testEnvironment": None}, "testEnvironment"),
            ({"testEnvironment": "node"}, "explicit testMatch"),
            ({"testMatch": []}, "testMatch"),
            ({"testMatch": "**/*.test.js"}, "testMatch"),
            ({"testMatch": [1]}, "testMatch"),
            # Jest matches these against absolute paths, so they select nothing.
            ({"testMatch": ["*.test.js"]}, "'*.test.js'"),
            ({"testMatch": ["./*.test.js"]}, "'./*.test.js'"),
            ({"testMatch": ["<rootDir>/../*.test.js"]}, "testMatch pattern"),
            ({"testMatch": ["**/*.test.js", "!**/a.test.js"]}, "'!**/a.test.js'"),
            ({"testMatch": ["**/__tests__/**/[a-z]*.js"]}, "glob"),
            ({"testMatch": ["**/?(*.)+(spec|test).js"]}, "glob"),
            ('{"testMatch":["**/a.js"],"testMatch":["**/*.test.js"]}', "Duplicate key"),
            ("[]", "Expected an object"),
            ("{", "Invalid JSON"),
            ("module.exports = {}", "Invalid JSON"),
        ]:
            with self.subTest(config=config):
                self.write("jest.config.json", config)
                data = self.run_jest(status=1)
                self.assertEqual((data["passed"], data["failed"]), (0, 1), data)
                self.assertTrue(data["errors"][0].startswith("Jest configuration: "), data)
                self.assertIn(message, data["errors"][0])

        self.write("jest.config.js", "module.exports = {};")
        self.assertIn("static .json", self.run_jest(status=1, config="jest.config.js")["errors"][0])
        self.assertIn("Cannot read", self.run_jest(status=1, config="missing.json")["errors"][0])
        self.write("jest.config.json", {"testMatch": ["**/*.none.js"]})
        self.assertEqual(self.run_jest(status=1)["passed"], 0)

    def test_package_mocks(self):
        # Jest applies a manual mock of an installed package without jest.mock.
        # Expected results were checked with Jest 22 and the current Jest.
        self.write("jest.config.json", MATCH)
        self.write("package.json", {})
        for name in ["lib", "real", "plain"]:
            self.write(f"node_modules/{name}/index.js", f"module.exports = {{who: 'installed {name}'}};")
        self.write("__mocks__/real.js", "module.exports = {who: 'mock over ' + require('real').who};")
        self.write("__mocks__/os.js", "module.exports = {platform: 'mocked'};")
        self.write("test/__mocks__/lib.js", "const lib = require('../../src')\n\nmodule.exports = lib\n")
        self.write("src/state.js", "export let count = 0; export function bump() { count++; }")
        self.write("src/index.js", "export default function who() { return 'local'; } export { bump, count } from './state';")
        self.write("src/user.js", "module.exports = require('real').who;")
        self.write("test/esm.test.js", """
            import lib, { bump, count } from 'lib';
            import real from 'real';
            import plain from 'plain';
            import os from 'os';
            import direct from '../src';
            import user from '../src/user.js';
            test('forwards to the source', () => { expect(lib()).toBe('local'); expect(lib).toBe(direct); });
            test('keeps live bindings', () => { expect(count).toBe(0); bump(); expect(count).toBe(1); });
            test('reaches the real package', () => expect(real.who).toBe('mock over installed real'));
            test('applies to dependencies', () => expect(user).toBe('mock over installed real'));
            test('leaves others alone', () => expect(plain.who).toBe('installed plain'));
            test('leaves core modules alone', () => expect(typeof os.platform).toBe('function'));
            test('control', () => expect(real.who).toBe('installed real'));
        """)
        script = "const { who } = require('real'); test('script', () => expect(who).toBe('mock over installed real'));"
        self.write("test/script.test.js", script)
        self.write("test/script.cjs", script)
        data = self.run_jest(status=1)
        self.assert_counts(data, 2, 7, 1)
        self.assertIn("control", data["errors"][0])

        # The same files without a configuration, and Vitest without its call.
        self.write("vitest.js", "import { test, expect } from 'vitest'; import real from 'real'; test('import', () => expect(real.who).toBe('installed real'));")
        for framework, path, status in [("jest", "test/script.test.js", 0), ("jest", "test/script.cjs", 0),
                                        ("vitest", "vitest.js", 0)]:
            with self.subTest(framework=framework, path=path):
                proc = subprocess.run([str(BIN), "--blood", "--framework", framework, "--json", path],
                                      capture_output=True, timeout=15, **self.options())
                self.assertEqual(proc.returncode, status, proc)

    def test_scripts_require_mocks_that_lead_to_es_modules(self):
        self.write("jest.config.json", {"testMatch": ["**/*.test.js", "**/*.test.cjs"]})
        self.write("node_modules/lib/index.js", "module.exports = {who: 'installed'};")
        self.write("node_modules/direct/index.js", "module.exports = {who: 'installed'};")
        self.write("__mocks__/lib.js", "module.exports = require('../src/index.js');")
        self.write("__mocks__/direct.mjs", "export const who = 'direct mock';")
        self.write("src/state.js", "globalThis.loads = (globalThis.loads ?? 0) + 1; export const who = 'local';")
        self.write("src/user.cjs", "module.exports = require('lib');")
        self.write("src/index.js", "export { who } from './state.js'; export default () => 'called';"
                                   " export const later = () => import('./later.js');")
        self.write("src/later.js", "export const n = 7;")
        script = """
            test('nothing ran yet', () => expect(globalThis.loads).toBe(undefined));
            test('forwarded', () => {
                const lib = require('lib');
                expect([lib.who, lib.default()]).toEqual(['local', 'called']);
                expect(require('../src/user.cjs')).toBe(lib);
                expect(globalThis.loads).toBe(1);
            });
            test('dynamic import', async () => expect((await require('lib').later()).n).toBe(7));
            test('module mock', () => expect(require('direct').who).toBe('direct mock'));
            test('control', () => expect(require('lib').who).toBe('installed'));
        """
        self.write("test/a.test.cjs", script)
        self.write("test/b.test.js", script)
        for package in ({}, {"type": "commonjs"}):
            with self.subTest(package=package):
                self.write("package.json", package)
                data = self.run_jest(status=1)
                self.assert_counts(data, 2, 8, 2)
                self.assertTrue(all("control" in error for error in data["errors"]), data)
        # With this type only the .cjs test is still a script.
        self.write("package.json", {"type": "module"})
        self.write("__mocks__/lib.cjs", "module.exports = require('../src/index.js');")
        (self.root / "__mocks__/lib.js").unlink()
        (self.root / "test/b.test.js").unlink()
        self.assert_counts(self.run_jest(status=1), 1, 4, 1)
        # A TypeScript source is found before index.js and keeps its types.
        self.write("__mocks__/lib.cjs", "module.exports = require('../src');")
        self.write("src/index.ts", "export const who: string = 'typed';")
        self.write("test/a.test.cjs", "test('typed', () => expect(require('lib').who).toBe('typed'));")
        self.assert_counts(self.run_jest(), 1, 1, 0)

    def test_scripts_require_jsx_mocks(self):
        self.write("jest.config.json", {"testMatch": ["**/*.test.cjs"]})
        self.write("package.json", {})
        for name in ("script", "typed", "esm", "forward", "auto", "broken"):
            self.write(f"node_modules/{name}/index.js", "module.exports = {view: 'installed'};")
        self.write("node_modules/react/index.js", "exports.createElement = (type, props, ...rest) => [type, ...rest];")
        self.write("node_modules/ui/package.json", {"name": "ui", "exports": {"./jsx-runtime": "./runtime.js"}})
        self.write("node_modules/ui/runtime.js", "exports.jsx = (type, props) => ['auto', type, props.children];")
        self.write("__mocks__/script.jsx", "const React = require('react'); module.exports = {view: <p>it's a script</p>};")
        self.write("__mocks__/typed.tsx", "const React = require('react'); const text: string = 'typed'; exports.view = <p>{text}</p>;")
        self.write("__mocks__/esm.jsx", "import React from 'react'; export const view = <p>module</p>;")
        self.write("__mocks__/forward.js", "module.exports = require('../src/view');")
        self.write("src/view.jsx", "const React = require('react'); exports.view = <p>forwarded</p>;")
        self.write("__mocks__/auto.jsx", "'use strict'; /** @jsxImportSource ui */ exports.view = <p>auto</p>;"
                                         " exports.strict = (function () { return this === undefined; })();")
        self.write("__mocks__/broken.jsx", "exports.view = <p>;")
        self.write("a.test.cjs", """
            test.each([
                ['script', ['p', "it's a script"]], ['typed', ['p', 'typed']],
                ['esm', ['p', 'module']], ['forward', ['p', 'forwarded']], ['auto', ['auto', 'p', 'auto']],
            ])('%s', (name, expected) => {
                const views = {
                    script: () => require('script').view, typed: () => require('typed').view,
                    esm: () => require('esm').view, forward: () => require('forward').view,
                    auto: () => require('auto').view,
                };
                expect(views[name]()).toEqual(expected);
            });
            test('directive', () => expect(require('auto').strict).toBe(true));
            test('control', () => require('broken'));
        """)
        data = self.run_jest(status=1)
        self.assert_counts(data, 1, 6, 1)
        self.assertIn("control", data["errors"][0])
        self.assertIn("broken.jsx", data["errors"][0])

    def test_watch_only_reruns_users_of_a_changed_mock(self):
        self.write("jest.config.json", {"testMatch": ["**/*.test.cjs"]})
        self.write("package.json", {})
        self.write("node_modules/lib/index.js", "module.exports = 1;")
        self.write("__mocks__/lib.js", "module.exports = 2;")
        self.write("__mocks__/fwd.js", "module.exports = require('../one.js');")
        self.write("node_modules/fwd/index.js", "module.exports = 0;")
        self.write("one.js", "module.exports = 1;")
        self.write("two.js", "module.exports = 2;")
        self.write("value.js", "module.exports = 1;")
        self.write("lib.test.cjs", "test('lib', () => expect(require('lib')).toBe(2));")
        self.write("fwd.test.cjs", "test('fwd', () => expect(require('fwd')).toBe(1));")
        self.write("other.test.cjs", "test('other', () => expect(require('./value.js')).toBe(1));")
        proc = subprocess.Popen(self.command("--watch"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                **{**self.options(), "text": False})
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        pending = b""

        def report(seconds):
            nonlocal pending
            end = time.monotonic() + seconds
            while b"\n" not in pending:
                left = end - time.monotonic()
                if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                    return None
                chunk = os.read(proc.stdout.fileno(), 4096)
                self.assertTrue(chunk, "watcher exited")
                pending += chunk
            line, _, pending = pending.partition(b"\n")
            data = json.loads(line)
            return data["files"], data["passed"], data["failed"]

        def edit(path, text):
            self.write(".next", text)
            (self.root / ".next").replace(self.root / path)
            return report(10)

        self.assertEqual(report(10), (3, 3, 0))
        # Several full scans pass without an edit.
        self.assertIsNone(report(2))
        self.assertEqual(edit("value.js", "module.exports = 1; //"), (1, 1, 0))
        self.assertEqual(edit("__mocks__/lib.js", "module.exports = 3;"), (1, 0, 1))
        self.assertEqual(edit("__mocks__/lib.js", "module.exports = 2;"), (1, 1, 0))
        # The forwarding file is no module, but selects one.
        self.assertEqual(edit("__mocks__/fwd.js", "module.exports = require('../two.js');"), (1, 0, 1))
        self.assertEqual(edit("__mocks__/fwd.js", "module.exports = require('../one.js');"), (1, 1, 0))
        # Without its mock a test gets the installed package, and back.
        (self.root / "__mocks__/lib.js").unlink()
        self.assertEqual(report(10), (1, 0, 1))
        self.assertEqual(edit("__mocks__/lib.js", "module.exports = 2;"), (1, 1, 0))
        self.assertIsNone(report(2))

    def test_rejects_explicit_paths(self):
        self.write("jest.config.json", MATCH)
        self.write("a.test.js", "test('a', () => {});")
        proc = subprocess.run(self.command("a.test.js"), capture_output=True, timeout=15, **self.options())
        self.assertNotEqual(proc.returncode, 0, proc)
        self.assertIn("accepts no paths", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
