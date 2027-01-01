"""Packages that call asynchronous code synchronously block in Atomics.wait while a worker thread answers."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))

# A small package of that kind. One file is both sides.
SYNC = """
import { MessageChannel, Worker, isMainThread, parentPort, receiveMessageOnPort, workerData } from "node:worker_threads";
export class Remote {
  constructor(module) {
    this.worker = new Worker(new URL(import.meta.url), { workerData: { server: module }, stdout: true, stderr: true, trackUnmanagedFds: false });
    this.worker.unref();
    this.seen = 0;
  }
  open() {
    const { port1, port2 } = new MessageChannel();
    port1.unref(); port2.unref();
    this.port = port1;
    this.flag = new Int32Array(new SharedArrayBuffer(4));
    return [{ port: port2, flag: this.flag }, [port2]];
  }
  call(name, args = [], timeout) {
    const [channel, list] = this.port ? [] : this.open();
    this.worker.postMessage([name, args, channel], list);
    while (true) {
      const previous = this.seen;
      this.seen = Atomics.load(this.flag, 0);
      if (this.seen > previous) break;
      if (Atomics.wait(this.flag, 0, previous, timeout) === "timed-out") throw new Error("Timed out");
    }
    let last, entry;
    while ((entry = receiveMessageOnPort(this.port))) last = entry.message;
    if (last.output) console.log("output", JSON.stringify(last.output));
    if (last.error) throw last.error;
    return last.result;
  }
}
if (!isMainThread && workerData?.server) {
  const loading = import(workerData.server);
  let port, flag, output = "";
  for (const name of ["stdout", "stderr"]) process[name]._writev = (chunks, done) => { for (const { chunk } of chunks) output += chunk; done(); };
  parentPort.on("message", async ([name, args, channel]) => {
    if (channel) ({ port, flag } = channel);
    let answer;
    try { answer = { result: await (await loading)[name](...args) }; } catch (error) { answer = { error }; }
    if (output) answer.output = output;
    output = "";
    port.postMessage(answer);
    Atomics.add(flag, 0, 1);
    Atomics.notify(flag, 0, 1);
  });
}
"""
SERVICE = """
export const add = async (a, b) => { await new Promise(done => setTimeout(done, 1)); return a + b; };
export const fail = async text => { throw new RangeError(text); };
export const talk = async () => { console.log("a %d", 1); process.stderr.write("b"); return "said"; };
export const never = () => new Promise(() => {});
export const big = async text => text + text.length;
export const bytes = async view => { view[0] = 9; return view; };
let count = 0;
export const next = () => ++count;
"""


class SyncWorkers(unittest.TestCase):
    def run_script(self, tool, source, files):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name, text in {"sync.mjs": SYNC, "service.mjs": SERVICE, "main.mjs": source, **files}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            env = {"HOME": tmp, "PATH": "", "TMPDIR": tmp}
            result = subprocess.run([tool, "main.mjs"], cwd=root, env=env, capture_output=True, text=True, timeout=60)
            left = [item.name for item in root.iterdir() if item.name.startswith("bloodjs-")]
            self.assertEqual(left, [])
            return result

    def same(self, source, expected, files={}):
        """Node is the reference where it is installed."""
        for tool in (shutil.which("node"), BLOODJS):
            if tool:
                result = self.run_script(tool, source, files)
                self.assertEqual((result.stdout, result.returncode), (expected, 0), (tool, result.stderr))

    def test_package_pattern(self):
        self.same("""
            import { Remote } from "./sync.mjs";
            const remote = new Remote(new URL("service.mjs", import.meta.url).href);
            console.log(remote.call("add", [1, 2]), remote.call("add", ["x", "y"]));
            try { remote.call("fail", ["bad"]); } catch (error) { console.log(error.name, error.message, error instanceof RangeError); }
            console.log(remote.call("talk"), remote.call("big", ["é".repeat(300000)]).length);
            const view = new Uint8Array([1, 2]);
            console.log(String(remote.call("bytes", [view])), String(view));
        """, "3 xy\nRangeError bad true\noutput \"a 1\\nb\"\nsaid 300006\n9,2 1,2\n")

    def test_scripts_load_modules_of_packages(self):
        """The packages are required from CommonJS and imported by name in the worker."""
        package = "node_modules/sync-kit/"
        self.same("""
            import wrapped from "wrapped-service";
            import module from "node:module";
            console.log(wrapped.call("add", [1, 2]));
            const late = await import("sync-kit"), name = "wrapped-" + "service";
            console.log(typeof late.Remote, (await import(name)).default === wrapped);
            try { await import("sync-" + "none"); } catch (error) { console.log(error.code, error.message.split(" imported")[0]); }
            process.env.NODE_DISABLE_COMPILE_CACHE = "1";
            console.log(module.enableCompileCache().status, module.getCompileCacheDir(), module.flushCompileCache());
        """, "3\nfunction true\nERR_MODULE_NOT_FOUND Cannot find package 'sync-none'\n3 undefined undefined\n", {
            package + "package.json": '{"type": "module", "exports": {"module-sync": "./index.mjs", "require": "./index.cjs"}}',
            package + "index.mjs": SYNC,
            package + "index.cjs": "exports.Remote = null;",
            "node_modules/service/package.json": '{"type": "module", "exports": "./index.js"}',
            "node_modules/service/index.js": SERVICE,
            "node_modules/wrapped-service/package.json": '{"main": "index.cjs"}',
            "node_modules/wrapped-service/index.cjs": 'const { Remote } = require("sync-kit");\nmodule.exports = new Remote("service");\n',
        })

    def test_many_requests_and_two_workers(self):
        self.same("""
            import { Remote } from "./sync.mjs";
            const service = new URL("service.mjs", import.meta.url).href;
            const a = new Remote(service), b = new Remote(service);
            let good = 0;
            for (let i = 1; i <= 500; i++) if (a.call("next") === i) good++;
            for (let i = 1; i <= 20; i++) if (b.call("next") === i && a.call("add", [i, 1]) === i + 1) good++;
            console.log(good);
        """, "520\n")

    def test_a_busy_worker_has_a_budget_for_each_message(self):
        self.same("""
            import { Remote } from "./sync.mjs";
            const remote = new Remote(new URL("busy.mjs", import.meta.url).href);
            let sum = 0;
            for (let i = 0; i < 60; i++) sum += remote.call("work", [i]);
            console.log(sum);
        """, "601770\n", {"busy.mjs": """
            export const work = n => { const list = []; for (let i = 0; i < 10000; i++) list.push({ i: [i + n] }); return list.length + n; };
        """})

    def test_timeout(self):
        self.same("""
            import { Remote } from "./sync.mjs";
            const remote = new Remote(new URL("service.mjs", import.meta.url).href);
            console.log(remote.call("next"));
            const start = performance.now();
            try { remote.call("never", [], 80); } catch (error) { console.log(error.message, performance.now() - start >= 79); }
            console.log(await remote.worker.terminate());
        """, "1\nTimed out true\n1\n")

    def test_shared_memory(self):
        self.same("""
            import { Worker } from "node:worker_threads";
            const memory = new SharedArrayBuffer(64), cells = new Int32Array(memory), wide = new BigInt64Array(memory, 32);
            cells[1] = 5;
            const source = `
              const { workerData: { memory, cells, again }, parentPort } = require("node:worker_threads");
              const own = new Int32Array(memory), wide = new BigInt64Array(memory, 32);
              parentPort.postMessage([cells.buffer === memory, again === memory, own[1], cells instanceof Int32Array]);
              for (let i = 0; i < 300; i++) Atomics.add(own, 2, 1);
              Atomics.sub(wide, 1, 3n);
              own[3] = 7;
              Atomics.store(own, 0, 1);
              Atomics.add(own, 7, 1);
              Atomics.wait(own, 0, 1);
              parentPort.postMessage([own[4], Atomics.compareExchange(own, 5, 0, 8)]);
            `;
            const workers = [1, 2].map(() => new Worker(source, { eval: true, workerData: { memory, cells, again: memory } }));
            const messages = [];
            const ended = workers.map(worker => new Promise(done => { worker.on("message", value => messages.push(JSON.stringify(value))); worker.on("exit", done); }));
            for (let i = 0; i < 300; i++) Atomics.add(cells, 2, 1);
            while (Atomics.load(cells, 2) < 900 || Atomics.load(wide, 1) > -6n) Atomics.wait(cells, 6, 0, 1);
            while (Atomics.load(cells, 7) < 2) Atomics.wait(cells, 6, 0, 1);
            console.log([Atomics.load(cells, 0), cells[2], cells[3], wide[1]].join());
            cells[4] = 11;
            Atomics.store(cells, 0, 2);
            // A worker that waits only now does not sleep at all, so the number woken says nothing.
            let running = 2;
            for (const end of ended) end.then(() => running--);
            for (const start = performance.now(); running; await new Promise(done => setTimeout(done, 5))) {
              if (performance.now() - start > 20000) throw new Error("the workers did not wake up");
              Atomics.notify(cells, 0);
            }
            console.log(String(await Promise.all(ended)), cells[5]);
            console.log(messages.sort().join(" "));
        """, "1,900,7,-6\n0,0 8\n[11,0] [11,8] [true,true,5,true] [true,true,5,true]\n")

    def test_plain_writes_arrive(self):
        self.same("""
            import { Worker } from "node:worker_threads";
            const cells = new Int32Array(new SharedArrayBuffer(8));
            const ready = new Int32Array(new SharedArrayBuffer(4));
            new Worker("const { cells, ready } = require('worker_threads').workerData; Atomics.store(ready, 0, 1); Atomics.notify(ready, 0); setTimeout(() => { cells[0] = 4; setInterval(() => {}, 1000); }, 20)", { eval: true, workerData: { cells, ready } }).unref();
            // The limit for endless loops should not count the start of the worker.
            Atomics.wait(ready, 0, 0);
            while (cells[0] === 0) { cells[1]++; }
            console.log(cells[0]);
        """, "4\n")

    def test_wait_results_and_notify_counts(self):
        self.same("""
            import { Worker } from "node:worker_threads";
            const cells = new Int32Array(new SharedArrayBuffer(16));
            const source = `const { workerData: cells, parentPort } = require("worker_threads");
              Atomics.add(cells, 1, 1); Atomics.notify(cells, 1);
              parentPort.postMessage(Atomics.wait(cells, 0, 0, 20000));`;
            const results = [], workers = Array.from({ length: 3 }, () => new Worker(source, { eval: true, workerData: cells }));
            const ended = workers.map(worker => new Promise(done => worker.on("message", value => results.push(value)).on("exit", done)));
            while (Atomics.load(cells, 1) < 3) Atomics.wait(cells, 1, Atomics.load(cells, 1), 1000);
            await new Promise(done => setTimeout(done, 100));
            console.log(Atomics.wait(cells, 0, 1), Atomics.wait(cells, 0, 0, 5), Atomics.wait(cells, 0, 0, 0));
            await workers[0].terminate();
            console.log(Atomics.notify(cells, 2), Atomics.notify(cells, 0, 1), Atomics.notify(cells, 0), Atomics.notify(cells, 0));
            await Promise.all(ended);
            console.log(results.join());
            const later = Atomics.waitAsync(cells, 3, 0);
            new Worker("const cells = require('worker_threads').workerData; setTimeout(() => { Atomics.store(cells, 3, 1); Atomics.notify(cells, 3); }, 20)", { eval: true, workerData: cells });
            console.log(later.async, await later.value, Atomics.waitAsync(cells, 3, 0).value);
        """, "not-equal timed-out timed-out\n0 1 1 0\nok,ok\ntrue ok not-equal\n")

    def test_ports_move_in_both_directions(self):
        self.same("""
            import { MessageChannel, MessagePort, Worker, receiveMessageOnPort } from "node:worker_threads";
            const { port1, port2 } = new MessageChannel();
            const seen = [];
            port1.postMessage("early");
            const worker = new Worker(`
              const { parentPort, workerData, MessageChannel, MessagePort } = require("worker_threads");
              const { port1, port2 } = new MessageChannel();
              port1.on("message", m => { workerData.port.postMessage(["back", m]); port1.close(); workerData.port.close(); });
              workerData.port.on("message", m => workerData.port.postMessage(["got", m, workerData.port instanceof MessagePort]));
              parentPort.postMessage({ port: port2 }, [port2]);
              port2.postMessage("dropped");
            `, { eval: true, workerData: { port: port2 }, transferList: [port2] });
            port2.postMessage("dropped too");
            port1.on("message", m => seen.push(m)).on("close", () => seen.push("closed"));
            port1.postMessage("late");
            worker.on("message", ({ port }) => { console.log(port instanceof MessagePort, Object.keys(port).length, port.hasRef(), String(port)); port.postMessage("hi"); });
            await new Promise(done => worker.on("exit", done));
            await new Promise(done => setTimeout(done, 20));
            console.log(JSON.stringify(seen));
        """, 'true 0 false [object EventTarget]\n[["got","early",true],["got","late",true],["back","hi"],"closed"]\n')

    def test_transfer_errors(self):
        self.same("""
            import { MessageChannel, Worker, receiveMessageOnPort } from "node:worker_threads";
            const worker = new Worker("require('worker_threads').parentPort.once('message', () => {})", { eval: true });
            const { port1, port2 } = new MessageChannel(), buffer = new ArrayBuffer(4);
            const attempt = action => { try { console.log("fine", action()); } catch (error) { console.log(error.name, error.code, error.message); } };
            attempt(() => worker.postMessage({ port1 }));
            attempt(() => worker.postMessage(port1, [port1, port1]));
            attempt(() => port1.postMessage(port1, [port1]));
            attempt(() => worker.postMessage(1, [{}]));
            attempt(() => worker.postMessage(1, [new SharedArrayBuffer(1)]));
            attempt(() => worker.postMessage(1, 5));
            attempt(() => worker.postMessage(1, { transfer: 5 }));
            attempt(() => new Worker("", { eval: true, workerData: port1 }));
            attempt(() => receiveMessageOnPort({}));
            port2.postMessage("kept");
            console.log(receiveMessageOnPort(port1).message, receiveMessageOnPort(port1), buffer.byteLength);
            attempt(() => worker.postMessage({ buffer, port1 }, { transfer: [buffer, port1] }));
            console.log(buffer.byteLength);
            attempt(() => worker.postMessage(1, [port1]));
            const moved = structuredClone({ port2 }, { transfer: [port2] }).port2;
            console.log(moved === port2, moved.constructor.name);
        """, """DataCloneError 25 Object that needs transfer was found in message but not listed in transferList
DataCloneError 25 Transfer list contains duplicate MessagePort
DataCloneError 25 Transfer list contains source port
DataCloneError 25 Found invalid value in transferList.
DataCloneError 25 Found invalid value in transferList.
TypeError ERR_INVALID_ARG_TYPE Optional transferList argument must be an iterable
TypeError ERR_INVALID_ARG_TYPE Optional options.transfer argument must be an iterable
DataCloneError 25 Object that needs transfer was found in message but not listed in transferList
TypeError ERR_INVALID_ARG_TYPE The "port" argument must be a MessagePort instance
kept undefined 4
fine undefined
0
DataCloneError 25 MessagePort in transfer list is already detached
false MessagePort
""")

    def test_messages_between_two_workers(self):
        self.same("""
            import { MessageChannel, Worker } from "node:worker_threads";
            const { port1, port2 } = new MessageChannel();
            const source = `const { parentPort, workerData: { port, first } } = require("worker_threads");
              if (first) port.postMessage(0);
              port.on("message", n => { if (n < 40) port.postMessage(n + 1); if (n >= 39) { parentPort.postMessage(n); port.close(); } });`;
            const run = (port, first) => new Promise(done => {
              const seen = [];
              new Worker(source, { eval: true, workerData: { port, first }, transferList: [port] }).on("message", n => seen.push(n)).on("exit", code => done([code, ...seen]));
            });
            console.log((await Promise.all([run(port1, true), run(port2, false)])).join(" "));
        """, "0,39 0,40\n")

    def test_output_options_and_order(self):
        self.same("""
            import { Worker, receiveMessageOnPort } from "node:worker_threads";
            const worker = new Worker(`
              console.log("out", 1); console.error("err"); process.stdout.write(Buffer.from("raw"));
              const { parentPort } = require("worker_threads");
              parentPort.postMessage(typeof process.stdout._writev);
              for (let i = 0; i < 3000; i++) process.stdout.write("x".repeat(100));
              parentPort.postMessage("last");
              process.exit(3);
            `, { eval: true, stdout: true, stderr: true });
            const events = [];
            worker.on("message", m => events.push(m)).on("exit", code => events.push(code));
            await new Promise(done => worker.on("exit", done));
            let out = "", err = "";
            for await (const chunk of worker.stdout) out += chunk;
            for await (const chunk of worker.stderr) err += chunk;
            console.log(events.join(), out.length, JSON.stringify(out.slice(0, 9)), JSON.stringify(err));
            await new Promise(done => new Worker("console.log('to the parent')", { eval: true }).on("exit", done));
        """, 'function,last,3 300009 "out 1\\nraw" "err\\n"\nto the parent\n')

    def test_module_source(self):
        self.same("""
            import { Worker } from "node:worker_threads";
            const url = new URL("service.mjs", import.meta.url).href;
            for (const source of [`import { next } from ${JSON.stringify(url)}; import { parentPort } from "node:worker_threads"; parentPort.postMessage([next(), typeof require, await 5]);`,
                "require('worker_threads').parentPort.postMessage([typeof require])", "await null; throw new TypeError('late')", "let = ;"]) {
              await new Promise(done => new Worker(source, { eval: true }).on("message", m => console.log(m.join())).on("error", e => console.log(e.name, e instanceof Error)).on("exit", code => { console.log(code); done(); }));
            }
        """, "1,undefined,5\n0\nfunction\n0\nTypeError true\n1\nSyntaxError true\n1\n")

    def stops(self, worker, message, main="Atomics.wait(cells, 0, 0);"):
        """Node waits forever here, so BloodJS has to end the run and say why."""
        source = """
            import { Worker } from "node:worker_threads";
            const cells = new Int32Array(new SharedArrayBuffer(4));
            new Worker(%r, { eval: true, workerData: cells });
            %s
        """ % (worker, main)
        started = time.monotonic()
        result = self.run_script(BLOODJS, source, {})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stdout + result.stderr)
        self.assertLess(time.monotonic() - started, 20)

    def test_wait_ends_when_the_worker_does(self):
        left = "Atomics.wait has no timeout and no worker thread is left to end it"
        self.stops("throw new TypeError('broken')", left + ": TypeError: broken")
        self.stops("process.exit(2)", left)
        self.stops("let = ;", left)
        self.stops("require('worker_threads').parentPort.on('message', () => process.exit(0)); setTimeout(() => process.exit(0), 50)", left)

    def test_wait_ends_when_the_engine_gives_up(self):
        for wait in ("Atomics.wait(cells, 0, 0);", "Atomics.wait(cells, 0, 0, 15000);"):
            self.stops("process.binding('unknown'); while (true) {}", "Worker thread: ", wait)

    def test_jest_synchronous_worker_reply_and_explicit_deadline(self):
        # Jest 30 runs its implicit timeout as a timer. It cannot interrupt
        # a synchronous request, even when the response takes over 5 seconds.
        source = """
            const { Worker } = require("node:worker_threads");
            function request(delay) {
              const flag = new Int32Array(new SharedArrayBuffer(4));
              const worker = new Worker(`
                const { flag, delay } = require("node:worker_threads").workerData;
                setTimeout(() => { Atomics.store(flag, 0, 1); Atomics.notify(flag, 0); }, delay);
              `, {eval: true, workerData: {flag, delay}});
              Atomics.wait(flag, 0, 0, 15000);
              expect(Atomics.load(flag, 0)).toBe(1);
            }
            test("sync", () => request(5200));
            test("explicit", () => request(1500), 100);
            test("next", () => expect(2 + 2).toBe(4));
        """
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "wait.test.js").write_text(source, encoding="utf-8")
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--framework", "jest",
                                   "--json", "--test-ids", "wait.test.js"], cwd=tmp,
                                  env={"HOME": tmp, "PATH": "", "TMPDIR": tmp},
                                  capture_output=True, text=True, timeout=30)
            report = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 1, report)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual([(t["titles"], t["status"]) for t in report["tests"]],
                             [(["sync"], "passed"), (["explicit"], "failed"), (["next"], "passed")])
            self.assertEqual(len(report["errors"]), 1)
            self.assertIn("Jest callback timed out after 100ms", report["errors"][0])

    def test_wait_counts_against_the_test_timeout(self):
        source = """
            import { Worker } from "node:worker_threads";
            import { expect, test } from "bun:test";
            test("waits", () => {
              const cells = new Int32Array(new SharedArrayBuffer(4));
              new Worker("setInterval(() => {}, 1000)", { eval: true, workerData: cells });
              Atomics.wait(cells, 0, 0);
            }, 300);
            test("goes on", () => { expect(1).toBe(1); });
        """
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "wait.test.js").write_text(source, encoding="utf-8")
            started = time.monotonic()
            result = subprocess.run([BLOODJS, "--test", "--framework", "bun", "wait.test.js"], cwd=tmp, env={"HOME": tmp, "PATH": "", "TMPDIR": tmp},
                                    capture_output=True, text=True, timeout=60)
            self.assertLess(time.monotonic() - started, 15)
            output = result.stdout + result.stderr
            self.assertIn("timed out after 300ms", output)
            self.assertEqual(result.returncode, 1, output)
            self.assertIn("1 passed, 1 failed, 0 skipped", output)
            self.assertEqual([item.name for item in Path(tmp).iterdir()], ["wait.test.js"])

    def test_growable_memory_is_named(self):
        result = self.run_script(BLOODJS, """
            import { Worker } from "node:worker_threads";
            new Worker("", { eval: true, workerData: new SharedArrayBuffer(4, { maxByteLength: 8 }) });
        """, {})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("growable SharedArrayBuffer", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
