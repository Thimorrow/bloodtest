"""Callback deadlines and late rejection handlers in the native runner."""

import json
import subprocess as sp
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
SLEEP = "const sleep = ms => new Promise(ok => setTimeout(ok, ms));\n"
HANG = "new Promise(() => setInterval(() => {}, 20))"
NEVER = "new Promise(() => {})"
UNHANDLED = "Unhandled promise rejection"
QUEUE = "Timer queue exceeded"
# Each entry has the imports and a function that registers one test.
FRAMEWORKS = {
    "ava": ('import ava from "ava"; const add = (name, fn) =>'
            ' ava.serial(name, async t => { t.pass(); await fn(); });\n'),
    "jest": 'import { test as add } from "@jest/globals";\n',
    "mocha": 'import { it } from "mocha"; const add = (name, fn) => it(name, fn).timeout(4000);\n',
    "node": 'import { test as add } from "node:test";\n',
}


class AsyncRuntime(unittest.TestCase):
    def run_file(self, source, stdin=None):
        with TemporaryDirectory(prefix="async runtime ") as root:
            (Path(root) / "package.json").write_text('{"type":"module"}')
            (Path(root) / "case.test.js").write_text(source)
            proc = sp.run(
                [BIN, "--native", "--json", *(["--stdin"] if stdin else []), "case.test.js"],
                cwd=root, env={"PATH": "", "HOME": root, "XDG_CACHE_HOME": root},
                input=stdin, capture_output=True, text=True, timeout=30, check=False,
            )
        reports = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertTrue(reports, proc)
        self.assertEqual(proc.returncode, int(reports[-1]["failed"] > 0), proc)
        return reports

    def check_all(self, cases):
        """Run (label, source, passed, failed, error) cases side by side.

        They mostly sleep, so they do not compete for a CPU.
        """
        with ThreadPoolExecutor(8) as pool:
            jobs = [pool.submit(self.run_file, case[1]) for case in cases]
        for (label, _, passed, failed, message), job in zip(cases, jobs):
            with self.subTest(label):
                report = job.result()[0]
                self.assertEqual((report["passed"], report["failed"]), (passed, failed), report)
                if message:
                    self.assertIn(message, report["errors"][0])
                else:
                    self.assertEqual(report["errors"], [])

    def test_the_limit_applies_to_each_callback(self):
        # The file sleeps for longer than any one test or hook may.
        cases = [
            (name, imports + SLEEP +
             "for (const i of [1, 2, 3]) add('sleep ' + i, () => sleep(1900));", 3, 0, None)
            for name, imports in FRAMEWORKS.items()
        ]
        cases += [
            ("ava allows ten seconds", 'import test from "ava";\n' + SLEEP +
             "test('slow', async t => { await sleep(5500); t.pass(); });", 1, 0, None),
            # The sibling starts later and must not shorten the longer limit.
            ("overlapping node tests", 'import { test } from "node:test";\n' + SLEEP + """
             test("parent", { concurrency: true }, async t => {
               t.test("long", { timeout: 9000 }, () => sleep(5700));
               t.test("short", () => sleep(1));
             });""", 3, 0, None),
            ("configured mocha timeout", 'import { it } from "mocha";\n' + SLEEP + """
             it("long", async function () { this.timeout(9000); await sleep(5500); });
             """, 1, 0, None),
        ]
        self.check_all(cases)

    def test_hung_timers_still_fail(self):
        def hang(name, work=HANG):
            return FRAMEWORKS[name] + f"add('hang', () => {work}); add('next', () => {{}});"

        self.check_all([
            # A runner with its own timeout fails one test and continues.
            ("jest", hang("jest", NEVER), 1, 1, "timed out in 5000ms"),
            ("mocha", hang("mocha", NEVER), 1, 1, "Timeout of 4000ms exceeded"),
            ("ava t.timeout", 'import test from "ava";\n' +
             f"test('hang', t => {{ t.timeout(5000); return {NEVER}; }});\n"
             "test.serial('next', t => t.pass());", 1, 1, "Test timeout exceeded"),
            ("node timeout", 'import { test } from "node:test";\n'
             f"test('hang', {{ timeout: 5000 }}, () => {NEVER}); test('next', () => {{}});",
             1, 1, "test timed out after 5000ms"),
            # Otherwise the host ends the file.
            ("node", hang("node"), 0, 1, QUEUE),
            ("ava", hang("ava"), 0, 1, QUEUE),
            ("mocha without a timeout", 'import { it } from "mocha";\n' +
             f"it('hang', () => {HANG}).timeout(0);", 0, 1, QUEUE),
            ("leftover interval", FRAMEWORKS["jest"] +
             "add('leaks', () => { setInterval(() => {}, 20); });", 0, 1, QUEUE),
            ("synchronous loop", FRAMEWORKS["node"] +
             "add('spin', () => { for (;;); });", 0, 1, "terminated"),
        ])

    def test_handlers_attached_in_a_later_turn(self):
        body = SLEEP + """
          const caught = async promise => {
            try { await promise; } catch (error) { return error; }
            throw Error("expected a rejection");
          };
          add("late", async () => {
            const reason = Error("aborted"), controller = new AbortController();
            const wait = () => new Promise((_, no) =>
              controller.signal.addEventListener("abort", () => no(reason)));
            const jobs = [wait(), wait(), wait()];
            controller.abort();
            if (await caught(jobs[0]) !== reason) throw Error("first");
            await sleep(5);
            if (await caught(jobs[1]) !== reason) throw Error("second");
            await sleep(5);
            await jobs[2].catch(error => { if (error !== reason) throw Error("third"); });
          });
        """
        self.check_all([(name, imports + body, 1, 0, None)
                        for name, imports in FRAMEWORKS.items()])

    def test_lost_rejections_still_fail(self):
        body = SLEEP + 'add("lost", async () => { %s; await sleep(5); }); add("next", () => {});'
        lost = 'Promise.reject(Error("lost"))'
        cases = [(name, imports + body % lost, 0, 1, UNHANDLED)
                 for name, imports in FRAMEWORKS.items()]
        cases.append(("built-in", body.replace("add(", "test(") % lost, 0, 1, UNHANDLED))
        for label, code in {
            "only one handled": f"const a = {lost}, b = {lost}; await sleep(5); await a.catch(() => {{}})",
            # None of these attach a handler.
            "only inspected": f"const p = {lost}; await sleep(5); Promise.resolve(p); p.constructor; p.then",
            # The derived promise rejects too, and nobody handles that one.
            "derived": f"const p = {lost}; await sleep(5); p.then(() => {{}})",
            "from a timer": "setTimeout(async () => { throw Error('lost'); }, 1)",
            "before a hang": f"{lost}; await new Promise(() => {{}})",
            "in another realm": "(await import('node:vm')).runInNewContext('Promise.reject(1); 1')",
        }.items():
            cases.append((label, FRAMEWORKS["node"] + body % code, 0, 1, UNHANDLED))
        self.check_all(cases)

    def test_a_listener_still_receives_the_rejection(self):
        source = FRAMEWORKS["node"] + SLEEP + """
          add("listener", async () => {
            const seen = [];
            process.on("unhandledRejection", reason => seen.push(reason));
            Promise.reject("observed");
            await sleep(5);
            if (seen.join() !== "observed") throw Error("got " + seen);
          });
        """
        self.check_all([("listener", source, 1, 0, None)])

    def test_rejections_do_not_leak_into_the_next_hot_run(self):
        source = FRAMEWORKS["node"] + SLEEP + """
          add("late", async () => {
            const p = Promise.reject(1); await sleep(2); await p.catch(() => {});
          });
        """
        for report in self.run_file(source, stdin="\n\n\n"):
            self.assertEqual((report["passed"], report["failed"]), (1, 0), report)


if __name__ == "__main__":
    unittest.main()
