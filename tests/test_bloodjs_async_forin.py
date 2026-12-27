"""Differential tests for for...in loops inside async functions."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class AsyncForInTests(unittest.TestCase):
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
            'test("async for...in", async () => {\n'
            + source
            + "\n});\n"
        )
        self.entry.write_text(wrapped)
        blood_proc = self.cli(ROOT / "bloodjs", "--test", "--json", self.entry)
        blood_data = json.loads(blood_proc.stdout)
        self.assertEqual(
            (blood_data["engine"], blood_data["passed"], blood_data["failed"], blood_data["skipped"]),
            ("bloodjs", 1, 0, 0),
            blood_data,
        )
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

    def test_basic_order_nullish_and_await_in_target_and_body(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function keysOf(target) {
                const keys = [];
                for (const k in await p(target)) {
                    keys.push(await p(k));
                }
                return keys.join(",");
            }
            const nullProto = Object.create(null);
            nullProto.z = 1;
            nullProto.a = 2;
            console.log(await keysOf({ b: 1, "2": 2, a: 3, "0": 4 }));
            console.log(await keysOf(null));
            console.log(await keysOf(undefined));
            console.log(await keysOf({}));
            console.log(await keysOf(nullProto));
            console.log(await keysOf(["x", "y"]));
            console.log(await keysOf("hi"));
        """)
        self.assertEqual(out, "0,2,b,a\n\n\n\nz,a\n0,1\n0,1\n")

    def test_prototype_chain_shadowing_and_non_enumerable(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function run() {
                const grand = { g: 1, shadowed: 2 };
                Object.defineProperty(grand, "gHidden", { value: 3, enumerable: false });
                const parent = Object.create(grand);
                parent.p = 4;
                Object.defineProperty(parent, "shadowed", { value: 5, enumerable: false });
                Object.defineProperty(parent, "pHidden", { value: 6, enumerable: false });
                const child = Object.create(parent);
                child.c = 7;
                Object.defineProperty(child, "p", { value: 8, enumerable: false });
                child[Symbol("sym")] = 9;
                Object.defineProperty(child, "hidden", { value: 10, enumerable: false });

                const out = [];
                for (const k in await p(child)) {
                    out.push(await p(k));
                }
                class Base { constructor() { this.b = 1; } }
                class Sub extends Base { constructor() { super(); this.s = 2; } }
                const subKeys = [];
                for (const k in await p(new Sub())) {
                    subKeys.push(await p(k));
                }
                return out.join(",") + "|" + subKeys.join(",");
            }
            console.log(await run());
        """)
        self.assertEqual(out, "c,g|b,s\n")

    def test_binding_forms_and_per_iteration_closures(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function run() {
                const obj = { a: 1, b: 2, c: 3 };

                const constFns = [];
                for (const k in obj) {
                    await p(k);
                    constFns.push(() => k);
                }

                const letFns = [];
                for (let k in obj) {
                    if (k === "b") k = "B";
                    await p(k);
                    letFns.push(() => k);
                }

                const varFns = [];
                for (var vk in obj) {
                    await p(vk);
                    varFns.push(() => vk);
                }

                let existing = "";
                const existingLog = [];
                for (existing in await p(obj)) {
                    existingLog.push(await p(existing));
                }

                const chars = [];
                for (const [ch] in { ab: 1, cd: 2 }) {
                    chars.push(await p(ch));
                }

                console.log(constFns.map((f) => f()).join(","));
                console.log(letFns.map((f) => f()).join(","));
                console.log(varFns.map((f) => f()).join(","));
                console.log(existingLog.join(","), existing);
                console.log(chars.join(","));
            }
            await run();
        """)
        self.assertEqual(out, "a,b,c\na,B,c\nc,c,c\na,b,c c\na,c\n")

    def test_proxy_ownkeys_descriptors_and_trap_errors(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function run() {
                const target = { a: 1, b: 2 };
                const seen = [];
                let flip = false;
                const proxy = new Proxy(target, {
                    ownKeys() {
                        seen.push("ownKeys");
                        return ["b", "a", "hidden"];
                    },
                    getOwnPropertyDescriptor(t, key) {
                        seen.push("desc:" + key);
                        if (key === "hidden" || (flip && key === "a")) {
                            return { value: 3, enumerable: false, configurable: true };
                        }
                        return Object.getOwnPropertyDescriptor(t, key);
                    },
                });
                const keys = [];
                for (const k in await p(proxy)) {
                    keys.push(await p(k));
                    if (k === "b") flip = true;
                }

                const log = [];
                const throwingKeys = new Proxy({}, {
                    ownKeys() { throw new Error("ownKeys-boom"); },
                });
                try {
                    try {
                        for (const k in throwingKeys) { log.push(await p(k)); }
                    } finally {
                        log.push("fin1:" + await p("ok"));
                    }
                } catch (e) {
                    log.push("catch1:" + e.message);
                }

                const throwingDesc = new Proxy({ a: 1, b: 2 }, {
                    ownKeys() { return ["a", "b"]; },
                    getOwnPropertyDescriptor(t, key) {
                        if (key === "b") throw new Error("desc-boom");
                        return Object.getOwnPropertyDescriptor(t, key);
                    },
                });
                try {
                    try {
                        for (const k in throwingDesc) { log.push(await p(k)); }
                    } finally {
                        log.push("fin2:" + await p("ok"));
                    }
                } catch (e) {
                    log.push("catch2:" + e.message);
                }

                console.log(keys.join(","));
                console.log(seen.join(","));
                console.log(log.join(","));
            }
            await run();
        """)
        self.assertEqual(
            out,
            "b\nownKeys,desc:b,desc:a,desc:hidden\nfin1:ok,catch1:ownKeys-boom,a,fin2:ok,catch2:desc-boom\n",
        )

    def test_mutation_delete_and_add_during_iteration(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function run() {
                const obj = { a: 1, b: 2, c: 3, d: 4 };
                const keys = [];
                for (const k in obj) {
                    keys.push(await p(k));
                    if (k === "a") {
                        delete obj.b;
                        obj.e = 5;
                    }
                }

                const proto = { p1: 1, p2: 2 };
                const child = Object.create(proto);
                child.a = 1;
                const ckeys = [];
                for (const k in child) {
                    ckeys.push(await p(k));
                    if (k === "a") {
                        delete proto.p1;
                        proto.p3 = 3;
                    }
                }

                const shadowProto = { a: 99, b: 2 };
                const shadowChild = Object.create(shadowProto);
                shadowChild.first = 1;
                shadowChild.a = 10;
                const skeys = [];
                for (const k in shadowChild) {
                    skeys.push(await p(k));
                    if (k === "first") delete shadowChild.a;
                }

                console.log(keys.join(","));
                console.log(ckeys.join(","));
                console.log(skeys.join(","));
            }
            await run();
        """)
        self.assertEqual(out, "a,c,d\na,p2\nfirst,a,b\n")

    def test_break_continue_labeled_and_nested(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function run() {
                const log = [];
                const outerObj = { x: 1, y: 2, z: 3 };
                const innerObj = { a: 1, b: 2, c: 3 };
                outer: for (const ok in outerObj) {
                    if (ok === "z") {
                        await p(ok);
                        break outer;
                    }
                    for (const ik in innerObj) {
                        if (ik === "a") {
                            await p(ik);
                            continue;
                        }
                        if (ok === "y" && ik === "b") {
                            await p(ik);
                            continue outer;
                        }
                        if (ok === "x" && ik === "c") {
                            await p(ik);
                            break;
                        }
                        log.push(ok + ":" + ik);
                    }
                    log.push("after:" + ok);
                }
                return log.join(",");
            }
            console.log(await run());
        """)
        self.assertEqual(out, "x:b,after:x\n")

    def test_nested_in_for_await_with_finally(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            async function* gen() {
                yield { a: 1, b: 2 };
                yield { c: 3, d: 4 };
            }
            async function run() {
                const out = [];
                for await (const item of gen()) {
                    try {
                        for (const k in item) {
                            out.push(await p(k));
                            if (k === "a") break;
                        }
                    } finally {
                        out.push("fin");
                    }
                }
                return out.join(",");
            }
            console.log(await run());
        """)
        self.assertEqual(out, "a,fin,c,d,fin\n")

    def test_return_throw_rejection_and_try_finally_unwind(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            const rej = (m) => Promise.reject(new Error(m));
            async function run(mode) {
                const log = [];
                try {
                    try {
                        for (const k in await (mode === "target" ? rej("target-err") : p({ a: 1, b: 2 }))) {
                            log.push(k);
                            if (mode === "ret") return await p("ret:" + k);
                            if (mode === "thr") { await p(1); throw new Error("body-err"); }
                            if (mode === "rej") await rej("await-err");
                            if (mode === "brk") break;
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
            console.log(await run("target"));
            console.log(await run("brk"));
        """)
        self.assertEqual(
            out,
            "\n".join([
                "ret:a",
                "a,inner-fin:ok,catch:body-err,outer-fin",
                "a,inner-fin:ok,catch:await-err,outer-fin",
                "inner-fin:ok,catch:target-err,outer-fin",
                "a,inner-fin:ok,outer-fin",
            ]) + "\n",
        )

    def test_return_value_preserved_after_finally(self):
        out = self.compare("""
            const log = [];
            async function run() {
                try {
                    for (const k in { first: 1, second: 2 }) {
                        return await Promise.resolve(k);
                    }
                } finally {
                    log.push(await Promise.resolve("fin"));
                }
            }
            const value = await run();
            console.log(value, log.join(","));
        """)
        self.assertEqual(out, "first fin\n")

    def test_tdz_in_header_and_body_without_await(self):
        out = self.compare("""
            const p = (v) => Promise.resolve(v);
            const k = { a: 1, b: 2 };
            async function tdzHeader() {
                try {
                    for (const k in await p(k)) {
                        return k;
                    }
                    return "no-error";
                } catch (e) {
                    return e.name;
                }
            }
            async function awaitOnlyInTarget() {
                const seen = [];
                for (const key in await p({ m: 1, n: 2 })) {
                    seen.push(key);
                }
                return seen.join(",");
            }
            console.log(await tdzHeader());
            console.log(await awaitOnlyInTarget());
        """)
        self.assertEqual(out, "ReferenceError\nm,n\n")

    def test_intentional_failure_propagates(self):
        entry = self.root / "fail.test.mjs"
        entry.write_text("""
            import { test, expect } from "vitest";
            async function collect(obj) {
                const keys = [];
                for (const k in obj) {
                    keys.push(await Promise.resolve(k));
                }
                return keys;
            }
            test("passes", async () => {
                expect(await collect({ a: 1, b: 2 })).toEqual(["a", "b"]);
            });
            test("fails", async () => {
                expect(await collect({ a: 1, b: 2 })).toEqual(["wrong"]);
            });
        """)
        proc = self.cli(ROOT / "bloodjs", "--test", "--json", entry, status=1)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], data["skipped"]), (1, 1, 0), data)
        self.assertTrue(data["errors"], data)


if __name__ == "__main__":
    unittest.main()
