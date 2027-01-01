"""Vitest's test.isolate: false and precise invalidation in native watch mode."""

import json
import os
import re
import select
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
NATIVE = unittest.skipUnless(sys.platform in ("darwin", "linux"), "requires native Bloodtest")


class Project(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood shared ")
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

    def replace(self, name, text):
        """Save like an editor that renames a temporary file."""
        staged = self.home / "staged"
        staged.write_text(text)
        staged.replace(self.root / name)

    def env(self):
        return {"PATH": str(self.home), "HOME": str(self.home), "XDG_CACHE_HOME": str(self.home)}


@NATIVE
class SharedFiles(Project):
    CONFIG = "export default { test: { isolate: false, fileParallelism: false, setupFiles: './setup.ts' EXTRA } }"

    def config(self, extra="", source=None):
        self.write("vitest.config.ts", source or self.CONFIG.replace("EXTRA", extra))

    def cli(self, passed=0, failed=0, skipped=0, args=()):
        proc = subprocess.run(
            [BIN, "--config", "vitest.config.ts", "--json", *args], cwd=self.root, env=self.env(),
            capture_output=True, text=True, timeout=40, check=False)
        self.assertTrue(proc.stdout, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], report["skipped"]), (passed, failed, skipped), report)
        self.assertEqual(proc.returncode, int(failed > 0), report)
        report["stderr"] = proc.stderr
        return report

    def test_files_share_globals_and_modules_but_repeat_setup(self):
        # The same project under Vitest 3.2 and 5.1 with one worker gives
        # these numbers: setup files run again as new module instances.
        self.config()
        self.write("dep.ts", "globalThis.deps = (globalThis.deps ?? 0) + 1; export const state = { n: 0 };")
        self.write("setup.ts", """
            import "./dep"; import { beforeEach } from "vitest";
            let local; globalThis.seen = local; local = 1;
            globalThis.setups = (globalThis.setups ?? 0) + 1; globalThis.hooks = 0;
            beforeEach(() => { globalThis.hooks++ });
        """)
        for n, name in enumerate("abc", 1):
            self.write(f"{name}.test.ts", f"""
                import {{ test, expect }} from "vitest"; import {{ state }} from "./dep";
                test("{name}", () => {{
                    (globalThis.order ??= []).push("{name}"); state.n++;
                    expect([setups, deps, state.n, hooks, seen]).toEqual([{n}, 1, {n}, 1, undefined]);
                    expect(order.length).toBe({n});
                }});
            """)
        report = self.cli(passed=3)
        self.assertEqual((report["files"], report["stderr"]), (3, ""))
        # A cached bundle behaves the same.
        time.sleep(0.05)
        self.cli(passed=3)
        self.assertEqual(self.cli(passed=3)["compiled"], 0)
        # Isolation remains the default. Every later file notices.
        self.config(source="export default { test: { setupFiles: './setup.ts' } }")
        self.cli(passed=1, failed=2)

    def test_parallel_groups_report_every_file_once(self):
        self.config(source="export default { test: { isolate: false } }")
        for n in range(23):
            self.write(f"t{n}.test.ts", f"""
                import {{ test, describe, expect }} from "vitest";
                describe("s{n}", () => {{ test("ok", () => {{}}); test("bad", () => {{ expect({n} % 7).not.toBe(3) }}); test.skip("off", () => {{}}) }});
            """)
        report = self.cli(passed=43, failed=3, skipped=23, args=["--test-ids"])
        self.assertEqual(sorted({re.search(r"t(\d+)\.test", e)[1] for e in report["errors"]}, key=int), ["3", "10", "17"])
        expected = [
            (f"t{n}.test.ts", [f"s{n}", title], status)
            for n in range(23)
            for title, status in (("ok", "passed"), ("bad", "failed" if n % 7 == 3 else "passed"), ("off", "skipped"))
        ]
        actual = [(Path(t["file"]).name, t["titles"], t["status"]) for t in report["tests"]]
        self.assertEqual(sorted(actual), sorted(expected))

    def test_file_state_of_the_test_api_does_not_leak(self):
        self.config(", globals: true, expect: { requireAssertions: true }")
        self.write("setup.ts", "")
        # A cached helper must reach the adapter of the current file.
        self.write("helper.ts", """
            import { beforeEach, expect as check, test as it } from "vitest";
            export { check, it }; export const hook = (fn) => beforeEach(fn);
        """)
        self.write("a.test.ts", """
            import { vi } from "vitest"; import { it, check } from "./helper";
            vi.setConfig({ testTimeout: 50 });
            // The 50ms limit probes leakage into b's 80ms wait. Give setup its own budget on busy runners.
            it.only("focused", { timeout: 5000 }, () => {
                check(1).toBe(1); vi.useFakeTimers(); vi.spyOn(Math, "max").mockReturnValue(-1);
            });
            it("hidden", () => { throw Error("not selected") });
        """)
        self.write("b.test.ts", """
            import { it, check, hook } from "./helper";
            let ready = 0; hook(() => { ready++ });
            it("runs without focus", async () => {
                check.assertions(3);
                await new Promise((done) => setTimeout(done, 80));
                check(ready).toBe(1); check(Math.max(1, 2)).toBe(2); expect(2).toBe(2);
            });
            it("needs an assertion", () => {});
        """)
        report = self.cli(passed=2, failed=1, skipped=1, args=["--test-ids"])
        self.assertIn("b.test.ts > needs an assertion", report["errors"][0])
        self.assertEqual([t["status"] for t in report["tests"]], ["passed", "skipped", "passed", "failed"])

    def test_failures_stay_with_their_file(self):
        self.config()
        self.write("setup.ts", 'import { expect } from "vitest"; globalThis.expect = expect;')
        api = 'import { test } from "vitest";\n'
        self.write("a.test.ts", api + 'test("a", () => {})')
        self.write("b.test.ts", api + 'test("b", () => { Promise.reject(Error("detached")) })')
        self.write("c.test.ts", api + 'test("c", () => { setTimeout(() => { throw Error("late timer") }, 0) })')
        self.write("d.test.ts", 'throw Error("while loading")')
        self.write("e.test.ts", "export {}")
        self.write("f.test.ts", api + 'test("f", () => { setInterval(() => {}, 5) })')
        for args in ((), ("--test-ids",)):
            errors = self.cli(passed=4, failed=4, args=args)["errors"]
            self.assertEqual([Path(e.split(" > ")[0]).name[0] for e in errors], list("bcde"), errors)
            for error, text in zip(errors, ("detached", "late timer", "while loading", "No tests registered")):
                self.assertIn(text, error)

    def test_unfinished_files_fail(self):
        self.config()
        self.write("setup.ts", "")
        api = 'import { test } from "vitest";\n'
        self.write("a.test.ts", api + 'test("a", () => {})')
        self.write("b.test.ts", api + 'test("b", () => new Promise(() => {}))')
        self.write("c.test.ts", api + 'test("c", () => {})')
        for args in ((), ("--test-ids",)):
            report = self.cli(passed=1, failed=2, args=args)
            self.assertIn("did not settle", report["errors"][0])
        # A broken setup file fails every test file.
        self.write("b.test.ts", api + 'test("b", () => {})')
        self.cli(passed=3)
        self.write("setup.ts", 'throw Error("broken setup")')
        self.assertEqual(sum("broken setup" in e for e in self.cli(failed=3)["errors"]), 3)

    def test_files_with_their_own_module_graph_still_run(self):
        self.config()
        self.write("setup.ts", "globalThis.files = (globalThis.files ?? 0) + 1;")
        self.write("dep.ts", "export const value = 1;")
        for name in "abcdef":
            self.write(f"{name}.test.ts", 'import { test } from "vitest"; test("t", () => console.log("files=" + files))')
        self.write("m.test.ts", """
            import { test, expect, vi } from "vitest"; import { value } from "./dep";
            vi.mock("./dep", () => ({ value: 2 }));
            test("mocked", () => { expect(value).toBe(2); expect(files).toBe(1) });
        """)
        report = self.cli(passed=7)
        self.assertIn("does not apply to 1 of 7 files", report["stderr"])
        self.assertEqual(sorted(log[-1] for log in report["logs"]), list("123456"))
        # This one is only recognized while bundling. Its peers still share.
        self.write("n.test.ts", 'import { test, expect } from "vitest"; test("lazy", async () => expect((await import("./dep")).value).toBe(1))')
        report = self.cli(passed=8)
        self.assertIn("does not apply to 2 of 8 files", report["stderr"])
        self.assertGreater(max(int(log[-1]) for log in report["logs"]), 1)
        # A syntax error is still an error of that file alone.
        self.write("n.test.ts", "test('broken', () => {")
        self.assertIn("n.test.ts", self.cli(passed=7, failed=1)["errors"][0])

    def test_importing_a_setup_file_falls_back(self):
        self.config()
        self.write("setup.ts", "globalThis.count = (globalThis.count ?? 0) + 1; export const id = {}; globalThis.id = id;")
        for name in "ab":
            self.write(f"{name}.test.ts", """
                import { test, expect } from "vitest"; import { id } from "./setup";
                test("one instance", () => { expect(globalThis.id === id).toBe(true); expect(count).toBe(1) });
            """)
        self.assertIn("does not apply to 2 of 2", self.cli(passed=2)["stderr"])
        # A setup file with an import() of its own rules out every group.
        self.write("lazy.ts", "export {}")
        self.write("setup.ts", "globalThis.count = 1; export const id = {}; globalThis.id = id; import('./lazy');")
        self.assertIn("does not apply to 2 of 2", self.cli(passed=2)["stderr"])

    def test_dom_is_shared_within_a_worker(self):
        self.write("node_modules/jsdom/package.json", '{"main":"index.js"}')
        self.write("node_modules/jsdom/index.js", """
            exports.VirtualConsole = class { on() {} };
            exports.JSDOM = class { constructor() { this.window = { document: { nodes: [] } } } };
        """)
        self.config(", environment: 'jsdom'")
        self.write("setup.ts", 'document.nodes.push("setup")')
        for n, name in enumerate("abc", 1):
            self.write(f"{name}.test.ts", f"""
                import {{ test, expect }} from "vitest";
                test("{name}", () => expect(document.nodes.length).toBe({n}));
            """)
        self.write("node.test.ts", """// @vitest-environment node
            import { test, expect } from "vitest";
            test("separate", () => expect(typeof document).toBe("undefined"));
        """)
        self.write("setup.ts", 'globalThis.document?.nodes.push("setup")')
        self.cli(passed=4)
        self.assertEqual(len(self.cli(passed=4, args=["--test-ids"])["tests"]), 4)

    def test_projects_choose_their_own_isolation(self):
        self.config(source="""export default { test: { projects: [
            { test: { name: "shared", isolate: false, maxWorkers: 1, include: ["*.test.ts"] } },
            { test: { name: "alone", include: ["*.test.ts"] } } ] } }""")
        for name in "ab":
            self.write(f"{name}.test.ts", """
                import { test } from "vitest"; globalThis.n = (globalThis.n ?? 0) + 1;
                test("t", () => console.log("n=" + n));
            """)
        logs = self.cli(passed=4)["logs"]
        self.assertEqual(sorted((log.split("]")[0][1:], log[-1]) for log in logs),
                         [("alone", "1"), ("alone", "1"), ("shared", "1"), ("shared", "2")])

    def test_name_filter_and_locations(self):
        self.config()
        self.write("setup.ts", "")
        self.write("a.test.ts", 'import { test } from "vitest"; test("keep", () => {}); test("drop", () => {})')
        self.write("b.test.ts", 'import { test } from "vitest";\n\ntest("drop", () => {});\ntest("keep", () => {\n  throw Error("here");\n})')
        error, = self.cli(passed=1, failed=1, skipped=2, args=["-t", "keep"])["errors"]
        self.assertRegex(error, r"here[\s\S]*b\.test\.ts:\d+:")

    def test_captured_expect_and_custom_matchers_persist_across_shared_files(self):
        self.config(", expect: { requireAssertions: true }")
        self.write("setup.ts", "")
        self.write("helper.ts", """
            import { expect } from "vitest";
            const check = expect;
            const plan = expect.assertions;
            export const assertValue = (actual, expected) => check(actual).toBe(expected);
            export const requireCount = (n) => plan(n);
            let registrations = 0;
            registrations++;
            expect.extend({
                toBeEven(received) {
                    return {
                        pass: typeof received === "number" && received % 2 === 0,
                        message: () => "expected " + received + " to be even",
                    };
                },
            });
            expect.addSnapshotSerializer({
                test: (value) => value && value.tag === "box",
                print: (value) => "BOX<" + value.label + ">",
            });
            export const getRegistrations = () => registrations;
        """)
        self.write("a.test.ts", """
            import { test, expect } from "vitest";
            import { assertValue, requireCount, getRegistrations } from "./helper";
            test("first file", () => {
                requireCount(3);
                assertValue(getRegistrations(), 1);
                expect(4).toBeEven();
                expect({ tag: "box", label: "a" }).toMatchInlineSnapshot("BOX<a>");
            });
        """)
        self.write("b.test.ts", """
            import { test, expect } from "vitest";
            import { assertValue, requireCount, getRegistrations } from "./helper";
            test("second file reuses cached helper", () => {
                requireCount(4);
                assertValue(getRegistrations(), 1);
                expect(6).toBeEven();
                expect({ n: 8 }).toEqual({ n: expect.toBeEven() });
                expect({ tag: "box", label: "b" }).toMatchInlineSnapshot("BOX<b>");
            });
            test("failing custom matcher propagates", () => {
                expect(3).toBeEven();
            });
            test("missing assertion still fails", () => {});
        """)
        report = self.cli(passed=2, failed=2, args=["--test-ids"])
        self.assertEqual([t["status"] for t in report["tests"]], ["passed", "passed", "failed", "failed"])
        self.assertIn("expected 3 to be even", report["errors"][0])
        self.assertIn("requireAssertions", report["errors"][1])


@NATIVE
class Watch(Project):
    def start(self, *args):
        self.pending = b""
        self.proc = subprocess.Popen([BIN, "--json", "--watch", *args], cwd=self.root, env=self.env(),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop)

    def stop(self):
        self.proc.kill()
        self.proc.wait(timeout=5)
        self.proc.stdout.close()
        self.proc.stderr.close()

    def next(self, timeout=8):
        end = time.monotonic() + timeout
        while b"\n" not in self.pending:
            left = end - time.monotonic()
            if left <= 0 or not select.select([self.proc.stdout], [], [], left)[0]:
                return None
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            self.assertTrue(chunk, "the watcher exited")
            self.pending += chunk
        line, _, self.pending = self.pending.partition(b"\n")
        return json.loads(line)

    def report(self, passed, failed=0, unchanged=0):
        r = self.next()
        self.assertIsNotNone(r, f"no report for {passed=} {failed=}")
        self.assertEqual((r["passed"], r["failed"], r["unchanged_files"]), (passed, failed, unchanged), r)
        return r

    def settle(self, passed, failed=0):
        """Edits can arrive in several batches. Wait for the final state."""
        end = time.monotonic() + 8
        while time.monotonic() < end:
            r = self.next(end - time.monotonic())
            if r and (r["passed"], r["failed"]) == (passed, failed):
                return r
        self.fail(f"never reported {passed=} {failed=}")

    def quiet(self, seconds=0.8):
        self.assertIsNone(self.next(seconds))

    def files(self, count, config=False):
        for n in range(count):
            self.write(f"dep{n}.ts", "export const value = 1;")
            self.write(f"t{n}.test.ts", f"""
                import {{ test, expect }} from "vitest"; import {{ value }} from "./dep{n}";
                test("t{n}", () => expect(value).toBe(1));
            """)
        if config:
            self.write("vitest.config.ts", "export default { test: {} }")
        self.start(*(["--config", "vitest.config.ts"] if config else ["--native", "."]))
        self.report(count)

    def test_only_users_of_changed_files_run(self):
        for config in (False, True):
            with self.subTest(config=config):
                self.files(6, config)
                for save in (self.write, self.replace, self.write):
                    save("dep2.ts", "export const value = 2;")
                    self.assertIn("t2.test.ts", self.report(0, 1, unchanged=5)["errors"][0])
                    save("dep2.ts", "export const value = 1;")
                    self.report(1, unchanged=5)
                self.quiet()
                self.stop()

    def test_multi_file_edits_use_fresh_vms(self):
        for n in range(6):
            self.write(f"dep{n}.ts", "export const value = 0;")
            self.write(f"t{n}.test.ts", f"""
                import {{ test, expect }} from "vitest"; import {{ value }} from "./dep{n}";
                test("t{n}", () => {{ expect(globalThis.used).toBeUndefined(); globalThis.used = 1; console.log("v=" + value) }});
            """)
        self.start("--native", ".")
        self.report(6)
        for value in range(1, 9):
            for n in range(5):
                self.write(f"dep{n}.ts", f"export const value = {value};")
            seen = []
            while len(seen) < 5:
                r = self.next()
                self.assertIsNotNone(r, seen)
                self.assertEqual(r["failed"], 0, r)
                seen += [log for log in r["logs"] if log.endswith(f"v={value}")]
            self.assertEqual(len({log.split(" > ")[0] for log in seen}), 5)

    def test_outstanding_failures_rerun_with_unrelated_edits(self):
        self.files(3)
        self.write("dep0.ts", "export const value = 2;")
        self.report(0, 1, unchanged=2)
        self.write("dep1.ts", "export const value = 1; // edited")
        self.report(1, 1, unchanged=1)
        self.write("dep0.ts", "export const value = 1;")
        self.report(1, unchanged=2)

    def test_edits_during_a_batch_are_not_lost(self):
        self.write("dep.ts", "export const value = 1;")
        self.write("a.test.ts", """
            import { test, expect } from "vitest"; import { value } from "./dep";
            test("slow", async () => { await new Promise((r) => setTimeout(r, 150)); console.log("v=" + value) });
        """)
        self.start("--native", ".")
        self.report(1)
        for save in (self.write, self.replace):
            save("dep.ts", "export const value = 2;")
            time.sleep(0.07)
            save("dep.ts", "export const value = 3;")
            deadline = time.monotonic() + 5
            logs = []
            while not (logs and logs[-1].endswith("v=3")):
                self.assertLess(time.monotonic(), deadline, logs)
                logs += (self.next() or {"logs": []})["logs"]
            save("dep.ts", "export const value = 1;")
            self.assertTrue(self.report(1)["logs"][0].endswith("v=1"))

    @unittest.skipUnless(sys.platform == "linux", "overflows an inotify queue")
    def test_lost_events_rescan_and_subscribe_again(self):
        limit = int(Path("/proc/sys/fs/inotify/max_queued_events").read_text())
        if limit > 100000:
            self.skipTest("the event queue is too large to fill")
        for name in ("one", "two"):
            self.write(f"{name}.ts", "export const value = 0;")
        self.write("a.test.ts", """
            import { test } from "vitest"; import { value as a } from "./one"; import { value as b } from "./two";
            test("slow", async () => { await new Promise((r) => setTimeout(r, 1500)); console.log("v=" + a + b) });
        """)
        self.write("b.test.ts", 'import { test } from "vitest"; test("b", () => {})')
        self.start("--native", ".")
        self.report(2)
        self.write("one.ts", "export const value = 1;")
        time.sleep(0.2)
        # Equal consecutive events merge, so alternate between two files.
        files = [open(self.root / f"{name}.ts", "r+") for name in ("one", "two")]
        for _ in range(limit // 2 + 1000):
            for file in files:
                os.pwrite(file.fileno(), b"export const value = 2;", 0)
        for file in files:
            file.close()
        self.replace("two.ts", "export const value = 3;")
        logs = []
        while not (logs and logs[-1].endswith("v=23")):
            r = self.next()
            self.assertIsNotNone(r, logs)
            logs += r["logs"]
        # The replaced file wakes the watcher again.
        self.write("two.ts", "export const value = 4;")
        self.assertTrue(self.next()["logs"][0].endswith("v=24"))

    def test_removed_created_and_renamed_files(self):
        self.files(3)
        (self.root / "dep1.ts").unlink()
        self.assertIn("Cannot resolve ./dep1", self.report(0, 1, unchanged=2)["errors"][0])
        self.write("dep1.ts", "export const value = 1;")
        self.report(1, unchanged=2)
        # The restored path must be watched again.
        self.write("dep1.ts", "export const value = 2;")
        self.report(0, 1, unchanged=2)
        self.write("dep1.ts", "export const value = 1;")
        self.report(1, unchanged=2)
        # A candidate with precedence appears next to an unchanged importer.
        self.write("dep2", "export const value = 2;")
        self.report(0, 1, unchanged=2)
        (self.root / "dep2").unlink()
        self.report(1, unchanged=2)
        self.write("t9.test.ts", 'import { test } from "vitest"; test("new", () => {})')
        self.settle(4)
        (self.root / "t9.test.ts").unlink()
        self.settle(3)

    def test_replacing_a_test_file_keeps_the_count(self):
        self.files(3, config=True)
        # An edited test plans the run again. It must find the new file even
        # though the number of files stays the same.
        (self.root / "t0.test.ts").rename(self.root / "moved.test.ts")
        self.write("t1.test.ts", 'import { test } from "vitest"; test("edited", () => { throw Error("edited") })')
        seen = set()
        while not {"moved", "t1"} <= seen:
            r = self.next()
            self.assertIsNotNone(r, seen)
            seen |= {Path(name).name.split(".")[0] for name in re.findall(r"\S+\.test\.ts", " ".join(r["errors"]))}
            if r["files"] >= 2 and r["passed"]:
                seen.add("moved")
        self.write("t1.test.ts", 'import { test } from "vitest"; test("edited", () => {})')
        self.settle(1)
        self.write("dep0.ts", "export const value = 2;")
        self.assertIn("moved.test.ts", self.settle(0, 1)["errors"][0])

    def test_new_module_and_its_importer_arrive_together(self):
        for config in (False, True):
            with self.subTest(config=config):
                self.files(2, config)
                for n in range(6):
                    # Known resolutions are kept here, so a stale directory
                    # listing would report the new module as missing.
                    self.write("dep0.ts", f"export const value = 1; // {n}")
                    self.report(1, unchanged=1)
                    self.write(f"new{n}.ts", "export const value = 1;")
                    self.write("dep0.ts", f'export {{ value }} from "./new{n}";')
                    self.report(1, unchanged=1)
                self.stop()

    def test_package_manifests_and_nearer_packages(self):
        for config in (False, True):
            with self.subTest(config=config):
                self.write("node_modules/lib/package.json", '{"main":"one.js"}')
                for name, value in (("one", 1), ("two", 2)):
                    self.write(f"node_modules/lib/{name}.js", f"export const lib = {value};")
                self.write("src/use.ts", 'export { lib } from "lib";')
                self.write("a.test.ts", 'import { test, expect } from "vitest"; import { lib } from "./src/use"; test("a", () => expect(lib).toBe(1))')
                if config:
                    self.write("vitest.config.ts", "export default { test: {} }")
                self.start(*(["--config", "vitest.config.ts"] if config else ["--native", "."]))
                self.report(1)
                self.write("src/use.ts", 'export { lib } from "lib"; // warm')
                self.report(1)
                # The manifest and a source file change at the same moment.
                self.write("node_modules/lib/package.json", '{"main":"two.js"}')
                self.write("src/use.ts", 'export { lib } from "lib"; // again')
                self.assertIn("expected 2 toBe 1", self.report(0, 1)["errors"][0])
                self.write("node_modules/lib/package.json", '{"main":"one.js"}')
                self.settle(1)
                self.write("src/node_modules/lib/index.js", "export const lib = 3;")
                self.assertIn("expected 3 toBe 1", self.settle(0, 1)["errors"][0])
                (self.root / "src/node_modules/lib/index.js").unlink()
                self.settle(1)
                (self.root / "src/node_modules/lib").rmdir()
                self.stop()

    def test_configuration_and_environment_comments(self):
        self.write("setup.ts", "globalThis.mark = 1;")
        self.write("vitest.config.ts", "export default { test: { setupFiles: './setup.ts' } }")
        for name in "ab":
            self.write(f"{name}.test.ts", 'import { test, expect } from "vitest"; test("t", () => expect(mark).toBe(1))')
        self.start("--config", "vitest.config.ts")
        self.report(2)
        self.write("setup.ts", "globalThis.mark = 2;")
        self.report(0, 2)
        self.write("vitest.config.ts", "export default { test: { setupFiles: './setup.ts', env: { A: '1' } } }")
        self.report(0, 2)
        self.write("setup.ts", "globalThis.mark = 1;")
        self.report(2)
        # Never run this in the previous environment, not even once.
        self.write("a.test.ts", '// @vitest-environment jsdom\nimport { test } from "vitest"; test("t", () => {})')
        r = self.next()
        self.assertGreater(r["failed"], 0, r)
        self.assertTrue(any("jsdom" in e for e in r["errors"]), r)

    def test_constant_edits_do_not_hide_new_tests(self):
        self.files(2)
        self.write("t8.test.ts", 'import { test } from "vitest"; test("late", () => console.log("found late"))')
        end, n = time.monotonic() + 8, 0
        while time.monotonic() < end:
            n += 1
            self.write("dep0.ts", f"export const value = 1; // {n}")
            r = self.next(0.2)
            if r and any("found late" in log for log in r["logs"]):
                return
        self.fail("a stream of edits postponed the full scan")

    def test_sessions_isolate_files_and_say_so(self):
        self.write("vitest.config.ts", "export default { test: { isolate: false } }")
        for name in "ab":
            self.write(f"{name}.test.ts", 'import { test, expect } from "vitest"; test("t", () => { expect(globalThis.used).toBeUndefined(); globalThis.used = 1 })')
        self.start("--config", "vitest.config.ts")
        self.report(2)
        self.assertIn(b"test.isolate: false applies to single runs", os.read(self.proc.stderr.fileno(), 4096))
        self.write("a.test.ts", (self.root / "a.test.ts").read_text() + "\n")
        self.report(1, unchanged=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
