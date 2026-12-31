"""Vitest mocks in the standalone BloodJS engine. Run after make bloodjs.

Set BLOODTEST_RUNNERS to an npm project with Vitest to run the same sources
there and compare the result of every test.
"""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")
NODE = shutil.which("node")
HEAD = 'import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";\n'

# Every test passes, except those with a name starting with "fails".
SHARED = {
    "suspension": """
        test("async mock resumes and returns its value", async () => {
            const f = vi.fn(async () => await Promise.resolve(1));
            const pending = f();
            expect(f.mock.results[0].value).toBe(pending);
            expect(await pending).toBe(1);
        });
    """,
    "identity": """
        test("function identity", () => {
            const f = vi.fn(), g = vi.fn();
            expect(typeof f).toBe("function");
            expect(typeof f.mockClear).toBe("function");
            expect(typeof f.mock).toBe("object");
            expect(typeof vi).toBe("object");
            expect(f).toBe(f);
            expect(f).not.toBe(g);
            expect(f).toEqual(f);
            expect(f).not.toEqual(g);
            expect(f.mock).toBe(f.mock);
            expect(f.mockReturnValue(1)).toBe(f);
            expect(f.mockName("n").mockClear().mockReset()).toBe(f);
            expect(vi.fn(f)).toBe(f);
            expect(vi.mocked(f)).toBe(f);
            expect(f ? 1 : 2).toBe(1);
        });
        test("mocks are distinct collection keys", () => {
            const f = vi.fn(), g = vi.fn();
            const names = new Map([[f, "f"], [g, "g"], [f.mockClear, "clear"]]);
            expect(names.size).toBe(3);
            expect(names.get(f)).toBe("f");
            expect(names.get(g)).toBe("g");
            expect(new Set([f, g, f]).size).toBe(2);
            expect([g, f].indexOf(f)).toBe(1);
        });
        test("isMockFunction", () => {
            const f = vi.fn();
            const values = [f, () => 1, f.mock, f.mockClear, null, undefined, 1, vi];
            expect(values.map(v => vi.isMockFunction(v)))
                .toEqual([true, false, false, false, false, false, false, false]);
        });
        test("names", () => {
            const f = vi.fn();
            expect(f.getMockName()).toBe("vi.fn()");
            expect(f.mockName("load").getMockName()).toBe("load");
            expect(f.mockClear().getMockName()).toBe("load");
            expect(f.mockReset().getMockName()).toBe("vi.fn()");
            expect(f.mockName("").getMockName()).toBe("vi.fn()");
        });
    """,
    "calls": """
        test("arguments keep identity and arity", () => {
            const f = vi.fn(), row = {id: 1};
            f(); f(undefined); f(row, [2, 3], "x");
            expect(f.mock.calls).toEqual([[], [undefined], [{id: 1}, [2, 3], "x"]]);
            expect(f.mock.calls.map(c => c.length)).toEqual([0, 1, 3]);
            expect(f.mock.calls[2][0]).toBe(row);
            expect(f.mock.lastCall).toBe(f.mock.calls[2]);
            row.id = 9;
            expect(f).toHaveBeenCalledWith({id: 9}, [2, 3], "x");
            expect(f).not.toHaveBeenCalledWith({id: 1}, [2, 3], "x");
        });
        test("calls is live until it is cleared", () => {
            const f = vi.fn(), calls = f.mock.calls, state = f.mock;
            expect(f.mock.lastCall).toBeUndefined();
            f(1);
            expect(calls).toHaveLength(1);
            expect(calls).toBe(f.mock.calls);
            f.mockClear(); f(2); f(3);
            expect(calls).toEqual([[1]]);
            expect(state.calls).toEqual([[2], [3]]);
        });
        test("results record returns, throws and nesting", () => {
            const error = new Error("no");
            let inner;
            const f = vi.fn((x) => {
                if (x === 0) { inner = f.mock.results[0].type; throw error; }
                return {x};
            });
            let caught;
            try { f(0); } catch (e) { caught = e; }
            const value = f(5);
            expect(caught).toBe(error);
            expect(inner).toBe("incomplete");
            expect(f.mock.results[0].type).toBe("throw");
            expect(f.mock.results[0].value).toBe(error);
            expect(f.mock.results[1]).toEqual({type: "return", value: {x: 5}});
            expect(f.mock.results[1].value).toBe(value);
            expect(Object.keys(f.mock.results[1])).toEqual(["type", "value"]);
        });
        test("clearing during a call", () => {
            const f = vi.fn(() => { f.mockClear(); return 1; });
            expect(f()).toBe(1);
            expect(f.mock.results).toEqual([]);
            expect(f).not.toHaveBeenCalled();
        });
        test("invocation order spans mocks", () => {
            const a = vi.fn(), b = vi.fn();
            a(); b(); a();
            const start = a.mock.invocationCallOrder[0];
            expect(a.mock.invocationCallOrder).toEqual([start, start + 2]);
            expect(b.mock.invocationCallOrder).toEqual([start + 1]);
            expect(a).toHaveBeenCalledBefore(b);
            expect(b).toHaveBeenCalledAfter(a);
            expect(b).not.toHaveBeenCalledBefore(a);
            const never = vi.fn();
            expect(never).not.toHaveBeenCalledBefore(a);
            expect(never).toHaveBeenCalledBefore(a, false);
            expect(a).not.toHaveBeenCalledBefore(never);
        });
        test("callbacks, methods and destructured state", () => {
            const double = vi.fn((x) => x * 2);
            expect([3, 4].map(double)).toEqual([6, 8]);
            expect(double.mock.calls).toEqual([[3, 0, [3, 4]], [4, 1, [3, 4]]]);
            expect([1, 2, 3].filter(vi.fn((x) => x > 1))).toEqual([2, 3]);
            expect([1, 2, 3].reduce(vi.fn((a, b) => a + b), 1)).toBe(7);
            expect(Array.from([1, 2], double)).toEqual([2, 4]);
            expect([2, 1, 3].sort(vi.fn((a, b) => a - b))).toEqual([1, 2, 3]);
            const service = {load: vi.fn(() => "ok")};
            expect(service.load("a")).toBe("ok");
            expect(service.load).toHaveBeenCalledWith("a");
            const {calls, lastCall} = service.load.mock;
            expect(calls).toEqual([["a"]]);
            expect(lastCall).toEqual(["a"]);
            const optional = {load: undefined};
            expect(optional.load?.()).toBeUndefined();
        });
        test("toThrow runs a mock", () => {
            const f = vi.fn(() => { throw new Error("offline now"); });
            expect(f).toThrow("offline");
            expect(vi.fn()).not.toThrow();
            expect(f).toHaveBeenCalledTimes(1);
        });
    """,
    "behavior": """
        test("once values run first, in order", () => {
            const f = vi.fn(() => "initial")
                .mockReturnValueOnce("first")
                .mockImplementationOnce((x) => x * 2)
                .mockReturnValueOnce(undefined)
                .mockThrowOnce("bad");
            expect([f(), f(4), f()]).toEqual(["first", 8, undefined]);
            let caught;
            try { f(); } catch (e) { caught = e; }
            expect(caught).toBe("bad");
            expect([f(), f()]).toEqual(["initial", "initial"]);
        });
        test("fixed results", () => {
            const value = {a: 1}, f = vi.fn();
            expect(f()).toBeUndefined();
            expect(f.mockReturnValue(value)()).toBe(value);
            expect(f.mockReturnValueOnce(2)()).toBe(2);
            expect(f()).toBe(value);
            expect(f.mockImplementation((a, b) => a + b)(1, 2)).toBe(3);
            expect(f.mockImplementation(undefined)()).toBeUndefined();
            expect(vi.fn(() => 1).mockReturnValue(undefined)()).toBeUndefined();
            const error = new Error("always");
            f.mockThrow(error);
            expect(f).toThrow("always");
            expect(f).toThrow("always");
        });
        test("an undefined one-time implementation falls back", () => {
            const f = vi.fn(() => 1).mockImplementationOnce(undefined).mockReturnValueOnce(2);
            expect([f(), f(), f()]).toEqual([1, 2, 1]);
        });
        test("clear keeps behavior", () => {
            const f = vi.fn(() => "initial").mockReturnValue("fixed").mockReturnValueOnce("once");
            f(); f.mockReturnValueOnce("next");
            expect(f.mockClear().mock.calls).toEqual([]);
            expect([f(), f()]).toEqual(["next", "fixed"]);
        });
        test("reset and restore bring back the initial implementation", () => {
            const f = vi.fn(() => "initial").mockReturnValue("fixed").mockReturnValueOnce("once");
            f();
            f.mockReturnValueOnce("stale").mockReset();
            expect(f).not.toHaveBeenCalled();
            expect(f()).toBe("initial");
            f.mockReturnValue(3);
            expect(f.mockRestore()).toBeUndefined();
            expect(f.mock.results).toEqual([]);
            expect(f()).toBe("initial");
            expect(vi.fn().mockReturnValue(1).mockReset()()).toBeUndefined();
        });
        test("getMockImplementation", () => {
            const one = () => 1, two = () => 2, f = vi.fn(one);
            expect(f.getMockImplementation()).toBe(one);
            expect(f.mockImplementationOnce(two).getMockImplementation()).toBe(two);
            f();
            expect(f.getMockImplementation()).toBe(one);
            expect(vi.fn().getMockImplementation()).toBeUndefined();
        });
        test("all mocks", () => {
            const f = vi.fn(() => 1).mockReturnValue(2), g = vi.fn();
            f(); g(5);
            expect(vi.clearAllMocks()).toBe(vi);
            expect(f).not.toHaveBeenCalled();
            expect(g).not.toHaveBeenCalled();
            expect(f()).toBe(2);
            vi.restoreAllMocks();
            expect(f).toHaveBeenCalledTimes(1);
            expect(f()).toBe(2);
            vi.resetAllMocks();
            expect(f).not.toHaveBeenCalled();
            expect(f()).toBe(1);
        });
        test("mocks wrap mocks", () => {
            const inner = vi.fn((x) => x + 1), outer = vi.fn();
            outer.mockImplementation(inner);
            expect(outer(1)).toBe(2);
            expect(inner).toHaveBeenCalledWith(1);
        });
        test("types are erased", () => {
            const f = vi.fn<(x: number) => string>((x: number) => `n${x}`);
            expect(f(2)).toBe("n2");
        });
    """,
    # Mocks created outside the tests keep data that later tests must not reuse.
    "retention": """
        const shared = vi.fn((row) => ({got: row}));
        const queue = vi.fn();
        const saved = [];
        let local;
        test("retain objects", () => {
            const row = {id: 1, tags: ["a", {deep: true}]};
            saved.push(shared(row));
            queue.mockReturnValueOnce({kept: [1, 2]}).mockImplementationOnce(() => row.tags);
            local = vi.fn(() => row.id);
        });
        test("allocate over a released region", () => {
            const junk = Array.from([1, 2, 3, 4, 5, 6, 7, 8], (n) => ({id: n, tags: [n, {deep: n}]}));
            const other = vi.fn();
            junk.forEach((item) => other(item));
            expect(other).toHaveBeenCalledTimes(8);
        });
        test("retained data is intact", () => {
            expect(shared.mock.calls).toEqual([[{id: 1, tags: ["a", {deep: true}]}]]);
            expect(shared.mock.results[0].value).toBe(saved[0]);
            expect(shared.mock.calls[0][0]).toBe(saved[0].got);
            expect(queue()).toEqual({kept: [1, 2]});
            expect(queue()).toEqual(["a", {deep: true}]);
            expect(local()).toBe(1);
            expect(local).toHaveBeenCalledTimes(1);
        });
        test("clear all reaches older mocks", () => {
            vi.fn()(1);
            vi.clearAllMocks();
            expect(shared.mock.calls).toEqual([]);
            expect(local).not.toHaveBeenCalled();
            shared({id: 2});
        });
        test("state after a clear also survives", () => {
            const junk = [{id: 7}, {id: 8}];
            expect(shared).toHaveBeenCalledExactlyOnceWith({id: 2});
            expect(junk).toHaveLength(2);
        });
        describe("setup", () => {
            let f;
            const log = vi.fn();
            beforeEach(() => { f = vi.fn(() => "fresh"); });
            beforeEach(() => vi.clearAllMocks());
            afterEach(() => { log(f.mock.calls.length); });
            test("one", () => { f(1); f(2); expect(f).toHaveBeenCalledTimes(2); });
            test("two", () => {
                expect(f).not.toHaveBeenCalled();
                expect(log).not.toHaveBeenCalled();
                expect(f()).toBe("fresh");
            });
        });
        describe("cleanup", () => {
            const cleanup = vi.fn();
            describe("inner", () => {
                beforeEach(() => cleanup);
                test("not yet", () => expect(cleanup).not.toHaveBeenCalled());
            });
            test("a returned mock is a cleanup function", () => expect(cleanup).toHaveBeenCalledOnce());
        });
    """,
}

# Each assertion must hold as written and fail when negated.
TRUE = [
    "expect(f).toHaveBeenCalled()", "expect(f).toBeCalled()",
    "expect(f).toHaveBeenCalledTimes(3)", "expect(f).toBeCalledTimes(3)",
    "expect(one).toHaveBeenCalledOnce()",
    "expect(f).toHaveBeenCalledWith(1, undefined)", "expect(f).toBeCalledWith({a: [2]})",
    "expect(f).toHaveBeenCalledWith({a: [2], b: undefined})", "expect(f).toHaveBeenCalledWith()",
    "expect(f).toHaveBeenLastCalledWith()", "expect(f).lastCalledWith()",
    "expect(f).toHaveBeenNthCalledWith(2, {a: [2]})", "expect(f).nthCalledWith(1, 1, undefined)",
    "expect(one).toHaveBeenCalledExactlyOnceWith('x', NaN)",
    "expect(r).toHaveReturned()", "expect(r).toReturn()",
    "expect(r).toHaveReturnedTimes(2)", "expect(r).toReturnTimes(2)",
    "expect(r).toHaveReturnedWith({v: 1})", "expect(r).toReturnWith({v: 2})",
    "expect(r).toHaveNthReturnedWith(2, {v: 2})", "expect(r).nthReturnedWith(1, {v: 1})",
    "expect(one).toHaveLastReturnedWith('one')", "expect(one).lastReturnedWith('one')",
    "expect(f).toHaveBeenCalledBefore(one)", "expect(r).toHaveBeenCalledAfter(one)",
]
FALSE = [
    "expect(none).toHaveBeenCalled()", "expect(f).toHaveBeenCalledOnce()",
    "expect(f).toHaveBeenCalledTimes(2)", "expect(f).toHaveBeenCalledWith(1)",
    "expect(f).toHaveBeenCalledWith(1, null)", "expect(f).toHaveBeenCalledWith({a: [3]})",
    "expect(f).toHaveBeenCalledWith('1', undefined)", "expect(f).toHaveBeenLastCalledWith(undefined)",
    "expect(f).toHaveBeenNthCalledWith(1, {a: [2]})", "expect(f).toHaveBeenNthCalledWith(9)",
    "expect(f).toHaveBeenCalledExactlyOnceWith({a: [2]})",
    "expect(one).toHaveBeenCalledExactlyOnceWith('y')", "expect(none).toHaveBeenLastCalledWith()",
    "expect(none).toHaveReturned()", "expect(r).toHaveReturnedTimes(3)",
    "expect(r).toHaveReturnedWith('boom')", "expect(r).toHaveLastReturnedWith({v: 2})",
    "expect(r).toHaveNthReturnedWith(3, 'boom')", "expect(r).toHaveNthReturnedWith(4, undefined)",
    "expect(none).toHaveBeenCalledBefore(f)",
]
SETUP = """
    const f = vi.fn(), one = vi.fn(() => "one"), none = vi.fn();
    const r = vi.fn((v) => { if (v === 3) { throw "boom"; } return {v}; });
    f(1, undefined); f({a: [2]}); f();
    one("x", NaN);
    r(1); r(2);
    try { r(3); } catch (e) {}
"""


def matcher_source():
    lines = [SETUP]
    for expected, group in ((True, TRUE), (False, FALSE)):
        for source in group:
            subject, call = source.split(").", 1)
            for held, text in ((expected, source), (not expected, f"{subject}).not.{call}")):
                name = ("holds " if held else "fails ") + text
                lines.append(f"test({json.dumps(name)}, () => {{ {text}; }});")
    return "\n".join(lines)


SHARED["matchers"] = matcher_source()


class BloodMocks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def run_source(self, source, name="case.test.ts"):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [ROOT / "bloodjs", "--test", "--json", path], cwd=self.root,
            env={**os.environ, "PATH": ""}, capture_output=True, check=False,
            text=True, timeout=20,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs")
        self.assertEqual(proc.returncode, int(data["failed"] > 0), proc)
        self.assertEqual(len(data["errors"]), data["failed"], data)
        return data

    def fails_with(self, body, message, setup=""):
        # The sentinel shows that the failure stays inside its own test, and
        # try/catch shows that a program cannot swallow it.
        # Only recursion errors may reach the catch block, as in Node.
        rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in message else ""
        data = self.run_source(HEAD + setup + f"""
            test("rejected", () => {{ try {{ {body}; }} catch (e) {{ {rethrow} }} }});
            test("sentinel", () => {{ expect(1).toBe(1); }});
        """)
        self.assertEqual((data["passed"], data["failed"]), (1, 1), (body, data))
        self.assertIn("rejected", data["errors"][0])
        self.assertIn(message, data["errors"][0], body)

    def test_shared_sources(self):
        for name, source in SHARED.items():
            with self.subTest(name=name):
                data = self.run_source(HEAD + source)
                failing = source.count('test("fails ')
                self.assertEqual(data["failed"], failing, data["errors"])
                self.assertEqual(data["passed"], source.count('test("') - failing, data)
                for error in data["errors"]:
                    self.assertIn("> fails expect(", error)
                    self.assertIn("received ", error)

    @unittest.skipUnless(RUNNERS and NODE, "set BLOODTEST_RUNNERS to an npm project with Vitest")
    def test_vitest_agrees(self):
        modules = Path(RUNNERS).resolve() / "node_modules"
        (self.root / "node_modules").symlink_to(modules, target_is_directory=True)
        (self.root / "package.json").write_text('{"type": "module"}')
        # Vitest 5 clears calls before each test unless told otherwise. Like
        # the native runner, BloodJS keeps them until the program clears them.
        (self.root / "vitest.config.mjs").write_text("export default {test: {clearMocks: false}};")
        for name, source in SHARED.items():
            (self.root / f"{name}.test.ts").write_text(HEAD + source, encoding="utf-8")
        report = self.root / "report.json"
        proc = subprocess.run(
            [NODE, modules / "vitest" / "vitest.mjs", "run", "--root", self.root,
             "--reporter=json", f"--outputFile={report}"],
            cwd=self.root, capture_output=True, check=False, text=True, timeout=60,
        )
        self.assertTrue(report.exists(), proc)
        files = json.loads(report.read_text())["testResults"]
        self.assertEqual({Path(f["name"]).name for f in files}, {f"{n}.test.ts" for n in SHARED})
        for file in files:
            for case in file["assertionResults"]:
                with self.subTest(file=Path(file["name"]).name, test=case["fullName"]):
                    expected = "failed" if case["title"].startswith("fails ") else "passed"
                    self.assertEqual(case["status"], expected, case["failureMessages"])

    def test_failure_messages(self):
        data = self.run_source(HEAD + """
            test("a", () => { const f = vi.fn().mockName("load"); f({id: 1}); expect(f).toHaveBeenCalledWith({id: 2}, "x"); });
            test("b", () => { const f = vi.fn(() => 3); f(); expect(f).not.toHaveReturnedWith(3); });
            test("c", () => { const f = vi.fn(() => { throw new Error("inside"); }); f(); });
        """)
        self.assertEqual((data["passed"], data["failed"]), (0, 3))
        self.assertIn('expected load toHaveBeenCalledWith({"id": 2}, x), received 1 calls: [[{"id": 1}]]', data["errors"][0])
        self.assertIn("expected vi.fn() not.toHaveReturnedWith(3), received 1 results:", data["errors"][1])
        self.assertIn("inside", data["errors"][2])

    def test_invalid_assertions_fail_even_when_negated(self):
        setup = "const f = vi.fn();"
        for body, message in {
            "expect(() => 1).{}toHaveBeenCalled()": "requires a mock function",
            "expect(f.mock).{}toHaveBeenCalledWith(1)": "requires a mock function",
            "expect(f.mockClear).{}toHaveBeenCalled()": "requires a mock function",
            "expect(undefined).{}toHaveReturned()": "requires a mock function",
            "expect(f).{}toHaveBeenCalled(1)": "number of arguments",
            "expect(f).{}toHaveBeenCalledOnce(1)": "number of arguments",
            "expect(f).{}toHaveBeenCalledTimes()": "number of arguments",
            "expect(f).{}toHaveBeenCalledTimes('0')": "integer of at least 0",
            "expect(f).{}toHaveBeenCalledTimes(-1)": "integer of at least 0",
            "expect(f).{}toHaveBeenCalledTimes(0.5)": "integer of at least 0",
            "expect(f).{}toHaveBeenCalledTimes(NaN)": "integer of at least 0",
            "expect(f).{}toHaveBeenNthCalledWith()": "number of arguments",
            "expect(f).{}toHaveBeenNthCalledWith(0, 1)": "integer of at least 1",
            "expect(f).{}toHaveReturnedTimes(Infinity)": "integer of at least 0",
            "expect(f).{}toHaveNthReturnedWith(1)": "number of arguments",
            "expect(f).{}toHaveBeenCalledBefore(() => 1)": "requires another mock",
            "expect(f).{}toHaveBeenCalledBefore(f, 1)": "boolean flag",
            "expect(f).{}toHaveResolvedWith(1)": "Unsupported matcher",
            "expect(f.mock).{}toEqual({{calls: []}})": "comparison of mock state",
            "expect([f.mock]).{}toEqual([vi.fn().mock])": "comparison of mock state",
        }.items():
            for neg in ("", "not."):
                with self.subTest(body=body, neg=neg):
                    self.fails_with(body.format(neg), message, setup)

    def test_invalid_and_unsupported_mock_calls(self):
        for body, message in {
            "vi.fn(5)": "Expected a function as mock implementation",
            "vi.fn(null)": "Expected a function as mock implementation",
            "vi.fn({})": "Expected a function as mock implementation",
            "vi.fn(vi)": "Expected a function as mock implementation",
            "vi.fn(vi.fn().mock)": "Expected a function as mock implementation",
            "vi.fn(() => 1, 2)": "at most one",
            "return vi.fn(async () => await Promise.resolve({then: () => {}}))()": "did not settle",
            "vi.fn().mockImplementation(1)": "Expected a function as mock implementation",
            "vi.fn().mockImplementationOnce('x')": "Expected a function as mock implementation",
            "vi.fn().mockReturnValue(1, 2)": "too many arguments",
            "vi.fn().mockClear(1)": "too many arguments",
            "vi.fn().mockName(1)": "expects a string",
            "vi.fn().mockReturnValue(1).getMockImplementation()": "cannot represent",
            "vi.fn().mockResolvedValue(1, 2)": "too many arguments",
            "vi.fn().mockRejectedValueOnce(1, 2)": "too many arguments",
            "vi.fn().mockReturnThis()": "'mockReturnThis'",
            "vi.fn().mock.contexts": "'contexts'",
            "vi.fn().mock.instances": "'instances'",
            "vi.fn().mock.settledResults": "'settledResults'",
            "vi.fn().mock.typo": "'typo'",
            "vi.fn().mock()": "not callable",
            "vi.fn().mock = {}": "Unsupported write",
            "vi.fn().mockClear = 1": "Unsupported write",
            "vi.fn = 1": "Unsupported write",
            "vi.spyOn({a: 1}, 'a')": "spyOn",
            "vi.useFakeTimers(123)": "vi.useFakeTimers",
            "vi.stubGlobal('Math', 1)": "vi.stubGlobal",
            "vi.mock('./dep')": "vi.mock",
            "vi.isMockFunction()": "requires one argument",
            "vi.clearAllMocks(1)": "expects no arguments",
            "vi()": "Unsupported call 'vi'",
        }.items():
            with self.subTest(body=body):
                self.fails_with(body, message)

    def test_engine_errors_are_not_recorded_as_throws(self):
        self.fails_with("vi.fn(() => [2, 1].sort(() => ({})))()", "Unsupported conversion")
        self.fails_with("expect(vi.fn(() => [2, 1].sort(() => ({})))).not.toThrow()", "Unsupported conversion")
        self.fails_with("const f = vi.fn(); f.mockImplementation(f); f()", "Maximum call stack size exceeded")
        self.fails_with("const f = vi.fn(); while (true) { f(1); }", "limit exceeded")
        self.fails_with("const f = vi.fn(); const s = 'x'.repeat(1000000); while (true) { f(s); }",
                        "allocation limit")

    def test_many_tests_share_one_mock(self):
        data = self.run_source(HEAD + """
            const f = vi.fn((x) => ({x}));
            const rows = Array.from({length: 1500}, (_, i) => i);
            beforeEach(() => { vi.clearAllMocks(); });
            test.each(rows)("row %i", (i) => {
                f({i, list: [i]});
                expect(f).toHaveBeenCalledExactlyOnceWith({i, list: [i]});
                expect(f).toHaveReturnedWith({x: {i, list: [i]}});
            });
        """)
        self.assertEqual((data["passed"], data["failed"]), (1500, 0), data["errors"][:2])

    def test_unused_local_mocks_are_released(self):
        data = self.run_source(HEAD + """
            const rows = Array.from({length: 3000}, (_, i) => i);
            test.each(rows)("row %i", (i) => {
                const mocks = [1, 2, 3, 4, 5, 6, 7, 8].map(() => vi.fn(() => i));
                mocks.forEach((f) => { f("argument"); });
                expect(mocks[7]).toHaveReturnedWith(i);
            });
            test("clear all after release", () => { vi.clearAllMocks(); vi.resetAllMocks(); });
        """)
        self.assertEqual((data["passed"], data["failed"]), (3001, 0), data["errors"][:2])

    def test_import_sources(self):
        body = 'test("x", () => { const f = {api}.fn(); f(1); expect(f).toHaveBeenCalledWith(1); }});'
        for head, api in (
            ('import {test, expect, vi as v} from "vitest";', "v"),
            ('import {test, expect, vi} from "bloodtest";', "vi"),
            ('import {vi, type Mock} from "vitest";', "vi"),
            ("", "vi"),
        ):
            with self.subTest(head=head):
                data = self.run_source(head + body.replace("{api}", api).replace("}});", "});"))
                self.assertEqual((data["passed"], data["failed"]), (1, 0), data)
        # Bun exposes vi on bun:test. Its mock ownership still belongs to Bun.
        data = self.run_source('import {vi, test, expect} from "bun:test";' + body.replace("{api}", "vi").replace("}});", "});"))
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)
        for source in ("@jest/globals", "@rstest/core"):
            with self.subTest(source=source):
                data = self.run_source(f'import {{vi}} from "{source}"; test("x", () => {{}});')
                self.assertEqual((data["passed"], data["failed"]), (0, 1), data)
                self.assertIn("unsupported test API 'vi'", data["errors"][0])


if __name__ == "__main__":
    unittest.main()
