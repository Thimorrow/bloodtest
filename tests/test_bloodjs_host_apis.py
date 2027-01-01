"""Node host APIs that larger projects reach. Each script asserts for itself,
so a local Node checks the same expectations."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
HEADER = """
const assert = require('node:assert/strict'), fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const { AsyncLocalStorage, AsyncResource } = require('node:async_hooks'), EventEmitter = require('node:events'), util = require('node:util');
const temp = () => fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), 'host-'));
const done = () => process.exitCode = 0; process.exitCode = 3;
"""


class HostApis(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, files):
        for name, source in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")

    def check(self, source, files=None):
        """The script calls done() at its very end."""
        self.write({"job.js": HEADER + source, **(files or {})})
        for tool in filter(None, (shutil.which("node"), ROOT / "bloodrun")):
            with self.subTest(tool=Path(tool).name):
                proc = subprocess.run([tool, "job.js"], cwd=self.root, capture_output=True, text=True, timeout=20,
                                      env={"HOME": str(self.root), "PATH": "", "TMPDIR": str(self.root)})
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_async_local_storage_enter_exit_and_options(self):
        self.check("""
            const s = new AsyncLocalStorage();
            s.enterWith(1);
            assert.equal(s.getStore(), 1);
            assert.deepEqual([s.exit(() => s.getStore()), s.exit((a, b) => [a, b], 1, 2), s.getStore()], [undefined, [1, 2], 1]);
            s.run(5, () => { s.enterWith(6); assert.equal(s.getStore(), 6); });
            assert.equal(s.getStore(), 1);
            const bound = s.run('b', () => AsyncLocalStorage.bind(x => [x, s.getStore()]));
            assert.deepEqual(bound(4), [4, 'b']);
            s.disable();
            assert.equal(s.getStore(), undefined);
            assert.equal(s.run(9, () => s.getStore()), 9);
            const d = new AsyncLocalStorage({ defaultValue: 'dv' });
            assert.deepEqual([d.getStore(), d.run(undefined, () => d.getStore())], ['dv', undefined]);
            assert.throws(() => new AsyncLocalStorage(1), { code: 'ERR_INVALID_ARG_TYPE' });
            (async () => {
                s.enterWith(7);
                await null;
                assert.equal(s.getStore(), 7);
                done();
            })();
        """)

    def test_event_emitter_options_and_rejections(self):
        self.check("""
            const seen = [], e = new EventEmitter({ captureRejections: true });
            e.on('error', x => seen.push(x.message));
            e.on('a', async () => { throw new Error('boom'); });
            e.emit('a');
            const f = new EventEmitter({ captureRejections: true });
            f[Symbol.for('nodejs.rejection')] = (err, name, ...args) => seen.push([err.message, name, args]);
            f.on('b', async () => { throw new Error('two'); });
            f.emit('b', 1, 2);
            new EventEmitter({ wildcard: true });
            assert.throws(() => new EventEmitter({ captureRejections: 1 }), { code: 'ERR_INVALID_ARG_TYPE' });
            setImmediate(() => { assert.deepEqual(seen, ['boom', ['two', 'b', [1, 2]]]); done(); });
        """)

    def test_event_emitters_without_a_class(self):
        self.check("""
            function Boot() { EventEmitter.call(this); this.x = 1; }
            util.inherits(Boot, EventEmitter);
            const seen = [], b = new Boot();
            b.on('go', x => seen.push(x));
            b.emit('go', b.x);
            const lazy = Object.create(EventEmitter.prototype);
            lazy.setMaxListeners(3);
            lazy.on('y', () => seen.push('lazy'));
            lazy.emit('y');
            function server() {}
            Object.setPrototypeOf(server, EventEmitter.prototype);
            EventEmitter.call(server);
            server.on('a', v => seen.push(v));
            server.emit('a', 2);
            assert.deepEqual(seen, [1, 'lazy', 2]);
            done();
        """)

    def test_event_emitter_async_resource(self):
        self.check("""
            const { EventEmitterAsyncResource } = EventEmitter, s = new AsyncLocalStorage();
            const r = s.run(5, () => new EventEmitterAsyncResource({ name: 'Q' }));
            let seen;
            r.on('a', function (...v) { seen = [s.getStore(), v, this === r]; });
            assert.equal(s.run(6, () => r.emit('a', 1, 2)), true);
            assert.deepEqual(seen, [5, [1, 2], true]);
            assert.ok(r instanceof EventEmitter && r.asyncResource instanceof AsyncResource && r.asyncResource.eventEmitter === r);
            assert.equal(r.asyncId, r.asyncResource.asyncId());
            class Pool extends EventEmitterAsyncResource { constructor() { super({ name: 'Pool' }); this.x = 1; } }
            assert.equal(new Pool().x, 1);
            done();
        """)

    def test_buffer_encoding_methods(self):
        self.check("""
            const b = Buffer.alloc(12);
            assert.deepEqual([b.utf8Write('h\\u00e9\\u00e9', 1), b.toString('hex')], [5, '0068c3a9c3a9000000000000']);
            assert.deepEqual([b.utf8Write('abc', 0, 2), b.latin1Write('\\u00e9!', 3), b.asciiWrite('xy', 5), b.hexWrite('beef', 7), b.base64Write('aGk=', 9)], [2, 2, 2, 2, 2]);
            assert.deepEqual([b.utf8Slice(0, 2), b.latin1Slice(3, 5), b.hexSlice(7, 9), b.asciiSlice(5, 7)], ['ab', '\\u00e9!', 'beef', 'xy']);
            assert.throws(() => b.utf8Write(1), { code: 'ERR_INVALID_ARG_TYPE' });
            done();
        """)

    def test_buffer_prototype_and_numbers(self):
        self.check("""
            const P = Buffer.prototype, b = Buffer.from('hello world!');
            assert.deepEqual([P.slice.call(b, 1, 3).toString(), P.toString.call(b, 'hex', 0, 2), P.write.call(b, 'J')], ['el', '6865', 1]);
            assert.deepEqual([P.copy.call(b, b, 5, 0, 2), b.toString()], [2, 'JelloJeorld!']);
            assert.deepEqual(P.toJSON.call(b.subarray(0, 2)), { type: 'Buffer', data: [74, 101] });
            assert.ok(P instanceof Uint8Array && Object.create(P) instanceof Buffer && !(Uint8Array.prototype instanceof Uint8Array));
            const d = Buffer.alloc(16);
            assert.deepEqual([d.writeDoubleLE(1.5, 0), d.writeFloatBE(3.5, 8), d.readDoubleLE(0), d.readFloatBE(8)], [8, 12, 1.5, 3.5]);
            d.writeBigUInt64LE(258n, 0);
            assert.deepEqual([d.readBigUInt64LE(0), d.writeUIntBE(0x123456, 0, 3), d.readUIntLE(0, 3), d.writeIntLE(-5, 3, 6), d.readIntLE(3, 6)], [258n, 3, 0x563412, 9, -5]);
            assert.throws(() => d.readDoubleLE(12), { code: 'ERR_OUT_OF_RANGE' });
            done();
        """)

    def test_small_util_crypto_and_worker_functions(self):
        self.check("""
            assert.equal(util.stripVTControlCharacters('\\u001b[31mred\\u001b[39m'), 'red');
            assert.deepEqual(util.getSystemErrorMap().get(-2), ['ENOENT', 'no such file or directory']);
            const crypto = require('node:crypto');
            assert.equal(crypto.getFips(), 0);
            const hash = crypto.createHash('sha256').update('a'), copy = hash.copy();
            hash.update('b');
            assert.notEqual(hash.digest('hex'), copy.digest('hex'));
            assert.equal(crypto.createHash('sha384').update('a').digest('hex').length, 96);
            const { MessageChannel, receiveMessageOnPort } = require('node:worker_threads');
            const { port1, port2 } = new MessageChannel();
            port1.postMessage({ a: 1 });
            assert.deepEqual(receiveMessageOnPort(port2), { message: { a: 1 } });
            assert.equal(receiveMessageOnPort(port2), undefined);
            port1.close();
            assert.equal('abc'.toString('utf8') + (5).valueOf(3) + true.toString('q'), 'abc5true');
            done();
        """)

    def test_conversion_of_host_values(self):
        self.check("""
            const list = [new URL('http://a/b'), Buffer.from('q'), new URLSearchParams('x=1')];
            assert.equal(list.join('|') + `${list[0]}`, 'http://a/b|q|x=1http://a/b');
            assert.equal([new Map(), Map, 1n].join(' ').replace(/ function.*} /, ' F '), '[object Map] F 1');
            done();
        """)

    def test_namespaces_are_values(self):
        self.write({"ns.mjs": """
            import * as http from 'node:http';
            import * as https from 'node:https';
            const pick = secure => secure ? https : http;
            if (typeof pick(true).request !== 'function' || pick(true) === pick(false)) throw new Error('namespace');
            console.log('ok');
        """})
        for tool in filter(None, (shutil.which("node"), ROOT / "bloodrun")):
            proc = subprocess.run([tool, "ns.mjs"], cwd=self.root, capture_output=True, text=True, timeout=20, env={"PATH": ""})
            self.assertEqual((proc.returncode, proc.stdout), (0, "ok\n"), proc.stderr)

    def test_own_properties_of_web_objects(self):
        self.check("""
            const m = new Map(); m.get = () => 5;
            const signal = new AbortController().signal; signal.removeEventListener = () => 6;
            const headers = new Headers(); headers.get = () => 7;
            const url = new URL('http://a/b?c=1'); url.foo = 8; url.toString = () => 'x';
            const target = new EventTarget(); target.dispatchEvent = () => 9;
            assert.deepEqual([m.get(1), signal.removeEventListener('abort'), headers.get('a'), url.foo, url.toString(), target.dispatchEvent()], [5, 6, 7, 8, 'x', 9]);
            assert.deepEqual([Object.keys(url), url.href], [['foo', 'toString'], 'http://a/b?c=1']);
            url.search = '?q=1';
            assert.equal(url.searchParams.get('q'), '1');
            done();
        """)

    def test_require_paths_and_modules(self):
        self.check("""
            const Module = require('node:module'), parent = new Module('/x/p.js'), child = new Module('/x/c.js', parent);
            assert.deepEqual([child.path, child.loaded, parent.children[0] === child], ['/x', false, true]);
            assert.deepEqual(Module._nodeModulePaths('/a/b'), ['/a/b/node_modules', '/a/node_modules', '/node_modules']);
            const r = Module.createRequire(__filename);
            assert.equal(r.resolve(path.join(__dirname, 'lib/a.js')), path.join(__dirname, 'lib/a.js'));
            assert.equal(r.resolve('./a.js', { paths: [path.join(__dirname, 'lib')] }), path.join(__dirname, 'lib/a.js'));
            assert.equal(r.resolve('../a.js', { paths: [path.join(__dirname, 'lib/own')] }), path.join(__dirname, 'lib/a.js'));
            assert.throws(() => r.resolve('nopkg', { paths: [__dirname] }), { code: 'MODULE_NOT_FOUND' });
            // ES modules and erasable TypeScript load synchronously.
            assert.deepEqual([r('./lib/e.mjs').value, r('./lib/t.ts').value], [3, 4]);
            done();
        """, {"lib/a.js": "", "lib/e.mjs": "export const value = 3;", "lib/t.ts": "export const value: number = 4;", "lib/own/package.json": "{}"})

    def test_response_on_a_given_socket(self):
        self.check("""
            const http = require('node:http'), { Writable } = require('node:stream');
            const res = new http.ServerResponse({ method: 'GET', httpVersionMajor: 1, httpVersionMinor: 1, headers: {} });
            const parts = [], socket = new Writable({ write(c, e, cb) { parts.push(c); cb(); } });
            res.assignSocket(socket);
            assert.equal(res.socket, socket);
            assert.throws(() => res.assignSocket(socket), { code: 'ERR_HTTP_SOCKET_ASSIGNED' });
            res.sendDate = false;
            res.on('finish', () => {
                const text = Buffer.concat(parts).toString();
                assert.ok(text.startsWith('HTTP/1.1 200 OK\\r\\n') && text.endsWith('\\r\\n\\r\\nhi'), text);
                res.detachSocket(socket);
                assert.equal(res.socket, null);
                done();
            });
            res.end('hi');
        """)

    def test_writes_to_standard_descriptors(self):
        self.check("""
            const file = path.join(temp(), 'a'), fd = fs.openSync(file, 'w+');
            assert.deepEqual([fs.writeSync(1, 'one\\n'), fs.writeSync(1, Buffer.from('abcdef\\n'), 3, 4)], [4, 4]);
            assert.deepEqual([fs.writeSync(fd, 'abc', 'utf8'), fs.writeSync(fd, 'Q', 0), fs.readFileSync(file, 'utf8')], [3, 1, 'Qbc']);
            assert.throws(() => fs.writeSync(77, 'x'), { code: 'EBADF' });
            fs.write(1, 'two\\n', (e, n) => { assert.deepEqual([e, n], [null, 4]); done(); });
        """)

    def test_copy_trees_and_stat_kinds(self):
        self.check("""
            const dir = temp();
            fs.mkdirSync(dir + '/a/b', { recursive: true });
            fs.writeFileSync(dir + '/a/b/c', '1');
            fs.cpSync(dir + '/a', dir + '/z', { recursive: true });
            assert.equal(fs.readFileSync(dir + '/z/b/c', 'utf8'), '1');
            const stat = fs.statSync(dir + '/z/b/c');
            assert.deepEqual([stat.isFIFO(), stat.isSocket(), stat.isBlockDevice(), stat.isCharacterDevice()], [false, false, false, false]);
            const entry = new fs.Dirent('n', 2, '/p');
            assert.deepEqual([entry.isDirectory(), entry.name, entry.parentPath], [true, 'n', '/p']);
            assert.deepEqual([typeof fs.watch, typeof fs.watchFile, fs.unwatchFile('x')], ['function', 'function', undefined]);
            const cwd = process.cwd();
            process.chdir(dir);
            assert.deepEqual([process.cwd(), path.resolve('a'), fs.existsSync('a/b/c')], [dir, dir + '/a', true]);
            process.chdir(cwd);
            (async () => {
                await fs.promises.cp(dir + '/a', dir + '/y', { recursive: true });
                assert.ok(fs.existsSync(dir + '/y/b/c'));
                await assert.rejects(fs.promises.cp(dir + '/a', dir + '/q'), { code: 'ERR_FS_EISDIR' });
                done();
            })();
        """)

    def test_glob_choices_classes_and_absolute_patterns(self):
        files = {name: "" for name in ("src/a/x.ts", "src/a/y.tsx", "src/n.ts", "src/(group)/p.js", "src/[slug]/q.js", "top.js")}
        self.check("""
            const list = (...args) => fs.globSync(...args).sort(), at = name => path.join(__dirname, name);
            assert.deepEqual(list('src/{a/{x,y}.*,n.ts}'), ['src/a/x.ts', 'src/a/y.tsx', 'src/n.ts']);
            assert.deepEqual([list('src/[(]group[)]/*'), list('src/[[]slug[]]/*'), list('src/[a-m]/*.ts')], [['src/(group)/p.js'], ['src/[slug]/q.js'], ['src/a/x.ts']]);
            assert.deepEqual(list(at('src/**/*.ts'), { exclude: [at('src/a/**'), '/other/**'] }), [at('src/n.ts')]);
            assert.deepEqual(list([at('src/n.*'), at('src/a')], { exclude: [require('node:os').tmpdir() + '/none/'] }), [at('src/a'), at('src/n.ts')]);
            // Node starts with names in the root and then with the last pattern.
            assert.deepEqual(fs.globSync(['src/a/*.ts', at('src/a/*.ts'), 'top.js']), ['top.js', at('src/a/x.ts'), 'src/a/x.ts']);
            (async () => {
                const found = [];
                for await (const name of fs.promises.glob('src/n.*')) found.push(name);
                assert.deepEqual(found, ['src/n.ts']);
                done();
            })();
        """, files)

    def test_replaced_file_system_binding(self):
        self.check("""
            const binding = process.binding('fs'), files = { '/m/a.txt': 'mock' };
            const stat = binding.internalModuleStat, read = binding.readFileUtf8, exists = binding.existsSync;
            binding.readFileUtf8 = (name, flags) => {
                if (files[name] === undefined) throw Object.assign(new Error('none'), { code: 'ENOENT' });
                return files[name];
            };
            binding.existsSync = name => name in files;
            assert.deepEqual([fs.existsSync('/m/a.txt'), fs.readFileSync('/m/a.txt', 'utf8'), fs.existsSync(__filename)], [true, 'mock', false]);
            assert.throws(() => fs.readFileSync('/m/b.txt', 'utf8'), { code: 'ENOENT' });
            binding.readFileUtf8 = read;
            binding.existsSync = exists;
            assert.deepEqual([fs.existsSync('/m/a.txt'), fs.existsSync(__filename)], [false, true]);
            assert.equal(process.binding('uv').errname(-2), 'ENOENT');
            assert.deepEqual([process.binding('util').isMap(new Map()), process.binding('util').isMap({})], [true, false]);
            done();
        """)


if __name__ == "__main__":
    unittest.main()
