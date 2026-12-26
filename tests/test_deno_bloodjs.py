"""Deno's serial subset in both BloodJS entry points, with no executable lookup."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class DenoBloodJS(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="deno pure # ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "example_test.ts"

    def run_file(self, counts, *, modes=("blood", "test"), match=""):
        for mode in modes:
            with self.subTest(mode=mode):
                name = "bloodjs" if mode == "test" else "bloodtest"
                args = [ROOT / name, "--" + mode, "--serial", "--json"]
                if match:
                    args += ["-t", match]
                proc = subprocess.run(
                    [*args, self.case], cwd=self.root, stdin=subprocess.DEVNULL,
                    env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                    text=True, capture_output=True, check=False, timeout=15,
                )
                self.assertEqual(proc.returncode, int(counts[1] > 0), proc)
                r = json.loads(proc.stdout)
                self.assertEqual(r["engine"], "blood" if mode == "native" else "bloodjs", r)
                self.assertEqual(r["files"], 1)
                self.assertEqual(tuple(r[k] for k in ("passed", "failed", "skipped")), counts, r)
                self.assertEqual(bool(r["errors"]), bool(counts[1]), r)
                self.assertNotIn("jsc_files", r)
                if mode != "native":
                    self.assertNotIn("compiled", r)
        return r

    def test_registration_steps_origin_and_true_negative_repair(self):
        self.case.write_text("""
        import { add } from "./math.ts";
        import { strictEqual as eq } from "node:assert/strict";
        const { test } = Deno;
        test("root", async (t) => {
          eq(t.origin, import.meta.url);
          eq(t.parent, undefined);
          const ok = await t.step("outer", async (s) => {
            eq(s.parent, t);
            await s.step({ name:"inner", fn(child) {
              eq(child.parent.name, "outer");
              eq(add(1,2), 3, "check sum");
            }});
          });
          console.log(ok);
          eq(await t.step({ name:"ignored", ignore:true, fn(){ throw Error("not called") } }), false);
        });
        Deno.test(function named(t) { eq(t.name, "named"); });
        Deno.test({name:"object", fn(t){eq(t.name,"object")}});
        Deno.test("split", {ignore:false}, t => eq(t.name,"split"));
        Deno.test({name:"more"}, t => eq(t.name,"more"));
        Deno.test.ignore("later", () => { throw Error("not called") });
        """)
        untouched = self.case.read_bytes()
        dependency = self.root / "math.ts"
        for op in ("+", "-", "+"):
            dependency.write_text(f"export const add = (a:number, b:number) => a {op} b;")
            bad = op == "-"
            r = self.run_file((4, 3, 2) if bad else (7, 0, 2), modes=("native", "blood", "test"))
            self.assertEqual(r["logs"], [f'{self.case} > {"false" if bad else "true"}'])
            self.assertEqual(untouched, self.case.read_bytes())
            if bad:
                self.assertIn("root > outer > inner:", r["errors"][0])
                self.assertIn("check sum", r["errors"][0])
        # Filtering is a bloodtest CLI option, not a standalone bloodjs flag.
        self.run_file((1, 0, 5), modes=("native", "blood"), match="named")

    def test_hooks_order_and_cleanup_after_error(self):
        self.case.write_text("""
        const log: string[] = [];
        let attempt = 0;
        Deno.test.beforeAll(() => log.push("all"));
        Deno.test.beforeEach(() => {
          attempt++;
          if (attempt === 1) throw Error("before");
          log.push("ready");
        });
        Deno.test.afterEach(() => log.push("last"));
        Deno.test.afterEach(() => log.push("first"));
        Deno.test.afterAll(() => log.push("done"));
        Deno.test("one", () => log.push("never"));
        Deno.test("two", () => log.push("body"));
        globalThis.onunload = () => console.log(log.join(","));
        """)
        r = self.run_file((1, 1, 0), modes=("native", "blood", "test"))
        self.assertIn("before", r["errors"][0])
        self.assertEqual(r["logs"], [f"{self.case} > all,first,last,ready,body,first,last,done"])

    def test_table_context_filter_and_repeat(self):
        self.case.write_text("""
        Deno.test.each([[1, 2], [3, 4]])("row %# %i+%d", (a,b,t) => console.log(t.name));
        Deno.test.each([{n:{v:"x"}}, {n:{v:"y"}}])("$n.v", (row,t) => {
          if (t.name !== row.n.v) throw Error("title");
        });
        Deno.test.ignore.each([1, 2])("ignored %i", () => {throw Error("ignored")});
        let tries = 0;
        Deno.test("retry", { retry: 1, repeats: 1 }, () => {
          tries++;
          if (tries % 2 === 1) throw Error("retry me");
        });
        Deno.test.afterAll(() => { if (tries !== 4) throw Error("wrong attempts") });
        """)
        r = self.run_file((5, 0, 2), modes=("native", "blood", "test"))
        self.assertEqual([x.split(" > ")[1] for x in r["logs"][:2]], ["row 0 1+2", "row 1 3+4"])
        self.case.write_text("""
        Deno.test("plain", () => {});
        Deno.test.only("focus", () => {});
        """)
        self.run_file((1, 1, 1))
        self.run_file((1, 0, 1), modes=("native", "blood"), match="plain")

    def test_nested_rejections_not_hidden(self):
        self.case.write_text("""
        Deno.test("outer", t => t.step("inner", () => Promise.reject(new Error("not ok"))));
        Deno.test("then", () => Promise.resolve(1));
        """)
        r = self.run_file((1, 2, 0), modes=("native", "blood", "test"))
        self.assertIn("outer > inner:", r["errors"][0])
        self.assertIn("not ok", r["errors"][0])
        self.assertNotIn("Unsupported", "\n".join(r["errors"]))

    def test_no_retry_on_another_engine(self):
        for source, expected in (
            ('Deno.test("time", {timeout:20}, () => {})', "timeout"),
            ('Deno.test("denied", {permissions:"none"}, () => {})', "permissions"),
            ('Deno.test("detached", t => { t.step("lost", () => {}); })', "await t.step"),
            ('Deno.test("later", () => { Deno.test("nested", () => {}) })', "after collection"),
            ('Deno.test("bad", t => t.step("then", () => ({then(){}})))', "thenable"),
        ):
            with self.subTest(source=source):
                self.case.write_text(source)
                r = self.run_file((0, 2 if "thenable" in expected else 1, 0))
                self.assertIn(expected, "\n".join(r["errors"]))


if __name__ == "__main__":
    unittest.main()
