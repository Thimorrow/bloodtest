"""Differential tests for switch statements inside async functions."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class AsyncSwitchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "entry.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root)},
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, status, f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}")
        return proc

    def compare(self, source):
        wrapped = (
            'import { test } from "vitest";\n'
            'test("async switch", async () => {\n'
            + source
            + "\n});\n"
        )
        self.entry.write_text(wrapped)
        blood_proc = self.cli(ROOT / "bloodjs", "--test", "--json", self.entry)
        blood_data = json.loads(blood_proc.stdout)
        self.assertEqual((blood_data["engine"], blood_data["passed"], blood_data["failed"], blood_data["skipped"]),
                         ("bloodjs", 1, 0, 0), blood_data)
        blood_out = "".join(
            (line.split(" > ", 1)[1] if " > " in line else line) + "\n"
            for line in blood_data["logs"]
        )
        if NODE:
            node_out = self.cli(
                NODE,
                "--input-type=module",
                "-e",
                "async function __run() {\n" + source + "\n}\nawait __run();\n",
            ).stdout
            self.assertEqual(blood_out, node_out)
        return blood_out

    def test_await_in_discriminant_and_cases_order_and_short_circuit(self):
        out = self.compare("""
            const tick = (v) => Promise.resolve(v);
            async function run(target) {
                const log = [];
                const val = async (label, v) => { log.push(label); return await tick(v); };
                switch (await val("disc", target)) {
                    case await val("c1", 1):
                        log.push("b1");
                        break;
                    case await val("c2", 2):
                        log.push(await tick("b2"));
                        break;
                    case await val("c3", 3):
                        log.push("b3");
                        break;
                    default:
                        log.push(await tick("def"));
                }
                return log.join(",");
            }
            console.log(await run(1));
            console.log(await run(2));
            console.log(await run(99));
        """)
        self.assertEqual(out, "disc,c1,b1\ndisc,c1,c2,b2\ndisc,c1,c2,c3,def\n")

    def test_strict_equality_semantics(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function classify(x) {
                switch (await p(x)) {
                    case await p(0): return "zero";
                    case await p(NaN): return "nan";
                    case await p("1"): return "str1";
                    case await p(undefined): return "undef";
                    case await p(null): return "null";
                    default: return "other";
                }
            }
            const results = [];
            for (const v of [-0, 0, NaN, 1, "1", undefined, null, false]) {
                results.push(await classify(v));
            }
            console.log(results.join(","));
        """)
        self.assertEqual(out, "zero,zero,other,other,str1,undef,null,other\n")

    def test_default_position_and_fallthrough_no_reeval(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function run(n) {
                const log = [];
                const c = async (k) => { log.push("eval:" + k); return await p(k); };
                switch (await p(n)) {
                    default:
                        log.push(await p("d"));
                    case await c(1):
                    case await c(2):
                        log.push(await p("12"));
                    case await c(3):
                        log.push(await p("3"));
                        break;
                    case await c(4):
                        log.push(await p("4"));
                }
                return log.join(",");
            }
            console.log(await run(1));
            console.log(await run(2));
            console.log(await run(3));
            console.log(await run(9));
        """)
        self.assertEqual(
            out,
            "eval:1,12,3\neval:1,eval:2,12,3\neval:1,eval:2,eval:3,3\neval:1,eval:2,eval:3,eval:4,d,12,3\n",
        )

    def test_break_labeled_break_continue_and_nested_switches(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            const log = [];
            async function run() {
                outer: for (let i = 0; i < 4; i++) {
                    switch (await p(i)) {
                        case 0:
                            log.push("c0");
                            await p(0);
                            continue outer;
                        case 1:
                            sw: switch (await p("a")) {
                                case await p("a"):
                                    log.push("inner");
                                    switch (await p(10)) {
                                        case 10:
                                            await p(10);
                                            break sw;
                                    }
                                    log.push("bad1");
                            }
                            log.push("after-sw");
                            break;
                        case 2:
                            await p(2);
                            break outer;
                        default:
                            log.push("bad2");
                    }
                    log.push("end:" + i);
                }
            }
            await run();
            console.log(log.join(","));
        """)
        self.assertEqual(out, "c0,inner,after-sw,end:1\n")

    def test_return_throw_and_rejection_unwind_finally(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            const rej = (m) => Promise.reject(new Error(m));
            async function run(mode) {
                const log = [];
                try {
                    try {
                        switch (await (mode === "disc" ? rej("disc-err") : p(mode))) {
                            case await (mode === "case" ? rej("case-err") : p("ret")):
                                log.push("ret-case");
                                return await p("returned");
                            case "thr":
                                await p(1);
                                throw new Error("body-err");
                            case "rej":
                                await rej("await-err");
                                break;
                            case "sync-case":
                                return "sync-ret";
                            default:
                                log.push("def");
                        }
                    } finally {
                        log.push("inner-fin:" + await p("ok"));
                    }
                } catch (e) {
                    log.push("catch:" + e.message);
                } finally {
                    log.push("outer-fin");
                }
                return log.join(",");
            }
            console.log(await run("ret"));
            console.log(await run("thr"));
            console.log(await run("rej"));
            console.log(await run("case"));
            console.log(await run("disc"));
            console.log(await run("sync-case"));
            console.log(await run("none"));
        """)
        self.assertEqual(
            out,
            "\n".join([
                "returned",
                "inner-fin:ok,catch:body-err,outer-fin",
                "inner-fin:ok,catch:await-err,outer-fin",
                "inner-fin:ok,catch:case-err,outer-fin",
                "inner-fin:ok,catch:disc-err,outer-fin",
                "sync-ret",
                "def,inner-fin:ok,outer-fin",
            ]) + "\n",
        )

    def test_return_value_after_finally(self):
        out = self.compare("""
            const log = [];
            async function run() {
                try {
                    switch (await Promise.resolve(1)) {
                        case 1:
                            return await Promise.resolve("val");
                    }
                } finally {
                    log.push(await Promise.resolve("fin"));
                }
            }
            const res = await run();
            console.log(res, log.join(","));
        """)
        self.assertEqual(out, "val fin\n")

    def test_lexical_scope_tdz_shadowing_and_closures(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            const x = "outer";
            async function tdzDiscAndCase() {
                try {
                    switch (x) {
                        case await p(x):
                            break;
                        default:
                            let x = "inner";
                    }
                    return "no-error";
                } catch (e) {
                    return e.name;
                }
            }
            async function shadowingAndClosures() {
                const fns = [];
                for (let i = 0; i < 3; i++) {
                    switch (await p(i)) {
                        case 0:
                            const { v } = { v: await p(10 + i) };
                            fns.push(() => v);
                            break;
                        case 1:
                            let y = await p(20);
                            fns.push(() => y);
                        default:
                            if (i === 1) {
                                y += await p(1);
                                fns.push(() => y);
                            } else {
                                fns.push(() => i);
                            }
                    }
                }
                return fns.map((f) => f()).join(",");
            }
            async function outerVisibleInDisc() {
                let captured = "";
                switch (x) {
                    case await p("outer"):
                        const val = await p("shadow");
                        captured = val;
                        break;
                }
                switch (x) {
                    case "outer":
                        const x = await p("inner-shadow");
                        captured += "+" + x;
                        break;
                }
                return captured + ":" + x;
            }
            console.log(await tdzDiscAndCase());
            console.log(await shadowingAndClosures());
            console.log(await outerVisibleInDisc());
        """)
        self.assertEqual(out, "ReferenceError\n10,21,21,2\nshadow+inner-shadow:outer\n")

    def test_empty_switch_and_nested_in_loops_and_for_await(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function* gen() {
                yield 1;
                yield 2;
                yield 3;
            }
            async function run() {
                let ran = 0;
                switch (await p((ran++, 42))) {}
                const out = [];
                for await (const item of gen()) {
                    try {
                        switch (item) {
                            case await p(1):
                                out.push("one");
                                continue;
                            case 2:
                                await p(2);
                                out.push("two");
                                break;
                            case 3:
                                out.push("three");
                                break;
                        }
                        out.push("post:" + item);
                    } finally {
                        out.push("f:" + item);
                    }
                }
                return ran + "|" + out.join(",");
            }
            console.log(await run());
        """)
        self.assertEqual(out, "1|one,f:1,two,post:2,f:2,three,post:3,f:3\n")

    def test_intentional_failure_propagates(self):
        entry = self.root / "fail.test.mjs"
        entry.write_text("""
            import { test, expect } from "vitest";
            async function pick(n) {
                switch (await Promise.resolve(n)) {
                    case await Promise.resolve(1):
                        return await Promise.resolve("one");
                    default:
                        return "other";
                }
            }
            test("passes", async () => {
                expect(await pick(1)).toBe("one");
            });
            test("fails", async () => {
                expect(await pick(2)).toBe("wrong");
            });
        """)
        proc = self.cli(ROOT / "bloodjs", "--test", "--json", entry, status=1)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], data["skipped"]), (1, 1, 0), data)
        self.assertTrue(data["errors"], data)


if __name__ == "__main__":
    unittest.main()
