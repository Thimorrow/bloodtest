"""Overlapping children, callbacks after await and failure propagation."""

import unittest

from node_test_context import IMPORTS, NodeContract


class NodeConcurrency(NodeContract):
    def test_limit_applies_to_running_children_not_registration(self):
        self.compare("""
          test("parent", {concurrency: 2}, async t => {
            let active = 0, peak = 0, started = 0;
            const children = [];
            for (let i = 0; i < 5; i++) {
              children.push(t.test("row " + i, async child => {
                started++;
                active++;
                peak = Math.max(peak, active);
                await new Promise(resolve => setTimeout(resolve, 3));
                child.assert.equal(child.name, "row " + i);
                active--;
              }));
            }
            const result = await Promise.all(children);
            t.assert.strictEqual(started, 5);
            t.assert.strictEqual(peak, 2);
            t.assert.strictEqual(active, 0);
            t.assert.deepStrictEqual(result, Array(5).fill(undefined));
          });
        """, 6)

    def test_concurrent_suite_and_a_failed_subtest(self):
        report = self.compare("""
          describe("overlap", { concurrency:true }, () => {
            let release;
            const ready = new Promise(resolve => { release = resolve; });
            it("reader", {timeout: 1000}, async t => {
              t.assert.strictEqual(await ready, "value");
            });
            it("writer", () => release("value"));
          });
          test("group", { concurrency: 2 }, async t => {
            t.plan(3);
            await Promise.all([
              t.test("first", () => {}),
              t.test("second", async child => {
                await Promise.resolve();
                child.assert.fail("bad data");
              }),
              t.test("third", t => t.assert.ok(true)),
            ]);
          });
        """, 4, 2)
        self.assertIn("group > second: AssertionError", report["errors"][0])
        self.assertIn("group: Error: 1 subtest failed", report["errors"][1])

    def test_async_local_storage_in_node_test_callback(self):
        self.compare("""
          import { AsyncLocalStorage } from "node:async_hooks";
          const storage = new AsyncLocalStorage();
          test("request", async t => {
            await storage.run("request-42", async () => {
              await Promise.resolve();
              t.assert.strictEqual(storage.getStore(), "request-42");
              await new Promise(resolve => setTimeout(resolve, 1));
              t.assert.strictEqual(storage.getStore(), "request-42");
            });
            t.assert.strictEqual(storage.getStore(), undefined);
          });
        """, 1)

    def test_failed_suite_does_not_drop_the_next_suite(self):
        self.file.write_text(IMPORTS + """
          describe("bad", () => { throw Error("not initialized") });
          describe("next", () => { it("runs", t => t.assert.ok(1)); });
        """)
        [report] = self.native(self.file, failed=1)
        self.assertIn("bad: Error: not initialized", report["errors"][0])
        self.assertEqual(report["passed"], 1)

    def test_options_are_validated_even_if_no_assertion_is_planned(self):
        self.compare("""
          test("validation", t => {
            assert.throws(() => t.plan("1"), {code:"ERR_INVALID_ARG_TYPE"});
            assert.throws(() => t.plan(1, null), {code:"ERR_INVALID_ARG_TYPE"});
            assert.throws(() => t.plan(1, {wait:"1"}), {code:"ERR_INVALID_ARG_TYPE"});
            assert.throws(() => t.plan(1, {wait:-1}), {code:"ERR_OUT_OF_RANGE"});
            t.plan(1);
            t.assert.ok(true);
          });
        """, 1)


if __name__ == "__main__":
    unittest.main()
