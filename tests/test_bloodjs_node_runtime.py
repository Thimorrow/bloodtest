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
        self.assertEqual((data["passed"], data["failed"], len(data["errors"])), (passed, len(errors), len(errors)), proc)
        self.assertEqual(proc.returncode, int(bool(errors)), proc)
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
            ('import v8 from "node:v8"; try { v8.getHeapStatistics() } catch {}', "V8 heap functions are unsupported"),
            ('import {fork} from "node:child_process"; try { fork("true", {execArgv: ["--require"]}) } catch {}', "unsupported in BloodJS"),
        ):
            with self.subTest(source=source):
                self.script_fails(source, expected)
        # A name that Node does not export stays a link error.
        self.script_fails('import {parseArgz} from "node:util";', "parseArgz")

    def test_v8_serialization_keeps_an_error_that_causes_itself(self):
        self.script("""
            import v8 from "node:v8";
            const copy = value => v8.deserialize(v8.serialize(value));
            const own = new RangeError("x"); own.cause = own;
            const inner = new Error("a"), box = {inner}; inner.cause = box;
            const first = copy(own), second = copy(inner), none = copy(new Error("n", {cause: undefined}));
            console.log(first.cause === first, first instanceof RangeError, first.message, Object.keys(first).length);
            console.log(second.cause.inner === second, "cause" in none, none.cause, "cause" in copy(new Error("n")));
        """, "true true x 0\ntrue true undefined false\n")

    def test_v8_serialization_uses_the_format_of_node(self):
        self.script("""
            import v8 from "node:v8";
            const hex = value => v8.serialize(value).toString("hex").slice(4);
            const ring = {}; ring.self = ring; ring.list = [ring];
            const error = new RangeError("x", {cause: 1}); error.stack = "st";
            const named = [1]; named.k = 2;
            const values = ["a\u00e9", "a\u00df\u20ac", {a: 1, 5: 2, "-1": 3, u: undefined}, [1, , 3], named, ring, error, new Map([[1, {a: 2}]]), new Set([1]),
              new Date(5), /a/giu, new Uint8Array([1, 2]).buffer, new Uint8Array([1, 2]), Buffer.from("ab"), new DataView(new ArrayBuffer(2)),
              new BigInt64Array([1n]), -(2n ** 70n), 0n, -0, 1.5, 2 ** 31 - 1, 2 ** 31, -(2 ** 31), Object("q"), Object(2), Object(true), Object(3n), [null, true, false]];
            for (const value of values) {
              const text = hex(value);
              console.log(text);
              if (hex(v8.deserialize(v8.serialize(value))) !== text) console.log("changed");
            }
            for (const run of [() => v8.serialize(() => {}), () => v8.serialize(new WeakMap()), () => v8.deserialize("x"), () => v8.deserialize(Buffer.from([255, 15, 111])), () => v8.deserialize(Buffer.from([1]))])
              try { run(); } catch (error) { console.log(error.name, error.code, error.message); }
        """, """220261e9
63066100df00ac20
6f490a4904220161490222022d3149062201755f7b04
61034900490249044906400203
4101490222016b4904240101
6f220473656c665e0022046c69737441015e002400017b02
72526d22017873220273746349022e
3b49026f22016149047b013a02
2749022c01
440000000000001440
5222016113
42020102
5c01020102
5c0a026162
5c09020000
5c0b080100000000000000
5a2100000000000000004000000000000000
5a00
4e0000000000000080
4e000000000000f83f
49feffffff0f
4e000000000000e041
49ffffffff0f
73220171
6e0000000000000040
79
7a100300000000000000
4103305446240003
Error undefined () => {} could not be cloned.
Error undefined #<WeakMap> could not be cloned.
TypeError ERR_INVALID_ARG_TYPE buffer must be a TypedArray or a DataView
Error undefined Unable to deserialize cloned data.
Error undefined Unable to deserialize cloned data due to invalid or unsupported version.
""")

    def test_timerify_reports_calls_to_observers(self):
        self.script("""
            import { performance, PerformanceObserver } from "node:perf_hooks";
            const seen = [];
            const observer = new PerformanceObserver(list => { for (const e of list.getEntries()) seen.push(e); });
            observer.observe({entryTypes: ["function"]});
            const add = performance.timerify(function add(a, b) { return a + b; });
            console.log(add.name, add.length, add(1, 2));
            const fail = performance.timerify(() => { throw new Error("no"); });
            try { fail(); } catch (error) { console.log(error.message); }
            await new Promise(resolve => setTimeout(resolve, 5));
            console.log(seen.length, seen[0].name, seen[0].entryType, seen[0].duration >= 0, seen[0].constructor.name, performance.getEntries().length);
        """, "timerified add 2 3\nno\n1 add function true PerformanceNodeEntry 0\n")

    def test_loose_equality_converts_every_object(self):
        self.script("""
            const objects = [new Date(0), /a/, new Map(), new Set(), Promise.resolve(), Buffer.from("a"), new WeakMap(), new Uint8Array(1), (function* () {})(), new URL("http://a")];
            const values = [String(new Date(0)), "/a/", "[object Map]", "[object Promise]", "a", 0, 1, true, 1n, Symbol.iterator, null, "http://a/"];
            console.log(objects.map(a => values.map(b => (a == b) === (b == a) && (a != b) === !(a == b) ? Number(a == b) : "x").join("")).join());
        """, "100000000000,010000000000,001000000000,000000000000,000100000000,000010000000,000000000000,000001000000,000000000000,000000000001\n")

    def test_absent_members_of_prototypes_are_undefined(self):
        self.script("""
            const types = [Boolean, BigInt, Symbol, Date, Map, Set, WeakMap, WeakSet, WeakRef, FinalizationRegistry, DataView];
            console.log(types.map(type => typeof type.prototype.clear + typeof type.prototype.absent + typeof type.prototype.hasOwnProperty).join());
        """, ",".join(("function" if name in ("Map", "Set") else "undefined") + "undefinedfunction" for name in
             ("Boolean", "BigInt", "Symbol", "Date", "Map", "Set", "WeakMap", "WeakSet", "WeakRef", "FinalizationRegistry", "DataView")) + "\n")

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
