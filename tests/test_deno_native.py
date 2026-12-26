"""Deno's file-scoped test API without an external runtime or project script."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class NativeDeno(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="deno # ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def check(self, source, counts, *flags, other=None, repeat=1):
        files = []
        for i, body in enumerate([source] + (other or [])):
            path = self.root / f"{i}_test.ts"
            path.write_text(body)
            files.append(path.name)
        proc = subprocess.run(
            [BIN, "--native", "--json", "--serial", *flags, *files],
            cwd=self.root, env=self.env, input="\n" * repeat if "--stdin" in flags else "",
            capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, int(counts[1] > 0), proc)
        lines = proc.stdout.splitlines()
        self.assertEqual(len(lines), repeat, proc)
        for line in lines:
            r = json.loads(line)
            self.assertEqual((r["engine"], r["files"]), ("blood", len(files)), r)
            self.assertEqual((r["passed"], r["failed"], r["skipped"]), counts, r)
            self.assertEqual(bool(r["errors"]), bool(counts[1]), r)
        return "\n".join(r["errors"]), [x.split(" > ", 1)[1] for x in r["logs"]]

    def test_context_overloads_steps_and_identity(self):
        source = """
        import { strictEqual as eq } from "node:assert/strict";
        const { test } = Deno;
        Deno.test(function named(t) { eq(t.name, "named") });
        test({ ignore: false }, function split(t) { eq(t.name, "split") });
        test({ name: "opts", fn(t) { eq(t.name, "opts") } });
        test("root", { sanitizeOps: true }, async t => {
          eq(t.origin, import.meta.url);
          eq(t.parent, undefined);
          eq(Object.prototype.toString.call(t), "[object TestContext]");
          eq(await t.step(function simple(s) {
            eq(s.name, "simple"); eq(s.parent, t); eq(s.origin, t.origin);
          }), true);
          eq(await t.step({ name: "skip", ignore: true, fn() { throw Error("ignored") } }), false);
          eq(await t.step({ name: "branch", async fn(s) {
            eq(await s.step("nested", async child => {
              await Promise.resolve();
              eq(child.parent, s); eq(child.parent.parent, t);
            }), true);
          } }), true);
        });
        """
        for flags in ((), ("--stdin",), ("--stdin", "--hot")):
            with self.subTest(flags=flags):
                self.check(source, (7, 0, 1), *flags, repeat=2 if flags else 1)

    def test_failure_is_a_result_and_fails_all_ancestors(self):
        errors, logs = self.check("""
        Deno.test("root", async t => {
          const ok = await t.step("branch", async s => {
            console.log("inner", await s.step("leaf", async () => { throw Error("bad value") }));
          });
          console.log("branch", ok);
          await t.step("survivor", () => {});
        });
        Deno.test("next", () => console.log("continued"));
        """, (2, 3, 0))
        self.assertIn("root > branch > leaf: Error: bad value", errors)
        self.assertIn("root > branch: Error: 1 test step failed", errors)
        self.assertIn("root: Error: 1 test step failed", errors)
        self.assertEqual(logs, ["inner false", "branch false", "continued"])

    def test_incomplete_and_overlapping_steps(self):
        errors, logs = self.check("""
        Deno.test("unawaited", t => { t.step("fast", () => {}); });
        Deno.test("detached", async t => { t.step("fast", () => {}); await 0; });
        Deno.test("racing", async t => {
          const a = t.step("running", async () => { await 0 });
          console.log(await t.step("second", () => { throw Error("not called") }));
          await a;
        });
        Deno.test("parallel", { sanitizeExit: false }, async t => {
          await Promise.all([t.step("one", () => {}), t.step("two", () => {})]);
        });
        """, (5, 5, 0))
        self.assertIn("unawaited > fast", errors)
        self.assertIn("steps were still running", errors)
        self.assertIn("sanitizers", errors)
        self.assertNotIn("not called", errors)
        self.assertEqual(logs, ["false"])

    def test_registration_is_closed_even_inside_hooks(self):
        errors, _ = self.check("""
        Deno.test("nested", () => Deno.test("no", () => {}));
        Deno.test("bad hook", () => Deno.test.beforeAll(() => {}));
        """, (0, 2, 0))
        self.assertIn("after collection", errors)
        self.assertIn("t.step", errors)

    def test_file_hooks_unwind_and_reset(self):
        source = """
        Deno.test.beforeAll(async () => { await 0; console.log("setup") });
        Deno.test.beforeEach(() => console.log("before"));
        Deno.test.afterEach(() => console.log("last"));
        Deno.test.afterEach(async () => { await 0; console.log("first") });
        Deno.test.afterAll(() => console.log("end"));
        Deno.test.ignore("later", () => { throw Error("ignored") });
        Deno.test("body", t => t.step("step", () => console.log(t.origin)));
        Deno.test.beforeEach(() => {
          console.log("ready"); return () => { throw Error("not a Deno hook") };
        });
        """
        _, logs = self.check(source, (3, 0, 1), "--no-isolate", other=[
            'Deno.test("other", t => console.log(t.origin))',
        ])
        self.assertEqual(logs, [
            "setup", "before", "ready", (self.root / "0_test.ts").as_uri(),
            "first", "last", "end", (self.root / "1_test.ts").as_uri(),
        ])

    def test_file_and_case_hook_failures(self):
        errors, logs = self.check("""
        Deno.test.beforeAll(() => { throw Error("setup") });
        Deno.test.beforeAll(() => { throw Error("not run") });
        Deno.test.afterAll(() => console.log("teardown"));
        Deno.test("never", () => { throw Error("not run") });
        """, (0, 1, 1))
        self.assertEqual(logs, ["teardown"])
        self.assertIn("setup", errors)
        self.assertNotIn("not run", errors)
        errors, logs = self.check("""
        let n = 0;
        Deno.test.beforeEach(() => { if (!n++) throw Error("before") });
        Deno.test.afterEach(() => console.log("last"));
        Deno.test.afterEach(() => { if (n === 2) throw Error("after") });
        Deno.test("a", () => console.log("never"));
        Deno.test("b", () => console.log("body"));
        Deno.test("c", () => console.log("next"));
        Deno.test.afterAll(() => { throw Error("end") });
        """, (1, 3, 0))
        self.assertEqual(logs, ["last", "body", "next", "last"])
        for message in ("before", "after", "end"):
            self.assertIn("Error: " + message, errors)

    def test_each_filter_and_only(self):
        source = """
        Deno.test.each([[1, 2, 3], [3, 4, 7]])("sum %# %d+%i=%s", (a,b,c,t) => {
          if (a+b !== c) throw Error("addition");
          console.log(t.name);
        });
        Deno.test.each([{ user: {name: "Ada"} }])("hello $user.name %%", (row,t) => console.log(t.name));
        Deno.test.ignore.each([1, 2])("ignored %d", () => { throw Error("ignored") });
        """
        _, logs = self.check(source, (3, 0, 2))
        self.assertEqual(logs, ["sum 0 1+2=3", "sum 1 3+4=7", "hello Ada %"])
        self.check(source, (1, 0, 4), "-t", "1+2")
        errors, logs = self.check(source + """
        Deno.test.only("focus", () => console.log("only"));
        Deno.test({name:"also", only:true, fn() { console.log("also") }});
        """, (2, 1, 5))
        self.assertIn("only", errors)
        self.assertEqual(logs, ["only", "also"])
        self.check(source + 'Deno.test.only("focus", () => {});', (1, 0, 5), "-t", "1+2")

    def test_retry_repeats_and_timeout(self):
        errors, logs = self.check("""
        let attempt = 0;
        Deno.test("flaky", {retry:1, repeats:1}, () => {
          if (++attempt % 2) throw Error("retry")
        });
        Deno.test("bounded", {timeout:500, sanitizeOps:true}, t => t.step("child", () => {}));
        Deno.test("deadline", {timeout:10}, () => new Promise(() => {}));
        Deno.test("alive", () => console.log(attempt));
        """, (4, 1, 0))
        self.assertIn("Timed out after 10ms", errors)
        self.assertEqual(logs[-1], "4")

    def test_sanitized_timers_and_no_permissions(self):
        errors, _ = self.check("""
        Deno.test.sanitizer({ops:true});
        Deno.test("leak", () => { setInterval(() => {}, 6000) });
        Deno.test("clean", () => { const id = setTimeout(() => {}, 6000); clearTimeout(id); });
        Deno.test("exit", () => Deno.exit(0));
        Deno.test("secret", () => Deno.env.get("HOME"));
        """, (1, 3, 0))
        for message in ("leak", "timer", "exit", "Deno.env"):
            self.assertIn(message, errors)

    def test_denoland_inspection_and_locale(self):
        self.check(r"""
        import { strictEqual as eq } from "node:assert/strict";
        Deno.test("labels", () => {
          eq(Deno.inspect(-0), "-0");
          eq(Deno.inspect(2n), "2n");
          eq(Deno.inspect({key:[1, undefined, "a"]}), '{ key: [ 1, undefined, "a" ] }');
          eq(Deno.inspect(new Map([[1, "b"]])), 'Map(1) { 1 => "b" }');
          eq(Deno.inspect({z:2,a:1}, {sorted:true, compact:false, trailingComma:true}),
             "{\n  a: 1,\n  z: 2,\n}");
          const cycle = {}; cycle.self = cycle;
          eq(Deno.inspect(cycle), "<ref *1> { self: [Circular *1] }");
          const custom = { [Symbol.for("Deno.customInspect")](inspect) {
            return "container " + inspect([1, 2]);
          }};
          eq(Deno.inspect(custom), "container [ 1, 2 ]");
          let calls = 0;
          eq(Deno.inspect({ get sample() { calls++; return 42; } }), "{ sample: [Getter] }");
          eq(calls, 0);
          eq(navigator.language, Intl.NumberFormat().resolvedOptions().locale);
          eq(navigator.languages[0], navigator.language);
        });
        """, (1, 0, 0))

    def test_worker_lifecycle_is_per_file(self):
        source = """
        const order = [];
        const removed = () => { throw Error("removed") };
        addEventListener("load", removed);
        removeEventListener("load", removed);
        addEventListener("load", e => order.push(e.type));
        globalThis.onload = () => Deno.test("late", () => order.push("late"));
        Deno.test.beforeAll(() => order.push("setup"));
        Deno.test("main", () => order.push("main"));
        Deno.test.afterAll(() => order.push("done"));
        addEventListener("beforeunload", e => {
          e.preventDefault();
          if (!e.defaultPrevented) throw Error("not cancelable");
          order.push(e.type);
        });
        addEventListener("unload", e => order.push(e.type), { once: true });
        globalThis.onunload = () => console.log(order.join(","));
        """
        for flags in ((), ("--stdin", "--hot"), ("--no-isolate",)):
            with self.subTest(flags=flags):
                shared = "--no-isolate" in flags
                _, logs = self.check(
                    source, (3 if shared else 2, 0, 0), *flags,
                    other=['Deno.test("other", () => {});'] if shared else [],
                    repeat=2 if "--hot" in flags else 1,
                )
                self.assertEqual(logs, ["load,setup,main,late,done,beforeunload,unload"])
        errors, _ = self.check("""
        Deno.test("body", () => {});
        globalThis.onunload = () => { throw Error("unfinished cleanup") };
        """, (1, 1, 0))
        self.assertIn("unfinished cleanup", errors)

    def test_explicit_framework_and_no_global_leak(self):
        self.check('const { test } = Deno; test("ok", () => {});', (1, 0, 0), "--framework=deno")
        self.check('test("ordinary", () => { if ("Deno" in globalThis) throw Error("leak") });', (1, 0, 0))


if __name__ == "__main__":
    unittest.main()
