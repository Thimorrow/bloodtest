"""Node identity, os, module, readline and importable gaps, without a host JavaScript runtime on PATH."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "bloodjs"
RUNNER = ROOT / "bloodtest"


class NodeRuntime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.environment = {"PATH": "", "HOME": str(self.root)}

    def run_tool(self, *args):
        return subprocess.run(args, cwd=self.root, env=self.environment, text=True,
                              capture_output=True, timeout=20)

    def script(self, source, expected, name="case.mjs"):
        (self.root / name).write_text(source, encoding="utf-8")
        proc = self.run_tool(JS, name)
        self.assertEqual((proc.returncode, proc.stdout), (0, expected), proc)

    def script_fails(self, source, expected, name="case.mjs"):
        """The failure must survive a catch block. Otherwise a gap could pass a test."""
        (self.root / name).write_text(source, encoding="utf-8")
        proc = self.run_tool(JS, name)
        self.assertEqual(proc.returncode, 1, proc)
        self.assertIn(expected, proc.stderr)

    def report(self, source, passed, errors=(), name="case.test.js", mode=("--blood",)):
        (self.root / name).write_text(source, encoding="utf-8")
        proc = self.run_tool(RUNNER, *mode, "--json", "--test-ids", name)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"]), (passed, len(errors)), proc)
        for expected, actual in zip(errors, data["errors"]):
            self.assertIn(expected, actual)

    def test_process_identity(self):
        self.script("""
            import process, {execPath, uptime, memoryUsage, getuid, hrtime} from "node:process";
            const [major, minor, patch] = process.versions.node.split(".").map(Number);
            console.log(major >= 20, Number.isInteger(minor), Number.isInteger(patch));
            console.log(process.version === "v" + process.versions.node, process.release.name);
            console.log(process.versions.bloodtest !== undefined, process.versions.bun, process.versions.v8);
            console.log(execPath === process.argv[0], uptime() >= 0, typeof hrtime.bigint());
            const memory = memoryUsage();
            console.log(Object.keys(memory).join(), memory.heapUsed > 0 && memory.heapUsed <= memory.heapTotal);
            console.log(getuid() === process.geteuid(), process.getgid() === process.getegid());
            console.log(console._stdout === process.stdout, console._stderr === process.stderr,
                        Object.keys(console).includes("_stdout"));
        """, "true true true\ntrue node\ntrue undefined undefined\ntrue true bigint\n"
             "rss,heapTotal,heapUsed,external,arrayBuffers true\ntrue true\ntrue true false\n")

    def test_os_values_reveal_nothing_about_the_host(self):
        self.script("""
            import os, {hostname, constants} from "node:os";
            import {createRequire} from "node:module";
            console.log(hostname(), os.version(), os.loadavg().join(), os.uptime() >= 0, os.totalmem() >= os.freemem());
            console.log(os.cpus().length > 0, os.cpus()[0].times.user, typeof os.machine(), os.devNull);
            const user = os.userInfo();
            console.log(user.username, user.uid === process.getuid(), user.homedir === os.homedir(), user.shell);
            console.log(constants === createRequire(import.meta.url)("os").constants, constants.signals.SIGINT,
                        constants.errno.ENOENT);
        """, "localhost BloodJS 0,0,0 true true\ntrue 0 string /dev/null\nbloodjs true true null\ntrue 2 2\n")
        self.script_fails('import os from "os"; try { os.userInfo({encoding: "buffer"}) } catch {}',
                          "Unsupported userInfo options")

    def test_module_builtins_and_register(self):
        self.script("""
            import module, {builtinModules, isBuiltin, register, Module} from "node:module";
            console.log(builtinModules.includes("fs"), builtinModules.includes("node:fs"),
                        builtinModules.includes("test"), Object.isFrozen(builtinModules));
            console.log(module.builtinModules === builtinModules, Module === module, typeof register);
            console.log(["fs", "node:fs", "fs/promises", "node:test", "test", "node:x", "x", 1].map(v => isBuiltin(v)).join());
        """, "true false false true\ntrue true function\ntrue,true,true,true,false,false,false,false\n")
        self.script_fails('import {register} from "node:module";'
                          'try { register("./hooks.mjs", import.meta.url) } catch {}',
                          "Module loader hooks (module.register) are unsupported in BloodJS")

    def test_readline_events_question_and_iteration(self):
        self.script(r"""
            import readline, {createInterface} from "node:readline";
            import promises from "node:readline/promises";
            import {Readable} from "node:stream";
            console.log(readline.promises === promises);
            const seen = [];
            const rl = createInterface({input: Readable.from(["a\nb", "c\r\n", "d"]), crlfDelay: Infinity});
            rl.on("line", line => seen.push(line));
            await new Promise(resolve => rl.once("close", resolve));
            console.log(seen.join(), rl.closed);
            const prompts = [];
            const q = createInterface({input: Readable.from(["yes\nmore\n"]), output: {write(t) { prompts.push(t); }}});
            q.on("line", line => console.log("line", line));
            q.question("ok? ", answer => console.log("answer", answer, prompts.join()));
            await new Promise(resolve => q.on("close", resolve));
            const lines = [];
            for await (const line of createInterface({input: Readable.from(["1\n2\r\n", "3"])})) lines.push(line);
            console.log(lines.join("|"));
            const twice = createInterface({input: Readable.from(["1\n"])});
            let closes = 0;
            twice.on("close", () => closes++);
            twice.close(); twice.close();
            console.log(closes);
        """, "true\na,bc,d true\nanswer yes ok? \nline more\n1|2|3\n1\n")

    def test_missing_functions_import_but_fail_at_the_call(self):
        self.script("""
            import v8 from "node:v8";
            import {parseArgs} from "node:util";
            import {spawn} from "node:child_process";
            console.log(v8.startupSnapshot.isBuildingSnapshot(), typeof parseArgs, typeof spawn);
        """, "false function function\n")
        for source, expected in (
            ('import {setTraceSigInt} from "node:util"; try { setTraceSigInt(true) } catch {}', "Unsupported call 'node.util.setTraceSigInt'"),
            ('import v8 from "node:v8"; try { v8.serialize({}) } catch {}', "V8 heap and serialization functions are unsupported"),
            ('import {fork} from "node:child_process"; try { fork("true", {execArgv: ["--require"]}) } catch {}', "unsupported in BloodJS"),
        ):
            with self.subTest(source=source):
                self.script_fails(source, expected)
        # A name that Node does not export stays a link error.
        self.script_fails('import {parseArgz} from "node:util";', "parseArgz")

    def test_absent_static_members_are_undefined(self):
        # A package once probed value.constructor.isBuffer and got a callable.
        self.script("""
            console.log([[], {}, new Date(), new Map(), /x/, "", 1].map(v => typeof v.constructor.isBuffer).join());
            console.log(typeof Array.isArray, typeof Object.keys, typeof Array.call);
            console.log(Buffer.isBuffer(Buffer.alloc(1)), Buffer.isBuffer([]));
        """, "undefined,undefined,undefined,undefined,undefined,undefined,undefined\n"
             "function function function\ntrue false\n", "case.js")

    def test_legacy_buffer_calls(self):
        self.script("""
            console.log(new Buffer(3).join(), new Buffer("ff", "hex")[0], Buffer([1, 2]).length, Buffer("ab").toString());
            for (const make of [() => new Buffer(1, "utf8"), () => new Buffer(), () => new Buffer(-1)]) {
                try { make(); } catch (e) { console.log(e.name, e.code); }
            }
        """, "0,0,0 255 2 ab\nTypeError ERR_INVALID_ARG_TYPE\nTypeError ERR_INVALID_ARG_TYPE\n"
             "RangeError ERR_OUT_OF_RANGE\n", "case.js")

    def test_proxies_of_process_and_function_handlers(self):
        self.script("""
            const view = new Proxy(process, {get: (t, k) => k === "title" ? "mine" : t[k]});
            console.log(view.title, view.version === process.version, view.cwd() === process.cwd());
            function handler() {}
            handler.get = (t, k) => "got " + k;
            class Traps { static has() { return true; } }
            console.log(new Proxy({}, handler).x, "y" in new Proxy({}, Traps), new Proxy({a: 1}, () => {}).a);
        """, "mine true true\ngot x true 1\n", "case.js")

    def test_stream_state_views(self):
        self.script("""
            import {Writable, Readable, Transform} from "node:stream";
            const w = new Writable({objectMode: true, write(c, e, cb) { cb(); }});
            const state = w._writableState;
            console.log(state.objectMode, state.highWaterMark, state.ended, state.finished, w._readableState);
            w.end();
            await new Promise(resolve => w.on("close", resolve));
            console.log(state === w._writableState, state.ended, state.finished, state.destroyed);
            const t = new Transform({readableObjectMode: true});
            console.log(t._readableState.objectMode, t._writableState.objectMode, t._readableState.ended);
            const r = new Readable({read() {}});
            r.push("a"); r.push(null);
            console.log(r._readableState.length, r._readableState.ended, r._readableState.endEmitted, r._writableState);
        """, "true 16 false false undefined\ntrue true true true\ntrue false false\n1 true false undefined\n")
        self.script_fails('import {Writable} from "stream"; try { new Writable()._writableState.pendingcb } catch {}',
                          "Unsupported stream state field 'pendingcb'")

    def test_tty_prototype_probe(self):
        self.script("""
            const tty = require("tty");
            console.log(tty.WriteStream.prototype.hasColors(), tty.WriteStream.prototype.constructor === tty.WriteStream);
        """, "false true\n", "case.js")

    def test_missing_globals_throw_but_missing_calls_still_fail_the_run(self):
        self.report("""
            test("reads", () => {
                const seen = [];
                for (const code of ["zork", "new Zork", "new Zork(1)"]) {
                    try { new Function("return " + code)(); } catch (e) { seen.push(e instanceof ReferenceError); }
                }
                expect(seen).toEqual([true, true, true]);
                expect(() => zork).toThrow(ReferenceError);
            });
            test("call", () => { try { zork(); } catch {} });
        """, 1, ["Undefined name 'zork'"])

    def test_done_ends_a_test_with_an_unfinished_write(self):
        self.report("""
            const {Writable} = require("stream");
            test("done", done => { new Writable({write() { done(); }}).write("x"); });
            test("without done", () => { new Writable({write() {}}).write("x"); });
            test("later failure", done => { new Writable({write() { done(new Error("late")); }}).write("x"); });
        """, 1, ["Writable hook did not call its callback", "late"], mode=("--blood", "--framework", "jest"))

    def test_hybrid_leaves_gaps_to_the_full_engine(self):
        self.report("""
            import {test, expect} from "vitest";
            import {parseArgs} from "node:util";
            test("args", () => expect(parseArgs({args: ["-f"], options: {f: {type: "boolean", short: "f"}}}).values.f).toBe(true));
        """, 1, name="hybrid.test.mjs", mode=("--hybrid",))
        # One hybrid run must not report two different versions.
        self.report("""
            import {test, expect} from "vitest";
            test("version", () => expect(process.version).toBe("v" + process.versions.bloodtest));
        """, 1, name="hybrid.test.mjs", mode=("--hybrid",))


if __name__ == "__main__":
    unittest.main()
