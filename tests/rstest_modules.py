"""Exercise Rstest module replacements through the real native link graph."""

import json
import select
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
API = "import { rs, rstest, expect, test } from '@rstest/core';\n"


class RstestModules(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "example.test.ts"
        self.dep = self.root / "counter.ts"
        self.dep.write_text("export function add(n) { return n + 1 }")
        (self.root / "package.json").write_text('{"scripts":{"test":"rstest run"}}')
        self.env = {"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"}
        self.cmd = [BIN, "--native", "--serial", "--json"]

    def check(self, code, passed=1, failed=0):
        self.file.write_text(API + code)
        proc = subprocess.run(
            [*self.cmd, self.file], cwd=self.root, env=self.env, text=True,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        data = json.loads(proc.stdout)
        self.assertEqual(
            [data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
            ["blood", 1, passed, failed, 0], data,
        )
        self.assertEqual(bool(data["errors"]), bool(failed))
        return data

    def test_static_await_keeps_transitive_mocks_before_imports(self):
        (self.root / "facade.ts").write_text("export {add} from './counter'")
        (self.root / "async.ts").write_text("export const n = await Promise.resolve(7)")
        self.dep.write_text("throw Error('real module ran'); export const add = n => n")
        source = """
          import {add} from './facade'
          import {n} from './async'
          const replacement = rs.hoisted(()=>({add:x=>x+1}))
          rs.mock('./counter',()=>replacement)
          test('await',()=>expect(add(n)).toBe(8))
        """
        for mode in (["--native"], ["--framework", "rstest"]):
            self.cmd = [BIN, *mode, "--serial", "--json"]
            self.check(source)
            broken = source.replace("()=>replacement", "()=>{throw Error('bad factory')}")
            self.assertIn("bad factory", self.check(broken, 0, 1)["errors"][0])
            actual = source.replace("rs.mock('./counter',()=>replacement)", "")
            self.assertIn("real module ran", self.check(actual, 0, 1)["errors"][0])

    def test_import_identity_side_effects_and_typed_mock(self):
        self.dep.write_text("throw Error('real module ran'); export const add = n => n")
        (self.root / "service.ts").write_text(
            "import { add } from './counter.ts'; export const count = n => add(n) * 2"
        )
        self.check("""
            import { count } from './service'
            import { add } from './counter'
            const tools = rstest.hoisted(() => ({ calculate: rs.fn(n => n + 1) }))
            rs.mock(import('./counter'), () => ({ add: tools.calculate }))
            test('side effect', async () => {
                expect(count(2)).toBe(6)
                expect(add).toHaveBeenCalledExactlyOnceWith(2)
                expect((await import('./counter.ts')).add).toBe(add)
                expect((await rs.importMock('./counter')).add).toBe(add)
            })
        """)

    def test_unmock_preserves_prior_bindings_and_actual_identity(self):
        self.check("""
            import { add as original } from './counter' with { rstest: 'importActual' }
            import { add } from './counter'
            rs.mock('./counter', { spy: true })
            test('replaced', async () => {
                expect(rs.isMockFunction(original)).toBe(false)
                expect(rs.requireActual('./counter').add).toBe(original)
                expect(add(3)).toBe(4)
                expect(add).toHaveBeenCalledTimes(1)
                rs.doMock('./counter', () => ({add: n => n + 7}))
                expect((await import('./counter')).add(3)).toBe(10)
                expect(add(3)).toBe(4)
                rs.doUnmock('./counter')
                expect((await import('./counter')).add).toBe(original)
                rs.resetModules()
                const next = await import('./counter')
                expect(next.add).not.toBe(original)
                expect(next.add(3)).toBe(4)
            })
        """)

    def test_commonjs_factory_failure_can_be_repaired(self):
        self.check("""
            test('factory', () => {
                const f = rs.fn(() => ({ name: 'repaired' })).mockThrowOnce(Error('first'))
                rs.doMockRequire('./counter', f)
                expect(() => require('./counter')).toThrow('first')
                expect(require('./counter').name).toBe('repaired')
                expect(rs.requireMock('./counter')).toBe(require('./counter'))
                expect(f).toHaveBeenCalledTimes(2)
                rs.doUnmockRequire('./counter')
                expect(require('./counter').add(1)).toBe(2)
            })
        """)

    def test_import_actual_waits_for_module_initialization(self):
        self.dep.write_text("export const count = await Promise.resolve(7)")
        (self.root / "later.ts").write_text("export const done = await Promise.resolve(true)")
        self.check("""
            import * as real from './counter' with { rstest: 'importActual' }
            rs.mock('./counter', () => ({ ...real, other: 2 }))
            test('real and replacement', async () => {
                expect(real.count).toBe(7)
                expect(() => rs.requireActual('./counter')).toThrow('top-level await')
                expect((await rs.importActual('./counter')).count).toBe(7)
                expect((await import('./counter')).other).toBe(2)
                expect((await import('./later')).done).toBe(true)
            })
        """)

    def test_manual_mock_and_nested_declaration(self):
        manual = self.root / "__mocks__"
        manual.mkdir()
        (manual / "counter.ts").write_text("export const add = n => n + 4")
        self.check("""
            import { add } from './counter'
            test('already mocked', () => expect(add(3)).toBe(7))
            test('declaration', async () => {
                rs.mock('./counter')
                const request = './counter'
                expect((await rs.importMock(request)).add).toBe(add)
                expect(rs.requireActual('./counter').add(3)).toBe(4)
            })
        """, 2)

    def test_cyclic_imports_and_prototype_spies(self):
        (self.root / "consumer.ts").write_text("""
            import { add } from './counter'
            export function next(n) { return add(n) }
        """)
        self.dep.write_text("""
            import { next } from './consumer'
            export const add = n => n + 1
            export const init = next(0)
        """)
        self.check("""
            import { add, init } from './counter'
            import { next } from './consumer'
            rs.mock('./counter', { spy: true })
            test('back edge', () => {
                expect(init).toBe(1)
                add.mockReturnValue(8)
                expect(next(4)).toBe(8)
                expect(add).toHaveBeenCalledExactlyOnceWith(4)
            })
        """)

    def test_automock_and_instance_history(self):
        self.dep.write_text("export class Store { read(id) { return id } }")
        self.check("""
            import { Store } from './counter'
            rs.mock('./counter')
            test('stores', () => {
                const a = new Store(), b = new Store()
                Store.prototype.read.mockReturnValueOnce(8)
                a.read.mockReturnValue(3)
                expect(a.read('a')).toBe(3)
                expect(b.read('b')).toBe(8)
                expect(a.read).toHaveBeenCalledTimes(1)
                expect(Store.prototype.read.mock.calls).toEqual([['a'], ['b']])
            })
        """)

    def test_no_silent_fallback(self):
        for code, error in [
            ("rs.mock('node:fs')", "non-host"),
            ("const name = './counter'; rs.mock(name, () => ({}))", "literal"),
            ("test('late', () => rs.hoisted(() => 'late'))", "top-level"),
            (("rs.mock('./counter', async () => ({})); "
             "test('invalid', async () => { await import('./counter') })"), "Asynchronous"),
            (("rs.mock('./counter', () => { throw Error('factory broke') }); "
             "test('failure', () => require('./counter'))"), "factory broke"),
            (("rs.mock('./counter'); test('original', () => "
             "expect(rs.requireActual('./absent')).toBeDefined())"), "Cannot resolve"),
        ]:
            with self.subTest(code=code):
                self.assertIn(error, self.check(code, 0, 1)["errors"][0])

    def test_unchanged_test_observes_source_failure_and_repair_in_session(self):
        self.file.write_text(API + """
            import { add } from './counter'
            rs.mock('./counter', {spy: true})
            test('increment', () => {
                expect(add(4)).toBe(5)
                expect(add).toHaveBeenCalledExactlyOnceWith(4)
            })
        """)
        with subprocess.Popen(
            [*self.cmd, "--stdin", self.file], cwd=self.root, env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as proc:
            try:
                for n in (1, 2, 1):
                    self.dep.write_text(f"export function add(n) {{ return n + {n} }}")
                    proc.stdin.write("\n")
                    proc.stdin.flush()
                    self.assertTrue(select.select([proc.stdout], [], [], 10)[0], "no report")
                    row = json.loads(proc.stdout.readline())
                    bad = int(n != 1)
                    self.assertEqual(
                        [row[k] for k in ("engine", "passed", "failed", "skipped")],
                        ["blood", 1 - bad, bad, 0], row,
                    )
                    if bad:
                        self.assertIn("increment", row["errors"][0])
            finally:
                proc.stdin.close()
                proc.wait(timeout=10)
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
