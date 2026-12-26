"""Differential tests for labeled non-loop statements vs Node."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class LabeledBlocks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "entry.mjs"
        self.bundle = self.root / "bundle.mjs"

    def cli(self, *args, status=0, timeout=20):
        proc = subprocess.run(
            args,
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected, pack=True):
        self.entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, self.entry).stdout, expected)
        self.cli(ROOT / "bloodjs", "--check", self.entry)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(ROOT / tool, self.entry).stdout, expected)
        if pack:
            self.cli(ROOT / "bloodpack", self.entry, "-o", self.bundle)
            if NODE:
                self.assertEqual(self.cli(NODE, self.bundle).stdout, expected)

    def run_test_suite(self, source, passed=1, failed=0, message=""):
        entry = self.root / "labeled.test.mjs"
        entry.write_text(source)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = self.cli(ROOT / binary, mode, "--json", entry, status=int(failed > 0))
                report = json.loads(proc.stdout)
                self.assertEqual(report["engine"], "bloodjs")
                self.assertEqual(
                    (report["files"], report["passed"], report["failed"], report["skipped"]),
                    (1, passed, failed, 0),
                    report,
                )
                if message:
                    self.assertIn(message, " ".join(report["errors"]))

    def test_labeled_block_break_and_scoping(self):
        self.compare("""
            const log = [];
            outer: {
                let x = 1;
                log.push(x);
                if (x === 1) break outer;
                log.push("unreachable");
            }
            empty: {}
            chained1: chained2: {
                log.push("c");
                break chained1;
                log.push("bad");
            }
            chained3: chained4: {
                log.push("d");
                break chained4;
                log.push("bad");
            }
            bare: var v = 7;
            console.log(log.join(","), v);
        """, "1,c,d 7\n")

    def test_labeled_if_switch_try_and_finally(self):
        self.compare("""
            const log = [];
            branch: if (true) {
                log.push("if1");
                break branch;
                log.push("bad");
            } else {
                log.push("else");
            }
            branchElse: if (false) {
                log.push("bad");
            } else {
                log.push("else2");
                break branchElse;
                log.push("bad2");
            }
            outerSwitch: switch (1) {
                case 1:
                    switch (2) {
                        case 2:
                            log.push("inner");
                            break;
                    }
                    log.push("after-inner");
                    switch (3) {
                        case 3:
                            log.push("exit-outer");
                            break outerSwitch;
                    }
                    log.push("unreachable");
                case 2:
                    log.push("unreachable2");
            }
            guarded: try {
                log.push("try");
                break guarded;
                log.push("bad-try");
            } finally {
                log.push("finally");
            }
            caught: try {
                throw new Error("boom");
            } catch (e) {
                log.push("catch");
                break caught;
                log.push("bad-catch");
            } finally {
                log.push("finally2");
            }
            console.log(log.join(","));
        """, "if1,else2,inner,after-inner,exit-outer,try,finally,catch,finally2\n")

    def test_nested_labels_loops_and_ts_api_utils_pattern(self):
        self.compare("""
            const log = [];
            a: {
                b: {
                    log.push("in-b");
                    break a;
                    log.push("after-break-a");
                }
                log.push("after-b");
            }
            exitFromLoop: {
                for (let i = 0; i < 4; i++) {
                    try {
                        if (i === 2) break exitFromLoop;
                        log.push("i" + i);
                    } finally {
                        log.push("f" + i);
                    }
                }
                log.push("after-loop");
            }
            // Mirrors ts-api-utils isInConstContext (outer: switch + inner switch break outer)
            function walk(items) {
                let i = 0;
                while (i < items.length) {
                    const item = items[i++];
                    outer: switch (item.kind) {
                        case "wrap":
                            switch (item.op) {
                                case "+":
                                case "-":
                                    log.push("hit-" + item.op);
                                    break outer;
                                default:
                                    return false;
                            }
                        case "stop":
                            return true;
                        default:
                            break;
                    }
                    log.push("after-" + item.kind);
                }
                return false;
            }
            const ok = walk([{kind: "wrap", op: "-"}, {kind: "stop"}]);
            // Chained labels on a loop still allow continue targeting outer label
            loopA: loopB: for (let k = 0; k < 4; k++) {
                if (k === 1) continue loopA;
                if (k === 3) break loopA;
                log.push("k" + k);
            }
            console.log(ok, log.join(","));
        """, "true in-b,i0,f0,i1,f1,f2,hit--,after-wrap,k0,k2\n")

    def test_generators_and_non_suspending_async_labeled_blocks(self):
        self.compare("""
            function* gen() {
                done: {
                    yield 1;
                    break done;
                    yield 2;
                }
                yield 3;
            }
            console.log([...gen()].join(","));
        """, "1,3\n", pack=False)

        self.run_test_suite("""
            import { test, expect } from "vitest";
            async function f(flag) {
                const out = [];
                outer: {
                    out.push("a");
                    if (flag) break outer;
                    out.push("b");
                }
                return out.join(",");
            }
            test("async non-suspending labeled break", async () => {
                expect(await f(true)).toBe("a");
                expect(await f(false)).toBe("a,b");
            });
            test("async suspending labeled break with finally", async () => {
                const events = [];
                async function run(flag) {
                    outer: {
                        try {
                            events.push("start");
                            await Promise.resolve();
                            if (flag) break outer;
                            events.push("after-check");
                        } finally {
                            events.push("finally");
                        }
                        events.push("after-try");
                    }
                    events.push("done");
                }
                await run(true);
                await run(false);
                expect(events).toEqual(["start", "finally", "done", "start", "after-check", "finally", "after-try", "done"]);
            });
            test("generator labeled break with finally", () => {
                const events = [];
                function* g() {
                    block: {
                        try {
                            events.push("t");
                            yield 10;
                            break block;
                        } finally {
                            events.push("f");
                        }
                    }
                    yield events.join(",");
                }
                expect([...g()]).toEqual([10, "t,f"]);
            });
            test("generator labeled switch break", () => {
                function* g() {
                    outer: switch (1) {
                        case 1:
                            yield "a";
                            switch (2) {
                                case 2:
                                    yield "b";
                                    break outer;
                            }
                            yield "unreachable";
                    }
                    yield "c";
                }
                expect([...g()]).toEqual(["a", "b", "c"]);
            });
        """, passed=4, failed=0)

    def test_invalid_labels_and_continue_rejected(self):
        cases = [
            "outer: { continue outer; }",
            "outer: { for (let i = 0; i < 2; i++) { continue outer; } }",
            "outer: { break; }",
            "outer: { inner: { outer: {} } }",
            "a: a: {}",
            "a: { function f() { break a; } }",
            "a: let x = 1;",
            "a: const x = 1;",
            "a: class C {}",
            "a: function f() {}",
            "break missing;",
        ]
        for source in cases:
            with self.subTest(source=source):
                self.entry.write_text(source)
                if NODE:
                    self.cli(NODE, "--check", self.entry, status=1)
                self.cli(ROOT / "bloodjs", "--check", self.entry, status=1)
                self.cli(ROOT / "bloodjs", self.entry, status=1)

    def test_vitest_both_runners_and_failure_propagation(self):
        self.run_test_suite("""
            import { test, expect } from "vitest";
            test("labeled block works", () => {
                let n = 0;
                blk: {
                    n = 1;
                    break blk;
                    n = 2;
                }
                expect(n).toBe(1);
            });
            test("intentional failure propagates", () => {
                let n = 0;
                blk: {
                    n = 1;
                    break blk;
                    n = 2;
                }
                expect(n).toBe(2);
            });
        """, passed=1, failed=1, message="expected 1 toBe 2")


if __name__ == "__main__":
    unittest.main()
