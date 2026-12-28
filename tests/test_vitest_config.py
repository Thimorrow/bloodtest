"""Native runs with a static Vitest configuration. No Vitest, Node or Bun is used."""

import json
import os
import select
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

ALIAS = """
import { defineConfig } from "vitest/config";
import path from "node:path";
export default defineConfig({
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  test: { globals: true, setupFiles: ["./setup/first.ts", "setup/second"], env: { API: "local" } },
});
"""


class VitestConfig(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood vitest ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.home = Path(tmp.name) / "home"
        self.root.mkdir()
        self.home.mkdir()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def env(self, **extra):
        # Neither a runner nor a runtime can be found, and nothing is inherited.
        return {"PATH": str(self.home), "HOME": str(self.home), "XDG_CACHE_HOME": str(self.home), **extra}

    def run_cli(self, *args, config="vitest.config.ts", cwd=None, **extra):
        time.sleep(0.05)  # Files changed just before a build are not cached.
        proc = subprocess.run(
            [BIN, "--config", config, "--json", *args],
            cwd=cwd or self.root,
            env=self.env(**extra),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertTrue(proc.stdout, proc)
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "blood", report)
        self.assertEqual(proc.returncode, int(report["failed"] > 0), proc)
        report["stderr"] = proc.stderr
        return report

    def check(self, *args, passed=0, failed=0, skipped=0, **options):
        report = self.run_cli(*args, **options)
        counts = (report["passed"], report["failed"], report["skipped"])
        self.assertEqual(counts, (passed, failed, skipped), report)
        return report

    def refuse(self, source, *messages, args=(), **options):
        """The run fails before any test or setup file can log a line."""
        if source is not None:
            self.write("vitest.config.ts", source)
        report = self.run_cli(*args, **options)
        self.assertEqual((report["passed"], report["failed"], report["files"]), (0, 1, 0), report)
        self.assertEqual(report["logs"], [], report)
        for message in messages:
            self.assertIn(message, report["errors"][0])

    def logs(self, report):
        return [line.split(" > ", 1)[1] for line in report["logs"]]

    def project(self):
        self.write("vitest.config.ts", ALIAS)
        self.write("src/log.ts", "export const log: string[] = [];")
        self.write("src/math.ts", "export const twice = (n: number): number => n * 2;")
        self.write("setup/helper.ts", 'import { log } from "@/log"; log.push("helper");')
        self.write(
            "setup/first.ts",
            """
            import "./helper";
            import { log } from "@/log";
            log.push("first");
            beforeAll(() => { log.push("first all"); });
            beforeEach(() => { log.push("first each"); return () => { log.push("first cleanup"); }; });
            afterEach(() => { log.push("first after"); });
            afterAll(() => { console.log(log.join(",")); });
            """,
        )
        self.write(
            "setup/second.ts",
            """
            import { afterEach, beforeEach } from "vitest";
            import { log } from "../src/log";
            log.push("second");
            beforeEach(() => { log.push("second each"); });
            afterEach(() => { log.push("second after"); });
            """,
        )
        self.write(
            "math.test.ts",
            """
            import { log } from "@/log";
            import { twice } from "@/math";
            log.push("file");
            afterEach(() => { log.push("own after"); });
            test("twice", () => {
              log.push("test");
              expect(twice(3)).toBe(6);
              expect(process.env.API).toBe("local");
              expect(import.meta.env.API).toBe("local");
              expect(import.meta.env.DEV).toBe(true);
            });
            """,
        )

    ORDER = (
        "helper,first,second,file,first all,first each,second each,test,"
        "own after,second after,first after,first cleanup"
    )

    def test_setup_order_mutation_and_repair(self):
        self.project()
        self.assertEqual(self.logs(self.check(passed=1)), [self.ORDER])
        math = self.root / "src/math.ts"
        good = math.read_text()
        math.write_text(good.replace("* 2", "* 3"))
        report = self.check(failed=1)
        self.assertIn("expected 9 toBe 6", report["errors"][0])
        math.write_text(good)
        self.assertEqual(self.logs(self.check(passed=1)), [self.ORDER])
        # The same order without bundles and in a persistent session.
        self.write("math.test.ts", (self.root / "math.test.ts").read_text() + "\n__dirname;")
        self.assertEqual(self.logs(self.check(passed=1)), [self.ORDER])
        proc = subprocess.run(
            [BIN, "--config=vitest.config.ts", "--json", "--stdin"],
            cwd=self.root, env=self.env(), input="\n\n", capture_output=True, text=True, timeout=30, check=False,
        )
        reports = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([self.logs(r) for r in reports], [[self.ORDER]] * 2, proc)

    def test_every_file_gets_its_own_setup(self):
        self.write("vitest.config.mjs", 'export default { test: { setupFiles: "./setup.js" } }')
        self.write("count.js", "export const state = { runs: 0 };")
        self.write(
            "setup.js",
            """
            import { state } from "./count";
            state.runs++;
            globalThis.setups = (globalThis.setups ?? 0) + 1;
            Array.prototype.marks = [...(Array.prototype.marks ?? []), "setup"];
            """,
        )
        # Enough related files to share one compiled script.
        for name in "abcdefgh":
            self.write(
                f"{name}.test.js",
                f"""
                import {{ expect, test }} from "vitest";
                import {{ state }} from "./count";
                test("{name}", () => {{
                  expect([state.runs, globalThis.setups, [].marks]).toEqual([1, 1, ["setup"]]);
                  state.runs = 10; globalThis.setups = 10; Array.prototype.marks.push("{name}");
                  console.log("{name}");
                }});
                """,
            )
        for args in ((), (), ("--serial",)):
            report = self.check(*args, passed=8, config="vitest.config.mjs")
            self.assertEqual(self.logs(report), list("abcdefgh"))
        # One file that cannot be bundled uses the module loader next to them.
        self.write("i.test.js", 'import { test } from "vitest"; test(__filename, () => { if (setups !== 1) throw 1; });')
        self.check(passed=9, config="vitest.config.mjs")

    def test_modules_resolve_from_the_setup_file(self):
        self.write(
            "vitest.config.ts",
            """
            import { fileURLToPath } from "node:url";
            export default { test: {
              alias: [{ find: /^#(\\w+)$/, replacement: fileURLToPath(new URL("./lib/", import.meta.url)) + "$1.ts" },
                      { find: "bun:test", replacement: "vitest" }],
              setupFiles: ["./test/setup.ts", "preset/register"],
            } };
            """,
        )
        self.write("lib/names.ts", 'export const name = "aliased";')
        self.write("node_modules/dep/package.json", '{"exports": "./far.js"}')
        self.write("node_modules/dep/far.js", 'export default "far";')
        self.write("test/node_modules/dep/index.js", 'module.exports = "near";')
        self.write("node_modules/preset/package.json", '{"exports": {"./register": "./src/register.mjs"}}')
        self.write("node_modules/preset/src/register.mjs", 'import dep from "dep"; globalThis.seen.push(dep);')
        self.write("test/data.json", '{"json": true}')
        self.write(
            "test/setup.ts",
            """
            import dep from "dep";
            import { name } from "#names";
            import data from "./data.json";
            (globalThis as any).seen = [dep, name, data.json];
            """,
        )
        self.write(
            "a.test.ts",
            """
            import { expect, test } from "bun:test";
            import dep from "dep";
            test("resolved", () => expect([...(globalThis as any).seen, dep]).toEqual(["near", "aliased", true, "far", "far"]));
            """,
        )
        self.check(passed=1)
        self.write("node_modules/preset/src/register.mjs", 'import "absent";')
        self.assertIn("absent", self.check(failed=1)["errors"][0])

    def test_mocks_in_setup_files_and_reset_options(self):
        self.write(
            "vitest.config.ts",
            """
            export default { resolve: { alias: { "@": import.meta.dirname + "/src" } },
              test: { globals: true, setupFiles: "./setup.ts", restoreMocks: true, unstubEnvs: true } };
            """,
        )
        self.write("src/net.ts", 'export const get = () => "network";')
        self.write("src/service.ts", 'import { get } from "./net"; export const load = () => get();')
        self.write("setup.ts", 'vi.mock("@/net", () => ({ get: () => "mocked" })); (globalThis as any).jest = vi;')
        self.write(
            "a.test.ts",
            """
            import { load } from "@/service";
            const object = { value: () => 1 };
            test("first", () => {
              expect(load()).toBe("mocked");
              jest.spyOn(object, "value").mockReturnValue(2);
              vi.stubEnv("FLAG", "on");
              expect([object.value(), process.env.FLAG]).toEqual([2, "on"]);
            });
            test("second", () => expect([object.value(), process.env.FLAG]).toEqual([1, undefined]));
            """,
        )
        self.check(passed=2)
        self.write("setup.ts", "(globalThis as any).jest = vi;")
        self.assertIn('expected "network" toBe "mocked"', self.check(passed=1, failed=1)["errors"][0])

    def test_globals_are_opt_in(self):
        self.write("a.test.ts", 'test("global", () => {});')
        self.write("b.test.ts", 'import { test } from "vitest"; test("imported " + typeof expect, () => console.log(typeof expect + typeof vi));')
        self.write("vitest.config.ts", "export default { test: { globals: false } }")
        report = self.check(passed=1, failed=1)
        self.assertIn("globalThis.test", report["errors"][0])
        self.assertEqual(self.logs(report), ["undefinedundefined"])
        self.write("vitest.config.ts", "export default { test: { globals: true } }")
        self.assertEqual(self.logs(self.check(passed=2)), ["functionobject"])
        # Vitest has no Jest or Mocha globals.
        for name in ("jest", "context", "before"):
            self.write("a.test.ts", f'test("none", () => expect(typeof {name}).toBe("undefined"));')
            self.check(passed=2)

    def test_failures_in_setup_are_failures(self):
        self.write("vitest.config.ts", 'export default { test: { setupFiles: ["./setup.ts"] } }')
        for name in "ab":
            self.write(f"{name}.test.ts", 'import { test } from "vitest"; test("x", () => console.log("ran"));')
        for source, message in (
            ('throw Error("broken setup")', "broken setup"),
            ('import "./absent"', "absent"),
            ("const =", "setup.ts"),
            ('await Promise.reject(Error("setup await failed"))', "setup await failed"),
            ('import { missing } from "./lib"; missing()', "missing"),
            ('Promise.reject(Error("late"))', "rejection"),
        ):
            with self.subTest(source):
                self.write("lib.ts", "export const present = 1;")
                self.write("setup.ts", source)
                report = self.check(failed=2)
                self.assertEqual(report["logs"], [], report)
                self.assertIn(message, " ".join(report["errors"]))
        for hook in ("beforeAll", "beforeEach", "afterEach", "afterAll"):
            with self.subTest(hook):
                self.write("setup.ts", f'import {{ {hook} }} from "vitest"; {hook}(() => {{ throw Error("in hook"); }});')
                report = self.run_cli()
                self.assertEqual(report["failed"], 2, report)
                self.assertIn("in hook", report["errors"][0])
        self.write("setup.ts", "")
        self.check(passed=2)

    def test_timeouts(self):
        # A hook longer than a test must pass even if the CI host schedules
        # its timer late. The two slow tests and late hook must still fail.
        self.write("vitest.config.ts", "export default { test: { globals: true, testTimeout: 120, hookTimeout: 500 } }")
        self.write(
            "a.test.ts",
            """
            const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));
            test("quick", () => wait(1));
            test("slow", () => wait(150));
            test("busy", () => { const start = Date.now(); while (Date.now() - start < 150); });
            describe("hooks", () => { beforeEach(() => wait(160) as any); test("in time", () => {}); });
            describe("late", () => { beforeEach(() => wait(550) as any); test("too late", () => {}); });
            """,
        )
        errors = self.check(passed=2, failed=3)["errors"]
        self.assertEqual([("Test timed out in 120ms" in e, "Hook timed out in 500ms" in e) for e in errors],
                         [(True, False), (True, False), (False, True)])

    def test_discovery_and_selection(self):
        self.write(
            "vitest.config.ts",
            """
            import { configDefaults, defineConfig } from "vitest/config";
            export default defineConfig({ test: {
              include: ["src/**/*.{test,spec}.?(c|m)[jt]s?(x)", "checks/*.ts"],
              exclude: [...configDefaults.exclude, "src/slow/**"],
            } });
            """,
        )
        source = 'import { test } from "vitest"; test("one", () => {}); test("two", () => {});'
        for name in ("src/a.test.ts", "src/dist/b.spec.mts", "checks/plain.ts"):
            self.write(name, source)
        for name in ("src/slow/c.test.ts", "d.test.ts", "node_modules/p/src/e.test.ts", "src/f_test.ts"):
            self.write(name, 'throw Error("not selected")')
        self.assertEqual(self.check(passed=6)["files"], 3)
        self.check("-t", "two", passed=3, skipped=3)
        self.assertEqual(self.check("src", passed=4)["files"], 2)
        self.assertEqual(self.check("src/a.test.ts", "checks", passed=4)["files"], 2)
        for path, message in (("d.test.ts", "test.include"), ("src/slow", "test.include"), ("absent.test.ts", "cannot read")):
            self.refuse(None, message, args=("src/a.test.ts", path))
        self.refuse('export default { test: { include: ["none/**"] } }', "no test files")

    def test_configuration_location(self):
        self.project()
        for name in ("elsewhere", "empty"):
            (self.root / name).mkdir()
        # A directory means running from there, and prefers vitest.config.
        self.write("vite.config.ts", 'export default { test: { environment: "jsdom" } }')
        self.check(passed=1, config="..", cwd=self.root / "elsewhere")
        self.check("math.test.ts", passed=1, config="..", cwd=self.root / "elsewhere")
        self.check("math.test.ts", passed=1, config=str(self.root))
        self.refuse(None, "no vitest.config or vite.config file", config="empty")
        self.refuse(None, "cannot read the configuration", config="absent.config.ts")
        # Like Vitest, a file leaves the root at the working directory.
        self.refuse(None, "cannot find the setup file", str(self.root / "elsewhere"),
                    config="../vitest.config.ts", cwd=self.root / "elsewhere")
        (self.root / "vitest.config.ts").unlink()
        self.refuse(None, "jsdom", config=".")

    def test_global_and_imported_vitest_share_the_configured_test(self):
        self.write("vitest.config.ts", "export default { test: { globals: true } }")
        self.write("source.txt", "real data")
        self.write("test.test.ts", """
            import { expect as imported, vi, test as register } from "vitest"
            import { AsyncLocalStorage } from "node:async_hooks"
            import text from "./source.txt?raw"
            register("mixed", async ({expect: local}) => {
                expect.assertions(2)
                imported(text).toBe("real data")
                const store = new AsyncLocalStorage()
                vi.useFakeTimers()
                let result = ""
                store.run("ok", () => setTimeout(() => { result = store.getStore() }, 1))
                await vi.advanceTimersByTimeAsync(1)
                local.assertions(1)
                local(result).toBe("ok")
                expect(import.meta.env.MODE).toBe("test")
                vi.useRealTimers()
            })
        """)
        self.check(passed=1)
        self.write("source.txt", "broken")
        self.assertIn("mixed", self.check(failed=1)["errors"][0])
        self.write("source.txt", "real data")
        self.check(passed=1)

    def test_unsupported_configurations_stop_before_any_test(self):
        self.write("setup.ts", 'console.log("setup ran")')
        self.write("a.test.ts", 'console.log("test ran"); test("a", () => {})')
        for config, *messages in (
            ('export default { test: { environment: "jsdom" } }', "jsdom", "Vitest itself"),
            ('import vue from "@vitejs/plugin-vue"; export default { plugins: [vue()] }', "@vitejs/plugin-vue"),
            ("export default { test: { globalSetup: './absent.ts' } }", "global setup file", "./absent.ts"),
            ("export default { test: { setupFiles: ['./setup.ts', './absent.ts'] } }", "./absent.ts"),
            ("export default { test: { projects: ['a'] } }", "test.projects"),
            ("export default { test: { isolate: process.argv.length } }", "test.isolate"),
            ("export default { test: ", "vitest.config.ts:1:"),
            ("console.log('config ran'); export default { test: { css: true } }", "test.css"),
            ("if (true) throw Error('config broke'); export default {}", "runs code", "Error: config broke"),
            ("export default undefined", "must export or return an object"),
            ("export const config = {}", "no default export"),
        ):
            with self.subTest(config):
                self.refuse(config, *messages)
        # An empty file is an empty configuration, without the globals of this test.
        self.write("vitest.config.ts", "")
        self.assertIn("globalThis.test", self.check(failed=1)["errors"][0])
        # Vitest 4 removed workspace files.
        self.write("node_modules/vitest/package.json", '{"version": "3.2.4"}')
        self.write("vitest.workspace.ts", "export default ['a']")
        self.refuse("export default {}", "vitest.workspace.ts")

    def test_dom_comment_is_refused_per_file(self):
        self.write("vitest.config.ts", "export default { test: { globals: true } }")
        self.write("a.test.ts", 'test("node", () => {})')
        self.write("b.test.ts", '// @vitest-environment jsdom\ntest("dom", () => {})')
        self.assertIn("DOM test environment is unsupported", self.check(passed=1, failed=1)["errors"][0])
        for comment in ("@jest-environment jsdom", "@vitest-environment edge-runtime"):
            self.write("b.test.ts", f'/** {comment} */\ntest("dom", () => {{}})')
            self.assertIn("is unsupported", self.check(passed=1, failed=1)["errors"][0])
        self.write("b.test.ts", '// @vitest-environment node\ntest("node", () => {})')
        self.check(passed=2)

    def test_incompatible_modes(self):
        self.write("vitest.config.ts", "export default {}")
        self.write("a.test.ts", 'throw Error("must not run")')
        for args in (["--hot"], ["--no-isolate"], ["--hybrid"], ["--blood"], ["--project"], ["--parallel"]):
            proc = subprocess.run([BIN, "--config", "vitest.config.ts", "--json", *args], cwd=self.root,
                                  env=self.env(), capture_output=True, text=True, timeout=20, check=False)
            self.assertEqual((proc.returncode, proc.stdout), (2, ""), proc)
            self.assertIn("--config", proc.stderr)
        for args in (["--config"], ["--config="], ["--config", ""]):
            proc = subprocess.run([BIN, *args], cwd=self.root, env=self.env(), capture_output=True, text=True, timeout=20, check=False)
            self.assertEqual((proc.returncode, proc.stderr), (2, "Missing argument for --config\n"), proc)

    def test_settings_left_out_are_reported(self):
        self.write("a.test.ts", 'import { test } from "vitest"; test("a", () => {})')
        self.write(".env", "VITE_KEY=1\n")
        self.write("vitest.config.ts", "export default { test: { bail: 2, reporters: ['junit'], coverage: { provider: 'v8' } } }")
        report = self.check(passed=1)
        self.assertNotIn(".env", report["stderr"])
        for name in ("test.bail", "test.reporters"):
            self.assertIn(name, report["stderr"])
        self.assertNotIn("coverage", report["stderr"])

    def test_compile_cache_follows_the_configuration(self):
        def config(alias, setup, extra=""):
            self.write("vitest.config.ts", f'export default {{ resolve: {{ alias: {{ lib: import.meta.dirname + "/{alias}" }} }}, test: {{ setupFiles: "./{setup}"{extra} }} }}')

        for n in (1, 2):
            self.write(f"lib{n}.ts", f"export const lib = {n};")
            self.write(f"setup{n}.ts", f"(globalThis as any).setup = {n};")
        self.write("a.test.ts", 'import { test } from "vitest"; import { lib } from "lib"; test("a", () => console.log([lib, setup, process.env.X].join()));')

        def run(compiled, log, **options):
            report = self.check(passed=1, **options)
            self.assertEqual((report["compiled"], self.logs(report)), (compiled, [log]), report)

        config("lib1.ts", "setup1.ts")
        run(3, "1,1,")
        run(0, "1,1,")
        config("lib2.ts", "setup1.ts")
        run(3, "2,1,")
        config("lib2.ts", "setup2.ts")
        run(3, "2,2,")
        # Values for the test do not affect, or enter, the compiled script.
        config("lib2.ts", "setup2.ts", ', env: { X: process.env.SECRET }')
        run(0, "2,2,hidden-value", SECRET="hidden-value")
        for path in self.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"hidden-value", path.read_bytes())
        config("lib2.ts", "setup2.ts")
        run(0, "2,2,")
        self.write("setup2.ts", "(globalThis as any).setup = 3;")
        run(3, "2,3,")
        config("lib1.ts", "setup1.ts")
        run(0, "1,1,")
        # A run without the configuration has its own entries.
        proc = subprocess.run([BIN, "--native", "--json"], cwd=self.root, env=self.env(), capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(json.loads(proc.stdout)["failed"], 1, proc)

    def test_tsconfig_paths_need_the_plugin(self):
        self.write("tsconfig.json", '{"compilerOptions": {"paths": {"~/*": ["./src/*"]}}}')
        self.write("src/n.ts", "export const n = 1;")
        self.write("a.test.ts", 'import { test, expect } from "vitest"; import { n } from "~/n"; test("n", () => expect(n).toBe(1));')
        self.write("vitest.config.ts", "export default {}")
        self.assertIn("~/n", self.check(failed=1)["errors"][0])
        self.write("vitest.config.ts", 'import paths from "vite-tsconfig-paths"; export default { plugins: [paths()] }')
        self.check(passed=1)
        self.write("vitest.config.ts", "export default { resolve: { tsconfigPaths: true } }")
        self.check(passed=1)

    def test_automatic_selection_still_uses_the_project(self):
        self.write("package.json", '{"scripts": {"test": "vitest run"}}')
        self.write("setup.ts", "")
        self.write("a.test.ts", 'console.log("must not run")')
        self.write("vitest.config.ts", 'export default { test: { setupFiles: ["./setup.ts"] } }')
        proc = subprocess.run([BIN, "--json"], cwd=self.root, env=self.env(), capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual((proc.returncode, proc.stdout), (2, ""), proc)
        self.assertIn("vitest", proc.stderr)

    def test_watch_follows_setup_and_configuration(self):
        self.project()
        proc = subprocess.Popen([BIN, "--config", "vitest.config.ts", "--watch", "--json"], cwd=self.root, env=self.env(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.stderr.close)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        pending = b""

        def report(passed, failed):
            nonlocal pending
            deadline = time.monotonic() + 15
            while True:
                while b"\n" not in pending:
                    ready, _, _ = select.select([proc.stdout], [], [], max(0, deadline - time.monotonic()))
                    self.assertTrue(ready, f"no report with {passed} passed and {failed} failed")
                    data = os.read(proc.stdout.fileno(), 65536)
                    self.assertTrue(data, "watch mode ended")
                    pending += data
                line, pending = pending.split(b"\n", 1)
                r = json.loads(line)
                # An editor may be observed between truncating and writing.
                if (r["passed"], r["failed"]) == (passed, failed):
                    return r

        def replace(name, text):
            temporary = self.write(name + ".tmp", text)
            temporary.replace(self.root / name)

        self.assertEqual(self.logs(report(1, 0)), [self.ORDER])
        first = (self.root / "setup/first.ts").read_text()
        replace("setup/first.ts", 'throw Error("setup broke");')
        self.assertIn("setup broke", report(0, 1)["errors"][0])
        replace("setup/first.ts", first)
        report(1, 0)
        replace("vitest.config.ts", ALIAS.replace('"local"', '"remote"'))
        self.assertIn('expected "remote" toBe "local"', report(0, 1)["errors"][0])
        replace("vitest.config.ts", ALIAS.replace("globals: true", 'environment: "jsdom"'))
        self.assertIn("jsdom", report(0, 1)["errors"][0])
        replace("vitest.config.ts", ALIAS)
        self.assertEqual(self.logs(report(1, 0)), [self.ORDER])
        (self.root / "vitest.config.ts").unlink()
        self.assertIn("cannot read the configuration", report(0, 1)["errors"][0])
        self.write("other.test.ts", 'test("new file", () => {});')
        self.write("vitest.config.ts", ALIAS)
        report(2, 0)


if __name__ == "__main__":
    unittest.main()
