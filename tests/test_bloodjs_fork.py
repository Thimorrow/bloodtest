"""child_process.fork with IPC, Bun Shell and the heap numbers of bun:jsc."""

import json
import os
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

CHILD = r"""
const path = require("path");
console.log("child", process.argv.slice(2), process.execArgv, process.connected, process.env.X, process.env.HOME);
console.error("problem");
process.stdout.write("raw\n");
process.on("exit", code => console.log("exit", code));
process.on("disconnect", () => { console.log("gone", process.connected); process.exitCode = 7; });
process.on("message", message => {
  if (message.leave) { process.send({last: "x".repeat(200000)}); try { process.exit(3); } finally { console.log("never"); } }
  process.send({echo: message});
});
process.send({ready: true, main: require.main === module, file: path.basename(process.argv[1]), pid: process.pid});
"""


class Fork(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.temp = self.root / "temp"
        self.temp.mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        # No node in PATH: a fork needs nothing but BloodJS itself.
        self.environment = {"PATH": "/usr/bin:/bin", "HOME": str(self.root), "TMPDIR": str(self.temp)}
        self.write("child.js", CHILD)

    def write(self, name, source):
        (self.work / name).write_text(source, encoding="utf-8")

    def script(self, source, status=0):
        self.write("main.js", source)
        proc = subprocess.run([ROOT / "bloodjs", "main.js"], cwd=self.work, env=self.environment, text=True,
                              capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, status, proc)
        self.assertEqual(list(self.temp.iterdir()), [], "the private directory must be gone")
        return proc

    def report(self, source, passed, errors=(), name="a.test.js", options=()):
        self.write(name, source)
        proc = subprocess.run([ROOT / "bloodtest", "--blood", *options, "--json", name], cwd=self.work, env=self.environment,
                              text=True, capture_output=True, timeout=60)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], len(data["errors"])), (passed, len(errors), len(errors)), proc)
        self.assertEqual(proc.returncode, int(bool(errors)), proc)
        for expected, actual in zip(errors, data["errors"]):
            self.assertIn(expected, actual)
        self.assertEqual(list(self.temp.iterdir()), [], "the private directory must be gone")
        return data

    def bun(self, source, passed, errors=()):
        return self.report(source, passed, errors, options=("--framework", "bun"))

    def test_messages_events_and_output_match_node(self):
        proc = self.script(r"""
            const {fork} = require("child_process");
            const show = (...v) => console.log(JSON.stringify(v));
            const child = fork(__dirname + "/child", ["1", "b c"], {env: {X: "y"}, silent: true, execArgv: ["--no-warnings"]});
            const events = [];
            let out = "", err = "";
            child.stdout.on("data", d => { out += d; });
            child.stderr.on("data", d => { err += d; });
            show(child.connected, child.spawnargs.length, child.stdio.length, child.stdio[3]);
            const text = "é".repeat(100000);
            child.on("message", m => {
              if (m.ready) {
                show(m.main, m.file, m.pid === child.pid);
                child.send({n: [1, "ü", null], u: undefined, d: new Date(0)}, e => show("sent", e));
                child.send(text);
              } else if (m.echo === text) { child.disconnect(); show(child.connected); }
              else show(m);
            });
            child.on("disconnect", () => events.push("disconnect"));
            child.on("exit", (...a) => { events.push(["exit", ...a]); setTimeout(late, 50); });
            function late() {
              show(events, out, err);
              child.on("error", e => show(e.code));
              show(child.send("late"));
              child.disconnect();
              const next = fork("./child.js", {stdio: ["ignore", "ignore", "ignore", "ipc"]});
              next.on("message", m => m.ready ? next.send({leave: 1}) : show(m.last.length));
              next.on("close", (...a) => { show("close", ...a); stop(); });
            }
            function stop() {
              const last = fork("child.js", {silent: true});
              last.once("message", () => last.kill());
              last.on("exit", (...a) => show("killed", ...a));
            }
        """)
        lines = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(lines, [
            [True, 5, 4, None],
            [True, "child", True],
            ["sent", None],
            [{"echo": {"n": [1, "ü", None], "d": "1970-01-01T00:00:00.000Z"}}],
            [False],
            [["disconnect", ["exit", 7, None]],
             'child ["1", "b c"] ["--no-warnings"] true y undefined\nraw\ngone false\nexit 7\n', "problem\n"],
            [False],
            ["ERR_IPC_DISCONNECTED"],
            ["ERR_IPC_CHANNEL_CLOSED"],
            [200000],
            ["close", 3, None],
            ["killed", None, "SIGTERM"],
        ])
        self.assertEqual(proc.stderr, "")

    def test_the_channel_follows_the_listeners_of_the_child(self):
        self.write("quiet.js", "process.send('first'); process.send('second');")
        self.write("waits.js", """
            const stop = () => { process.off("message", stop); process.send("bye"); };
            process.on("message", stop);
        """)
        self.write("fails.js", "process.on('message', () => {}); throw new Error('broken child');")
        proc = self.script("""
            const {fork} = require("child_process");
            // Without a listener a child ends by itself, and early messages wait for theirs.
            const quiet = fork("quiet.js");
            setTimeout(() => quiet.on("message", m => console.log("early", m)), 0);
            quiet.on("close", code => {
              console.log(code);
              const waits = fork("waits.js");
              waits.send({});
              waits.on("message", m => console.log(m));
              waits.on("close", code => {
                console.log(code);
                const fails = fork("fails.js", {silent: true});
                let text = "";
                fails.stderr.on("data", d => { text += d; });
                fails.on("close", code => {
                  console.log(code, text.includes("broken child"));
                  const none = fork("missing.js", {silent: true});
                  none.stderr.resume();
                  none.on("close", code => console.log(code, typeof process.send, process.connected));
                });
              });
            });
        """)
        self.assertEqual(proc.stdout, "early first\nearly second\n0\nbye\n0\n1 true\n1 undefined undefined\n")

    def test_the_child_reads_its_stdin(self):
        self.write("line.mjs", """
            import {createInterface} from "node:readline";
            const input = createInterface({input: process.stdin});
            input.prompt();
            input.on("line", line => { input.close(); console.log("line", line); });
        """)
        self.write("all.js", """
            let text = "";
            process.stdin.setEncoding("utf8");
            process.stdin.on("data", part => { text += part; });
            process.stdin.on("end", () => console.log(process.stdin.fd, text.length, text.slice(-3)));
        """)
        self.write("each.mjs", "let n = 0; for await (const part of process.stdin) n += part.length; console.log(n);")
        self.write("unread.js", "console.log(typeof process.stdin.on);")
        self.write("paused.js", "process.stdin.once('data', part => { process.stdin.pause(); console.log(String(part)); });")
        proc = self.script("""
            const {fork} = require("child_process");
            const run = (file, input, end) => new Promise(done => {
              const child = fork(file, [], {stdio: ["pipe", "pipe", "inherit", "ipc"]});
              let text = "";
              child.stdout.on("data", part => { text += part; });
              child.on("close", code => done([file, code, text]));
              if (input) child.stdin.write(input);
              if (end) child.stdin.end();
            });
            (async () => {
              console.log(JSON.stringify([
                await run("line.mjs", '{"a":1}', true), await run("line.mjs", "first\\nsecond\\n", false),
                await run("all.js", "é".repeat(200000) + "end", true), await run("each.mjs", "x".repeat(100000), true),
                await run("unread.js", "", false), await run("paused.js", "one", false)]));
              const empty = fork("all.js", {stdio: ["ignore", "inherit", "inherit", "ipc"]});
              empty.on("close", code => console.log(code));
            })();
        """)
        first, *rest = proc.stdout.splitlines()
        self.assertEqual(json.loads(first), [
            ["line.mjs", 0, 'line {"a":1}\n'], ["line.mjs", 0, "line first\n"], ["all.js", 0, "0 200003 end\n"],
            ["each.mjs", 0, "100000\n"], ["unread.js", 0, "function\n"], ["paused.js", 0, "one\n"]])
        self.assertEqual(rest, ["0 0 ", "0"])

    def test_an_uncaught_error_reads_as_in_node(self):
        self.write("config.mjs", "export default () => {\n  throw new Error('bad config');\n};\n")
        self.write("late.mjs", "import load from './config.mjs';\nprocess.on('exit', code => console.log('exit', code));\n"
                               "const start = async () => { await 1; load(); };\nawait start();\n")
        self.write("fields.js", "const make = () => Object.assign(new TypeError('no'), {code: 'E_NO'});\n    throw make();\n")
        self.write("value.js", "throw {a: 1};\n")
        self.write("engine.js", "process.send({}, {});\n")
        proc = self.script("""
            const {fork} = require("child_process");
            (async () => {
              for (const file of ["late.mjs", "fields.js", "value.js", "engine.js"]) await new Promise(done => {
                const child = fork(file, {silent: true});
                let out = "", err = "";
                child.stdout.on("data", part => { out += part; });
                child.stderr.on("data", part => { err += part; });
                child.on("close", code => { console.log(JSON.stringify([code, out, err])); done(); });
              });
            })();
        """)
        late, fields, value, engine = (json.loads(line) for line in proc.stdout.splitlines())
        self.assertEqual(late[:2], [1, "exit 1\n"])
        self.assertIn("config.mjs:2\n  throw new Error('bad config');\n  ^\n\nError: bad config\n    at ", late[2])
        self.assertRegex(late[2], r"\n\nNode\.js v\d+\.\d+\.\d+\n$")
        self.assertEqual(fields[0], 1)
        self.assertIn("TypeError: no\n    at ", fields[2])
        self.assertIn("code: 'E_NO'\n}", fields[2])
        self.assertEqual(value[0], 1)
        self.assertIn("{ a: 1 }", value[2])
        self.assertEqual((engine[0], "Node.js v" in engine[2]), (1, False))

    def test_arguments_and_unsupported_parts(self):
        proc = self.script("""
            const {fork, spawn, spawnSync} = require("child_process");
            for (const run of [() => fork(), () => fork("x", 5), () => fork("x", {stdio: ["pipe", "pipe", "pipe"]}), () => fork("x", {stdio: "bad"}),
                () => spawn("ls", {stdio: ["ipc", "ipc"]}), () => spawnSync("ls", {stdio: ["pipe", "pipe", "pipe", "ipc"]})]) {
              try { run(); console.log("none"); } catch (error) { console.log(error.code); }
            }
        """)
        self.assertEqual(proc.stdout.split(), ["ERR_INVALID_ARG_TYPE", "ERR_INVALID_ARG_TYPE", "ERR_CHILD_PROCESS_IPC_REQUIRED",
                                               "ERR_INVALID_ARG_VALUE", "ERR_IPC_ONE_PIPE", "ERR_IPC_SYNC_FORK"])
        for call, message in (('fork("child.js", {execArgv: ["--require", "x"]})', "execArgv flag '--require'"),
                              ('fork("child.js", {serialization: "advanced"})', "advanced serialization"),
                              ('fork("child.js").send({}, {})', "Sending handles")):
            with self.subTest(call=call):
                proc = self.script(f'const {{fork}} = require("child_process"); try {{ {call}; }} catch {{}}', status=1)
                self.assertIn(message, proc.stderr)
        self.report('''
            import {fork} from "node:child_process"; import {test} from "vitest";
            test("x", () => { try { fork("child.js").send("x".repeat(16777216)); } catch {} });
        ''', 0, ["limited to 16 MiB"])
        proc = subprocess.run([ROOT / "bloodtest", "--fork-script", "child.js"], cwd=self.work, env=self.environment,
                              text=True, capture_output=True, timeout=30)
        self.assertEqual((proc.returncode, proc.stdout), (1, ""), proc)
        self.assertIn("reserved for child_process.fork", proc.stderr)

    def test_a_child_writes_where_its_parent_may(self):
        (self.work / "project").mkdir()
        self.write("project/writer.js", """
            const fs = require("fs"), os = require("os");
            fs.writeFileSync(os.tmpdir() + "/shared.txt", "shared");
            fs.writeFileSync("inside.txt", "inside");
            try { fs.writeFileSync("../outside.txt", "x"); } catch (error) { process.send(error.code); }
        """)
        self.write("project/main.js", """
            const {fork} = require("child_process"), fs = require("fs"), os = require("os");
            const child = fork("writer.js");
            child.on("message", m => console.log(m));
            child.on("close", code => console.log(code, fs.readFileSync(os.tmpdir() + "/shared.txt", "utf8"), fs.readFileSync("inside.txt", "utf8")));
            fork("writer.js", {cwd: "..", silent: true}).on("message", m => console.log("cwd", m));
        """)
        proc = subprocess.run([ROOT / "bloodjs", "main.js"], cwd=self.work / "project", env=self.environment, text=True,
                              capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc)
        self.assertIn("EACCES\n", proc.stdout, proc)
        self.assertIn("0 shared inside\n", proc.stdout, proc)
        self.assertFalse((self.work / "outside.txt").exists())
        self.assertFalse((self.work / "inside.txt").exists(), "a cwd above the project must not become writable")
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_tests_receive_messages_and_leave_no_child(self):
        mark = f"mark-{uuid.uuid4().hex}"
        data = self.report(f"""
            import {{test, expect}} from "vitest";
            import {{fork}} from "node:child_process";
            test("answers", async () => {{
              const child = fork("child.js", ["{mark}"]);
              expect((await new Promise(resolve => child.once("message", resolve))).ready).toBe(true);
              child.send("hello");
              expect(await new Promise(resolve => child.once("message", resolve))).toEqual({{echo: "hello"}});
            }});
            test("hangs", async () => {{
              const child = fork("child.js", ["{mark}"]);
              await new Promise(resolve => child.on("close", resolve));
            }}, 300);
        """, 1, ["timed out after 300ms"])
        self.assertIn("problem", "\n".join(data["logs"]))
        for _ in range(100):
            if mark not in subprocess.run(["ps", "-axo", "command"], text=True, capture_output=True, timeout=10).stdout:
                return
            time.sleep(0.02)
        self.fail("a forked child is still running")

    def test_shell_values_are_arguments(self):
        self.bun(r"""
            import {$} from "bun";
            import {test, expect} from "bun:test";
            test("words", async () => {
              const evil = `a  b"; touch pwned; $(touch pwned) '`;
              expect(await $`printf ${"%s|"} ${evil} ${["1 2", "3"]} ${""} x${"y z"}w "q ${1} \$HOME" '${true}'`.text())
                .toBe(evil + "|1 2|3||xy zw|q 1 $HOME|true|");
              expect(await $`echo a\\ b 'c d'"e f"g # comment`.text()).toBe("a\\ b c de fg\n");
              expect(await $`echo ${{raw: `a 'b  c'`}}`.text()).toBe("a b  c\n");
              expect(await $`echo ${'{"a":1}'}`.json()).toEqual({a: 1});
              const lines = [];
              for await (const line of $`printf ${"a\nb\n"}`.lines()) lines.push(line);
              expect(lines).toEqual(["a", "b", ""]);
              expect(() => $`echo ${{}}`).toThrow("Invalid JS object used in shell");
              expect(() => $`echo "a`).toThrow("Unclosed double quote");
              expect(() => $("echo")).toThrow("tagged template");
            });
            test("results", async () => {
              const output = await $`sh -c ${"echo $FOO; pwd; echo err >&2; exit 3"}`.cwd("/usr").env({FOO: "bar", PATH: process.env.PATH}).quiet().nothrow();
              expect([output.exitCode, String(output.stdout), String(output.stderr), output.text()]).toEqual([3, "bar\n/usr\n", "err\n", "bar\n/usr\n"]);
              const error = await $`sh -c "exit 4"`.quiet().then(() => 0, e => e);
              expect(error).toBeInstanceOf($.ShellError);
              expect([error.name, error.message, error.exitCode]).toEqual(["ShellError", "Failed with exit code 4", 4]);
              const missing = await $`no-such-program`.quiet().nothrow();
              expect([missing.exitCode, String(missing.stderr)]).toEqual([1, "bun: command not found: no-such-program\n"]);
              expect((await Bun.$`false`.quiet().nothrow()).exitCode).toBe(1);
            });
        """, 2)
        self.assertFalse((self.work / "pwned").exists())

    def test_shell_rm_keeps_the_write_rules(self):
        outside = self.root / "outside.txt"
        outside.write_text("keep")
        self.write("one", "1")
        self.write("two words", "2")
        (self.work / "deep/er").mkdir(parents=True)
        self.write("deep/er/file", "3")
        self.bun(f"""
            import {{$}} from "bun";
            import {{existsSync}} from "node:fs";
            import {{test, expect}} from "bun:test";
            const run = async promise => {{ const r = await promise.quiet().nothrow(); return [r.exitCode, String(r.stdout), String(r.stderr)]; }};
            test("rm", async () => {{
              expect(await run($`rm gone one ${{"two words"}}`)).toEqual([1, "", "rm: gone: No such file or directory\\n"]);
              expect([existsSync("one"), existsSync("two words")]).toEqual([false, false]);
              expect(await run($`rm -f gone`)).toEqual([0, "", ""]);
              expect(await run($`rm deep`)).toEqual([1, "", "rm: deep: Is a directory\\n"]);
              expect(await run($`rm -rv deep`)).toEqual([0, "deep/er/file\\ndeep/er\\ndeep\\n", ""]);
              expect(await run($`rm ${{{json.dumps(str(outside))}}}`)).toEqual([1, "", {json.dumps(f"rm: {outside}: Permission denied" + chr(10))}]);
              expect(await run($`rm -z x`)).toEqual([1, "", "rm: illegal option -- z\\n"]);
            }});
        """, 1)
        self.assertEqual(outside.read_text(), "keep")
        self.assertFalse((self.work / "deep").exists())

    def test_shell_syntax_fails_visibly(self):
        for command, message in (("echo a | cat", "Pipes"), ("echo a > f", "Pipes"), ("echo a; echo b", "command lists"), ("echo *", "Globs"),
                                 ("echo $HOME", "Variables"), ("echo $(pwd)", "Variables"), ('echo "$HOME"', "Variables"), ("FOO=1 env", "Variable assignments"),
                                 ("echo {a,b}", "Brace"), ("echo ~", "Home"), ("cd /", "The command 'cd'"), ("echo a\necho b", "Several commands")):
            with self.subTest(command=command):
                self.bun(f"""
                    import {{$}} from "bun"; import {{test}} from "bun:test";
                    test("x", async () => {{ try {{ await $`{command}`; }} catch {{}} }});
                """, 0, [message])

    def test_heap_stats_measure_the_heap(self):
        self.bun("""
            import {heapStats} from "bun:jsc";
            import {test, expect} from "bun:test";
            test("live objects", () => {
              Bun.gc(true);
              const before = heapStats();
              let kept = Array.from({length: 1000}, (_, i) => ({i}));
              for (let i = 0; i < 1000; i++) ({i});
              Bun.gc(true);
              const during = heapStats();
              expect(during.objectCount - before.objectCount).toBeGreaterThanOrEqual(1000);
              expect(during.objectCount - before.objectCount).toBeLessThan(1050);
              expect(during.heapSize - before.heapSize).toBeGreaterThan(100000);
              kept = null;
              Bun.gc(true);
              expect(heapStats().objectCount - before.objectCount).toBeLessThan(50);
              expect(heapStats().heapSize - before.heapSize).toBeLessThan(20000);
            });
        """, 1)
        self.bun("""
            import {heapStats} from "bun:jsc"; import {test} from "bun:test";
            test("x", () => { try { heapStats().heapCapacity } catch {} });
        """, 0, ["Only heapSize and objectCount"])
        self.bun('import {memoryUsage} from "bun:jsc"; import {test} from "bun:test"; test("x", () => {});', 0, ["unsupported import 'memoryUsage' from 'bun:jsc'"])


if __name__ == "__main__":
    unittest.main()
