"""Real child processes in BloodJS: node:child_process, Bun.spawn and their cleanup."""

import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "bloodjs"
RUNNER = ROOT / "bloodtest"


class ChildProcess(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.temp = self.root / "temp"
        self.temp.mkdir()
        # A shell script stands in for Node, so no JavaScript runtime is needed.
        node = self.root / "bin" / "node"
        node.parent.mkdir()
        node.write_text('#!/bin/sh\necho "node $*"\n')
        node.chmod(0o755)
        self.environment = {"PATH": f"{node.parent}:/usr/bin:/bin", "HOME": str(self.root), "TMPDIR": str(self.temp)}
        self.work = self.root / "work"
        self.work.mkdir()

    def script(self, source, expected, name="case.mjs", **environment):
        (self.work / name).write_text(source, encoding="utf-8")
        proc = subprocess.run([JS, name], cwd=self.work, env=self.environment | environment, text=True,
                              capture_output=True, timeout=60)
        self.assertEqual((proc.returncode, proc.stdout), (0, expected), proc)
        self.assertEqual(list(self.temp.iterdir()), [], "the private directory must be gone")

    def report(self, sources, passed, errors=(), options=()):
        """Run test files and compare the counts and the start of each error."""
        for name, source in sources.items():
            (self.work / name).write_text(source, encoding="utf-8")
        proc = subprocess.run([RUNNER, "--blood", *options, "--json", *sources], cwd=self.work, env=self.environment,
                              text=True, capture_output=True, timeout=60)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], len(data["errors"])), (passed, len(errors), len(errors)), proc)
        self.assertEqual(proc.returncode, int(bool(errors)), proc)
        for expected, actual in zip(errors, data["errors"]):
            self.assertIn(expected, actual)
        self.assertEqual(list(self.temp.iterdir()), [], "the private directory must be gone")
        return data

    def running(self, mark):
        listing = subprocess.run(["ps", "-axo", "command"], text=True, capture_output=True, timeout=10).stdout
        return [line for line in listing.splitlines() if mark in line]

    def assertStopped(self, mark):
        for _ in range(100):
            if not self.running(mark):
                return
            time.sleep(0.02)
        self.fail(f"still running: {self.running(mark)}")

    def test_serial_files_recheck_executables_on_path(self):
        first = self.work / "first choice"
        first.mkdir()
        node = first / "node"
        node.write_text("#!/bin/sh\nexit 0\n")
        node.chmod(0o644)
        self.environment["PATH"] = f'{first}:{self.environment["PATH"]}'
        self.report({
            "a.test.js": f"""
                import fs from "node:fs";
                test("skip a non-executable", () => {{
                    expect(process.execPath).toBe({json.dumps(str(self.root / "bin/node"))});
                    fs.chmodSync("first choice/node", 0o755);
                }});
            """,
            "b.test.js": f"""
                test("see the new executable", () => {{
                    expect(process.execPath).toBe({json.dumps(str(node))});
                }});
            """,
        }, 2, options=("--serial",))

    def test_synchronous_calls_have_the_result_and_error_shapes_of_node(self):
        self.script(r"""
            import {spawnSync, execSync, execFileSync} from "node:child_process";
            const show = (...v) => console.log(JSON.stringify(v));
            const caught = f => { try { f(); } catch (error) { return error; } };
            const all = spawnSync("sh", ["-c", "printf '%s|' \"$@\"; echo bad >&2; exit 3", "x", "a b", "$(touch pwned)", "*"], {encoding: "utf8"});
            show(all.status, all.signal, all.stdout, all.stderr, all.output, all.pid > 1, "error" in all);
            const raw = spawnSync("cat", {input: Buffer.from([0, 255, 10])});
            show(Buffer.isBuffer(raw.stdout), [...raw.stdout], raw.output[0]);
            show(spawnSync("cat", {input: "x".repeat(400000), encoding: "utf8"}).stdout.length);
            const missing = spawnSync("no-such-program", ["a"]);
            show(missing.error.message, missing.error.code, missing.error.errno, missing.error.syscall, missing.error.path,
                 missing.error.spawnargs, missing.status, missing.stdout, missing.pid);
            show(spawnSync("ls", {cwd: "/no/such/directory"}).error.code);
            const slow = spawnSync("sleep", ["30"], {timeout: 50});
            show(slow.error.code, slow.error.syscall, slow.signal, slow.status);
            show(spawnSync("sleep", ["30"], {timeout: 50, killSignal: "SIGKILL"}).signal);
            const much = spawnSync("sh", ["-c", "while :; do echo yes; done"], {maxBuffer: 10, encoding: "utf8"});
            show(much.error.code, much.stdout);
            show(execSync("echo $GREETING | tr a-z A-Z", {env: {...process.env, GREETING: "hi"}, encoding: "utf8"}));
            const failed = caught(() => execSync("echo out; echo why >&2; exit 2", {stdio: "pipe"}));
            show(failed.message, failed.status, failed.signal, String(failed.stdout), String(failed.stderr));
            show(caught(() => execFileSync("sh", ["-c", "exit 4"])).message);
            show(caught(() => execFileSync("no-such-program")).code);
            show(caught(() => spawnSync("")).code, caught(() => spawnSync("a\0b")).code, caught(() => spawnSync(5)).code,
                 caught(() => spawnSync("ls", {killSignal: "SIGNOPE"})).code);
        """, '\n'.join([
            r'[3,null,"a b|$(touch pwned)|*|","bad\n",[null,"a b|$(touch pwned)|*|","bad\n"],true,false]',
            '[true,[0,255,10],null]',
            '[400000]',
            '["spawnSync no-such-program ENOENT","ENOENT",-2,"spawnSync no-such-program","no-such-program",["a"],null,null,0]',
            '["ENOENT"]',
            '["ETIMEDOUT","spawnSync sleep","SIGTERM",null]',
            '["SIGKILL"]',
            r'["ENOBUFS","yes\nyes\nye"]',
            r'["HI\n"]',
            r'["Command failed: echo out; echo why >&2; exit 2\nwhy\n",2,null,"out\n","why\n"]',
            '["Command failed: sh -c exit 4"]',
            '["ENOENT"]',
            '["ERR_INVALID_ARG_VALUE","ERR_INVALID_ARG_VALUE","ERR_INVALID_ARG_TYPE","ERR_UNKNOWN_SIGNAL"]',
        ]) + '\n')
        self.assertFalse((self.work / "pwned").exists())

    def test_spawn_streams_events_and_signals(self):
        self.script(r"""
            import {spawn, ChildProcess} from "node:child_process";
            import {EventEmitter} from "node:events";
            const once = (emitter, name) => new Promise(resolve => emitter.once(name, (...a) => resolve(a)));
            const show = (...v) => console.log(JSON.stringify(v));
            (async () => {
            const events = [];
            const child = spawn("sh", ["-c", "cat; echo err >&2; exit 5"]);
            show(child instanceof ChildProcess, child instanceof EventEmitter, child.pid > 1, child.spawnfile, child.spawnargs.length, child.exitCode);
            for (const name of ["spawn", "exit", "close"]) child.on(name, (...a) => events.push([name, ...a]));
            let out = "", err = "";
            child.stdout.setEncoding("utf8").on("data", text => { out += text; });
            child.stderr.on("data", chunk => { err += chunk; });
            child.stdin.write("start ");
            child.stdin.end("é".repeat(100000));
            await once(child, "close");
            show(out.length, out.slice(0, 7), err, events, child.exitCode, child.signalCode);
            const stopped = spawn("sleep", ["30"]);
            show(stopped.kill(0), stopped.killed, stopped.kill(), stopped.killed);
            show(await once(stopped, "exit"), stopped.exitCode, stopped.signalCode, stopped.kill());
            const missing = spawn("no-such-program", ["x"]);
            const [error] = await once(missing, "error");
            show(error.message, error.code, error.syscall, error.path, error.spawnargs, missing.pid);
            const chunks = [];
            for await (const chunk of spawn("sh", ["-c", "echo a; sleep 0.05; echo b"]).stdout) chunks.push(String(chunk));
            show(chunks.join(""));
            const control = new AbortController();
            const aborted = spawn("sleep", ["30"], {signal: control.signal});
            setTimeout(() => control.abort(), 20);
            const [reason] = await once(aborted, "error");
            show(reason.name, reason.code, reason.message);
            const timed = spawn("sleep", ["30"], {timeout: 30});
            show(await once(timed, "exit"));
            })();
        """, '\n'.join([
            '[true,true,true,"sh",3,null]',
            r'[100006,"start é","err\n",[["spawn"],["exit",5,null],["close",5,null]],5,null]',
            '[true,false,true,true]',
            '[[null,"SIGTERM"],null,"SIGTERM",false]',
            '["spawn no-such-program ENOENT","ENOENT","spawn no-such-program","no-such-program",["x"],null]',
            r'["a\nb\n"]',
            '["AbortError","ABORT_ERR","The operation was aborted"]',
            '[[null,"SIGTERM"]]',
        ]) + '\n')

    def test_exec_callbacks_and_promises(self):
        self.script(r"""
            import {exec, execFile} from "node:child_process";
            import {promisify} from "node:util";
            const show = (...v) => console.log(JSON.stringify(v));
            const run = promisify(exec), file = promisify(execFile);
            show(await run("echo a; echo b >&2"));
            show(await file("printf", ["%s", "$HOME"]));
            const pending = run("exit 0");
            show(pending.child.pid > 1); await pending;
            const failed = await file("sh", ["-c", "echo q; exit 6"]).catch(error => error);
            show(failed.message, failed.code, failed.killed, failed.signal, failed.cmd, failed.stdout, failed.stderr);
            const call = (...args) => new Promise(resolve => exec(...args, (error, out) => resolve([error, out])));
            const [much, part] = await call("while :; do echo yes; done", {maxBuffer: 9});
            show(much.name, much.code, much.message, part);
            const [slow] = await call("sleep 30", {timeout: 40});
            show(slow.killed, slow.signal, slow.code);
            const [missing] = await new Promise(resolve => execFile("no-such-program", (...a) => resolve(a)));
            show(missing.code, missing.cmd);
            show((await call("printf abc", {encoding: "buffer"}))[1].length);
        """, '\n'.join([
            r'[{"stdout":"a\n","stderr":"b\n"}]',
            '[{"stdout":"$HOME","stderr":""}]',
            '[true]',
            r'["Command failed: sh -c echo q; exit 6\n",6,false,null,"sh -c echo q; exit 6","q\n",""]',
            r'["RangeError","ERR_CHILD_PROCESS_STDIO_MAXBUFFER","stdout maxBuffer length exceeded","yes\nyes\ny"]',
            '[true,"SIGTERM",null]',
            '["ENOENT","no-such-program"]',
            '[3]',
        ]) + '\n')

    def test_children_share_the_files_and_the_environment_of_the_test(self):
        self.script(r"""
            import {execSync, execFileSync, spawnSync} from "node:child_process";
            import fs from "node:fs"; import os from "node:os"; import path from "node:path";
            const show = (...v) => console.log(JSON.stringify(v));
            const dir = fs.mkdtempSync(path.join(os.tmpdir(), "x-"));
            fs.writeFileSync(path.join(dir, "in"), "from the test");
            show(execFileSync("cat", ["in"], {cwd: dir, encoding: "utf8"}));
            execSync("echo from the child > out", {cwd: dir});
            show(fs.readFileSync(path.join(dir, "out"), "utf8"));
            process.env.MARK = "set";
            show(execSync('echo "$MARK,$HOME,$TMPDIR,$SECRET"', {encoding: "utf8"}) === `set,${os.homedir()},${os.tmpdir()},\n`);
            show(execSync("pwd", {encoding: "utf8"}).trim() === process.cwd());
            const log = path.join(dir, "log"), fd = fs.openSync(log, "w");
            spawnSync("sh", ["-c", "echo one; echo two >&2"], {stdio: ["ignore", fd, fd]});
            fs.closeSync(fd);
            show(fs.readFileSync(log, "utf8"));
            show(execFileSync(process.execPath, ["file.js", "a b"], {encoding: "utf8"}), process.argv[0] === process.execPath);
        """, r'''["from the test"]
["from the child\n"]
[true]
[true]
["one\ntwo\n"]
["node file.js a b\n",true]
''', SECRET="not for the VM")
        # Without Node the failure names the missing program.
        self.script("""
            import {spawnSync} from "node:child_process";
            console.log(spawnSync(process.execPath, []).error.message);
        """, "spawnSync node ENOENT\n", PATH="/nowhere")

    def test_inherited_output_joins_the_report(self):
        data = self.report({"a.test.js": """
            import {test} from "vitest"; import {execSync} from "node:child_process";
            test("x", () => { execSync("echo shown; printf part >&2", {stdio: "inherit"}); });
        """}, 1)
        self.assertEqual([line.split(" > ")[-1] for line in data["logs"]], ["shown", "part"])

    def test_event_loop_and_parallel_files(self):
        source = """
            import {test, expect, vi} from "vitest";
            import {spawn, exec, execSync} from "node:child_process";
            import fs from "node:fs"; import os from "node:os";
            const done = child => new Promise(resolve => child.on("close", resolve));
            test("timers and other processes run meanwhile", async () => {
                let ticks = 0;
                const timer = setInterval(() => ticks++, 5), start = Date.now();
                await Promise.all(Array.from({length: 8}, () => done(exec("sleep 0.3"))));
                clearInterval(timer);
                expect(ticks).toBeGreaterThan(10);
                expect(Date.now() - start).toBeLessThan(2000);
            });
            test("each file has its own directory", () => {
                const file = os.tmpdir() + "/same-name";
                expect(fs.existsSync(file)).toBe(false);
                fs.writeFileSync(file, "NAME");
                execSync("sleep 0.1");
                expect(execSync(`cat ${file}`, {encoding: "utf8"})).toBe("NAME");
            });
            test("full pipes in both directions", async () => {
                const child = spawn("cat");
                let size = 0;
                child.stdout.on("data", chunk => { size += chunk.length; });
                child.stdin.end(Buffer.alloc(3000000));
                expect(await done(child)).toBe(0);
                expect(size).toBe(3000000);
            });
            test("fake timers leave processes alone", async () => {
                vi.useFakeTimers();
                try { expect(await done(spawn("true"))).toBe(0); } finally { vi.useRealTimers(); }
            });
            test("process.kill reaches only own processes", async () => {
                const child = spawn("sleep", ["30"]);
                expect(process.kill(child.pid, 0)).toBe(true);
                process.kill(child.pid, "SIGINT");
                await done(child);
                expect(child.signalCode).toBe("SIGINT");
                for (const pid of [child.pid, OUTER, 0, -1]) {
                    let error;
                    try { process.kill(pid, 0); } catch (e) { error = e; }
                    expect(error).toMatchObject({code: "ESRCH", syscall: "kill"});
                }
            });
        """.replace("OUTER", str(os.getpid()))
        self.report({f"p{i}.test.js": source.replace("NAME", f"n{i}") for i in range(4)}, 20)

    def test_nothing_outlives_a_timeout_or_the_file(self):
        mark = str(900000 + uuid.uuid4().int % 90000)
        # The background process belongs to the group of the command.
        command = f"sleep {mark} & sleep {mark}"
        start = time.monotonic()
        self.report({"a.test.js": f"""
            import {{test, expect}} from "vitest";
            import {{spawn, spawnSync, execSync}} from "node:child_process";
            test("sync", () => {{ spawnSync("sh", ["-c", "{command}"]); }}, 300);
            test("async", async () => {{ await new Promise(r => spawn("sh", ["-c", "{command}"]).on("close", r)); }}, 300);
            test("both are gone", () => {{ expect(execSync("ps -axo command").toString()).not.toMatch(/^sleep {mark}/m); }});
            test("still running at the end", () => {{ spawn("sh", ["-c", "{command}"]); }});
        """}, 2, ["sync: line 4: Vitest callback timed out after 300ms", "async: line 5: Vitest callback timed out after 300ms"])
        self.assertLess(time.monotonic() - start, 5)
        self.assertStopped(f"sleep {mark}")
        self.report({"b.test.js": f"""
            import {{test}} from "vitest"; import {{spawn}} from "node:child_process";
            spawn("sleep", ["{mark}"]);
            test("x", () => {{}});
            throw new Error("the file fails");
        """}, 0, ["the file fails"])
        self.assertStopped(f"sleep {mark}")

    def test_an_endless_child_meets_the_default_timeout(self):
        self.report({"a.test.js": """
            import {test} from "vitest"; import {spawn} from "node:child_process";
            test("x", async () => { await new Promise(r => spawn("sleep", ["30"]).on("close", r)); });
        """}, 0, ["Vitest callback timed out after 5000ms"])

    def test_nothing_outlives_an_interrupted_run(self):
        (self.work / "a.test.js").write_text("""
            import {test} from "vitest"; import {spawn} from "node:child_process";
            test("x", async () => { await new Promise(r => spawn("sh", ["-c", process.env.VITE_RUN]).on("close", r)); }, 30000);
        """)
        for number in (signal.SIGINT, signal.SIGKILL):
            mark = str(900000 + uuid.uuid4().int % 90000)
            source = (self.work / "a.test.js").read_text().replace("process.env.VITE_RUN", f'"sleep {mark} & sleep {mark}"')
            (self.work / f"{mark}.test.js").write_text(source)
            proc = subprocess.Popen([RUNNER, "--blood", f"{mark}.test.js"], cwd=self.work, env=self.environment,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    # A shell starts background jobs with SIGINT ignored.
                                    preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
            for _ in range(500):
                if len(self.running(f"sleep {mark}")) >= 2:
                    break
                time.sleep(0.02)
            else:
                self.fail("the child did not start")
            proc.send_signal(number)
            proc.wait(10)
            self.assertStopped(f"sleep {mark}")

    def test_unsupported_options_fail_visibly(self):
        for call, text in (('fork("x.js", {execArgv: ["--require"]})', "The execArgv flag '--require'"),
                           ('spawn("true", {stdio: ["ipc", "pipe", "pipe"]})', "An IPC channel in place of stdin, stdout or stderr is unsupported"),
                           ('spawn("true", {uid: 1})', "The uid option of child processes is unsupported")):
            with self.subTest(call=call):
                self.report({"a.test.js": f"""
                    import {{test}} from "vitest"; import {{fork, spawn}} from "node:child_process";
                    test("x", () => {{ try {{ {call} }} catch {{}} }});
                """}, 0, [text])

    def test_every_way_to_load_the_module(self):
        self.script("""
            const cp = require("child_process");
            console.log(cp === require("node:child_process"), typeof cp.spawn, cp.execSync("echo a").toString().trim());
            const {createRequire} = require("node:module");
            console.log(createRequire(__filename)("node:child_process").execSync("echo b").toString().trim());
        """, "true function a\nb\n", "case.cjs")
        self.script("""
            const ns = await import("node:child_process");
            console.log(ns.default.execSync("echo c").toString().trim(), new ns.ChildProcess().exitCode);
        """, "c null\n")

    def test_streams_of_live_input(self):
        self.script(r"""
            import {Readable} from "node:stream"; import {createInterface} from "node:readline"; import {spawn} from "node:child_process";
            const show = (...v) => console.log(JSON.stringify(v));
            const split = new Readable({read() {}}).setEncoding("utf8");
            const parts = [];
            split.on("data", part => parts.push(part));
            split.push(Buffer.from([0xc3])); split.push(Buffer.from([0xa4])); split.push(null);
            await new Promise(resolve => split.on("end", resolve));
            show(parts);
            show("" + Buffer.from("text"), `${new Uint8Array([1, 2])}`);
            const lines = [];
            for await (const line of createInterface({input: spawn("printf", ["a\\nb\\r\\nc"]).stdout, crlfDelay: Infinity})) lines.push(line);
            show(lines);
            const broken = new Readable({read() {}});
            setTimeout(() => broken.destroy(new Error("cut")), 5);
            try { for await (const chunk of broken) show(chunk); } catch (error) { show(error.message); }
            const early = new Readable({read() { this.push("x"); }});
            for await (const chunk of early) break;
            show(early.destroyed);
        """, '[["ä"]]\n["text","1,2"]\n[["a","b","c"]]\n["cut"]\n[true]\n')

    def test_pipelines_of_live_streams(self):
        self.script(r"""
            import {spawn} from "node:child_process"; import {PassThrough, Transform, Writable, pipeline as callback} from "node:stream";
            import {pipeline} from "node:stream/promises"; import {createInterface} from "node:readline"; import fs from "node:fs";
            const show = (...v) => console.log(JSON.stringify(v));
            const both = new PassThrough(), child = spawn("sh", ["-c", "echo a; echo b >&2"]);
            let open = 2;
            for (const stream of [child.stdout, child.stderr]) pipeline(stream, both, {end: false}).then(() => { if (!--open) both.end(); });
            const lines = [];
            for await (const line of createInterface({input: both})) lines.push(line);
            show(lines.sort());
            const upper = new Transform({transform(chunk, encoding, done) { done(null, String(chunk).toUpperCase()); }});
            await pipeline(spawn("echo", ["up"]).stdout, upper, fs.createWriteStream("piped"));
            show(fs.readFileSync("piped", "utf8"));
            const sink = new Writable({write(chunk, encoding, done) { done(new Error("sink")); }});
            const source = spawn("sh", ["-c", "echo x; sleep 0.1; echo y"]).stdout;
            await pipeline(source, sink).catch(error => show(error.message, source.destroyed, sink.destroyed));
            show(await new Promise(resolve => callback(spawn("echo", ["x"]).stdout, new PassThrough().resume(), error => resolve(error ?? null))));
            const abort = new AbortController();
            setTimeout(() => abort.abort(), 20);
            await pipeline(new PassThrough(), new PassThrough(), {signal: abort.signal}).catch(error => show(error.name, error.code));
            const early = new PassThrough();
            setTimeout(() => early.destroy(), 5);
            await pipeline(early, new PassThrough()).catch(error => show(error.code));
            spawn("echo", ["y"]).stdout.pipe(process.stdout);
        """, '[["a","b"]]\n["UP\\n"]\n["sink",true,true]\n[null]\n["AbortError","ABORT_ERR"]\n["ERR_STREAM_PREMATURE_CLOSE"]\ny\n')

    def test_errors_name_the_line_of_the_call(self):
        self.report({"a.test.js": r"""import {test} from "vitest"; import {execSync, spawnSync} from "node:child_process";
            test("status", () => {
                execSync("exit 4");
            });
            test("argument", () => { spawnSync("x", 5); });
        """}, 0, ["status: line 3: Error: Command failed: exit 4", "argument: line 5: TypeError"])

    def test_bun_spawn(self):
        self.report({"a.test.js": r"""
            import {test, expect} from "bun:test";
            test("output, status and environment", async () => {
                const child = Bun.spawn(["sh", "-c", "echo $MARK; echo err >&2; exit 3"], {env: {...process.env, MARK: "m"}, stderr: "pipe"});
                const [out, err, code] = await Promise.all([new Response(child.stdout).text(), child.stderr.text(), child.exited]);
                expect([out, err, code, child.exitCode, child.signalCode, child.pid > 1]).toEqual(["m\n", "err\n", 3, 3, null, true]);
            });
            test("input", async () => {
                const child = Bun.spawn({cmd: ["cat"], stdin: "pipe", stdout: "pipe"});
                child.stdin.write("a"); child.stdin.end("b");
                expect(new Uint8Array(await child.stdout.arrayBuffer())).toEqual(new Uint8Array([97, 98]));
                expect(await Bun.spawn(["cat"], {stdin: Buffer.from("bytes")}).stdout.text()).toBe("bytes");
            });
            test("reader and onExit", async () => {
                let seen;
                const child = Bun.spawn(["printf", "xyz"], {onExit(child, code, signal) { seen = [code, signal]; }});
                const {value, done} = await child.stdout.getReader().read();
                await child.exited;
                expect([new TextDecoder().decode(value), done, seen]).toEqual(["xyz", false, [0, null]]);
            });
            test("kill", async () => {
                const child = Bun.spawn(["sleep", "30"]);
                child.kill();
                expect([await child.exited, child.signalCode, child.killed]).toEqual([143, "SIGTERM", true]);
            });
            test("missing program", () => {
                expect(() => Bun.spawn(["no-such-program"])).toThrow('Executable not found in $PATH: "no-such-program"');
            });
            test("sync", () => {
                const result = Bun.spawnSync(["sh", "-c", "cat; exit 2"], {stdin: Buffer.from("in")});
                expect([result.stdout.toString(), result.exitCode, result.success]).toEqual(["in", 2, false]);
            });
        """}, 6, options=("--framework", "bun"))


if __name__ == "__main__":
    unittest.main()
