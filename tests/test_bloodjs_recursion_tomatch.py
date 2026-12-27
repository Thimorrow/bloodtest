"""Differential tests for expect(error).toMatchObject and --large recursion bounds."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class RecursionAndToMatchObjectTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def run_cli(self, binary, *args, status=0, timeout=30):
        proc = subprocess.run([binary, *args], env=self.env, cwd=self.root,
                              timeout=timeout, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def run_suite(self, source, passed=1, failed=0, skipped=0, large=False, message="",
                  filename="sample.test.js"):
        entry = self.root / filename
        entry.write_text(source)
        opts = ["--large"] if large else []
        last = None
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, large=large):
                out = self.run_cli(ROOT / binary, mode, "--json", *opts, entry,
                                   status=int(failed > 0))
                report = json.loads(out)
                self.assertEqual(report["engine"], "bloodjs")
                self.assertEqual(
                    (report["files"], report["passed"], report["failed"], report["skipped"]),
                    (1, passed, failed, skipped),
                    report,
                )
                if message:
                    self.assertIn(message, " ".join(report["errors"]))
                last = report
        return last

    def test_error_to_match_object_positive(self):
        source = """
            class SMTPError extends Error {
                constructor(message, code, responseCode, command) {
                    super(message);
                    this.name = "SMTPError";
                    this.code = code;
                    this.responseCode = responseCode;
                    this.command = command;
                }
            }

            test("plain Error matches name and message", () => {
                const err = new Error("boom");
                expect(err).toMatchObject({ name: "Error", message: "boom" });
                expect(err).toMatchObject({ message: "boom" });
                expect(err).toMatchObject({ stack: expect.any(String) });
                expect(err).toMatchObject({ message: expect.stringContaining("oo") });
                expect(err).toMatchObject({});
            });

            test("subclass Error matches custom fields", () => {
                const err = new SMTPError("Mailbox unavailable", "EENVELOPE", 550, "RCPT TO");
                expect(err).toMatchObject({
                    name: "SMTPError",
                    message: "Mailbox unavailable",
                    code: "EENVELOPE",
                    responseCode: 550,
                });
                expect(err).toMatchObject({ code: "EENVELOPE", command: "RCPT TO" });
            });

            test("builtin Error subclasses match name", () => {
                expect(new TypeError("bad type")).toMatchObject({ name: "TypeError", message: "bad type" });
                expect(new RangeError("out of range")).toMatchObject({ name: "RangeError", message: "out of range" });
            });

            test("nested Errors in objects, arrays, cause, and errors array", () => {
                const inner = Object.assign(new Error("conn refused"), { code: "ECONNREFUSED" });
                const outer = Object.assign(new Error("send failed", { cause: inner }), {
                    errors: [new SMTPError("first", "E1", 450, "MAIL"), new Error("second")],
                });
                expect(outer).toMatchObject({
                    message: "send failed",
                    cause: { name: "Error", message: "conn refused", code: "ECONNREFUSED" },
                    errors: [
                        { name: "SMTPError", code: "E1", responseCode: 450 },
                        { name: "Error", message: "second" },
                    ],
                });
                expect({ err: outer }).toMatchObject({ err: { message: "send failed", cause: { code: "ECONNREFUSED" } } });
                expect([inner]).toMatchObject([{ code: "ECONNREFUSED" }]);
            });

            test("Error as expected subset ignores stack line difference", () => {
                const a = Object.assign(new Error("same"), { code: "EOK" });
                const b = new Error("same");
                expect(a).toMatchObject(b);
                expect({ err: a }).toMatchObject({ err: b });
                const c = new SMTPError("smtp", "E1", 550, "DATA");
                const d = new SMTPError("smtp", "E1", 550, "DATA");
                expect(c).toMatchObject(d);
            });

            test("cyclic Error cause terminates cleanly", () => {
                const a = new Error("loop");
                a.cause = a;
                const b = new Error("loop");
                b.cause = b;
                expect(a).toMatchObject({ message: "loop", cause: { message: "loop" } });
                expect(a).not.toMatchObject({ message: "loop", cause: { message: "nope" } });
                expect(a).toMatchObject(b);
            });

            test("negative assertions pass for mismatches", () => {
                const err = new SMTPError("fail", "EENVELOPE", 550, "RCPT");
                expect(err).not.toMatchObject({ name: "Error" });
                expect(err).not.toMatchObject({ message: "other" });
                expect(err).not.toMatchObject({ code: "EAUTH" });
                expect(err).not.toMatchObject({ missing: undefined });
                expect(err).not.toMatchObject([]);
                expect(new Error("a")).not.toMatchObject(new Error("b"));
                expect(new TypeError("a")).not.toMatchObject(new Error("a"));
            });
        """
        if NODE:
            probe = self.root / "node_error_probe.mjs"
            probe.write_text("""
                class SMTPError extends Error {
                    constructor(message, code, responseCode, command) {
                        super(message);
                        this.name = "SMTPError";
                        this.code = code;
                        this.responseCode = responseCode;
                        this.command = command;
                    }
                }
                const err = new SMTPError("Mailbox unavailable", "EENVELOPE", 550, "RCPT TO");
                console.log(JSON.stringify([err.name, err.message, err.code, err.responseCode, err.command]));
            """)
            self.assertEqual(
                json.loads(self.run_cli(NODE, probe)),
                ["SMTPError", "Mailbox unavailable", "EENVELOPE", 550, "RCPT TO"],
            )
        self.run_suite(source, passed=7, failed=0)

    def test_error_to_match_object_mismatches_fail(self):
        cases = [
            ("wrong name", 'expect(new TypeError("x")).toMatchObject({ name: "Error" });'),
            ("wrong message", 'expect(new Error("a")).toMatchObject({ message: "b" });'),
            ("missing custom field", 'expect(new Error("a")).toMatchObject({ code: "ENOENT" });'),
            ("missing undefined field", 'expect(new Error("a")).toMatchObject({ missing: undefined });'),
            (
                "wrong custom field value",
                'const e = Object.assign(new Error("a"), { code: "EENVELOPE" }); expect(e).toMatchObject({ code: "EAUTH" });',
            ),
            (
                "nested error mismatch",
                'expect({ err: new Error("a") }).toMatchObject({ err: { message: "b" } });',
            ),
            ("expected Error message mismatch", 'expect(new Error("a")).toMatchObject(new Error("b"));'),
            ("expected Error name mismatch", 'expect(new TypeError("a")).toMatchObject(new Error("a"));'),
            (
                "expected Error extra field mismatch",
                'const b = Object.assign(new Error("a"), { code: 1 }); expect(new Error("a")).toMatchObject(b);',
            ),
        ]
        for label, body in cases:
            with self.subTest(case=label):
                self.run_suite(f'test("{label}", () => {{ {body} }});', passed=0, failed=1)

    def test_to_match_object_rejects_non_objects(self):
        cases = [
            'expect(null).toMatchObject({});',
            'expect(new Error("a")).toMatchObject(null);',
            'expect(undefined).toMatchObject(new Error("a"));',
            'expect(123).toMatchObject(new Error("a"));',
            'expect(new Error("a")).toMatchObject("a");',
        ]
        for body in cases:
            with self.subTest(body=body):
                self.run_suite(
                    f'test("reject", () => {{ {body} }});',
                    passed=0,
                    failed=1,
                    message="toMatchObject requires two objects or arrays",
                )

    def test_large_normalized_host_recursion_depths(self):
        # Exercises normalized depth steps in array_api, proxy_keys, node_assert,
        # and node_inspect under --large without overflowing stack.
        source = """
            import assert from "node:assert";
            import util from "node:util";

            test("nested array map recursion under --large", () => {
                function recMap(n) {
                    if (n === 0) return 1;
                    return [n].map(() => recMap(n - 1))[0];
                }
                expect(recMap(45)).toBe(1);
            });

            test("nested Proxy ownKeys and descriptor recursion under --large", () => {
                function wrap(n) {
                    const target = { v: n };
                    return new Proxy(target, {
                        ownKeys(t) {
                            return n === 0 ? Reflect.ownKeys(t) : Reflect.ownKeys(wrap(n - 1));
                        },
                        getOwnPropertyDescriptor(t, k) {
                            return n === 0 ? Reflect.getOwnPropertyDescriptor(t, k) : Reflect.getOwnPropertyDescriptor(wrap(n - 1), k);
                        },
                    });
                }
                expect(Object.keys(wrap(16))).toEqual(["v"]);
                expect(Object.getOwnPropertyDescriptor(wrap(16), "v").value).toBe(0);
            });

            test("nested assert.throws recursion under --large", () => {
                function recAssert(n) {
                    if (n === 0) return 7;
                    let out = 0;
                    assert.throws(() => { throw new Error("x"); }, () => { out = recAssert(n - 1); return true; });
                    return out;
                }
                expect(recAssert(20)).toBe(7);
            });

            test("nested util.inspect custom recursion under --large", () => {
                const custom = util.inspect.custom;
                function recInspect(n) {
                    if (n === 0) return "done";
                    const obj = { [custom]() { return recInspect(n - 1); } };
                    return util.inspect(obj);
                }
                expect(recInspect(20)).toBe("done");
            });

            test("intentional failure still propagates", () => {
                expect(1 + 1).toBe(3);
            });
        """
        self.run_suite(source, passed=4, failed=1, large=True, message="expected 2 toBe 3")

        # Default (non---large) limits remain unchanged.
        self.run_suite("""
            import util from "node:util";
            test("default inspect recursion limit unchanged", () => {
                const custom = util.inspect.custom;
                function recInspect(n) {
                    if (n === 0) return "done";
                    const obj = { [custom]() { return recInspect(n - 1); } };
                    return util.inspect(obj);
                }
                expect(recInspect(12)).toBe("done");
            });
        """, passed=0, failed=1, large=False, message="recursion limit")

        self.run_suite("""
            import assert from "node:assert";
            test("default assert recursion limit unchanged", () => {
                function recAssert(n) {
                    if (n === 0) return 7;
                    let out = 0;
                    assert.throws(() => { throw new Error("x"); }, () => { out = recAssert(n - 1); return true; });
                    return out;
                }
                expect(recAssert(20)).toBe(7);
            });
        """, passed=0, failed=1, large=False, message="Assertion recursion limit exceeded")


if __name__ == "__main__":
    unittest.main()
