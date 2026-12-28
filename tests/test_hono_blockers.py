"""Hono compatibility regressions on the native JavaScriptCore runner."""

import json
import subprocess
import unittest

if __package__:
    from . import test_host
else:
    import test_host


class HonoBlockers(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_node_md5_only(self):
        self.check("""
          import {createHash, getHashes, webcrypto} from "node:crypto";
          test("Node MD5 and WebCrypto algorithms", async () => {
            expect(getHashes()).toContain("md5");
            const hash = createHash("MD5").update("a").update(new Uint8Array([98, 99]));
            expect(hash.digest("hex")).toBe("900150983cd24fb0d6963f7d28e17f72");
            expect(require("crypto").createHash("md5").digest("hex"))
              .toBe("d41d8cd98f00b204e9800998ecf8427e");
            await expect(webcrypto.subtle.digest("MD5", new Uint8Array()))
              .rejects.toHaveProperty("name", "NotSupportedError");
          });
        """, passed=1)

    def test_async_suites_keep_hooks_and_registration_order(self):
        self.check("""
          import {describe, test, beforeEach, afterEach, expect} from "vitest";
          const calls = [], collected = [];
          describe("outer", async () => {
            beforeEach(() => { calls.push("before") });
            test("early", () => { calls.push("early") });
            describe("inner", async () => {
              await Promise.resolve();
              beforeEach(() => { calls.push("inner") });
              test("nested", () => { calls.push("nested") });
            });
            await new Promise(resolve => setTimeout(resolve, 1));
            collected.push("outer");
            afterEach(() => { calls.push("after") });
            describe("late", () => test("last", () => { calls.push("last") }));
          });
          describe("sibling", async () => {
            await Promise.resolve();
            collected.push("sibling");
            test("separate", () => { calls.push("separate") });
          });
          test("outside", () => {
            expect(collected).toEqual(["outer", "sibling"]);
            expect(calls).toEqual(["before", "early", "after",
              "before", "inner", "nested", "after",
              "before", "last", "after", "separate"]);
          });
        """, passed=5)

    def test_nested_focus_and_ids_after_await(self):
        (self.root / "focus.test.ts").write_text("""
          import {describe, test} from "vitest";
          describe("outer", async () => {
            await Promise.resolve();
            describe("inner", async () => {
              await Promise.resolve();
              test.only("selected", () => {});
            });
            test("other", () => { throw Error("not selected") });
          });
          test("outside", () => { throw Error("not selected") });
        """)
        proc = subprocess.run(
            [test_host.BIN, "--native", "--json", "--test-ids"],
            cwd=self.root, capture_output=True, text=True, timeout=12,
        )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["skipped"]), (1, 2))
        self.assertEqual([(t["titles"], t["status"]) for t in report["tests"]], [
            (["outer", "inner", "selected"], "passed"),
            (["outer", "other"], "skipped"),
            (["outside"], "skipped"),
        ])

    def test_async_suite_rejection_aborts_execution(self):
        errors = self.check("""
          import {describe, test} from "vitest";
          test("must not run", () => { throw Error("ran too early") });
          describe("outer", async () => {
            await Promise.resolve();
            describe("inner", async () => {
              await Promise.resolve();
              throw Error("collection rejected");
            });
          });
        """, failed=1)
        self.assertIn("suite: Error: collection rejected", errors[0])

    def test_direct_eval_in_bundle_and_module_loader(self):
        source = """
          import {describe, test, expect} from "vitest";
          describe("prepared router", async () => {
            await Promise.resolve();
            const serialized = '[prefix, /abc/]';
            const prefix = require("node:path").basename("/route");
            const params = eval(serialized);
            test("restores parameters", () => {
              expect(params[0]).toBe("route");
              expect(params[1].test("abc")).toBe(true);
            });
          });
        """
        self.check(source, passed=1)
        self.check(source, passed=1, reruns=2)

    def test_eval_does_not_hide_compiler_errors(self):
        for invalid, message in [
            ("const broken = ;", "Unexpected"),
            ('import "./missing-module";', "Cannot resolve ./missing-module"),
        ]:
            with self.subTest(invalid=invalid):
                errors = self.check('test("eval", () => eval("1"));' + invalid, failed=1)
                self.assertIn(message, errors[0])
        # Only a warning. The last key wins, as in every engine.
        self.check('const x = {a:1, a:2}; test("eval", () => { if (eval("x.a") !== 2) throw 1 });', passed=1)

    def test_sync_describe_executes_immediately_before_following_module_code(self):
        self.check("""
          import {describe, test, expect} from "vitest";
          const order = [];
          describe("sync", () => {
            order.push("sync");
            describe("nested-async", async () => {
              await Promise.resolve();
              order.push("nested-async");
              test("from nested async", () => {
                expect(order).toEqual(["sync", "each-1", "module", "nested-async", "async-each-2"]);
              });
            });
          });
          describe.each([1])("each-%i", (n) => {
            order.push("each-" + n);
            test("sync each", () => {
              expect(n).toBe(1);
            });
          });
          describe.each([2])("async-each-%i", async (n) => {
            await Promise.resolve();
            order.push("async-each-" + n);
            test("async each", () => {
              expect(n).toBe(2);
            });
          });
          order.push("module");
          test("module order", () => {
            expect(order.slice(0, 3)).toEqual(["sync", "each-1", "module"]);
          });
        """, passed=4)


if __name__ == "__main__":
    unittest.main()
