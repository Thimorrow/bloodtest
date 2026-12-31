"""Bun APIs, language details, Intl and the watcher. Local copies of Node 24 and
Bun 1.5 check the same expectations."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest"))
SCRIPTS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))
HEADER = "import { test, expect } from 'bun:test';\n"


def oracle(name, version):
    tool = shutil.which(name)
    if tool and subprocess.run([tool, "--version"], capture_output=True, text=True).stdout.startswith(version):
        return tool
    return None


NODE = oracle("node", "v24.")
BUN = oracle("bun", "1.5.")


class Runner(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"HOME": str(self.root), "PATH": "", "TMPDIR": str(self.root), "TZ": "UTC", "BLOODTEST_NO_CACHE": "1"}

    def write(self, files):
        for name, source in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")

    def run_in(self, *command):
        return subprocess.run(command, cwd=self.root, env=self.env, capture_output=True, text=True, timeout=30)

    def script(self, source, expected, name="case.mjs", files=None, node=True):
        for tool in ([NODE] if NODE and node else []) + [SCRIPTS]:
            self.write({name: source, **(files or {})})
            proc = self.run_in(tool, name)
            self.assertEqual((proc.returncode, proc.stdout.split("\n")[:-1]), (0, expected), (tool, proc.stderr))

    def report(self, *arguments):
        proc = self.run_in(RUNNER, "--blood", "--json", *arguments)
        data = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, int(data["failed"] > 0), data)
        return data

    def bun(self, source, files=None):
        self.write({"case.test.ts": HEADER + source, **(files or {})})
        if BUN:
            proc = self.run_in(BUN, "test", "./case.test.ts")
            self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report("case.test.ts")
        self.assertEqual((data["engine"], data["passed"], data["failed"]), ("bloodjs", 1, 0), data)


class RoundTwo(Runner):
    def test_context(self):
        self.write({"a.test.js": """
            import {beforeEach, test, expect} from 'vitest';
            import {AsyncLocalStorage} from 'node:async_hooks';
            const s = new AsyncLocalStorage();
            let first = true;
            beforeEach(() => { if (first) s.enterWith(42); first = false; });
            test("inside", () => expect(s.getStore()).toBe(42));
            test("outside", () => expect(s.getStore()).toBeUndefined());
        """})
        data = self.report("a.test.js")
        self.assertEqual(data["passed"], 2, data)

    def test_attempt(self):
        self.write({"a.test.js": """
            import test from 'ava';
            test('attempt', async t => {
                let cleaned = false;
                const result = await t.try(async x => {
                    x.teardown(() => { cleaned = true; });
                    await x.throwsAsync(Promise.reject(Error('actual')), {
                        message() { throw Error('validator failed'); }
                    });
                });
                result.discard();
                t.true(cleaned);
                t.false(result.passed);
            });
        """})
        data = self.report("a.test.js")
        self.assertEqual(data["passed"], 1, data)

    def test_gate(self):
        self.bun("""
            import {mock} from 'bun:test';
            test('gate', async () => {
                let release, calls = 0;
                const gate = new Promise(resolve => { release = resolve; });
                mock.module('virtual-gated', async () => { calls++; await gate; return {x: 42}; });
                const name = 'virtual-gated';
                const a = import(name), b = import(name);
                release();
                expect((await a).x).toBe(42);
                expect(await b).toBe(await a);
                expect(calls).toBe(1);
            });
        """)

    def test_schema(self):
        self.bun("""
            import {Database} from 'bun:sqlite';
            test('columns', () => {
                const db = new Database(':memory:');
                db.exec('create table t(a); insert into t values(1)');
                const s = db.prepare('select * from t');
                expect(s.get()).toEqual({a:1});
                db.exec('alter table t rename column a to b');
                expect(s.get()).toEqual({b:1});
                expect(s.columnNames).toEqual(['b']);
                db.exec('alter table t add column c default 2');
                expect(s.get()).toEqual({b:1,c:2});
                expect(s.columnNames).toEqual(['b','c']);
            });
        """)

    def test_busy(self):
        self.write({"a.test.js": HEADER + """
            import {Database} from 'bun:sqlite';
            test('busy', () => new Database(':memory:').exec('pragma busy_timeout=100000'));
        """})
        data = self.report("a.test.js")
        self.assertEqual(data["failed"], 1, data)
        self.assertIn("busy_timeout", str(data))

    def test_tags(self):
        self.write({"a.test.js": """
            import {test, expect} from 'vitest';
            test('tags', () => expect({x:Buffer.from([1])}).not.toStrictEqual({x:new Uint8Array([1])}));
        """})
        data = self.report("a.test.js")
        self.assertEqual(data["passed"], 1, data)

    def test_stdin(self):
        self.script("""
            import {spawn} from 'node:child_process';
            const child = spawn('/bin/cat');
            child.stdin.write('x', err => console.log(err?.code));
            child.stdin.destroy();
        """, ["ERR_STREAM_DESTROYED"], node=False)


    def test_blob(self):
        self.bun("""
            test("type", () => {
                for (const type of ["text/plain","application/javascript"])
                    expect(new Blob(["a"], {type}).type).toBe(type);
            });
        """)

    def test_slice(self):
        self.bun("""
            test("slice", async () => {
                const f = Bun.file("source.txt");
                expect(await f.slice(0.6,3.6).text()).toBe("abc");
                expect(f.slice(1,4,"TEXT/Plain").type).toBe("text/plain");
                expect(f.slice(1,4,"bad\\nvalue").type).toBe(f.type);
            });
        """, {"source.txt": "abcdef"})

    def test_explicit(self):
        self.write({"package.json": '{"scripts":{"test":"bun test ./one.test.js two"}}',
                    "one.test.js": HEADER + "test('a',()=>{});", "two.test.js": HEADER + "test('b',()=>{throw 1});"})
        data = self.report()
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)
        self.write({"two/other.test.js": HEADER + "test('dir',()=>{});"})
        data = self.report()
        self.assertEqual((data["passed"], data["failed"]), (2, 0), data)

    def test_host(self):
        self.bun("""
            test("computed", async () => {
                const name = "node:path";
                expect((await import(name)).basename("/a/b")).toBe("b");
            });
        """)

    def test_children(self):
        self.script("""
            for(let i=0;i<2;i++) try {require('./bad.cjs')} catch {}
            console.log(module.children.length);
        """, ["0"], "a.cjs", {"bad.cjs": "throw Error('oops')"})

    def test_ambiguous(self):
        self.write({"a.test.js": """
            import {test, expect} from 'bun:test'; import {foo} from './entry.js';
            test("amb",()=>expect(foo).toBe(3));
        """, "entry.js": "export * from './amb.js'; export * from './c.cjs';",
            "amb.js": "export * from './a.cjs'; export * from './b.cjs';",
            **{name+".cjs": f"const k='foo'; module.exports[k]={n};" for n,name in enumerate("abc",1)}})
        data = self.report("a.test.js")
        self.assertIn("foo", str(data["errors"]))

    def test_extension(self):
        self.write({"case.cjs": "require.extensions['.cjs'] = () => {}; require('./a.cjs');", "a.cjs": "module.exports=1;"})
        proc = self.run_in(SCRIPTS, "case.cjs")
        self.assertIn("Unsupported require.extensions handler for '.cjs'", proc.stderr)

    def test_excluded_getter(self):
        self.script("""
            function f() {}
            let n = 0;
            Object.defineProperty(f,'x',{enumerable:true,get(){return ++n}});
            const {x,...rest} = f;
            console.log(x,n,Object.keys(rest).length);
        """, ["1 1 0"])

    def test_url_proxy(self):
        self.script("""
            const u=new URL('https://example.org/');
            const p=new Proxy(u,{});
            console.log(Reflect.preventExtensions(p),Reflect.isExtensible(u),Reflect.isExtensible(p));
        """, ["true false false"])

    def test_event_snapshot(self):
        self.write({"a.test.js": """
            import {test, expect} from 'vitest';
            test('event',()=>expect(new Event("x")).toMatchInlineSnapshot('Event {}'));
        """})
        data = self.report("a.test.js")
        self.assertEqual(data["passed"], 1, data)

    def test_alias(self):
        self.script("namespace N { export import type A = Other.Type; } console.log(Object.keys(N).length);",
                    ["0"], "a.ts", node=False)

    def test_glob(self):
        self.script("""
            import fs from 'node:fs';
            process.chdir('sub');
            console.log(fs.globSync('*.js').join(),fs.globSync('*.js',{cwd:'nested'}).join());
        """, ["b.js c.js"], files={"a.js":"","sub/b.js":"","sub/nested/c.js":""})

    def test_fetch_conversion(self):
        self.write({"a.test.js": """
            import {test, expect} from 'vitest';
            import http from 'node:http';
            test('coerce',async()=>{
                const server=http.createServer((req,res)=>res.end("ok"));
                await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
                try {
                    let calls=0;
                    const input={toString(){calls++;return "http://127.0.0.1:"+server.address().port+"/"}};
                    expect(await (await fetch(input)).text()).toBe("ok");
                    expect(calls).toBe(1);
                } finally {await new Promise(resolve=>server.close(resolve));}
            });
        """})
        data=self.report("a.test.js")
        self.assertEqual(data["passed"],1,data)

    def test_generic(self):
        self.script("""
            const fmt = new Intl.DateTimeFormat("de",{timeZone:"America/Los_Angeles",timeZoneName:"shortGeneric"});
            console.log(fmt.format(0));
        """, ["31.12.1969, Los Angeles (Ortszeit)"])

    def test_swiss(self):
        self.script("""
            const fmt=new Intl.DateTimeFormat("de-CH",{timeZone:"UTC",era:"short",year:"numeric",month:"numeric",day:"numeric",weekday:"short"});
            for (const t of [1704413047000,Date.UTC(2024,11,31),Date.UTC(2023,0,1)]) console.log(fmt.format(t));
        """, ["Fr., 01.05.2024 n. Chr.", "Di., 12.31.2025 n. Chr.", "So., 01.01.2022 n. Chr."])

    def test_future(self):
        self.script("""
            const fmt=new Intl.DateTimeFormat("en",{timeZone:"Australia/Sydney",timeZoneName:"long"});
            for (const [y,m] of [[2099,6],[2099,10],[2100,6],[2101,0]])
                console.log(fmt.formatToParts(Date.UTC(y,m,1)).find(x=>x.type==='timeZoneName').value);
        """, ["Australian Eastern Standard Time", "Australian Eastern Daylight Time"] * 2)

    def test_conditions(self):
        self.write({"package.json": json.dumps({"devDependencies":{"jest":"29.7.0"},
                    "jest":{"testEnvironmentOptions":{"customExportConditions":[]}}}),
                    "node_modules/jest/package.json": '{"name":"jest","version":"29.7.0"}',
                    "node_modules/target/package.json": '{"exports":{"node":"./n.js","default":"./d.js"}}',
                    "node_modules/target/n.js": "module.exports=1;", "node_modules/target/d.js": "module.exports=2;",
                    "a.test.js": "test('conditions',()=>expect(require('target')).toBe(2));"})
        data = self.report()
        self.assertEqual(data["passed"],1,data)

    def test_extensions(self):
        self.write({"vite.config.js": "export default {resolve:{extensions:['.js','.ts']}};",
                    "value.js":"export default 1;", "value.ts":"export default 2;",
                    "late.mjs":"export {default} from './value';",
                    "a.test.js": """
                        import {test,expect} from 'vitest'; import direct from './value';
                        test('extensions',async()=>{const name='./late.mjs';expect(direct).toBe(1);expect((await import(name)).default).toBe(direct);});
                    """})
        data = self.report("--config","vite.config.js","a.test.js")
        self.assertEqual(data["passed"],1,data)


class BunApis(Runner):
    def test_sqlite_statements_and_options(self):
        self.bun("""
            import { Database } from "bun:sqlite";
            test("sqlite", () => {
                const db = new Database(":memory:");
                const named = db.prepare("select $x as x", { $x: 2 });
                expect([named.get(), named.get()]).toEqual([{ x: 2 }, { x: 2 }]);
                expect([named.get({ x: 3 }), named.get({ $x: 4, x: 5 }), named.get({})]).toEqual([{ x: 3 }, { x: 4 }, { x: null }]);
                let error;
                try { db.prepare("selec 1"); } catch (e) { error = e; }
                expect([error.errno, error.code]).toEqual([1, "SQLITE_ERROR"]);
                // Neither a rejected wrapper nor the transaction controller stays open.
                expect(() => db.prepare("select ?", [1, 2])).toThrow();
                db.transaction(() => {})();
                named.finalize();
                expect(() => db.close(true)).not.toThrow();
            });
        """)

    def test_sqlite_statements_of_a_closed_database(self):
        self.bun("""
            import { Database } from "bun:sqlite";
            const uses = q => ["get", "all", "values", "run", "columnNames", "paramsCount"].map(key => {
                try { const value = q[key]; if (typeof value === "function") value.call(q); return "ok"; } catch (e) { return e.message; }
            });
            test("close", () => {
                const db = new Database(":memory:");
                const kept = db.prepare("select 1 as a"), cached = db.query("select 2 as a"), dropped = db.query("select 3 as a");
                cached.get(); dropped.finalize();
                db.close();
                expect(uses(kept)).toEqual(Array(6).fill("ok"));
                expect(uses(cached)).toEqual(Array(6).fill("Database has closed"));
                expect(uses(dropped)).toEqual(Array(6).fill("Statement has finalized"));
                expect([cached.isFinalized, String(cached)]).toEqual([true, ""]);
                const strict = new Database(":memory:"), open = strict.prepare("select 1 as a");
                strict.close(true);
                expect(uses(open)).toEqual(Array(6).fill("Database has closed"));
            });
        """)

    def test_file_slices_follow_the_file(self):
        self.bun("""
            import { appendFileSync, rmSync, writeFileSync } from "node:fs";
            test("slices", async () => {
                const path = import.meta.dir + "/f.txt";
                writeFileSync(path, "abc");
                const open = Bun.file(path).slice(1), bounded = Bun.file(path).slice(1, 5), nested = Bun.file(path).slice(1).slice(1), tail = Bun.file(path).slice(-2);
                appendFileSync(path, "def");
                expect([await open.text(), await bounded.text(), await nested.text(), await tail.text()]).toEqual(["bcdef", "bcde", "cdef", "bc"]);
                const short = Bun.file(path).slice(1, 2);
                writeFileSync(path, "");
                expect([short.size, await short.text()]).toEqual([0, ""]);
            });
        """)

    def test_uuid_order_survives_a_full_counter(self):
        self.bun("""
            test("uuid", () => {
                let last = "", unordered = 0;
                for (let i = 0; i < 4200; i++) { const id = Bun.randomUUIDv7("hex", 1700000000000); if (id <= last) unordered++; last = id; }
                expect(unordered).toBe(0);
            });
        """)

    def test_semver_partial_bounds_and_prereleases(self):
        self.bun("""
            test("semver", () => {
                const ok = range => Bun.semver.satisfies("1.2.0-beta", range);
                expect([ok("<1.2 >=1.2.0-alpha"), ok("<1.2.0 >=1.2.0-alpha"), ok("<=1.2 >=1.2.0-alpha")]).toEqual([false, true, true]);
                expect([ok(">1.1 >=1.2.0-alpha"), ok(">1.0 >=1.2.0-alpha")]).toEqual([false, true]);
            });
        """)

    def test_redis_close_while_connecting(self):
        self.bun("""
            import { RedisClient } from "bun";
            test("redis", async () => {
                const client = new RedisClient("redis://localhost:1"), seen = [];
                client.onclose = e => seen.push(e.message);
                const command = client.get("x").catch(e => seen.push(e.message)), opening = client.connect().catch(e => seen.push(e.message));
                client.close();
                await Promise.all([command, opening]);
                expect(seen.length).toBe(3);
                expect(seen.every(message => message === "Connection closed")).toBe(true);
            });
        """)

    def test_an_ignored_file_stays_ignored_by_name(self):
        self.write({"package.json": '{"scripts":{"test":"bun test ./a.test.js ./b.test.js --path-ignore-patterns=a.test.js"}}',
                    "a.test.js": HEADER + "test('a', () => { throw 1; });", "b.test.js": HEADER + "test('b', () => {});"})
        data = self.report()
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_case_reports_get_the_environment_of_the_script(self):
        self.write({"package.json": '{"scripts":{"test":"MODE=expected bun test"}}',
                    "a.test.js": HEADER + "test('a', () => expect(process.env.MODE).toBe('expected'));"})
        proc = self.run_in(RUNNER, "--blood", "--vitest-cases")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class Language(Runner):
    def test_storage_without_a_callback(self):
        self.script("""
            import { AsyncLocalStorage } from "node:async_hooks";
            for (const use of [s => s.run(), s => s.run(1), s => s.run(1, () => 5)])
                try { console.log(use(new AsyncLocalStorage())); } catch (e) { console.log(e.name); }
        """, ["TypeError", "TypeError", "5"])

    def test_keys_after_await(self):
        self.script("""
            const date = new Date(0), box = { [String(date)]: 7 };
            (async () => {
                console.log(box[await Promise.resolve(date)], (await date) in box);
                box[await date] += 4; console.log(Object.values(box)[0], delete box[await date], Object.keys(box).length);
            })();
        """, ["7 true", "11 true 0"])

    def test_a_namespace_is_no_callback(self):
        self.script("""
            import win32 from "node:path/win32";
            for (const use of [() => [].map(win32), () => Array.from([], win32)]) try { use(); console.log("ok"); } catch (e) { console.log(e.name); }
        """, ["TypeError", "TypeError"])

    def test_interval_unreferenced_by_its_callback(self):
        self.write({"case.test.mjs": """
            import test from "node:test"; import assert from "node:assert";
            test("x", () => new Promise(done => {
                const timer = setInterval(() => { timer.unref(); assert.equal(timer.hasRef(), false); done(); }, 1);
            }));
        """})
        if NODE:
            self.assertEqual(self.run_in(NODE, "--test", "case.test.mjs").returncode, 0)
        started = time.monotonic()
        data = self.report("case.test.mjs")
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)
        self.assertLess(time.monotonic() - started, 4)

    def test_a_late_export_getter_throws(self):
        self.write({"late.cjs": 'const key = "value"; Object.defineProperty(exports, key, { enumerable: true, get() { throw new Error("from the getter"); } });',
                    "case.test.js": 'import { value } from "./late.cjs"; test("x", () => { expect(value).toBeUndefined(); });'})
        data = self.report("--framework", "jest", "case.test.js")
        self.assertEqual((data["passed"], data["failed"]), (0, 1), data)
        self.assertIn("from the getter", data["errors"][0])

    def test_spread_reads_getters_and_symbols(self):
        self.script("""
            let reads = 0;
            const fn = () => {};
            Object.defineProperty(fn, "x", { enumerable: true, configurable: true, get() { reads++; return 5; } });
            Object.defineProperty(fn, "hidden", { value: 1 });
            fn.y = 2; fn[Symbol.for("s")] = 3;
            const { x, ...rest } = fn, all = { ...fn };
            console.log(x, Reflect.ownKeys(rest).map(String).join(), Reflect.ownKeys(all).map(String).join(), reads);
            const buffer = new ArrayBuffer(2), view = new DataView(buffer); buffer.a = 1; view.b = 2;
            console.log(JSON.stringify([{ ...new ArrayBuffer(2) }, { ...buffer }, { ...view }, { ...new DataView(buffer) }]));
            console.log(Object.keys(buffer).join(), Object.hasOwn(buffer, "a"), Object.hasOwn(view, "a"));
        """, ["5 y,Symbol(s) x,y,Symbol(s) 2", '[{},{"a":1},{"b":2},{}]', "a true false"])

    def test_dynamic_code_imports_beside_its_creator(self):
        self.script("""
            import make from "../a/factory.mjs";
            console.log((await make()()).default);
        """, ["from a"], "b/main.mjs", {
            "a/factory.mjs": r"""export default () => Function("return eval(\"import('./dep.mjs')\")");""",
            "a/dep.mjs": 'export default "from a";', "b/dep.mjs": 'export default "from b";'})

    def test_a_warm_name_lookup_does_not_leak(self):
        self.script("""
            const read = x => x.name;
            console.log(read(Object.create(Object.create({ constructor: null, name: "warm" }))));
            class E extends TypeError {}
            class C {}
            const c = new C; Object.setPrototypeOf(c, E.prototype);
            console.log(read(c));
        """, ["warm", "TypeError"])

    def test_buffers_with_own_methods(self):
        self.script("""
            const a = Buffer.from("ab"); a.toJSON = () => ({ custom: true });
            const b = Buffer.from("ab"); b.toString = () => "own";
            const c = new Uint8Array([1]); c[Symbol.toPrimitive] = hint => "as " + hint;
            console.log(JSON.stringify([a, Buffer.from("z")]), String(b), b + "", String(c), Object.keys({ [b]: 1, [c]: 1 }).join());
        """, ['[{"custom":true},{"type":"Buffer","data":[122]}] own own as string own,as string'])

    def test_urls_with_own_methods(self):
        self.script("""
            const url = new URL("http://a/b"), query = new URLSearchParams("a=1");
            url.toString = () => "own"; query.toString = () => "5";
            console.log("" + url, `${url}`, String(url), Object.keys({ [url]: 1 })[0], query * 2, query == 5);
            console.log("" + new URL("http://a/b"), `${new URLSearchParams("a=1")}`);
        """, ["own own own own 10 true", "http://a/b a=1"])

    def test_bare_names_from_the_object_prototype(self):
        self.script("""
            Object.defineProperty(Object.prototype, "toString", { configurable: true, get() { return this === globalThis ? 7 : "no"; } });
            console.log(typeof toString, toString);
            delete Object.prototype.toString;
            console.log(typeof toString);
            Object.prototype.toString = () => "again";
            console.log(toString());
        """, ["number 7", "undefined", "again"], "case.cjs")

    def test_a_decorator_from_a_block(self):
        self.script("""
            function build() { let make; { const dec = C => C; make = () => { @dec class A {} return A; }; } return make; }
            console.log(build()().name);
        """, ["A"], node=False)

    def test_proxy_handlers_that_are_functions(self):
        self.script("""
            const handler = () => {}; handler.defineProperty = () => false;
            const target = {};
            console.log(Reflect.set(new Proxy(target, handler), "x", 1), "x" in target);
        """, ["false false"])

    def test_a_module_that_takes_the_source_of_another(self):
        self.script("""
            const fs = require("fs"), a = __dirname + "/a.cjs", again = () => { delete require.cache[a]; return require("./a.cjs"); };
            const old = fs.readFileSync(a, "utf8"), read = [require("./a.cjs"), require("./b.cjs")];
            fs.writeFileSync(a, fs.readFileSync(__dirname + "/b.cjs")); read.push(again());
            fs.writeFileSync(a, old); read.push(again());
            console.log(read.join());
        """, ["1,2,2,1"], "case.cjs", {"a.cjs": "module.exports = 1", "b.cjs": "module.exports = 2"})

    def test_aliases_of_types_are_erased_along_the_chain(self):
        self.script("""
            declare namespace N { interface X {} }
            import A = N.X; import B = A; import C = B;
            namespace M { export const v = 4 }
            import D = M; import E = D;
            console.log("ok", E.v);
        """, ["ok 4"], "case.ts", node=False)

    def test_utf16_after_a_broken_pair(self):
        self.script("""
            const decode = (...steps) => { const d = new TextDecoder("utf-16le", { fatal: true });
                return steps.map(s => { try { return JSON.stringify(d.decode(new Uint8Array(s), { stream: true })); } catch { return "E"; } }).join(" "); };
            console.log(decode([0, 0xd8], [0x41, 0], [0x42, 0]), decode([0], [0xd8, 0x41, 0], [0x42, 0]), decode([0x43, 0, 0, 0xd8, 0x41, 0], [0x42, 0]));
        """, ['"" E "\u4241" "" E "\u4241" E "B"'])


class Internationalization(Runner):
    def test_hebrew_years_outside_the_usual_numerals(self):
        # No year may crash and none may lose its sign.
        self.script("""
            const f = new Intl.DateTimeFormat("he", { calendar: "hebrew", dateStyle: "long", timeZone: "UTC" });
            const year = time => f.formatToParts(time).find(part => part.type === "year").value;
            console.log(year(0), year(-180832867200000 - 400 * 864e5).startsWith("\u2212"), typeof year(-180832867200000), typeof year(-8.64e15));
        """, ["תש״ל true string string"])

    def test_plurals_of_padded_and_large_numbers(self):
        self.script("""
            const days = digits => new Intl.NumberFormat("ar", { style: "unit", unit: "day", unitDisplay: "long", minimumIntegerDigits: digits, useGrouping: false }).format(1.5);
            console.log(days(17).endsWith(days(16).split("1.5").at(-1)) && /1[.٫]5|١٫٥/.test(days(17)));
            console.log(new Intl.PluralRules("ar").select(1e18), new Intl.PluralRules("ar", { minimumIntegerDigits: 17 }).select(1.5));
        """, ["true", "other other"])


class Watch(Runner):
    """The watcher must neither repeat a test for what it wrote nor lose an edit."""

    def watch(self, *options):
        proc = subprocess.Popen([RUNNER, "--blood", "--watch", *options, "."], cwd=self.root, env=self.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        timer = threading.Timer(60, proc.kill)
        timer.start()
        self.addCleanup(timer.cancel)
        return proc

    def runs(self, wanted, seconds=15):
        """The content of the file runs once it has this length, or at the end of the time."""
        path, end = self.root / "runs", time.monotonic() + seconds
        while time.monotonic() < end:
            text = path.read_text() if path.exists() else ""
            if len(text) >= wanted:
                return text
            time.sleep(0.02)
        return text

    def test_edit_while_a_sibling_is_running(self):
        self.write({"dep.js": "export default 0;", "a.test.js": """
            import {test} from "vitest"; import fs from "node:fs"; import v from "./dep.js";
            test("fast", () => fs.appendFileSync("runs", "" + v));
        """, "b.test.js": """
            import {test} from "vitest";
            test("slow", async () => {await new Promise(done => setTimeout(done, 900));});
        """})
        self.watch()
        self.assertEqual(self.runs(1), "0")
        time.sleep(0.2)
        self.write({"dep.js": "export default 1;"})
        self.assertEqual(self.runs(2), "01")

    def test_edits_during_every_run_count(self):
        self.write({"edit.js": "export default 0;", "a.test.js": """
            import {test} from "vitest"; import fs from "node:fs"; import edit from "./edit.js";
            test("x", async () => { fs.appendFileSync("runs", "" + edit); await new Promise(done => setTimeout(done, 700)); });
        """})
        self.watch()
        for i in range(1, 6):
            self.assertEqual(self.runs(i), "012345"[:i])
            time.sleep(0.2)
            self.write({"edit.js": f"export default {i};"})
        self.assertEqual(self.runs(6), "012345")
        time.sleep(1.5)
        self.assertEqual(self.runs(6), "012345")

    def test_an_edit_counts_beside_the_writes_of_the_test(self):
        self.write({"edit.js": "export default 0;", "made.js": "export default 0;", "a.test.js": """
            import {test} from "vitest"; import fs from "node:fs"; import "./made.js"; import edit from "./edit.js";
            test("x", async () => {
                fs.appendFileSync("runs", "" + edit); fs.writeFileSync("made.js", `export default ${Math.random()};`);
                await new Promise(done => setTimeout(done, 700));
            });
        """})
        self.watch()
        for i in range(1, 5):
            self.assertEqual(self.runs(i), "01234"[:i])
            time.sleep(0.2)
            self.write({"edit.js": f"export default {i};"})
        self.assertEqual(self.runs(5), "01234")
        time.sleep(1.5)
        self.assertEqual(self.runs(5), "01234")

    def test_an_edit_counts_beside_a_child_process(self):
        self.write({"edit.js": "export default 0;", "a.test.js": """
            import {test} from "vitest"; import fs from "node:fs"; import { execSync } from "node:child_process"; import edit from "./edit.js";
            test("x", async () => { fs.appendFileSync("runs", "" + edit); execSync("true"); await new Promise(done => setTimeout(done, 700)); });
        """})
        self.watch()
        for i in range(1, 3):
            self.assertEqual(self.runs(i), "012"[:i])
            time.sleep(0.2)
            self.write({"edit.js": f"export default {i};"})
        self.assertEqual(self.runs(3), "012")
        time.sleep(1.5)
        self.assertEqual(self.runs(3), "012")

    def test_the_writes_of_a_child_process_settle(self):
        self.write({"edit.js": "export default 0;", "made.js": "export default 0;", "a.test.js": """
            import {test} from "vitest"; import fs from "node:fs"; import { execSync } from "node:child_process"; import "./made.js"; import edit from "./edit.js";
            test("x", () => { fs.appendFileSync("runs", "" + edit); execSync("echo 'export default 1;' > made.js"); });
        """})
        self.watch()
        # Nobody can tell the first writes from edits. Later edits cost one run.
        time.sleep(3)
        self.assertEqual(self.runs(3), "000")
        self.write({"edit.js": "export default 1;"})
        time.sleep(2)
        self.assertEqual(self.runs(4), "0001")

    def test_every_new_file_of_a_glob_counts(self):
        self.write({"parts/p0.js": "export default 0;", "package.json": '{"type":"module","devDependencies":{"vitest":"*"}}', "a.test.js": """
            import {test} from "vitest";
            const parts = import.meta.glob("./parts/*.js");
            test(`has ${Object.keys(parts).length} parts`, () => { throw new Error(`count ${Object.keys(parts).length}.`); });
        """})
        command = [RUNNER, "--hybrid", "--watch", "a.test.js"]
        out = self.root / "output"
        with out.open("w") as stream:
            proc = subprocess.Popen(command, cwd=self.root, env=self.env, stdout=stream, stderr=subprocess.STDOUT)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        for i in range(1, 8):
            end = time.monotonic() + 15
            while f"count {i}." not in out.read_text() and time.monotonic() < end:
                time.sleep(0.02)
            self.assertIn(f"count {i}.", out.read_text())
            self.write({f"parts/p{i}.js": "export default 0;"})


if __name__ == "__main__":
    unittest.main()
