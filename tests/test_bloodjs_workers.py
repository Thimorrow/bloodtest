"""Worker threads of node:worker_threads run as BloodJS processes. Node checks the same script."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .test_bloodjs_bun_host_apis import Runner
else:
    from test_bloodjs_bun_host_apis import Runner

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))
# Every worker ends before the next one starts. RUN logs its events in order.
HELPER = """
import { Worker, isMainThread, threadId, parentPort, workerData } from "node:worker_threads";
import { writeFileSync } from "node:fs";
const show = value => JSON.stringify(value, (key, item) => typeof item === "bigint" ? item + "n" : item instanceof Map ? ["map", ...item] : item instanceof Uint8Array ? ["bytes", ...item] : item === undefined ? "undef" : item);
const run = (name, source, options = {}, act = () => {}) => new Promise(done => {
  const worker = new Worker(source, { eval: true, ...options }), events = [];
  const started = worker.threadId > 0;
  worker.on("online", () => events.push("online"));
  worker.on("message", message => { events.push(["message", message]); act(worker, message); });
  worker.on("error", error => events.push(["error", error?.name, error?.message ?? error, error?.code, error instanceof Error]));
  worker.on("exit", code => { console.log(name, started, show([...events, ["exit", code, worker.threadId]])); done(); });
  act(worker);
});
"""


class Workers(unittest.TestCase):
    def compare(self, source, node=True):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "main.mjs").write_text(HELPER + source, encoding="utf-8")
            env = {"HOME": tmp, "PATH": "", "TMPDIR": tmp}
            results = []
            for tool in (shutil.which("node") if node else None, BLOODJS):
                if not tool:
                    continue
                results.append(subprocess.run([tool, "main.mjs"], cwd=root, env=env, capture_output=True, text=True, timeout=60))
            if node and len(results) == 2:
                self.assertEqual(results[0].returncode, 0, results[0].stderr)
                self.assertEqual(results[1].stdout, results[0].stdout, results[1].stderr)
                self.assertEqual(results[1].returncode, 0, results[1].stderr)
            return results[-1]

    def test_messages_and_data(self):
        self.compare("""
            console.log(isMainThread, threadId, parentPort, workerData);
            await run("echo", `const { parentPort, workerData, threadId, isMainThread } = require("worker_threads");
              parentPort.on("message", m => { if (m === "bye") parentPort.close(); else parentPort.postMessage([m, workerData, threadId > 0, isMainThread]); });`,
              { workerData: { big: 1n, date: new Date(0), none: undefined } }, (worker, message) => {
                if (message !== undefined) return;
                worker.postMessage("q"); worker.postMessage(new Map([[1, { bytes: new Uint8Array([1, 2]) }]])); worker.postMessage("bye");
              });
            await run("environment", `require("worker_threads").parentPort.postMessage([process.env.Q, process.argv.slice(2)])`, { env: { Q: "1" }, argv: ["x", 2] });
            writeFileSync("file.mjs", `import { parentPort, workerData } from "node:worker_threads"; parentPort.postMessage(["file", workerData]);`);
            await run("path", "./file.mjs", { eval: false, workerData: 9 });
            await run("url", new URL("file.mjs", import.meta.url), { eval: false, workerData: 8 });
        """)

    def test_errors_and_exit_codes(self):
        self.compare("""
            await run("timer", `setTimeout(() => { const e = new TypeError("oops"); e.code = "X"; throw e; }, 5)`);
            await run("text", `throw "str"`);
            await run("rejection", `Promise.reject(new Error("rej"))`);
            await run("exit", `process.exit(3)`);
            await run("exit code", `process.exitCode = 4`);
            await run("exit event", `process.on("exit", c => require("worker_threads").parentPort.postMessage(["x", c]))`);
            const worker = new Worker(`setInterval(() => {}, 1000); require("worker_threads").parentPort.postMessage("up")`, { eval: true });
            await new Promise(resolve => worker.once("message", resolve));
            console.log("terminate", await worker.terminate(), worker.threadId);
            for (const args of [[5], ["none.js"], [new URL("http://x/")], []]) {
              try { new Worker(...args); } catch (error) { console.log(error.name, error.code, error.message); }
            }
        """)

    def test_unsupported_options_are_named(self):
        for option in ("stdin: true", "resourceLimits: { maxOldGenerationSizeMb: 9 }", "execArgv: ['--no-warnings']", "env: Symbol.for('nodejs.worker_threads.SHARE_ENV')"):
            with self.subTest(option=option):
                result = self.compare(f"try {{ new Worker('1', {{ eval: true, {option} }}); }} catch {{}}", node=False)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("unsupported", result.stderr.lower())


class BunWorkers(Runner):
    def test_a_worker_shares_a_database_file(self):
        self.check("""
            import { Worker } from "node:worker_threads";
            import { Database } from "bun:sqlite";
            test("shared", async () => {
                const path = import.meta.dir + "/shared.db", db = new Database(path);
                db.run("create table if not exists t(a)");
                db.run("delete from t");
                const worker = new Worker(new URL("./adder.ts", import.meta.url), { workerData: { path } });
                const total = await new Promise<number>((resolve, reject) => { worker.on("message", resolve); worker.on("error", reject); });
                expect(total).toBe(6);
                expect(db.query("select sum(a) as s from t").get()).toEqual({ s: 6 });
                await worker.terminate();
            });
        """, {"adder.ts": """
            import { parentPort, workerData } from "node:worker_threads";
            import { Database } from "bun:sqlite";
            const db: Database = new Database((workerData as { path: string }).path);
            for (const n of [1, 2, 3]) db.run("insert into t values(?)", [n]);
            parentPort!.postMessage((db.query("select sum(a) as s from t").get() as { s: number }).s);
            db.close();
        """})


if __name__ == "__main__":
    unittest.main()
