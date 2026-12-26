"""Static Rstest configuration must affect the real, isolated native runner."""

import json
import select
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class RstestConfig(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"}
        self.config = self.root / "rstest.config.ts"
        self.config.write_text("export default {}")
        self.test = self.root / "index.test.ts"
        self.test.write_text("import {test, expect} from '@rstest/core'; "
                             "test('loaded', () => expect(process.env.RSTEST).toBe('true'))")
        (self.root / "package.json").write_text('{"scripts":{"test":"rstest run"}}')
        (self.root / "vitest.config.ts").write_text("throw Error('wrong framework')")
        self.args = [BIN, "--json", "--serial", "--rstest-config", "."]

    def check(self, *files, counts=(1, 1, 0, 0), error=None):
        proc = subprocess.run(
            [*self.args, *files], cwd=self.root, env=self.env, text=True,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, int(counts[2] > 0), proc)
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "blood", data)
        self.assertEqual(
            tuple(data[k] for k in ("files", "passed", "failed", "skipped")),
            counts, data,
        )
        self.assertEqual(bool(data["errors"]), bool(counts[2]))
        if error:
            self.assertIn(error, "\n".join(data["errors"]))
        return proc

    def test_setup_order_alias_root_and_isolation(self):
        self.config.write_text("""
            import { defineConfig, mergeRstestConfig } from '@rstest/core'
            import shared from './shared'
            export default defineConfig(mergeRstestConfig(shared, {
                root: './project', globals: true,
                include: ['<rootDir>/**/*.case.ts'],
                exclude: ['**/ignored*'],
                setupFiles: ['<rootDir>/second.ts'],
                env: { STAGE: 'ready' },
                source: { define: { FACTOR: '4' } },
                resolve: { alias: { '@lib': '<rootDir>/lib' } },
            }))
        """)
        (self.root / "shared.ts").write_text("""
            export default { include:['**/*.never.ts'], setupFiles: './first.ts' }
        """)
        project = self.root / "project"
        (project / "lib").mkdir(parents=True)
        (project / "lib/value.ts").write_text("export const value = FACTOR * 2")
        (project / "first.ts").write_text("""
            if (globalThis.events) throw Error('shared state')
            globalThis.events = [await Promise.resolve(process.env.STAGE)]
        """)
        (project / "second.ts").write_text("""
            events.push(import.meta.env.STAGE)
            beforeEach(() => { events.push('hook') })
        """)
        for file in ("one.case.ts", "two.case.ts"):
            (project / file).write_text("""
                import { value } from '@lib/value'
                test('setup', () => {
                    expect(events).toEqual(['ready', 'ready', 'hook'])
                    expect(value).toBe(8)
                })
            """)
        for file in ("ignored.case.ts", "no.never.ts"):
            (project / file).write_text("throw Error('wrong selection')")
        self.check(counts=(2, 2, 0, 0))
        self.check("project/one.case.ts")
        self.check("project/ignored.case.ts", counts=(0, 0, 1, 0), error="no tests")
        (project / "first.ts").write_text("throw Error('setup stopped')")
        self.check("project/two.case.ts", counts=(1, 0, 1, 0), error="setup stopped")

    def test_source_registration_is_private_to_entry(self):
        self.config.write_text("""
            export default { includeSource: ['src/**/*.ts'] }
        """)
        (self.root / "src").mkdir()
        (self.root / "src/value.ts").write_text("""
            export const answer = 42
            if (import.meta.rstest) {
                const { test, expect } = import.meta.rstest
                test('source', () => expect(answer).toBe(42))
            }
        """)
        (self.root / "src/other.ts").write_text("throw Error('not a test')")
        self.test.write_text("""
            import { test, expect } from '@rstest/core'
            import { answer } from './src/value'
            test('consumer', () => expect(answer).toBe(42))
        """)
        self.check(counts=(2, 2, 0, 0))
        self.check("src/other.ts", counts=(0, 0, 1, 0), error="no selected Rstest")

    def test_globals_are_opt_in_and_mock_bindings_obey_aliases(self):
        self.test.write_text("test('implicit', () => expect(1).toBe(1))")
        self.check(counts=(1, 0, 1, 0), error="test")
        self.config.write_text("""
            export default { globals: true, clearMocks: true,
                unstubEnvs: true, unstubGlobals: true, env: { FLAG: 'original' },
                resolve: { alias: { 'dep$': '<rootDir>/dep.ts' } } }
        """)
        (self.root / "dep.ts").write_text("export function read() { return 'real' }")
        self.test.write_text("""
            import { read } from 'dep'
            rs.mock('dep', () => ({ read: rstest.fn(() => 'fake') }))
            test('mutate', () => {
                rs.stubEnv('FLAG', 'changed')
                rs.stubGlobal('mockedFlag', true)
                expect(read()).toBe('fake')
                expect(rs.requireActual('dep').read()).toBe('real')
            })
            test('reset', () => {
                expect(read).not.toHaveBeenCalled()
                expect(process.env.FLAG).toBe('original')
                expect(globalThis.mockedFlag).toBeUndefined()
                expect(read()).toBe('fake')
            })
        """)
        self.check(counts=(1, 2, 0, 0))

    def test_focus_pattern_and_set_config(self):
        self.config.write_text("""
            export default {
                globals: true, allowOnly: false, testNamePattern: /^group runs/i,
                retry: 1, repeats: 1, expect: { poll: { timeout: 125 } }
            }
        """)
        self.test.write_text("""
            let called = 0
            describe('group', () => {
                test('runs', () => {
                    if (called++ === 0) throw Error('retry')
                    expect(rs.getConfig().expect.poll.timeout).toBe(125)
                    rs.setConfig({ testTimeout: 75 })
                    expect(rs.getConfig().testTimeout).toBe(75)
                    rs.resetConfig()
                    expect(rs.getConfig().retry).toBe(1)
                })
                test('filtered', () => { throw Error('filtered') })
            })
            afterAll(() => expect(called).toBe(3))
        """)
        self.check(counts=(1, 1, 0, 1))
        self.test.write_text("test.only('group runs', () => { throw Error('too late') })")
        self.check(counts=(1, 0, 1, 0), error=".only")

    def test_invalid_options_cannot_start_the_project_or_accept_no_files(self):
        for config, reason in [
            ("testEnvironment: 'jsdom'", "testEnvironment"),
            ("projects: ['./foo']", "projects"),
            ("plugins: [{ name: 'runtime' }]", "plugins"),
            ("setupFiles: ['./missing.ts']", "setup file not found"),
            ("include: ['**/nothing.ts'], passWithNoTests: true", "no test files"),
            ("sequence: { hooks: 'parallel' }", "sequence.hooks"),
            ("env: { VALUE: function () {} }", "env.VALUE"),
            ("globals: Math.random() > 0.1", "globals"),
        ]:
            with self.subTest(config=config):
                self.config.write_text("export default {" + config + "}")
                self.check(counts=(0, 0, 1, 0), error=reason)
        self.config.write_text("export default { reporters: ['verbose'] }")
        self.assertIn("reporters", self.check().stderr)

    def test_config_argument_conflicts(self):
        for extra in (
            ["--config", "."], ["--rstest-config=."], ["--framework", "rstest"],
            ["--project"], ["--blood"], ["--hybrid"], ["--hot"], ["--no-isolate"],
        ):
            with self.subTest(extra=extra):
                proc = subprocess.run(
                    [*self.args, *extra], cwd=self.root, env=self.env,
                    capture_output=True, timeout=15, check=False,
                )
                self.assertEqual(proc.returncode, 2, proc)
                self.assertFalse(proc.stdout, proc)
                self.assertTrue(proc.stderr, proc)

    def test_unchanged_test_observes_config_error_and_repair_in_session(self):
        self.test.write_text("""
            import { test, expect } from '@rstest/core'
            test('environment', () => expect(process.env.COLOR).toBe('blue'))
        """)
        with subprocess.Popen(
            [*self.args, "--stdin"], cwd=self.root, env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as proc:
            try:
                for color in ("blue", "red", None, "blue"):
                    self.config.write_text(
                        f"export default {{ env: {{ COLOR: '{color}' }} }}" if color
                        else "export default { testEnvironment: 'unsupported' }"
                    )
                    proc.stdin.write("\n")
                    proc.stdin.flush()
                    self.assertTrue(select.select([proc.stdout], [], [], 10)[0], "no report")
                    row = json.loads(proc.stdout.readline())
                    bad = int(color != "blue")
                    self.assertEqual(
                        [row[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["blood", int(color is not None), 1 - bad, bad, 0], row,
                    )
                    if bad:
                        self.assertIn("environment" if color else "testEnvironment",
                                      row["errors"][0])
            finally:
                proc.stdin.close()
                proc.wait(timeout=10)
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
