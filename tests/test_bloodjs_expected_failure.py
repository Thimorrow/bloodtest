"""Expected failures must invert only the test body, including in suites and tables."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
APIS = (("vitest", "fails"), ("@rstest/core", "fails"), ("@jest/globals", "failing"))
BODY = """
    import {answer} from "./answer.mjs";
    describe("known", () => {
        test("first", () => expect(1).toBe(1));
        test.MODIFIER("defect", () => expect(answer()).toBe(42));
        it.MODIFIER("async", async () => { await Promise.resolve(); throw new Error("bug"); });
        test.MODIFIER.each([[1], [2]])("item %i", n => expect(n).toBe(0));
        test("rest", () => expect(1).toBe(1));
        test.skip("disabled", () => {});
    });
"""


class ExpectedFailure(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "example.test.mjs"

    def check_run(self, cases, messages=(), preset=None, select=None):
        commands = [[ROOT / "bloodtest", "--blood", "--test-ids", "--json"]]
        if preset:
            commands[0] += ["--framework", preset]
        else:
            commands.append([ROOT / "bloodjs", "--test", "--vitest-cases"])
        counts = tuple(sum(s == status for _, s in cases) for status in ("passed", "failed", "skipped"))
        for command in commands:
            if select:
                command += ["-t", select]
            with self.subTest(command=command):
                proc = subprocess.run(
                    [*command, self.file.name], cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                    text=True, capture_output=True, timeout=15,
                )
                self.assertEqual(proc.returncode, int(bool(counts[1])), proc)
                data = json.loads(proc.stdout)
                report = data.get("summary", data)
                tests = data["reports"][0]["tests"] if "reports" in data else data["tests"]
                self.assertEqual((report["engine"], report["files"]), ("bloodjs", 1))
                self.assertEqual([(t["titles"], t["status"]) for t in tests], cases, report)
                self.assertEqual(tuple(report[k] for k in ("passed", "failed", "skipped")), counts)
                self.assertEqual(len(report["errors"]), len(messages), report)
                for message, error in zip(messages, report["errors"]):
                    self.assertIn(message, error)

    def test_defect_repair_and_reintroduction(self):
        for module, modifier in APIS:
            header = f'import {{test, it, expect, describe}} from "{module}";\n'
            self.file.write_text(header + BODY.replace("MODIFIER", modifier))
            original = self.file.read_bytes()
            for value in (0, 42, 0):
                with self.subTest(api=module, value=value):
                    (self.root / "answer.mjs").write_text(f"export function answer() {{ return {value} }}")
                    rows = [(["known", "first"], "passed"),
                            (["known", "defect"], "failed" if value else "passed"),
                            (["known", "async"], "passed"), (["known", "item 1"], "passed"),
                            (["known", "item 2"], "passed"), (["known", "rest"], "passed"),
                            (["known", "disabled"], "skipped")]
                    message = "Failing test passed" if modifier == "failing" else "Expect test to fail"
                    self.check_run(rows, [message] if value else [])
                    self.assertEqual(self.file.read_bytes(), original)

    def test_hooks_and_unsupported_matchers_cannot_satisfy_an_expected_failure(self):
        for module, modifier in APIS:
            with self.subTest(api=module):
                self.file.write_text(
                    f'import {{test, expect, describe, beforeEach, afterEach}} from "{module}";\n' + """
                    describe("setup", () => {
                        beforeEach(() => { throw Error("setup error"); });
                        test.MODIFIER("blocked", () => expect(1).toBe(2));
                    });
                    describe("teardown", () => {
                        afterEach(() => { throw Error("cleanup error"); });
                        test.MODIFIER("known", () => expect(1).toBe(2));
                    });
                    test.MODIFIER("unsupported", () => expect(1).toUnknownMethod());
                    test("ordinary", () => expect(1).toBe(2));
                """.replace("MODIFIER", modifier))
                self.check_run([
                    (["setup", "blocked"], "failed"), (["teardown", "known"], "failed"),
                    (["unsupported"], "failed"), (["ordinary"], "failed"),
                ], ["setup error", "cleanup error", "toUnknownMethod", "toBe"])

    def test_jest_done_is_not_a_vitest_context(self):
        self.file.write_text("""
            import {test, expect} from "@jest/globals";
            test("ok", done => done());
            test("arg", done => done(Error("broken")));
            test("defer", done => { setTimeout(done, 1); });
            test("return timer", done => setTimeout(done, 1));
            test("never", done => {}, 250);
            test("async", async done => { await Promise.resolve(); done(); });
            test.failing("fixed", done => done());
            test.failing("expected", done => done(Error("still broken")));
            test.failing("duplicate", done => { done(); done(); });
            test.each([[1],[2]])("item %i", (n, done) => {
                expect(n).toBeGreaterThan(0);
                done();
            });
            test("rest", () => expect(1).toBe(1));
        """)
        titles = ["ok", "arg", "defer", "return timer", "never", "async", "fixed",
                  "expected", "duplicate", "item 1", "item 2", "rest"]
        failed = {"arg", "return timer", "never", "async", "fixed"}
        self.check_run([([name], "failed" if name in failed else "passed") for name in titles],
                       ["broken", "cannot both", "done() was not called", "cannot both", "Failing test passed"])

    def test_jest_globals_and_filter(self):
        self.file.write_text("""
            test.failing("expected", () => expect(2).toBe(3));
            test.failing("fixed", () => expect(2).toBe(2));
        """)
        self.check_run([(["expected"], "passed"), (["fixed"], "failed")], ["Failing test passed"], "jest")

        self.check_run([(["expected"], "passed"), (["fixed"], "skipped")], preset="jest", select="expected")


if __name__ == "__main__":
    unittest.main()
