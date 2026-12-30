"""Standalone util.promisify, with isolated Node controls and no runner fallback."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")
IMPORTS = """
import util, {promisify} from "node:util";
import * as bare from "util";
import assert from "node:assert/strict";
"""
VITEST = 'import {test, expect} from "vitest";\n'


class Promisify(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=15,
                              env={"PATH": "", "HOME": str(self.root), "TMPDIR": str(self.root)})
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def check(self, *files, passed, errors=(), serial=False):
        flags = ["--serial"] if serial else []
        report = json.loads(self.cli(BIN, "--test", "--json", *flags, *files,
                                     status=int(bool(errors))))
        self.assertEqual((report["engine"], report["files"], report["passed"],
                          report["failed"], report["skipped"]),
                         ("bloodjs", len(files), passed, len(errors), 0), report)
        self.assertEqual(len(report["errors"]), len(errors), report)
        for expected, actual in zip(errors, report["errors"]):
            self.assertIn(expected, actual)

    def compare(self, body, imports=""):
        path = self.write("promisify.test.mjs", IMPORTS + imports + """
            import {test} from "node:test";
            test("promisify", async () => {
        """ + body + "});")
        self.check(path, passed=1)
        self.assertEqual(list(self.root.iterdir()), [path])
        if NODE:
            self.cli(NODE, path)

    def test_receivers_bind_apply_and_metadata(self):
        self.compare("""
            assert.equal(promisify, util.promisify);
            assert.equal(promisify, bare.promisify);
            function send(key, suffix, cb) { cb(null, this.prefix + key + suffix, "ignored"); }
            send.marker = 5;
            const fn = promisify(send);
            const obj = {prefix:"a", fn};
            assert.equal(typeof fn, "function");
            assert.equal(fn.name, "send");
            assert.equal(fn.length, 3);
            assert.equal(fn.marker, 5);
            fn.marker = 7;
            assert.equal(send.marker, 5);
            assert.deepEqual(Object.keys(fn), ["marker"]);
            assert.equal(promisify(fn), fn);
            assert.notEqual(promisify(send), fn);
            assert.equal(await obj.fn("b", "c"), "abc");
            assert.equal(await fn.call({prefix:"A"}, "B", "C"), "ABC");
            assert.equal(await fn.apply(obj, ["x","z"]), "axz");
            const bound = fn.bind(obj, "left");
            assert.equal(bound.length, 2);
            assert.equal(await bound.bind({prefix:"other"})("right"), "aleftright");
            const boundFirst = promisify(send.bind(obj, "first"));
            assert.equal(boundFirst.name, "bound send");
            assert.equal(boundFirst.length, 2);
            assert.equal(await boundFirst("second"), "afirstsecond");
        """)

    def test_custom_symbol_and_descriptors(self):
        self.compare("""
            const key = promisify.custom;
            assert.equal(typeof key, "symbol");
            assert.equal(key, Symbol.for("nodejs.util.promisify.custom"));
            assert.equal(Symbol.keyFor(key), "nodejs.util.promisify.custom");
            assert.equal("custom" in bare.promisify, true);
            function original(cb) { cb(null, "base"); }
            const other = Symbol("nodejs.util.promisify.custom");
            original[other] = 123;
            let gets = 0;
            Object.defineProperty(original, "hidden", {get() { gets++; return 42; }});
            const fn = promisify(original);
            assert.equal(gets, 0);
            assert.equal(fn.hidden, 42);
            assert.equal(gets, 1);
            assert.equal(fn[other], 123);
            assert.equal(fn[key], fn);
            const desc = Object.getOwnPropertyDescriptor(fn, key);
            assert.equal(desc.enumerable, false);
            assert.equal(desc.writable, false);
            assert.equal(desc.configurable, true);
            assert.equal(key in fn, true);
            assert.equal(await fn(), "base");
            const custom = () => Promise.resolve("custom");
            original[key] = custom;
            assert.equal(promisify(original), custom);
            assert.equal(promisify(custom), custom);
            assert.equal(await promisify(original)(), "custom");
            assert.equal(await fn(), "base");
        """)

    def test_custom_async_receiver_and_callback_invocation(self):
        self.compare("""
            function api() { throw new Error("original must be bypassed"); }
            const custom = async function (value) {
                await Promise.resolve();
                return Promise.resolve(this.base + value);
            };
            api[promisify.custom] = custom;
            const fn = promisify(api);
            assert.equal(fn, custom);
            assert.equal(await fn.call({base:4}, 3), 7);
            assert.equal(await fn.apply({base:5}, [3]), 8);
            assert.equal(await promisify(cb => cb.call(null, null, 2))(), 2);
            assert.equal(await promisify(cb => cb.apply({}, [null, 3, 4]))(), 3);
        """)

    def test_validation_is_synchronous(self):
        self.compare("""
            let bad = 0;
            try { promisify({}); } catch (e) {
                assert.equal(e.code, "ERR_INVALID_ARG_TYPE");
                assert.equal(e instanceof TypeError, true);
                bad++;
            }
            function original(cb) { cb(null, 3); }
            original[promisify.custom] = "invalid";
            try { promisify(original); } catch (e) {
                assert.equal(e.code, "ERR_INVALID_ARG_TYPE");
                bad++;
            }
            const error = new Error("custom getter");
            function other() {}
            Object.defineProperty(other, promisify.custom, {get() { throw error; }});
            try { promisify(other); } catch (e) {
                assert.equal(e, error);
                bad++;
            }
            assert.equal(bad, 3);
        """)

    def test_settlement_truthiness_and_original_errors(self):
        self.compare("""
            const error = new Error("failed");
            const value = {ok:1};
            const fn = promisify((x, cb) => {
                cb(null, x, "extra");
                cb(error);
                throw new Error("after success");
            });
            const result = fn(value);
            assert.equal(result instanceof Promise, true);
            assert.equal(await result, value);
            assert.equal(await promisify(cb => cb())(), undefined);
            assert.equal(await promisify(cb => cb(false, 0))(), 0);
            assert.equal(await promisify(cb => cb("", false))(), false);
            assert.equal(await promisify(cb => cb(0, null))(), null);
            const failed = promisify(cb => { cb(error); cb(null, "late"); });
            assert.equal(await failed().catch(e => e), error);
            const throws = promisify(() => { throw value; });
            assert.equal(await throws().catch(e => e), value);
            const adopted = promisify(cb => {
                cb(null, Promise.resolve(31));
                cb(error);
                throw error;
            });
            assert.equal(await adopted(), 31);
        """)

    def test_script_execution_and_reaction_order(self):
        path = self.write("script.mjs", IMPORTS + """
            const log = [];
            const fn = promisify((n, cb) => {
                log.push(n);
                cb(null, n + 1);
                return 100;
            });
            fn(1).then(x => fn(x)).then(x => {
                log.push(x);
                console.log(JSON.stringify(log));
            });
            log.push("sync");
        """)
        actual = json.loads(self.cli(BIN, path))
        self.assertEqual(actual, [1, "sync", 2, 3])
        if NODE:
            self.assertEqual(actual, json.loads(self.cli(NODE, path)))

    def test_filesystem_callbacks_are_real_builtins(self):
        self.compare("""
            const dir = await promisify(fs.mkdtemp)(tmpdir() + "/isolated-");
            const dest = dir + "/data";
            const write = promisify(fs.writeFile);
            const read = promisify(readFile);
            assert.equal(read.name, "readFile");
            assert.equal(read.length, 3);
            assert.equal((await read(null).catch(e => e)).code, "ERR_INVALID_ARG_TYPE");
            assert.equal(await write(dest,"hé"), undefined);
            await promisify(fs.appendFile)(dest,"!");
            assert.equal(await read(dest,"utf8"), "hé!");
            assert.equal((await promisify(fs.stat)(dest)).size, 4);
            const order = [];
            const raw = new Promise((resolve, reject) => {
                readFile(dest, "utf8", (error, data) => {
                    if (error) { reject(error); return; }
                    order.push(data);
                    resolve(data);
                });
            });
            order.push("sync");
            assert.equal(await raw, "hé!");
            assert.deepEqual(order, ["sync","hé!"]);
            await promisify(fs.unlink)(dest);
            const err = await read(dest).catch(e => e);
            assert.equal(err.code, "ENOENT");
            assert.equal(err.path, dest);
        """, """
            import fs, {readFile} from "node:fs";
            import {tmpdir} from "node:os";
        """)

    def test_timers_microtasks_and_callback_first_result(self):
        path = self.write("timers.test.ts", IMPORTS + VITEST + """
            test("timers", async () => {
                const delay = promisify(setTimeout);
                expect(delay).toBe(setTimeout[promisify.custom]);
                expect(promisify(delay)).toBe(delay);
                expect(await delay(1, "value")).toBe("value");
                expect(await promisify(queueMicrotask)()).toBe(undefined);
                const fn = promisify((value, cb) => { setTimeout(cb, 1, null, value); });
                expect(await fn(42)).toBe(42);
            });
            test("settle once", async () => {
                const fn = promisify(cb => {
                    queueMicrotask(() => cb(null, "late"));
                    throw new Error("first");
                });
                await expect(fn()).rejects.toThrow("first");
                const api = promisify((value, cb) => {
                    queueMicrotask(() => cb(null, value));
                    return "ignored";
                });
                expect(await Promise.all([api(2), api(3)])).toEqual([2,3]);
            });
        """)
        self.check(path, passed=2)

    def test_file_isolation_and_host_denial(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        host = Path(outside.name).resolve() / "canary"
        host.write_text("unchanged")
        files = [self.write(f"isolated{i}.test.ts", IMPORTS + VITEST + """
            import fs from "fs";
            import {tmpdir} from "os";
            const read = promisify(fs.readFile);
            const write = promisify(fs.writeFile);
            test("isolated", async () => {
                const path = tmpdir() + "/shared";
                await expect(read(path)).rejects.toThrow("ENOENT");
                await write(path, "CONTENTS");
                expect(await read(path, "utf8")).toBe("CONTENTS");
                expect(await read(HOST, "utf8")).toBe("unchanged");
                await expect(write(HOST, "changed")).rejects.toThrow("EACCES");
                await expect(write(tmpdir() + "/../../../forbidden-bloodjs", "changed")).rejects.toThrow("EACCES");
            });
        """.replace("CONTENTS", f"file-{i}").replace("HOST", json.dumps(str(host)))) for i in range(2)]
        for serial in [False, True]:
            self.check(*files, passed=2, serial=serial)
            self.assertEqual(host.read_text(), "unchanged")

    def test_failure_and_repair(self):
        source = IMPORTS + VITEST + """
            test("wrong result", async () => {
                const fn = promisify(cb => cb(null, 42));
                expect(await fn()).toBe(99);
            });
            test("unhandled", () => {
                promisify(cb => cb(new Error("unobserved")))();
            });
            test("throw", async () => {
                await promisify(cb => { throw new Error("broken"); })();
            });
        """
        path = self.write("failure.test.ts", source)
        self.check(path, passed=0, errors=["expected 42", "unobserved", "broken"])
        self.write(path.name, source.replace("99", "42").replace('new Error("unobserved")', 'null')
                   .replace('throw new Error("broken");', 'cb(null);'))
        self.check(path, passed=3)

    def test_unsettled_callbacks_and_capability_errors_fail(self):
        path = self.write("bounds.test.ts", IMPORTS + VITEST + """
            test("no callback", async () => {
                await promisify(() => 123)();
            });
            test("unsupported", async () => {
                try { await promisify(cb => { unavailableHost(); })(); } catch (e) {}
            });
            test("recursive custom getter", () => {
                function api() {}
                Object.defineProperty(api, promisify.custom, {get() { return promisify(api); }});
                promisify(api);
            });
            test("recursive", async () => {
                const fn = promisify(cb => { fn(); });
                try { await fn(); } catch (e) {}
            });
        """)
        self.check(path, passed=0, errors=["did not settle", "unavailableHost",
                                           "recursion limit", "did not settle"])
