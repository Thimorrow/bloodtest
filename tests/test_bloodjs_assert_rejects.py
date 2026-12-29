"""assert.rejects and assert.doesNotReject. The same file passes on Node 24.22.2."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = r"""
const test = require("node:test");
const assert = require("node:assert/strict");

const fail = error => () => Promise.reject(error);
async function failure(run) {
  try { await run(); } catch (error) { return error; }
  throw new Error("expected a rejection");
}
async function check(run, name, code, message, generated) {
  const error = await failure(run);
  assert.equal(error.name, name);
  assert.equal(error.code, code);
  if (message !== undefined) assert.equal(error.message, message);
  assert.equal(error.generatedMessage, generated);
  return error;
}

test("matching rejections", async () => {
  assert.equal(await assert.rejects(fail(new TypeError("a")), TypeError), undefined);
  await assert.rejects(Promise.reject(new Error("later")), /^Error: later$/);
  await assert.rejects(fail(new RangeError("b")), {name: "RangeError", message: /b/});
  await assert.rejects(async () => { throw new Error("c"); }, error => error.message === "c");
  await assert.rejects(async () => { null.x; });
  await assert.rejects({then(ok, no) { no(new Error("t")); }, catch() {}}, /t/);
  await assert.doesNotReject(async () => 1);
  await assert.doesNotReject(Promise.resolve());
  const coded = Object.assign(new Error("e"), {code: "A"});
  await assert.rejects(fail(new Error("e")), new Error("e"));
  await assert.rejects(fail(Object.assign(new Error("e"), {code: "A"})), coded);
  await assert.rejects(fail({name: "Error", message: "e"}), new Error("e"));
  let settled = false;
  const pending = assert.rejects(fail(new Error("d"))).then(() => { settled = true; });
  assert.equal(settled, false);
  await pending;
  assert.equal(settled, true);
});

test("failed assertions", async () => {
  const A = "AssertionError", C = "ERR_ASSERTION";
  await check(() => assert.rejects(async () => 1), A, C, "Missing expected rejection.", false);
  await check(() => assert.rejects(async () => 1, TypeError), A, C, "Missing expected rejection (TypeError).", false);
  await check(() => assert.rejects(async () => 1, TypeError, "note"), A, C, "Missing expected rejection (TypeError): note", false);
  await check(() => assert.rejects(fail(new Error("a")), TypeError), A, C, undefined, true);
  await check(() => assert.rejects(fail(new Error("a")), /b/), A, C, undefined, true);
  await check(() => assert.rejects(fail(new Error("a")), () => false), A, C, undefined, true);
  await check(() => assert.rejects(fail(new Error("a")), {message: "b"}, "note"), A, C, "note", false);
  await check(() => assert.rejects(fail(new Error("a")), new Error("b")), A, C, undefined, true);
  await check(() => assert.rejects(fail(new TypeError("a")), new Error("a")), A, C, undefined, true);
  await check(() => assert.rejects(fail(new Error("a")), Object.assign(new Error("a"), {code: "A"})), A, C, undefined, true);
  await check(() => assert.rejects(fail(new Error("a")), {missing: undefined}), A, C, undefined, true);
  await check(() => assert.rejects(fail({a: 1}), {a: 1, missing: undefined}), A, C, undefined, true);
  await assert.rejects(fail(Object.assign(new Error("a"), {present: undefined})), {present: undefined});
  await assert.rejects(fail({present: undefined}), {present: undefined});
  const unwanted = await check(() => assert.doesNotReject(fail(new Error("a"))), A, C, "Got unwanted rejection.\nActual message: \"a\"", false);
  assert.equal(unwanted.operator, "doesNotReject");
  assert.equal(unwanted.actual.message, "a");
});

test("other errors settle the returned promise", async () => {
  await check(() => assert.rejects(() => 1), "TypeError", "ERR_INVALID_RETURN_VALUE");
  await check(() => assert.rejects(1), "TypeError", "ERR_INVALID_ARG_TYPE");
  await check(() => assert.rejects({then() {}}), "TypeError", "ERR_INVALID_ARG_TYPE");
  await check(() => assert.rejects(fail(new Error("same")), "same"), "TypeError", "ERR_AMBIGUOUS_ARGUMENT");
  const thrown = assert.rejects(() => { throw new RangeError("sync"); }, RangeError);
  assert.equal((await failure(() => thrown)).message, "sync");
});
"""

# The callable export of every assert entry carries the async assertions.
CALLABLE = r"""
test("callable export", async () => {
  assert(true);
  assert.equal(typeof assert.rejects, "function");
  assert.equal(typeof assert.doesNotReject, "function");
  assert.equal(assert.ok.rejects, assert.rejects);
  assert.equal(assert.strict.doesNotReject, assert.doesNotReject);
  await assert.rejects(Promise.reject(new TypeError("a")), TypeError);
  await assert.doesNotReject(async () => 1);
  await assert.rejects(assert.rejects(Promise.resolve()), {code: "ERR_ASSERTION"});
  await assert.rejects(assert.doesNotReject(Promise.reject(new Error("b"))), {code: "ERR_ASSERTION"});
});
"""


class AssertRejects(unittest.TestCase):
    def run_source(self, source, name="sample.test.cjs"):
        with TemporaryDirectory() as tmp:
            Path(tmp, name).write_text(source)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", name],
                                  cwd=tmp, capture_output=True, text=True, timeout=15)
            return proc, json.loads(proc.stdout)

    def test_matches_node(self):
        proc, report = self.run_source(SOURCE)
        self.assertEqual((proc.returncode, report["engine"], report["passed"]), (0, "bloodjs", 3), report)

    def test_module_bindings(self):
        for module in ("node:assert", "node:assert/strict"):
            with self.subTest(module=module), TemporaryDirectory() as tmp:
                Path(tmp, "sample.test.mjs").write_text(f"""
                    import test from "node:test";
                    import {{rejects, doesNotReject}} from "{module}";
                    import * as assert from "{module}";
                    test("bindings", async () => {{
                      await rejects(Promise.reject(new TypeError("a")), TypeError);
                      await doesNotReject(Promise.resolve());
                      assert.equal(assert.rejects, rejects);
                      assert.equal(assert.doesNotReject, doesNotReject);
                      await assert.rejects(rejects(Promise.resolve()), {{code: "ERR_ASSERTION"}});
                    }});
                """)
                proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "sample.test.mjs"],
                                      cwd=tmp, capture_output=True, text=True, timeout=15)
                self.assertEqual((proc.returncode, json.loads(proc.stdout)["passed"]), (0, 1), proc)

    def test_callable_exports(self):
        for module in ("node:assert", "assert", "node:assert/strict", "assert/strict"):
            for name, head in (
                ("sample.test.cjs", f'const test = require("node:test");\nconst assert = require("{module}");'),
                ("sample.test.mjs", f'import test from "node:test";\nimport assert from "{module}";'),
            ):
                with self.subTest(module=module, name=name):
                    proc, report = self.run_source(head + CALLABLE, name)
                    self.assertEqual((proc.returncode, report["engine"], report["passed"]), (0, "bloodjs", 1), report)
                    for old, new in (('new TypeError("a")), TypeError', 'new Error("a")), TypeError'),
                                     ("async () => 1", 'async () => { throw new Error("c"); }')):
                        source = CALLABLE.replace(old, new)
                        self.assertNotEqual(source, CALLABLE)
                        proc, report = self.run_source(head + source, name)
                        self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 0, 1), report)

    def test_wrong_expectation_fails(self):
        source = SOURCE.replace('new TypeError("a")), TypeError), undefined', 'new Error("a")), TypeError), undefined')
        self.assertNotEqual(source, SOURCE)
        proc, report = self.run_source(source)
        self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 2, 1), report)


if __name__ == "__main__":
    unittest.main()
