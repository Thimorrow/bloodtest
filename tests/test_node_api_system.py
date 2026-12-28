"""node:os, node:process and node:readline against the installed Node."""

import unittest

if __package__:
    from .node_api import NodeAPI
else:
    from node_api import NodeAPI


class System(unittest.TestCase):
    maxDiff = None
    run_native, check, compare = NodeAPI.run_native, NodeAPI.check, NodeAPI.compare

    def test_os(self):
        self.compare(r"""
          import os from "node:os";
          async function probe() {
            const cpus = os.cpus(), networks = os.networkInterfaces(), user = os.userInfo();
            const close = (a, b) => typeof a === "number" && a > 0 && a <= b;
            for (const list of Object.values(networks)) for (const item of list) delete item.scopeid;
            return [
              os.hostname(), os.version(), os.release(), os.machine(), os.type(), os.totalmem(), close(os.freemem(), os.totalmem()),
              os.loadavg().length, os.loadavg().every(Number.isFinite), os.uptime() > 0,
              cpus.length, cpus.map(c => c.model), Object.keys(cpus[0]), Object.keys(cpus[0].times), cpus[0].times.idle > 0,
              networks, user.username, user.uid, user.gid, user.shell, typeof user.homedir,
              Buffer.isBuffer(os.userInfo({encoding: "buffer"}).username), os.getPriority(), os.constants,
              Object.isFrozen(os.constants.signals), attempt(() => os.getPriority("x")),
            ];
          }
        """)

    def test_process(self):
        self.compare(r"""
          import process, {hrtime, getuid} from "node:process";
          async function probe() {
            const start = hrtime(), big = hrtime.bigint();
            await new Promise(resolve => setTimeout(resolve, 12));
            const elapsed = hrtime(start), usage = process.cpuUsage(), memory = process.memoryUsage();
            const previous = process.umask(0o027), now = process.umask();
            process.umask(previous); process.exitCode = 0; const code = process.exitCode; process.exitCode = undefined;
            process.title = "renamed";
            return [
              elapsed[0] === 0 && elapsed[1] > 8e6 && elapsed[1] < 5e8, hrtime.bigint() - big > 8000000n, typeof big,
              attempt(() => hrtime(1)), attempt(() => hrtime([1])),
              Object.keys(usage), usage.user > 0, attempt(() => process.cpuUsage({user: "x"})), attempt(() => process.cpuUsage(1)),
              Object.keys(memory), memory.rss > 1e6, process.memoryUsage.rss() > 1e6, Object.keys(process.resourceUsage()),
              process.uptime() > 0, process.pid > 1, process.ppid > 0, getuid(), process.geteuid(), process.getgid(), process.getegid(),
              process.getgroups().sort(), now, code, process.exitCode, attempt(() => { process.exitCode = "a"; }).code,
              attempt(() => process.umask("9")), attempt(() => process.umask(-1)).code, process.title,
              process.release.name, Object.keys(process.features).sort(), process.execPath.startsWith("/"), typeof process.argv0,
              Object.keys(process.config).sort(), process.getBuiltinModule("fs") === process.getBuiltinModule("node:fs"),
              process.getBuiltinModule("nope"), attempt(() => process.getBuiltinModule(1)), process.kill(process.pid, 0),
              attempt(() => process.kill("x")), attempt(() => process.kill(process.pid, "SIGNOPE")),
              Array.isArray(process.getActiveResourcesInfo()), process.report.getReport().header.glibcVersionRuntime,
              process.report.getReport().header.arch, globalThis.process === process, process.sourceMapsEnabled,
            ];
          }
        """, files={".env": "FROM_FILE=1"})

    def test_a_test_cannot_end_or_change_the_run(self):
        report = self.run_native("""
          import {test, expect, vi} from "vitest";
          test("exit", () => { process.exit(3); });
          test("async exit", async () => { await null; process.exit(); });
          test("others", () => {
            process.exitCode = 9;
            for (const call of [() => process.abort(), () => process.kill(process.ppid), () => process.kill(process.pid),
                                () => process.setuid(0), () => process.dlopen({}, "x")])
              expect(call).toThrow("unsupported in Bloodtest");
            expect(() => process.chdir("/")).toThrow("not supported in workers");
            expect(() => process.reallyExit(1)).toThrow("unexpectedly called");
          });
          test("spies", () => {
            const exit = vi.spyOn(process, "exit").mockImplementation(() => {});
            process.exit(4);
            expect(exit).toHaveBeenCalledWith(4);
            exit.mockRestore();
            expect(() => process.exit(5)).toThrow('process.exit unexpectedly called with "5"');
            vi.spyOn(process, "uptime").mockReturnValue(7);
            expect(process.uptime()).toBe(7);
          });
          test("environment", async () => {
            process.loadEnvFile();
            expect(process.env.FROM_FILE).toBe("1");
            let ended = false;
            for await (const chunk of process.stdin) throw Error("unexpected input " + chunk);
            expect({...process, env: {}}.pid).toBe(process.pid);
          });
        """, files={".env": "FROM_FILE=1"})
        self.assertEqual((report["passed"], report["failed"]), (3, 2), report)
        self.assertIn('process.exit unexpectedly called with "3"', report["errors"][0])
        self.assertIn('process.exit unexpectedly called with "0"', report["errors"][1])

    def test_readline(self):
        self.compare(r"""
          import readline from "node:readline";
          import promises from "node:readline/promises";
          import {Readable, PassThrough, Writable} from "node:stream";
          import {once} from "node:events";
          async function probe() {
            const lines = async (chunks, options = {}) => {
              const result = [];
              for await (const line of readline.createInterface({input: Readable.from(chunks), ...options})) result.push(line);
              return result;
            };
            const collect = () => {
              const sink = new Writable({write(chunk, _, done) { sink.text += chunk; done(); }});
              return Object.assign(sink, {text: ""});
            };
            const input = new PassThrough(), output = collect(), events = [];
            const rl = readline.createInterface({input, output, prompt: "$ "});
            for (const name of ["line", "pause", "resume", "close"]) rl.on(name, value => events.push([name, value]));
            rl.prompt();
            const answer = new Promise(resolve => rl.question("name? ", resolve));
            input.write("Ada\nnext\n");
            const answered = await answer;
            await new Promise(resolve => setImmediate(resolve));
            rl.pause(); rl.resume(); rl.close();

            const asking = promises.createInterface({input: Readable.from(["yes\n"]), output: collect()});
            const reply = await asking.question("ok? ");
            asking.close();
            const waiting = promises.createInterface({input: new PassThrough(), output: collect()});
            const aborted = await settle(waiting.question("?", {signal: AbortSignal.abort()}));
            waiting.close();

            const keys = new PassThrough(), screen = collect(), typed = [];
            const terminal = readline.createInterface({input: keys, output: screen, terminal: true, history: ["old"],
              completer: text => [["hello", "help"].filter(word => word.startsWith(text)), text]});
            terminal.on("line", line => typed.push(line)); terminal.on("history", list => typed.push([...list]));
            keys.write("abc\x7fd\x1b[D\x1b[DX\r"); keys.write("\x1b[A\x1b[A\r"); keys.write("hel\t\r"); keys.write("one two\x17\x15end\r");
            await new Promise(resolve => setImmediate(resolve));
            const position = terminal.getCursorPos(); terminal.close();

            const pressed = [], source = new PassThrough();
            readline.emitKeypressEvents(source);
            source.on("keypress", (text, key) => pressed.push([text, key]));
            source.write("aB\x03\x1b[1;5C\x1bOP\r😀");
            const target = collect();
            readline.cursorTo(target, 3); readline.cursorTo(target, 1, 2); readline.moveCursor(target, -1, 2);
            readline.clearLine(target, 0); readline.clearLine(target, 1); readline.clearScreenDown(target);
            await new promises.Readline(target).cursorTo(4).clearLine(-1).commit();
            return [
              await lines(["a\nb", "c\r\nd\r", "\ne"]), await lines(["é".slice(0), Buffer.from([0xe2, 0x82]), Buffer.from([0xac, 10])]),
              await lines([""]), await lines(["\n\n"]), events, output.text, answered, reply, aborted,
              typed, screen.text, position, pressed, target.text, attempt(() => readline.createInterface({input, completer: 1})),
              attempt(() => readline.cursorTo(target, NaN)), attempt(() => rl.question("late", () => {})),
              rl instanceof readline.Interface, rl.closed, promises === readline.promises,
              Object.keys(readline).sort(), attempt(() => readline.createInterface({input, historySize: -1})),
            ];
          }
        """)

    def test_readline_over_a_file(self):
        self.compare("""
          import fs from "node:fs";
          import readline from "node:readline";
          import events from "node:events";
          async function probe() {
            const rl = readline.createInterface({input: fs.createReadStream("data.txt"), crlfDelay: Infinity});
            const seen = [];
            rl.on("line", line => seen.push(line));
            await events.once(rl, "close");
            return seen;
          }
        """, files={"data.txt": "one\r\ntwo\n\nlast"})


if __name__ == "__main__":
    unittest.main()
