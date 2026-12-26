"""Bun scopes may narrow focus or share a concurrent batch across a suite."""

import json
import subprocess
import unittest

if __package__:
    from . import bun_test
else:
    import bun_test


class BunSelection(unittest.TestCase):
    setUp = bun_test.NativeBun.setUp
    check = bun_test.NativeBun.check

    def test_innermost_only_narrows_one_branch_without_hiding_other_focused_branches(self):
        code = """
            describe.only("first", () => {
                test("plain", () => expect.unreachable());
                describe("inner", () => {
                    test.only("selected", () => console.log("inner"));
                    test("plain", () => expect.unreachable());
                });
            });
            describe.only("second", () => {
                test("sibling", () => console.log("sibling"));
                test.skip("disabled", () => expect.unreachable());
            });
            describe("third", () => {
                test.only("selected", () => console.log("third"));
            });
            test("unfocused", () => expect.unreachable());
        """
        for engine in ("--native", "--blood"):
            self.case.write_text(code)
            proc = subprocess.run(
                [bun_test.BIN, engine, "--framework=bun", "--serial", "--json", self.case],
                cwd=self.root, env=self.env, text=True, capture_output=True, timeout=12, check=False,
            )
            result = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertEqual([result[k] for k in ("engine", "passed", "failed", "skipped")],
                             ["bloodjs" if engine == "--blood" else "blood", 3, 0, 1], result)
            self.assertEqual([x.split(" > ")[-1] for x in result["logs"]], ["inner", "sibling", "third"])

    def test_settled_jobs_finish_before_opening_another_slot(self):
        result = self.check("""
            beforeEach(async () => console.log("before"));
            afterEach(async () => console.log("after"));
            test.concurrent("left", async () => console.log("left"));
            test.concurrent("right", async () => console.log("right"));
        """, 2)
        self.assertEqual([x.split(" > ")[-1] for x in result["logs"]],
                         ["before", "left", "after", "before", "right", "after"])

    def test_suites_with_only_each_hooks_can_join_a_live_batch(self):
        self.check("""
            const events = [];
            let release;
            const pending = new Promise(resolve => { release = resolve; });
            test.concurrent("outside", async () => {
                events.push("outer");
                await pending;
                events.push("joined");
            }, 200);
            describe.concurrent("inner", () => {
                beforeEach(async () => { events.push("before"); });
                test("release", () => { events.push("inside"); release(); });
            });
            test.serial("verify", () => expect(events).toEqual(["outer", "before", "inside", "joined"]));
        """, 3, runs=2)

    def test_suite_setup_and_teardown_still_bracket_all_concurrent_leaves(self):
        self.check("""
            const events = [];
            test.concurrent("earlier", async () => { await Bun.sleep(2); events.push("earlier"); });
            describe.concurrent("bracket", () => {
                beforeAll(() => events.push("start"));
                afterAll(() => events.push("end"));
                test("a", async () => { await Bun.sleep(3); events.push("a"); });
                test("b", () => events.push("b"));
            });
            test.concurrent("later", () => { events.push("later"); });
            test.serial("verify", () => {
                expect(events).toEqual(["earlier", "start", "b", "a", "end", "later"]);
            });
        """, 5)
