"""test.globalSetup in the native runner: once per run, around all test files."""

import json
import os
import signal
import subprocess
import time
import unittest

from test_vitest_runtime_config import BIN, Project

READ = """
import {{ inject, test }} from "vitest";
test("{name}", () => {{ console.log(JSON.stringify([inject("root" as never), inject("own" as never), process.env.TRACE])); }});
"""


class GlobalSetup(Project):
    def lines(self, report):
        return [line.split(" > ", 1)[1] for line in report["logs"]]

    def test_named_exports_and_provided_values(self):
        self.write("vitest.config.ts", """
            import { defineConfig } from "vitest/config";
            export default defineConfig({ resolve: { alias: { "@": import.meta.dirname + "/src" } }, test: {
              globalSetup: ["tests/globalSetup.ts"],
              projects: [
                { test: { name: "unit", include: ["src/**/*.test.ts"], exclude: ["src/db/**"], fileParallelism: false } },
                { test: { name: "db", include: ["src/db/**/*.test.ts"], fileParallelism: false } },
              ] } });
        """)
        self.write("src/url.ts", 'export const url = "memory://db";')
        self.write("tests/globalSetup.ts", """
            import type { TestProject } from "vitest/node";
            import { url } from "@/url";
            let ready = false;
            export async function setup(project: TestProject) {
              await new Promise((done) => setTimeout(done, 5));
              const shared = { url }, cyclic: any = { shared, again: shared };
              cyclic.self = cyclic;
              project.provide("db" as never, { cyclic, at: new Date(5), ids: new Map([[1, new Set([2n])]]), none: undefined,
                bytes: new Uint8Array([1, 2]), pattern: /a/gi, zero: -0, error: new RangeError("e"), list: [1, , 3] } as never);
              shared.url += "!"; // The tests see the value at the end of the setup.
              ready = true;
              console.log("setup");
            }
            export async function teardown() { if (!ready) throw Error("lost state"); console.log("teardown"); }
        """)
        for name in ("src/a", "src/db/b"):
            self.write(f"{name}.test.ts", """
                import { expect, inject, test } from "vitest";
                test("values", () => {
                  const db = inject("db" as never) as any;
                  expect(db.cyclic.self).toBe(db.cyclic);
                  expect(db.cyclic.shared).toBe(db.cyclic.again);
                  expect(db.cyclic.shared.url).toBe("memory://db!");
                  expect(db.at).toEqual(new Date(5));
                  expect(db.ids.get(1).has(2n)).toBe(true);
                  expect("none" in db && db.none === undefined).toBe(true);
                  expect([...db.bytes, String(db.pattern), Object.is(db.zero, -0), 1 in db.list]).toEqual([1, 2, "/a/gi", true, false]);
                  expect(db.error).toBeInstanceOf(RangeError);
                  expect(inject("absent" as never)).toBeUndefined();
                  db.cyclic.shared.url = "changed"; // Every file has its own copy.
                });
            """)
        report = self.check(passed=2)
        self.assertEqual(self.lines(report), ["setup", "teardown"])
        self.assertEqual(self.lines(self.check("src/db", passed=1)), ["setup", "teardown"])

    def projects(self):
        self.write("vitest.config.ts", """
            const project = (name) => ({ extends: name !== "c", test: { name, include: [name + "/*.test.ts"], ...(name === "c" ? {} : { globalSetup: `./${name}.ts` }) } });
            export default { test: { globalSetup: ["./root.ts"], projects: ["a", "b", "c"].map(project) } };
        """)
        for name in ("root", "a", "b"):
            key = "root" if name == "root" else "own"
            self.write(f"{name}.ts", f"""
                export default ({{ name, provide }}) => {{
                  process.env.TRACE = (process.env.TRACE ?? "") + "{name[0]}";
                  provide("{key}", "{name}"); console.log("up {name}:" + name);
                  return () => console.log("down {name}");
                }};
            """)
        for name in "abc":
            self.write(f"{name}/x.test.ts", READ.format(name=name))

    def test_projects_follow_vitest(self):
        self.projects()
        self.major(5)
        self.assertEqual(self.lines(self.check("--serial", passed=3)), [
            "up a:a", "up b:b", "up root:", '["root","a","abr"]', '["root","b","abr"]', '["root",null,"abr"]',
            "down root", "down b", "down a"])
        # Only selected projects are set up. The root always is.
        one = ["up a:a", "up root:", '["root","a","ar"]', "down root", "down a"]
        self.assertEqual(self.lines(self.check("a", passed=1)), one)
        self.assertEqual(self.lines(self.check("--vitest-project", "a", passed=1)), one)
        # Until version 5 an extending project repeats the setup of the root.
        self.major(4)
        self.assertEqual(self.lines(self.check("a", passed=1)), [
            "up root:a", "up a:a", "up root:", '["root","a","rar"]', "down root", "down a", "down root"])

    def test_configured_values_take_precedence_by_project(self):
        self.write("vitest.config.ts", """
            export default { test: { globalSetup: "./root.ts", provide: { key: "root" }, env: { MINE: "config" }, projects: [
              { extends: false, test: { name: "a", include: ["a.test.ts"], provide: { key: "own" } } },
              { extends: false, test: { name: "b", include: ["b.test.ts"] } } ] } };
        """)
        self.write("root.ts", 'export const setup = ({ provide }) => { provide("key", "setup"); process.env.MINE = "setup"; };')
        for name, value in (("a", "own"), ("b", "setup")):
            self.write(f"{name}.test.ts", f'import {{ expect, inject, test }} from "vitest"; test("{name}", () => expect([inject("key" as never), process.env.MINE]).toEqual(["{value}", "config"]));')
        self.check(passed=2)

    def test_variables_of_the_configuration_reach_the_setup(self):
        self.write("vitest.config.ts", 'process.env.KEPT = "1"; process.env.GONE = "1"; export default { test: { globalSetup: "./setup.ts", env: { TEST_ENV: "1" } } };')
        self.write("setup.ts", 'const early = process.env.HOST; export default ({ provide }) => { provide("early", early); provide("seen", ["KEPT", "GONE", "TEST_ENV", "HOST"].map((key) => process.env[key] ?? null)); delete process.env.GONE; };')
        self.write("a.test.ts", """
            import { expect, inject, test } from "vitest";
            test("a", () => {
              expect(inject("seen" as never)).toEqual(["1", "1", null, "host"]);
              expect(inject("early" as never)).toBe("host");
              expect(["KEPT", "GONE", "TEST_ENV", "HOST"].map((key) => process.env[key] ?? null)).toEqual(["1", null, "1", null]);
            });
        """)
        self.check(passed=1, HOST="host")

    def fixture(self, second):
        self.write("vitest.config.ts", 'export default { test: { globalSetup: ["./one.ts", "./two.ts"] } }')
        self.write("one.ts", 'export default () => { console.log("up"); return () => console.log("down"); };')
        self.write("two.ts", second)

    def test_failures(self):
        self.write("a.test.ts", 'import { test } from "vitest"; test("a", () => console.log("ran"));')
        for source, message, logs in (
            ('export default () => { throw Error("no database"); };', "Error: no database", ["up", "down"]),
            ('export const setup = async () => { await Promise.reject(Error("late")); };', "Error: late", ["up", "down"]),
            ("export default () => 5;", "Must return a function", ["up", "down"]),
            ("export const other = 1;", "Must export setup, teardown or have a default export", []),
            ("export const setup = 5;", "setup must be a function", []),
            ('throw Error("top level");', "Error: top level", []),
            ('import "./absent";', "./absent", []),
            ('export default ({ provide }) => provide("f", () => {});', 'Cannot provide "f"', ["up", "down"]),
            ("export default (project) => { project.vitest.start(); };", "project.vitest is unsupported", ["up", "down"]),
            ("export default () => new Promise(() => {});", "did not settle", []),
        ):
            with self.subTest(source):
                self.fixture(source)
                report = self.check(failed=1)
                self.assertEqual((report["files"], self.lines(report)[:2]), (0, logs), report)
                self.assertIn(message, report["errors"][0])

    def test_teardown(self):
        self.write("a.test.ts", 'import { test } from "vitest"; test("a", () => { throw Error("broken test"); });')
        self.fixture('export const setup = () => () => console.log("returned"); export const teardown = async () => console.log("named");')
        report = self.check(failed=1)
        self.assertIn("broken test", report["errors"][0])
        self.assertEqual(self.lines(report), ["up", "named", "down"])
        self.write("a.test.ts", 'import { test } from "vitest"; test("a", () => {});')
        self.fixture('export const teardown = () => { throw Error("cannot stop"); };')
        report = self.check(passed=1, failed=1)
        self.assertIn("Error: cannot stop", report["errors"][0])
        self.assertEqual(self.lines(report), ["up"])  # Vitest stops at the first failure, too.

    def test_async_context(self):
        self.write("vitest.config.ts", 'export default { test: { globalSetup: "./setup.ts" } };')
        self.write("helper.ts", "export const pause = async () => { await null; await new Promise((r) => setTimeout(r, 1)); };")
        self.write("setup.ts", """
            import { AsyncLocalStorage } from "node:async_hooks";
            import { pause } from "./helper";
            const storage = new AsyncLocalStorage();
            const inside = (value) => storage.run(value, async () => { await pause(); return storage.getStore(); });
            export default async function ({ provide }) {
              await pause();
              provide("value", [storage.getStore() ?? null, await inside(4)]);
              return async () => { await pause(); throw Error("teardown saw " + await inside(5)); };
            }
        """)
        self.write("a.test.ts", """
            import { expect, inject, it } from "vitest";
            it("value", () => expect(inject("value")).toEqual([null, 4]));
        """)
        report = self.check(passed=1, failed=1)
        self.assertIn("teardown saw 5", str(report["errors"]))

    def test_module_forms(self):
        self.write("vitest.config.ts", 'export default { test: { globalSetup: "./setup.ts" } }')
        self.write("dynamic.ts", "export const value = 2;")
        self.write("setup.ts", """
            import path from "node:path";
            const first = await Promise.resolve(1);
            export default async (project) => {
              const { value } = await import("./dynamic");
              project.provide("list", [first, value, path.basename(__filename), project.config.root === process.cwd()]);
              setInterval(() => {}, 1000); // Must not keep the run waiting.
            };
        """)
        self.write("a.test.ts", 'import { expect, inject, test } from "vitest"; test("a", () => expect(inject("list" as never)).toEqual([1, 2, "setup.ts", true]));')
        self.check(passed=1)
        for option in ("isolate: false", "pool: 'vmThreads'"):
            self.write("vitest.config.ts", f'export default {{ test: {{ globalSetup: "./setup.ts", {option} }} }}')
            self.write("b.test.ts", (self.root / "a.test.ts").read_text())
            self.check(passed=2)

    def test_doctor_does_not_run_it(self):
        self.write("package.json", '{"scripts": {"test": "vitest run"}}')
        self.write("a.test.ts", 'import { test } from "vitest"; test("a", () => {});')
        self.fixture('throw Error("doctor ran a setup")')
        predicted = self.doctor()
        self.assertEqual(predicted["native"][0]["status"], "supported", predicted)
        self.assertIn("test.globalSetup", {o.get("option") for o in predicted["supported_options"]})

    def test_watch_session(self):
        self.write("vitest.config.ts", 'export default { test: { globalSetup: "./setup.ts" } }')
        self.write("setup.ts", """
            let runs = 0;
            export default (project) => {
              project.provide("runs", runs);
              project.onTestsRerun(() => project.provide("runs", ++runs));
              console.log("up");
              return () => console.log("down");
            };
        """)
        source = 'import { inject, test } from "vitest"; test("a", () => { console.log("run " + inject("runs" as never)); });'
        self.write("a.test.ts", source)
        proc = subprocess.Popen([BIN, "--framework", "vitest", "--watch", "--json"], cwd=self.root, env=self.env(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(proc.kill)

        def logs():
            return self.lines(json.loads(proc.stdout.readline()))

        self.assertEqual(logs(), ["up", "run 0"])
        for runs in (1, 2):
            temporary = self.write("a.tmp", source + "\n" * runs)
            os.replace(temporary, self.root / "a.test.ts")
            self.assertEqual(logs(), [f"run {runs}"])
        # A new configuration starts over.
        temporary = self.write("config.tmp", 'export default { test: { globalSetup: "./setup.ts", env: { A: "1" } } }')
        os.replace(temporary, self.root / "vitest.config.ts")
        self.assertEqual(logs(), ["down", "up", "run 0"])
        time.sleep(0.1)
        proc.send_signal(signal.SIGINT)
        _, stderr = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 128 + signal.SIGINT, stderr)
        self.assertIn("down", stderr)


if __name__ == "__main__":
    unittest.main()
