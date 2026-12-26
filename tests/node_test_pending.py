"""Only explicit Node skips or TODOs can satisfy an all-pending native run."""

import unittest

from node_test_context import IMPORTS, NodeContract


class NodePending(NodeContract):
    def test_explicit_node_pending_declarations(self):
        for body, count in [
            ('test.skip("skipped", () => assert.fail());', 1),
            ('test.todo("later", () => assert.fail("not ready"));', 1),
            ('test("defer", t => t.skip()); test("later", t => t.todo());', 2),
            ('describe.todo("group", () => { it("one", () => {}); it("two", () => {}); });', 2),
        ]:
            with self.subTest(body=body):
                self.compare(body, 0, skipped=count)

    def test_empty_files_filters_and_unrelated_pending_tests_still_fail(self):
        self.file.write_text(IMPORTS + 'test.skip("later", () => {});')
        for pattern in ("absent", "later"):
            [report] = self.native("-t", pattern, self.file, failed=1)
            self.assertIn("No runnable tests matched", report["errors"])
        second = self.root / "other.test.mjs"
        second.write_text(IMPORTS + 'test.todo("later", () => {});')
        for args in ((), ("--no-isolate",)):
            [report] = self.native(*args)
            self.assertEqual((report["passed"], report["skipped"]), (0, 2))
        for body in ("", IMPORTS, 'test.skip("not node");', 'test("real error", () => { throw 1 });'):
            with self.subTest(body=body):
                second.write_text(body)
                [report] = self.native(failed=1)
                self.assertEqual(report["passed"], 0, report)
        self.file.write_text(IMPORTS + 'test.skip("later", () => {});')
        second.unlink()
        self.file.write_text('import testNode from "node:test"; testNode.skip("n"); test.skip("global");')
        [report] = self.native(failed=1)
        self.assertIn("No runnable tests matched", report["errors"])

    def test_guard_after_an_unsupported_todo(self):
        self.file.write_text(IMPORTS + 'test.todo("cannot hide", t => t.assert.snapshot({}));')
        [report] = self.native(failed=1)
        self.assertIn("unsupported", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
