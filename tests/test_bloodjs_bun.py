"""Bun imports in the interpreter and in the standalone, JSC-free CLI."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'import { test, expect, jest, spyOn, mock, afterEach } from "bun:test";\n'


class BloodBunMocks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "example.test.ts"
        self.env = {**os.environ, "PATH": "", "HOME": tmp.name,
                    "XDG_CACHE_HOME": str(self.root / ".cache"), "BLOODTEST_NO_CACHE": "1"}

    def check(self, code, passed, failed=0, header=HEADER):
        self.case.write_text(header + code)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            proc = subprocess.run(
                [ROOT / binary, mode, "--serial", "--json", self.case], cwd=self.root,
                env=self.env, text=True, capture_output=True, timeout=10, check=False,
            )
            self.assertEqual(proc.returncode, int(failed > 0), proc)
            data = json.loads(proc.stdout)
            self.assertEqual(
                tuple(data[k] for k in ("engine", "files", "passed", "failed", "skipped")),
                ("bloodjs", 1, passed, failed, 0), data,
            )
            self.assertEqual(len(data["errors"]), failed, data)
        return data

    def test_histories_scopes_and_temporary_implementations(self):
        self.check("""
            const obj = { add: (n) => n + 4 };
            const original = obj.add;
            afterEach(() => { mock.restore(); });
            test("spy", () => {
                const f = spyOn(obj, "add");
                expect(jest.spyOn(obj, "add")).toBe(f);
                expect(obj.add(2)).toBe(6);
                expect(f.mock.contexts[0]).toBe(obj);
                expect(f.mock.instances).toHaveLength(1);
                expect(f.mock.instances[0]).toBe(obj);
                expect(f.mock.lastCall).toEqual([2]);
                const saved = f.mock;
                f.mockClear();
                expect(saved.calls).toEqual([[2]]);
                expect(f.mock.calls).toEqual([]);
                f.mockReturnValueOnce(9);
                expect(() => f.withImplementation(() => 8, () => {
                    expect(obj.add(2)).toBe(8);
                    throw new Error("restore now");
                })).toThrow("restore now");
                expect(obj.add(1)).toBe(9);
                expect(obj.add(2)).toBe(6);
                expect(f).toHaveNthReturnedWith(2, 9);
            });
            test("restored", () => {
                expect(obj.add).toBe(original);
                const f = mock(() => 5).mockName("fetch");
                expect(f()).toBe(5);
                expect(jest.fn).toBe(mock);
                expect(f.getMockName()).toBe("fetch");
                expect(f.mockReset()).toBe(f);
                expect(f()).toBeUndefined();
                f.mockReturnValueOnce(3);
                expect(f()).toBe(3);
            });
        """, 2)

    def test_distinct_owners_and_repair(self):
        code = """
            import {vi} from "vitest";
            import {value} from "./data";
            test("owner", () => {
                const v = vi.fn(() => 1);
                const b = mock(() => value);
                v();
                b();
                mock.clearAllMocks();
                expect(v).toHaveBeenCalledOnce();
                expect(b).not.toHaveBeenCalled();
                b();
                vi.resetAllMocks();
                expect(b).toHaveReturnedWith(2);
                expect(v).not.toHaveBeenCalled();
                expect(v()).toBe(1);
            });
        """
        for value in (2, 3, 2):
            (self.root / "data.ts").write_text(f"export const value = {value};")
            failed = int(value != 2)
            result = self.check(code, 1 - failed, failed)
            if failed:
                self.assertIn("owner:", result["errors"][0])
                self.assertIn("toHaveReturnedWith", result["errors"][0])

    def test_failures_never_retry_on_a_different_engine(self):
        report = self.check("""
            test("wrong", () => { const f = mock(() => 8); f(); expect(f).toHaveReturnedWith(7); });
            test("implementation", () => { mock(() => { throw Error("broken"); })(); });
            test("async", () => mock(async () => { await Promise.resolve(1); throw Error("late"); })());
            test("invalid spy", () => spyOn({field: 2}, "field"));
            test("invalid module", () => mock.module("./absent", () => ({})));
            test("following", () => expect(true).toBeTruthy());
        """, 1, 5)
        for index, name in enumerate(("wrong", "implementation", "async", "invalid spy", "invalid module")):
            self.assertIn(name + ":", report["errors"][index])

    def test_bun_expect_scoped_matchers_and_failure_propagation(self):
        data = self.check("""
            test("types", () => {
                const f = mock(() => x => x * 2);
                expect(f).toBeTypeOf("function");
                expect(f()).toBeFunction();
                expect(f).toHaveReturnedWith(expect.any(Function));
                expect([2, {ok:true}]).toEqual([expect.any(Number), {ok:expect.anything()}]);
                expect(-3).toBeOdd();
                expect(false).not.toBeTrue();
                expect(Symbol("s")).toBeSymbol();
                expect([1, 2]).toBeArrayOfSize(2);
                expect([]).toBeEmpty();
                expect("ready").toEndWith("dy");
                expect(2).toBeWithin(1, 3);
            });
            test("unreachable", () => {
                const error = Error("exact");
                expect(() => expect.unreachable(error)).toThrow(error);
                expect(() => expect.unreachable()).toThrow(/unreachable/);
                expect(() => expect(() => 1).toHaveReturnedWith(1)).toThrow("must be a mock function");
            });
            test("wrong type", () => expect([2]).toEqual([expect.any(String)]));
            test("wrong negation", () => expect(3).not.toBeOdd());
            test("invalid bound", () => expect(5).not.toBeWithin(1));
            test("capability", () => expect(() => mock(async () => { await Promise.resolve(1); return 1; })).toThrow(/unsupported/));
            test("suspends", async () => expect(await mock(async n => { await Promise.resolve(1); return n; })(4)).toBe(4));
        """, 3, 4)
        for index, name in enumerate(("wrong type", "wrong negation", "invalid bound", "capability")):
            self.assertIn(name + ":", data["errors"][index])
        self.assertIn("expected function toThrow", data["errors"][3])

    def test_spy_calls_the_original_with_its_receiver(self):
        self.check("""
            test("receiver", () => {
                const obj = {n: 6, read: function (extra) { return this.n + extra; }};
                const spy = spyOn(obj, "read");
                expect(obj.read(1)).toBe(7);
                expect(obj["read"](2)).toBe(8);
                expect(spy.mock.contexts[1]).toBe(obj);
                spy.mockReturnThis();
                expect(obj.read()).toBe(obj);
                spy.mockRestore();
                expect(obj.read(3)).toBe(9);
            });
        """, 1)

    def test_no_bun_mock_globals(self):
        report = self.check('test("ordinary", () => mock(() => 1));', 0, 1, header="")
        self.assertIn("Undefined name 'mock'", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
