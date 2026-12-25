"""Native AVA and Deno.test subsets, compared with the real runners.

The built CLI runs the fixtures without invoking a project runner.
Set BLOODTEST_RUNNERS to a project with AVA installed to compare with AVA.
"""

import json
import os
import re
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
RUNNERS = os.getenv("BLOODTEST_RUNNERS")

# The first word of each name is the outcome that AVA reports.
AVA = r"""
const boom = () => { throw new TypeError("boom") };
const no = () => Promise.reject(new TypeError("boom"));
class Extended extends TypeError {}

test("pass basic", t => {
  t.pass(); t.is(NaN, NaN); t.not(0, -0); t.true(true); t.false(false);
  t.truthy(1); t.falsy(""); t.assert("x"); t.regex("abc", /b/); t.notRegex("abc", /d/);
});
test("pass return values", t => {
  t.true(t.is(1, 1)); t.true(t.notThrows(() => {})); t.is(t.throws(boom).message, "boom");
});
test("fail is", t => t.is(0, -0));
test("fail is objects", t => t.is({}, {}));
test("fail not", t => t.not(NaN, NaN));
test("fail true", t => t.true(1));
test("fail false", t => t.false(0));
test("fail truthy", t => t.truthy(0));
test("fail falsy", t => t.falsy(1));
test("fail assert", t => t.assert(null));
test("fail fail", t => t.fail("reason"));
test("fail regex", t => t.regex("abc", /d/));
test("fail notRegex", t => t.notRegex("abc", /b/));
test("fail regex with a string", t => t.regex("abc", "b"));
test("fail notRegex with a number", t => t.notRegex(1, /b/));
test("pass sticky and global regex", t => {
  const re = /a/g; t.regex("a", re); t.regex("a", re); t.throws(() => { throw Error("a") }, { message: re });
});
test("fail invalid message", t => t.is(1, 1, 5));
test("fail null message", t => t.true(true, null));

test("fail no assertions", () => {});
test("fail no assertions async", async () => {});
test("fail generator", function* (t) { t.pass() });
test("pass plan", t => { t.plan(2); t.pass(); t.pass() });
test("pass plan zero", t => t.plan(0));
test("fail plan low", t => { t.plan(2); t.pass() });
test("fail plan high", t => { t.plan(1); t.pass(); t.pass() });
test("fail plan zero", t => { t.plan(0); t.pass() });
test("fail plan type", t => { t.pass(); t.plan("1") });
test("pass plan skip", t => { t.plan.skip(9); t.pass() });
test("pass plan async", async t => { t.plan(2); await null; t.pass(); await t.notThrowsAsync(async () => {}) });
test("pass skipped assertion", t => { t.plan(2); t.is.skip(1, 2); t.throwsAsync.skip() });

test("fail caught assertion", t => { try { t.is(1, 2) } catch {} t.pass() });
test("fail nested assertion", t => { t.throws(() => t.is(1, 2)) });
test("fail caught async assertion", async t => { try { await t.throwsAsync(async () => {}) } catch {} });
test("fail thrown error", t => { t.pass(); boom() });
test("fail thrown undefined", t => { t.pass(); throw undefined });
test("fail rejected", async t => { t.pass(); await no() });
test("fail thenable", t => { t.pass(); return { then(_, bad) { bad(Error("bad")) } } });
test("pass thenable", t => ({ then(ok) { t.pass(); ok() } }));
test("fail late thenable failure", t => { t.pass(); return Promise.resolve().then(() => t.is(1, 2)) });

test("pass throws", t => {
  t.throws(boom); t.throws(boom, undefined); t.throws(boom, undefined, "text");
  t.throws(boom, { instanceOf: TypeError, name: "TypeError", message: "boom" });
  t.throws(boom, { message: /^bo/ }); t.throws(boom, { message: m => m === "boom" });
  t.throws(boom, { message: () => undefined });
  const e = Object.assign(new Extended("x"), { code: "E1" });
  t.throws(() => { throw e }, { is: e, code: "E1", instanceOf: TypeError });
  t.throws(() => { throw 5 }, { any: true }); t.throws(() => { throw null }, { any: true, is: null });
});
test("fail throws nothing", t => t.throws(() => {}));
test("fail throws promise", t => t.throws(no));
test("fail throws without function", t => t.throws(5));
test("fail throws non-error", t => t.throws(() => { throw 5 }));
test("fail throws error-like", t => t.throws(() => { throw Object.create(Error.prototype) }));
test("fail throws message", t => t.throws(boom, { message: "boo" }));
test("fail throws regex", t => t.throws(boom, { message: /x/ }));
test("fail throws callback", t => t.throws(boom, { message: () => false }));
test("fail throws class", t => t.throws(boom, { instanceOf: RangeError }));
test("fail throws name", t => t.throws(boom, { name: "Error" }));
test("fail throws code", t => t.throws(boom, { code: 1 }));
test("fail throws is", t => t.throws(boom, { is: new TypeError("boom") }));
test("fail expectation null", t => t.throws(boom, null));
test("fail expectation empty", t => t.throws(boom, {}));
test("fail expectation string", t => t.throws(boom, "boom"));
test("fail expectation regex", t => t.throws(boom, /boom/));
test("fail expectation class", t => t.throws(boom, TypeError));
test("fail expectation unknown", t => t.throws(boom, { toString: 1 }));
test("fail expectation type", t => t.throws(boom, { message: undefined }));
test("fail notThrows", t => t.notThrows(boom));
test("fail notThrows without function", t => t.notThrows(5));
test("pass notThrows promise", t => { t.notThrows(() => Promise.resolve()) });

test("pass async", async t => {
  t.is((await t.throwsAsync(no)).message, "boom"); await t.throwsAsync(no(), { message: "boom" });
  t.true(await t.notThrowsAsync(Promise.resolve(1))); await t.notThrowsAsync(async () => {});
});
test("pass returned async", t => t.throwsAsync(no));
test("fail throwsAsync", async t => { await t.throwsAsync(async () => {}) });
test("fail throwsAsync sync", async t => { await t.throwsAsync(boom) });
test("fail throwsAsync value", async t => { await t.throwsAsync(() => 1) });
test("fail throwsAsync type", async t => { await t.throwsAsync(1) });
test("fail throwsAsync message", async t => { await t.throwsAsync(no, { message: "x" }) });
test("fail throwsAsync expectation", async t => { await t.throwsAsync(no(), {}) });
test("fail throwsAsync text", async t => { await t.throwsAsync(no(), undefined, 1) });
test("fail notThrowsAsync", async t => { await t.notThrowsAsync(no) });
test("fail notThrowsAsync sync", async t => { await t.notThrowsAsync(boom) });
test("fail notThrowsAsync value", async t => { await t.notThrowsAsync(() => 1) });
test("fail unawaited", t => { t.throwsAsync(no) });
test("fail unawaited resolved", t => { t.notThrowsAsync(Promise.resolve()) });
test("pass unawaited but settled", async t => { t.throwsAsync(no) });
test("fail unawaited notThrowsAsync", async t => { t.notThrowsAsync(Promise.resolve()) });

test("pass like", t => {
  t.like({ a: 1, b: { c: 2, d: 3 } }, { b: { c: 2 } }); t.like([1, 2, 3], [1, 2]);
  t.like({ a: undefined }, { b: undefined });
});
test("fail like", t => t.like({ a: 1 }, { a: 2 }));
test("fail like nested", t => t.like({ a: { b: [1, 2] } }, { a: { b: [1, 3] } }));
test("fail like empty", t => t.like({ a: 1 }, {}));
test("fail like primitive", t => t.like(1, { a: 1 }));
test("fail like circular", t => { const s = {}; s.s = s; t.like({ s: {} }, s) });

const order = [];
test("pass teardown", t => {
  t.teardown(() => order.push(1)); t.teardown(async () => { await null; order.push(2) }); t.pass();
});
test("fail teardown error", t => { t.teardown(boom); t.pass() });
test("fail teardown assertion", t => { t.teardown(() => t.pass()); t.pass() });
test("fail teardown nested", t => { t.teardown(() => { try { t.teardown(() => {}) } catch {} }); t.pass() });
test("pass   collapsed \n title ", t => { t.is(t.title, "pass collapsed title"); t.true(t.passed) });
test("pass context", t => { t.deepEqual(t.context, {}); t.context.x = 1; t.is(t.context.x, 1) });
test("pass arguments", (t, a, b) => t.is(a + b, 3), 1, 2);
const macro = test.macro({ exec: (t, a, b) => t.is(a, b), title: (given, a) => `${given} macro ${a}` });
test("pass", macro, 1, 1);
test("fail", macro, 2, 3);
test("pass plain macro", test.macro((t, a) => t.is(a, 1)), 1);
test.skip("skip this", t => t.fail());
test.todo("skip todo");
"""

# Every pair is compared, so each group of equal values must stay complete.
VALUES = r"""
const cycle = depth => { const a = { n: { n: {} } }; (depth ? a.n : a.n.n).n = a; return a };
class A { constructor(x) { this.x = x } }
const B = class A { constructor(x) { this.x = x } };
const f = () => {}, named = { f() {} }.f, shared = { s: 1 };
const values = [
  () => ({}), () => Object.create(null), () => ({ a: undefined }), () => ({ a: 1, b: 2 }), () => ({ b: 2, a: 1 }),
  () => ({ a: 1 }), () => ({ x: 1 }), () => new A(1), () => new B(1), () => new A(2), () => new (class extends A {})(1),
  () => [], () => [undefined], () => [,], () => [1, 2], () => [2, 1], () => Object.assign([1, 2], { k: 1 }),
  () => ({ 0: 1, 1: 2 }), () => ({ 0: 1, 1: 2, length: 2 }), () => ({ length: 0 }), () => ({ length: 1 }), () => ({ length: 1, 0: undefined }),
  () => new Map([[1, 2], [3, 4]]), () => new Map([[3, 4], [1, 2]]), () => new Map([[{ a: 1 }, { b: 1 }]]), () => new Map(),
  () => new Set([1, 2]), () => new Set([2, 1]), () => new Set([{ a: 1 }]), () => new Set(), () => Object.assign(new Set(), { k: 1 }),
  () => new Date(0), () => new Date(1), () => new Date(NaN), () => Object.assign(new Date(0), { k: 1 }),
  () => /a/g, () => /a/i, () => /b/g, () => new Error("a"), () => new Error("b"), () => new TypeError("a"),
  () => Object.assign(new Error("a"), { code: 1 }), () => new Error("a", { cause: 1 }), () => Object.assign(new TypeError("a"), { name: "Error" }),
  () => new Uint8Array([1, 0]), () => new Uint8Array([1, 0, 0]).subarray(0, 2), () => new Uint8Array(2), () => new Uint16Array([1]), () => new Int8Array([1, 0]), () => new Float64Array([NaN]),
  () => 0, () => -0, () => NaN, () => 1n, () => 1, () => "1", () => "", () => null, () => undefined, () => true,
  () => Symbol.for("a"), () => Symbol("a"), () => Symbol.iterator, () => ({ [Symbol.for("a")]: 1, [Symbol.for("b")]: 2 }), () => ({ [Symbol.for("b")]: 2, [Symbol.for("a")]: 1 }),
  () => f, () => () => {}, () => named, () => ({ f }), () => ({ f: named }), () => async () => {}, () => async () => {}, () => ({ g: async () => {} }), () => ({ g: async () => {} }),
  () => cycle(0), () => cycle(1), () => [shared, shared], () => [{ s: 1 }, { s: 1 }],
  () => ({ constructor: 1 }), () => ({ constructor: { name: "Object" } }), () => JSON.parse('{"__proto__":1}'), () => JSON.parse('{"__proto__":2}'),
  () => Object.defineProperty({}, "a", { value: 1 }), () => ({ get a() { return 1 } }), () => ({ [Symbol.toStringTag]: "T" }), () => new WeakMap(),
];
values.forEach((a, i) => values.forEach((b, j) => {
  test(`deep ${i} ${j}`, t => t.deepEqual(a(), b()));
  test(`not ${i} ${j}`, t => t.notDeepEqual(a(), b()));
  test(`in ${i} ${j}`, t => t.deepEqual({ v: [a()] }, { v: [b()] }));
}));
"""

DENO = r"""
Deno.test("pass name", () => {});
Deno.test("pass name", async () => { await null });
Deno.test(function pass_function() {});
Deno.test({ name: "pass options", fn() {} });
Deno.test({ name: "pass split" }, () => {});
Deno.test("pass three", { sanitizeOps: true, sanitizeResources: false, sanitizeExit: true }, () => {});
Deno.test({ fn: function pass_inferred() {} });
Deno.test({ name: "pass inert", only: false, permissions: "inherit", timeout: 0, retry: 0, repeats: 0, ignore: undefined, fn() {} });
Deno.test("pass value", () => 7);
Deno.test("fail throw", () => { throw Error("bad") });
Deno.test("fail undefined", () => { throw undefined });
Deno.test("fail reject", async () => { throw Error("bad") });
Deno.test("fail thenable", () => ({ then(_, bad) { bad(Error("bad")) } }));
Deno.test("fail options", { ignore: false }, () => { throw Error("bad") });
Deno.test.ignore("skip name", () => { throw Error("bad") });
Deno.test({ name: "skip options", ignore: true, fn() { throw Error("bad") } });
Deno.test("skip three", { ignore: true }, () => { throw Error("bad") });
Deno.test.ignore({ name: "skip both", ignore: false, fn() { throw Error("bad") } });
"""


def command(*args, cwd=None, env=None):
    return sp.run(
        [str(a) for a in args],
        cwd=cwd,
        env=os.environ | (env or {}),
        stdin=sp.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


class ExtraNative(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="extra native ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def native(self, *files, match=""):
        args = [BIN, "--native", "--json", "--serial", "--no-isolate"]
        if match:
            args.extend(["-t", match])
        for i, source in enumerate(files):
            path = self.root / f"{i}.test.js"
            prefix = "" if "Deno.test" in source else 'import test from "ava";\n'
            path.write_text(prefix + source)
            args.append(path)
        proc = command(*args, cwd=self.root)
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, int(report["failed"] > 0), proc)
        self.assertEqual(report["engine"], "blood")
        report["errors"] = [s.partition(" > ")[2] for s in report["errors"]]
        return report

    def ava(self, source):
        if not RUNNERS:
            return None
        local = self.root / "node_modules"
        if not local.exists():
            local.mkdir()
            modules = Path(RUNNERS).expanduser().resolve() / "node_modules"
            (local / "ava").symlink_to(modules / "ava")
            (self.root / "package.json").write_text('{"type": "module"}')
        (self.root / "case.test.js").write_text('import test from "ava";\n' + source)
        cli = (local / "ava").resolve() / "entrypoints" / "cli.js"
        return command("node", cli, "--tap", "case.test.js", cwd=self.root)

    def deno(self, source):
        if not shutil.which("deno"):
            return None
        (self.root / "case.test.js").write_text(source)
        env = {"DENO_DIR": str(self.root / ".deno"), "DENO_NO_UPDATE_CHECK": "1"}
        args = ("test", "--no-config", "--reporter=tap", "case.test.js")
        return command("deno", *args, cwd=self.root, env=env | {"NO_COLOR": "1"})

    @staticmethod
    def tap_failures(proc):
        found = re.findall(r"^not ok \d+ - (.*)$", proc.stdout, re.MULTILINE)
        return sorted(name for name in found if not name.endswith(" # TODO"))

    def check_named(self, source, reference):
        """Check outcomes against the test names, natively and for real."""
        report = self.native(source)
        failed = sorted(e.split(":")[0] for e in report["errors"])
        self.assertEqual(report["failed"], len(failed), report)
        self.assertTrue(all(n.startswith("fail") for n in failed), failed)
        listed = re.findall(r'^(?:test|Deno\.test)\S*\(.*?"(\w+)', source, re.MULTILINE)
        self.assertEqual(report["failed"], listed.count("fail"), failed)
        self.assertEqual(report["skipped"], listed.count("skip"), report)
        proc = reference(source)
        if proc:
            self.assertEqual(self.tap_failures(proc), failed, proc)

    def check_rejected(self, source, message, reference=None):
        report = self.native(source)
        self.assertEqual((report["passed"], report["failed"]), (0, 1), report)
        self.assertIn(message, report["errors"][0])
        if reference and (proc := reference(source)):
            self.assertNotEqual(proc.returncode, 0, proc)

    def test_ava_outcomes(self):
        self.check_named(AVA, self.ava)

    def test_ava_deep_equality(self):
        proc = self.ava(VALUES)
        report = self.native(VALUES)
        self.assertNotIn("not supported", "\n".join(report["errors"]))
        failed = {e.split(":")[0] for e in report["errors"]}
        for name in ("deep 0 0", "deep 3 4", "not 22 23", "not 9 7", "in 7 8"):
            self.assertNotIn(name, failed)
        for name in ("deep 22 23", "deep 7 9", "deep 14 15", "not 12 13"):
            self.assertIn(name, failed)
        if proc:
            self.assertEqual(failed ^ set(self.tap_failures(proc)), set())

    def test_ava_registration_errors(self):
        for source, message in (
            ("test(t => t.pass())", "must have a title"),
            ("test('', t => t.pass())", "must have a title"),
            ("test('a')", "Expected an implementation"),
            ("test.skip('a')", "Expected an implementation"),
            ("test.todo('a', t => t.pass())", "not allowed"),
            ("test.todo()", "must have a title"),
            ("test('a b', t => t.pass()); test('a  b', t => t.pass())", "Duplicate"),
        ):
            with self.subTest(source):
                self.check_rejected(source, message, self.ava)

    def test_ava_unsupported_is_explicit(self):
        names = ("before", "after", "beforeEach", "afterEach", "only", "failing")
        for name in names + ("serial.before", "skipIf", "runIf"):
            with self.subTest(name):
                source = f"test('a', t => t.pass()); test.{name}('b', t => t.pass())"
                self.check_rejected(source, f"test.{name} is not supported")
        self.check_rejected(
            "test('a', t => t.pass()); test.serial('b', t => t.pass())",
            "after a concurrent test",
        )
        for body in (
            "t.snapshot(1)",
            "t.log(1)",
            "t.timeout(9)",
            "t.try(() => {})",
            "t.snapshot.skip()",
            "t.teardown({})",
            "t.notDeepEqual(new Number(1), 2n ** 2n === 4n && new Number(2))",
            "t.notDeepEqual(new ArrayBuffer(1), new ArrayBuffer(2))",
        ):
            with self.subTest(body):
                # Swallowing the error must not turn the test green.
                source = f"test('a', t => {{ t.pass(); try {{ {body} }} catch {{}} }})"
                self.check_rejected(source, "not supported")
        self.check_rejected(
            "test('a', t => { t.pass(); return { subscribe() {} } })", "not supported"
        )

    def test_ava_serial_filter_and_files(self):
        source = """
        const seen = [];
        test.serial("one", async t => { await null; seen.push(1); t.pass() });
        test.serial("two", t => t.deepEqual(seen, [1]));
        test("three", t => t.pass());
        """
        report = self.native(source)
        self.assertEqual((report["passed"], report["failed"]), (3, 0), report)
        report = self.native(source, match="three")
        self.assertEqual((report["passed"], report["skipped"]), (1, 2), report)
        # Titles may repeat across files, even if a file fails to load.
        reports = self.native("test('a', t => t.pass()); boom()", source, source)
        self.assertEqual((reports["passed"], reports["failed"]), (6, 1), reports)
        self.assertIn("boom", reports["errors"][0])

    def test_ava_failure_message(self):
        report = self.native("test('a', t => t.is(1, 2, 'bad value'))")
        self.assertIn("t.is(): bad value: expected 1 toBe 2", report["errors"][0])

    def test_deno_outcomes(self):
        self.check_named(DENO, self.deno)

    def test_deno_registration_errors(self):
        for source, message in (
            ("Deno.test('', () => {})", "non-empty name"),
            ("Deno.test(() => {})", "non-empty name"),
            ("Deno.test('a')", "options must be an object"),
            ("Deno.test(null)", "options must be an object"),
            ("Deno.test('a', {})", "Missing test function"),
            ("Deno.test({ name: 'a', ignore: true })", "Missing test function"),
            ("Deno.test('a', { name: 'b' }, () => {})", "two names"),
            ("Deno.test('a', { fn() {} }, () => {})", "two test functions"),
            ("Deno.test({ name: 'a', fn() {} }, () => {})", "two test functions"),
        ):
            with self.subTest(source):
                self.check_rejected(source, message, self.deno)

    def test_deno_unsupported_is_explicit(self):
        for source, message in (
            ("Deno.test('a', t => t.step('b', () => {}))", "zero-argument"),
            ("Deno.test('a', function* () {})", "Generator"),
            ("Deno.test({ name: 'a', only: true, fn() {} })", "option only"),
            ("Deno.test({ name: 'a', timeout: 5, fn() {} })", "option timeout"),
            ("Deno.test({ name: 'a', permissions: 'none', fn() {} })", "permissions"),
            ("Deno.test({ name: 'a', other: 1, fn() {} })", "option other"),
            ("Deno.test.only('a', () => {})", "Deno.test.only"),
            ("Deno.test.beforeAll(() => {})", "Deno.test.beforeAll"),
            ("Deno.test('a', () => { Deno.readTextFileSync('b') })", "Deno.readText"),
        ):
            with self.subTest(source):
                self.check_rejected(source, message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
