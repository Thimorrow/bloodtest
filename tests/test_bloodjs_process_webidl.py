"""Differential tests for process.argv, WebIDL globals, Promise.withResolvers, well-formed strings, and ArrayBuffer.detached."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODRUN = ROOT / "bloodrun"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")


class ProcessAndWebIDL(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare_script(self, source):
        entry = self.write("entry.mjs", source)
        results = {}
        tools = [("bloodjs", BLOODJS), ("bloodrun", BLOODRUN)]
        if NODE:
            tools.append(("node", NODE))
        for label, tool in tools:
            with self.subTest(tool=label):
                proc = self.cli(tool, entry)
                self.assertEqual(proc.stderr, "")
                results[label] = proc.stdout
        if NODE:
            self.assertEqual(results["bloodjs"], results["node"])
            self.assertEqual(results["bloodrun"], results["node"])
        else:
            self.assertEqual(results["bloodjs"], results["bloodrun"])
        return results["bloodjs"]

    def check_test(self, source, passed=1, failed=0, errors=()):
        entry = self.write("case.test.mjs", source)
        for label, cmd in [
            ("bloodjs", (BLOODJS, "--test", "--json", entry)),
            ("bloodtest", (BLOODTEST, "--blood", "--json", entry)),
        ]:
            with self.subTest(runner=label):
                proc = self.cli(*cmd, status=int(bool(failed)))
                report = json.loads(proc.stdout)
                self.assertEqual(
                    (report["engine"], report["files"], report["passed"], report["failed"], report["skipped"]),
                    ("bloodjs", 1, passed, failed, 0),
                    report,
                )
                self.assertEqual(len(report["errors"]), len(errors), report)
                for expected, actual in zip(errors, report["errors"]):
                    self.assertIn(expected, actual)

    def test_process_argv_and_metadata_without_next_tick(self):
        script = self.write(
            "argv.mjs",
            """
            console.log(
                Array.isArray(process.argv),
                process.argv.length,
                typeof process.argv[0],
                typeof process.argv[1],
                Array.isArray(process.execArgv),
                process.execArgv.length,
                typeof process.pid,
                process.pid > 0,
                typeof process.ppid,
                process.ppid >= 0
            );
            """,
        )
        self.assertEqual(
            self.cli(BLOODJS, script).stdout,
            "true 2 string string true 0 number true number true\n",
        )
        args_script = self.write(
            "args.mjs",
            """
            console.log(process.argv[2], process.argv[3], Array.isArray(process.execArgv), process.pid > 0, process.ppid >= 0);
            """,
        )
        self.assertEqual(
            self.cli(BLOODRUN, args_script, "alpha", "beta").stdout,
            "alpha beta true true true\n",
        )
        self.check_test(
            """
            import { test, expect } from "vitest";
            test("process argv and no nextTick", () => {
                expect(Array.isArray(process.argv)).toBe(true);
                expect(process.argv[0]).toBe("bloodjs");
                expect(typeof process.argv[1]).toBe("string");
                expect(process.argv.length).toBe(2);
                expect(process.execArgv).toEqual([]);
                expect(process.pid).toBe(1);
                expect(process.ppid).toBe(0);
                expect(typeof process.cwd()).toBe("string");
                expect(process.cwd().length).toBeGreaterThan(0);
                expect(process.stdout.fd).toBe(1);
                expect(process.stdout.isTTY).toBe(false);
                expect(process.stdout.write("ignored")).toBe(true);
                expect(process.stderr.fd).toBe(2);
                expect(process.stderr.isTTY).toBe(false);
                expect(process.stderr.write("ignored")).toBe(true);
                expect(process.emitWarning("ignored")).toBeUndefined();
                expect(process.versions.node).toBeUndefined();
                expect(typeof process.nextTick).toBe("undefined");
            });
            """,
            passed=1,
        )
        cwd_script = self.write(
            "cwd.mjs",
            """
            console.log(
                typeof process.cwd(),
                process.cwd().startsWith("/"),
                process.stdout.fd,
                process.stdout.isTTY,
                process.stdout.write(""),
                process.stderr.fd,
                process.stderr.isTTY,
                process.stderr.write(""),
                process.emitWarning("ignored"),
                typeof process.emitWarning,
                process.emitWarning.name,
                process.cwd.name,
                process.cwd.length
            );
            """,
        )
        self.assertEqual(
            self.cli(BLOODJS, cwd_script).stdout,
            "string true 1 false true 2 false true undefined function emitWarning cwd 0\n",
        )
        self.assertEqual(
            self.cli(BLOODRUN, cwd_script).stdout,
            "string true 1 false true 2 false true undefined function emitWarning cwd 0\n",
        )
        if NODE:
            node_cwd = self.cli(NODE, self.write("node_cwd.mjs", "console.log(typeof process.cwd(), process.cwd().startsWith('/'), process.stdout.fd, process.stderr.fd, process.stdout.write(''), process.stderr.write(''), typeof process.emitWarning, process.emitWarning.name, process.cwd.length);")).stdout
            self.assertEqual(node_cwd, "string true 1 2 true true function emitWarning 0\n")

    def test_global_message_port_and_message_channel(self):
        out = self.compare_script(
            """
            import wt from "node:worker_threads";
            function errName(fn) {
                try { fn(); return "ok"; } catch (e) { return e instanceof TypeError ? "TypeError" : e.name; }
            }
            const ch = new MessageChannel();
            console.log(
                globalThis.MessagePort === wt.MessagePort,
                globalThis.MessageChannel === wt.MessageChannel,
                "MessagePort" in globalThis,
                "MessageChannel" in globalThis,
                typeof MessagePort.prototype,
                MessagePort.prototype.constructor === MessagePort,
                typeof MessageChannel.prototype,
                MessageChannel.prototype.constructor === MessageChannel,
                MessagePort.name,
                MessagePort.length,
                MessageChannel.name,
                MessageChannel.length
            );
            console.log(
                ch instanceof MessageChannel,
                ch.port1 instanceof MessagePort,
                ch.port2 instanceof MessagePort,
                ({}) instanceof MessagePort,
                null instanceof MessagePort,
                (123) instanceof MessagePort,
                Object.getPrototypeOf(ch) === MessageChannel.prototype,
                Object.getPrototypeOf(ch.port1) === MessagePort.prototype,
                MessagePort.prototype[Symbol.toStringTag],
                MessageChannel.prototype[Symbol.toStringTag]
            );
            console.log(
                errName(() => new MessagePort()),
                errName(() => MessagePort()),
                errName(() => MessageChannel())
            );
            ch.port1.on("message", (msg) => {
                console.log("received", msg.ok, msg.count);
                ch.port1.close();
                ch.port2.close();
            });
            ch.port2.postMessage({ ok: true, count: 7 });
            """
        )
        self.assertIn("received true 7\n", out)

        self.check_test(
            """
            import { test, expect } from "vitest";
            test("global MessageChannel works without worker_threads import", async () => {
                const ch = new MessageChannel();
                expect(ch instanceof MessageChannel).toBe(true);
                expect(ch.port1 instanceof MessagePort).toBe(true);
                expect(ch.port2 instanceof MessagePort).toBe(true);
                expect(() => new MessagePort()).toThrow(TypeError);
                const received = await new Promise((resolve) => {
                    ch.port1.on("message", (data) => {
                        ch.port1.close();
                        ch.port2.close();
                        resolve(data);
                    });
                    ch.port2.postMessage({ greeting: "hello" });
                });
                expect(received).toEqual({ greeting: "hello" });
            });
            """,
            passed=1,
        )

    def test_promise_with_resolvers_differential(self):
        self.compare_script(
            """
            function errName(fn) {
                try { fn(); return "ok"; } catch (e) { return e instanceof TypeError ? "TypeError" : e.name; }
            }
            console.log(typeof Promise.withResolvers, Promise.withResolvers.name, Promise.withResolvers.length);
            const detached = Promise.withResolvers;
            console.log(errName(() => detached()));

            const r1 = Promise.withResolvers();
            console.log(r1.promise instanceof Promise, typeof r1.resolve, typeof r1.reject);
            r1.resolve(42);
            r1.resolve(99);
            r1.reject(new Error("ignored"));
            r1.promise.then((v) => console.log("r1", v));

            const r2 = Promise.withResolvers();
            r2.reject(new RangeError("boom"));
            r2.resolve(1);
            r2.promise.then(
                () => console.log("r2 bad"),
                (e) => console.log("r2", e.name, e.message)
            );

            const r3 = Promise.withResolvers();
            r3.resolve(Promise.resolve("adopted"));
            r3.promise.then((v) => console.log("r3", v));

            const r4 = Promise.withResolvers();
            r4.resolve({ then(res) { res("thenable"); } });
            r4.promise.then((v) => console.log("r4", v));

            const r5 = Promise.withResolvers();
            r5.resolve(r5.promise);
            r5.promise.then(
                () => console.log("r5 bad"),
                (e) => console.log("r5", e instanceof TypeError)
            );
            """
        )

        self.check_test(
            """
            import { test, expect } from "vitest";
            test("Promise.withResolvers in vitest", async () => {
                const { promise, resolve, reject } = Promise.withResolvers();
                resolve("done");
                reject(new Error("late"));
                expect(await promise).toBe("done");
            });
            test("Promise.withResolvers sync return", () => {
                const { promise, resolve } = Promise.withResolvers();
                resolve(123);
                return promise;
            });
            """,
            passed=2,
        )

    def test_string_well_formed_differential(self):
        self.compare_script(
            """
            function errName(fn) {
                try { fn(); return "ok"; } catch (e) { return e instanceof TypeError ? "TypeError" : e.name; }
            }
            console.log(
                String.prototype.isWellFormed.name,
                String.prototype.isWellFormed.length,
                String.prototype.toWellFormed.name,
                String.prototype.toWellFormed.length
            );
            const samples = [
                "",
                "abc",
                "café",
                "\\u{1F600}",
                "\\uD83D\\uDE00",
                "\\uD83D" + "\\uDE00",
                "\\uD800",
                "\\uDBFF",
                "\\uDC00",
                "\\uDFFF",
                "a\\uD800b",
                "a\\uDFFFb",
                "\\uDE00\\uD83D",
                "\\uFDD0",
                "\\uFDD0\\uD800\\u{1F600}\\uDFFF"
            ];
            for (const s of samples) {
                const wf = s.isWellFormed();
                const fixed = s.toWellFormed();
                const codes = [];
                for (let i = 0; i < fixed.length; i += 1) codes.push(fixed.charCodeAt(i));
                console.log(wf, fixed.isWellFormed(), codes.join(","));
            }
            console.log(
                String.prototype.isWellFormed.call(123),
                String.prototype.toWellFormed.call(123),
                errName(() => String.prototype.isWellFormed.call(null)),
                errName(() => String.prototype.toWellFormed.call(undefined)),
                errName(() => String.prototype.isWellFormed.call(Symbol("x")))
            );
            """
        )

    def test_array_buffer_detached_differential(self):
        self.compare_script(
            """
            function errName(fn) {
                try { fn(); return "ok"; } catch (e) { return e instanceof TypeError ? "TypeError" : e.name; }
            }
            const ab0 = new ArrayBuffer(0);
            const ab8 = new ArrayBuffer(8);
            const desc = Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "detached");
            console.log(
                ab0.detached,
                ab8.detached,
                typeof desc.get,
                desc.set === undefined,
                desc.enumerable,
                desc.configurable,
                desc.get.name,
                desc.get.length,
                desc.get.call(ab8),
                errName(() => desc.get.call({}))
            );
            """
        )

    def test_failure_propagation(self):
        self.check_test(
            """
            import { test, expect } from "vitest";
            test("intentional failure", () => {
                expect(new ArrayBuffer(4).detached).toBe(true);
            });
            test("passes", () => {
                expect("ok".isWellFormed()).toBe(true);
            });
            """,
            passed=1,
            failed=1,
            errors=["intentional failure"],
        )


if __name__ == "__main__":
    unittest.main()
