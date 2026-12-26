"""Read-only filesystem compatibility through the compiled JavaScriptCore CLI."""

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

if __package__:
    from . import test_host, test_watch
else:
    import test_host
    import test_watch


class NativeFS(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_node_parity(self):
        folder = self.root / "fixtures"
        folder.mkdir()
        (folder / "00.sql").write_bytes(b"\xef\xbb\xbfA\0\xff")
        (folder / "empty").touch()
        (folder / ".hidden.sql").touch()
        (folder / "link").symlink_to("00.sql")
        (folder / "broken").symlink_to("absent")
        (folder / "sub # ü").mkdir()
        (folder / "sub # ü" / "01.sql").write_text("select 1")
        (folder / "sub # ü" / "cycle").symlink_to("..")
        source = r"""
            import fs, { promises, globSync, statSync } from 'node:fs';
            import fsp from 'fs/promises';
            import { readFile, readdir, stat, realpath, access } from 'node:fs/promises';
            import { readdirSync, readFileSync } from 'fs';
            async function samples() {
              const dir = new URL('./fixtures/', import.meta.url);
              const file = new URL('00.sql', dir);
              const types = d => [d.isFile(), d.isDirectory(), d.isSymbolicLink()];
              const list = entries => entries.map(d => [
                d.name, d.parentPath, d instanceof fs.Dirent, ...types(d),
              ]);
              const binary = await readFile(file);
              const info = await stat(file);
              await access(file, fs.constants.R_OK);
              fs.accessSync(dir, fs.constants.X_OK);
              const patterns = ['*.sql', '*/0?.sql', '**/*.sql', './*.sql',
                                'missing/*.sql', 'sub # ü/*.sql', '.hidden.*'];
              const sql = [];
              for await (const name of fsp.glob('**/*.sql', {cwd: dir})) sql.push(name);
              return [
                fsp === promises, promises === fs.promises, fsp.readFile === readFile,
                fsp.constants.R_OK, Buffer.isBuffer(binary), [...binary],
                [...readFileSync(file)], await promises.readFile(file, 'UTF-8'),
                readFileSync(file, {encoding: 'utf8', flag: 'r'}),
                await readFile(file, 'binary'), (await readFile('fixtures/empty')).length,
                await readdir('fixtures'), readdirSync(dir),
                list(await readdir('fixtures', {withFileTypes: true})),
                list(readdirSync('fixtures', {withFileTypes: true})),
                types(info), info instanceof fs.Stats, info.size, info.mtime instanceof Date,
                types(statSync(dir)), types(await stat('fixtures/link')),
                fs.existsSync('fixtures/broken'), fs.existsSync(dir),
                fs.realpathSync('fixtures/link'), await realpath(file),
                patterns.map(p => globSync(p, {cwd: 'fixtures'}).sort()), sql.sort(),
              ];
            }
        """
        script = self.root / "reference.mjs"
        script.write_text(source + "console.log(JSON.stringify(await samples()));")
        expected = subprocess.check_output(
            ["node", script], cwd=self.root, text=True, timeout=10,
        )
        test = source + f"""
            test('filesystem parity', async () => {{
              expect(require('fs/promises')).toBe(require('node:fs').promises);
              expect(require('node:fs/promises')).toBe(require('fs').promises);
              expect(await samples()).toEqual({json.dumps(json.loads(expected))});
            }});
        """
        self.check(test, passed=1)
        self.check(test, passed=1, reruns=2)

    def test_errors_and_read_only_contract(self):
        fixture = self.root / "value"
        fixture.write_text("unchanged")
        (self.root / "loop").symlink_to("loop")
        os.mkfifo(self.root / "pipe")
        self.check(r"""
            import fs from 'node:fs';
            import p from 'node:fs/promises';
            test('path failures reject or throw', async () => {
              for (const [op, path, code, syscall] of [
                ['readFile', 'missing', 'ENOENT', 'open'],
                ['readFile', '.', 'EISDIR', 'read'],
                ['readdir', 'value', 'ENOTDIR', 'scandir'],
                ['stat', 'missing', 'ENOENT', 'stat'],
                ['access', 'value/child', 'ENOTDIR', 'access'],
                ['realpath', 'loop', 'ELOOP', 'realpath'],
              ]) {
                const promise = p[op](path);
                expect(promise).toBeInstanceOf(Promise);
                const e = await promise.catch(e => e);
                expect(e).toBeInstanceOf(Error);
                expect([e.code, e.path, e.syscall, e.errno < 0]).toEqual([code, path, syscall, true]);
                expect(() => fs[op + 'Sync'](path)).toThrow(code);
              }
              expect(fs.statSync('missing', {throwIfNoEntry:false})).toBeUndefined();
              expect(fs.existsSync('value\0extension')).toBe(false);
              await expect(p.readFile('value\0extension')).rejects.toThrow();
              await expect(p.readFile('pipe')).rejects.toThrow('ENOTSUP');
            });
            test('no writes or ignored options', async () => {
              for (const op of ['writeFile', 'mkdir', 'unlink', 'rename', 'open']) {
                expect(fs[op + 'Sync']).toBeUndefined();
                expect(p[op]).toBeUndefined();
              }
              for (const flag of ['w', 'a', 'r+', 1]) {
                await expect(p.readFile('value', {flag})).rejects.toThrow();
                expect(() => fs.readFileSync('new', {flag})).toThrow();
              }
              await expect(p.stat('value', {bigint: true})).rejects.toThrow();
              await expect(p.readdir('.', {recursive:true})).rejects.toThrow();
              await expect(p.access('value', 8)).rejects.toThrow();
              await expect(p.readFile(0)).rejects.toThrow();
              expect(() => fs.globSync('*.{sql,ts}')).toThrow();
              expect(() => fs.globSync('*', {exclude: ['value']})).toThrow();
            });
        """, passed=2)
        self.assertEqual(fixture.read_text(), "unchanged")
        self.assertFalse((self.root / "new").exists())

    @unittest.skipUnless(sys.platform == "linux", "requires byte-valued filenames")
    def test_invalid_utf8_directory_name(self):
        folder = self.root / ".fixtures"
        folder.mkdir()
        os.mkdir(os.fsencode(folder) + b"/\xff")
        self.check("""
          import { globSync } from 'node:fs';
          test('invalid component', () => {
            expect(() => globSync('**/*.sql', {cwd: '.fixtures'})).toThrow('EILSEQ');
          });
        """, passed=1)

    def test_assertion_fault_and_repair(self):
        case = """
          import {test, expect} from 'vitest';
          import {readFile} from 'fs/promises';
          test('fixture', async () => {
            expect(await readFile('value', 'utf8')).toBe('ok');
          });
        """
        for value in ("ok", "bad", "ok"):
            (self.root / "value").write_text(value)
            if value == "bad":
                error, = self.check(case, failed=1)
                self.assertIn("fixture: Error: expected", error)
            else:
                self.check(case, passed=1)


class WatchFS(unittest.TestCase):
    setUp = test_watch.Watch.setUp
    start = test_watch.Watch.start
    stop = test_watch.Watch.stop
    report = test_watch.Watch.report
    replace = test_watch.Watch.replace

    def test_missing_promise_read_and_repair(self):
        self.test.write_text("""
          import {readFile} from 'node:fs/promises';
          test('value', async () => expect(await readFile('value', 'utf8')).toBe('ok'));
        """)
        with patch.dict(os.environ, PATH=""):
            self.start(hot=False)
        self.assertIn("ENOENT", self.report(0, 1)[0])
        path = self.root / "value"
        self.replace(path, "ok")
        self.report(1, 0)
        self.replace(path, "bad")
        self.assertIn("expected", self.report(0, 1)[0])
        self.replace(path, "ok")
        self.report(1, 0)

    def test_glob_and_read_invalidation(self):
        (self.root / "other.test.ts").write_text('test("other", () => {})')
        self.test.write_text("""
          import {globSync} from 'node:fs';
          import {readFile} from 'fs/promises';
          test('migration', async () => {
            const names = globSync('**/*.sql', {cwd: 'fixtures'});
            expect(names).toEqual(['schema/001.sql']);
            expect(await readFile('fixtures/' + names[0], 'utf8')).toBe('ok');
          });
        """)
        folder = self.root / "fixtures" / "schema"
        folder.mkdir(parents=True)
        path = folder / "001.sql"
        with patch.dict(os.environ, PATH=""):
            self.start()
        self.report(1, 1)
        self.replace(path, "ok")
        self.report(1, 0, unchanged=1)
        self.replace(path, "bad")
        self.assertIn("expected", self.report(0, 1, unchanged=1)[0])
        self.replace(path, "ok")
        self.report(1, 0, unchanged=1)
        path.unlink()
        self.report(0, 1, unchanged=1)
        self.replace(path, "ok")
        self.report(1, 0, unchanged=1)


if __name__ == "__main__":
    unittest.main()
