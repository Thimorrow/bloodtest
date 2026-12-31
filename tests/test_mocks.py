"""Native mock regressions. Run python3 tests/test_mocks.py after make."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class NativeMocks(unittest.TestCase):
    def execute(self, files, *args, runs=None):
        with TemporaryDirectory() as root:
            for name, source in files.items():
                Path(root, name).write_text(source)
            proc = subprocess.run(
                [BIN, "--native", "--json", *args],
                cwd=root,
                input="\n" * runs if runs else None,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        reports = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(reports), runs or 1, proc)
        for report in reports:
            self.assertEqual(report["engine"], "blood", report)
        return proc, reports

    def check(self, source, *, passed=0, failed=0):
        proc, [report] = self.execute({"case.test.js": source})
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        self.assertEqual(
            (report["passed"], report["failed"], report["skipped"]),
            (passed, failed, 0),
            report,
        )
        self.assertEqual(len(report["errors"]), failed, report)
        return report["errors"]

    def test_vitest_accessor_spies(self):
        self.check("""
          import {vi, test, expect} from "vitest";
          test("inherited descriptor and receiver", () => {
            const proto = {
              get value() { return this.number; },
              set value(v) { this.number = v; }
            };
            const obj = Object.create(proto);
            const get = vi.spyOn(obj, "value", "get").mockReturnValueOnce(8);
            const set = vi.spyOn(obj, "value", "set");
            obj.value = 4;
            expect(obj.value).toBe(8);
            expect(obj.value).toBe(4);
            expect(get.mock.contexts[0]).toBe(obj);
            set.mockRestore();
            obj.value = 9;
            expect(obj.value).toBe(9);
            expect(get).toHaveBeenCalledTimes(3);
            get.mockRestore();
            expect(Object.hasOwn(obj, "value")).toBe(false);
          });
          test("own property, no eager call, restore and invalid inputs", () => {
            const obj = { get value() { throw Error("original"); } };
            const before = Object.getOwnPropertyDescriptor(obj, "value");
            vi.spyOn(obj, "value", "get").mockReturnValue(3);
            expect(obj.value).toBe(3);
            vi.restoreAllMocks();
            expect(Object.getOwnPropertyDescriptor(obj, "value")).toEqual(before);
            expect(() => obj.value).toThrow("original");
            const setter = vi.spyOn(obj, "value", "set");
            obj.value = 12;
            expect(setter).toHaveBeenCalledWith(12);
            setter.mockRestore();
          });
        """, passed=2)

    def test_fetch_spy(self):
        self.check(
            """
            import { afterEach, expect, spyOn, test } from "bun:test";
            const load = async (id) => {
              const response = await fetch("/users/" + id, { headers: { accept: "json" } });
              if (!response.ok) throw Error("status " + response.status);
              return response.json();
            };
            const before = Object.getOwnPropertyDescriptor(globalThis, "fetch");
            let spy;
            afterEach(() => {
              spy.mockRestore();
              expect(Object.getOwnPropertyDescriptor(globalThis, "fetch")).toEqual(before);
            });
            test("responses", async () => {
              spy = spyOn(globalThis, "fetch")
                .mockResolvedValue({ ok: true, json: async () => ({ id: 1 }) })
                .mockResolvedValueOnce({ ok: false, status: 500 })
                .mockRejectedValueOnce(Error("offline"));
              await expect(load(1)).rejects.toThrow("status 500");
              await expect(load(2)).rejects.toThrow("offline");
              expect(await load(3)).toEqual({ id: 1 });
              expect(spy).toHaveBeenCalledTimes(3);
              expect(fetch).toHaveBeenLastCalledWith("/users/3", { headers: { accept: "json" } });
              expect(spy).not.toHaveBeenCalledWith("/users/3", { headers: { accept: "xml" } });
              expect(spy).not.toHaveBeenCalledWith("/users/3");
            });
            """,
            passed=1,
        )

    def test_unmocked_fetch_fails(self):
        errors = self.check(
            """
            import { expect, test, vi } from "vitest";
            test("no implementation", () => {
              const spy = vi.spyOn(globalThis, "fetch");
              expect(spy).not.toHaveBeenCalled();
              return fetch("/");
            });
            """,
            failed=1,
        )
        self.assertIn("fetch is unsupported", errors[0])

    def test_calls_context_and_results(self):
        self.check(
            """
            import { expect, jest, test } from "@jest/globals";
            test("record", () => {
              const error = Error("bad");
              const add = jest.fn(function (n) {
                if (n < 0) throw error;
                return this.base + n;
              });
              const object = { base: 2, add };
              const arg = { deep: [1] };
              expect(object.add(3, arg)).toBe(5);
              expect(() => object.add(-1)).toThrow("bad");
              expect(add.mock.calls).toEqual([[3, { deep: [1] }], [-1]]);
              expect(add.mock.calls[0][1]).toBe(arg);
              expect(add.mock.lastCall).toEqual([-1]);
              expect(add.mock.contexts[0]).toBe(object);
              expect(add.mock.results[0]).toEqual({ type: "return", value: 5 });
              expect(add.mock.results[1].type).toBe("throw");
              expect(add.mock.results[1].value).toBe(error);
              const other = jest.fn();
              expect(other()).toBeUndefined();
              expect(other.mock.contexts).toEqual([undefined]);
              expect(other.mock.invocationCallOrder[0])
                .toBeGreaterThan(add.mock.invocationCallOrder[1]);
              expect(other.mockReturnThis().call(object)).toBe(object);
            });
            test("nested calls and clearing", () => {
              const f = jest.fn((n) => {
                if (n) return f(n - 1);
                expect(f.mock.results.map(r => r.type)).toEqual(["incomplete", "incomplete"]);
                f.mockClear();
                return "end";
              });
              expect(f(1)).toBe("end");
              expect(f.mock.results).toEqual([]);
            });
            """,
            passed=2,
        )

    def test_implementation_order(self):
        self.check(
            """
            import { expect, test, vi } from "vitest";
            test("once before default", async () => {
              const f = vi.fn(() => "initial")
                .mockReturnValueOnce("first")
                .mockImplementationOnce((x) => x * 2);
              f.mockClear();
              expect([f(), f(4), f()]).toEqual(["first", 8, "initial"]);
              f.mockReturnValue("fixed");
              expect([f(), f()]).toEqual(["fixed", "fixed"]);
              f.mockReturnValueOnce(undefined);
              expect(f()).toBeUndefined();
              const unused = vi.fn().mockRejectedValue(Error("unused"));
              await expect(unused()).rejects.toThrow("unused");
              vi.fn().mockRejectedValue(Error("never called"));
              expect(() => f.mockImplementation(1)).toThrow(TypeError);
              expect(() => vi.fn({})).toThrow(TypeError);
            });
            """,
            passed=1,
        )

    def test_reset_follows_the_framework(self):
        self.check(
            """
            import { expect, test, vi } from "vitest";
            import { jest } from "@jest/globals";
            import { vi as bunVi } from "bun:test";
            const setup = (api) => {
              const object = { m: () => "real" };
              const f = api.fn(() => "initial").mockReturnValueOnce("once");
              const spy = api.spyOn(object, "m").mockReturnValue("fake");
              object.m();
              return { f, object, spy };
            };
            test("vitest", () => {
              const { f, object, spy } = setup(vi);
              vi.resetAllMocks();
              expect(spy).not.toHaveBeenCalled();
              expect([f(), object.m()]).toEqual(["initial", "real"]);
              expect(object.m).toBe(spy);
            });
            for (const api of [jest, bunVi])
              test("jest and bun", () => {
                const { f, object, spy } = setup(api);
                api.resetAllMocks();
                expect(spy).not.toHaveBeenCalled();
                expect([f(), object.m()]).toEqual([undefined, undefined]);
                expect(object.m).toBe(spy);
              });
            test("clear keeps implementations", () => {
              const { f, object, spy } = setup(vi);
              vi.clearAllMocks();
              expect(spy).not.toHaveBeenCalled();
              expect([f(), object.m()]).toEqual(["once", "fake"]);
            });
            """,
            passed=4,
        )

    def test_spies_restore_the_property(self):
        self.check(
            """
            import { expect, test, vi } from "vitest";
            class Base { m() { return this.n; } }
            test("own and inherited", () => {
              const child = Object.assign(new Base(), { n: 7 });
              const spy = vi.spyOn(child, "m");
              expect(child.m()).toBe(7);
              expect(vi.spyOn(child, "m")).toBe(spy);
              expect(new Base().m).not.toBe(spy);
              spy.mockRestore();
              expect(Object.hasOwn(child, "m")).toBe(false);
              const own = Object.defineProperty({}, "f", {
                value: () => 1, configurable: true, enumerable: false, writable: false,
              });
              const before = Object.getOwnPropertyDescriptor(own, "f");
              vi.spyOn(own, "f").mockReturnValue(2);
              expect(own.f()).toBe(2);
              vi.restoreAllMocks();
              expect(Object.getOwnPropertyDescriptor(own, "f")).toEqual(before);
            });
            test("restore all layers", () => {
              const real = () => 1, object = { f: real };
              const first = vi.spyOn(object, "f");
              object.f = () => 2;
              vi.spyOn(object, "f");
              object.f();
              vi.restoreAllMocks();
              expect(object.f).toBe(real);
              expect(first).not.toHaveBeenCalled();
            });
            test("one failed restore keeps the others", () => {
              const a = { f() {} }, b = { f() {} }, f = a.f;
              vi.spyOn(a, "f");
              vi.spyOn(b, "f");
              Object.freeze(b);
              expect(() => vi.restoreAllMocks()).toThrow(TypeError);
              expect(a.f).toBe(f);
            });
            """,
            passed=3,
        )

    def test_constructors(self):
        self.check(
            """
            import { expect, test, vi } from "vitest";
            import { jest } from "@jest/globals";
            class Client {
              static version = 4;
              constructor(url) { this.url = url; }
              get() { return this.url; }
            }
            test("spied class", () => {
              const lib = { Client };
              const spy = vi.spyOn(lib, "Client");
              const client = new lib.Client("/a");
              expect(client.get()).toBe("/a");
              expect(client).toBeInstanceOf(Client);
              expect(client).toBeInstanceOf(lib.Client);
              expect(lib.Client.version).toBe(4);
              expect(spy.mock.instances[0]).toBe(client);
              expect(spy).toHaveBeenCalledExactlyOnceWith("/a");
              spy.mockImplementation(class { get() { return "fake"; } });
              expect(new lib.Client().get()).toBe("fake");
            });
            test("arrow functions", () => {
              const Vi = vi.fn(() => ({})), Jest = jest.fn(() => ({ a: 1 }));
              expect(() => new Vi()).toThrow(TypeError);
              expect(new Jest()).toEqual({ a: 1 });
            });
            """,
            passed=2,
        )

    def test_failing_assertions_are_reported(self):
        failing = [
            "expect(f).not.toHaveBeenCalled()",
            "expect(f).toHaveBeenCalledOnce()",
            "expect(f).toHaveBeenCalledTimes(1)",
            "expect(f).not.toHaveBeenCalledTimes(2)",
            "expect(f).toHaveBeenCalledWith({ a: [2] })",
            "expect(f).not.toHaveBeenCalledWith({ a: [1] })",
            "expect(f).toHaveBeenLastCalledWith({ a: [1] })",
            "expect(f).toHaveBeenNthCalledWith(3, 'x')",
            "expect(f).toHaveBeenNthCalledWith(1, 'x')",
            "expect(f).toHaveBeenCalledExactlyOnceWith('x')",
            "expect(vi.fn()).toHaveBeenCalled()",
            "expect(vi.fn()).toHaveBeenLastCalledWith()",            "k(new K(1)); expect(k).not.toHaveBeenCalledWith(new K(1))",
        ]
        invalid = [
            "expect(() => {}).not.toHaveBeenCalled()",
            "expect(f.mock).not.toHaveBeenCalledWith(1)",
            "expect(f).toHaveBeenCalled(2)",
            "expect(f).not.toHaveBeenCalledTimes()",
            "expect(f).not.toHaveBeenNthCalledWith(0, 'x')",
            # Native equality cannot compare these. Negation must not hide it.
            "k(new WeakMap()); expect(k).not.toHaveBeenCalledWith(new WeakMap())",
        ]
        source = """
            import { expect, test, vi } from "vitest";
            class K { constructor(n) { this.n = n; } }
            const f = vi.fn(), k = vi.fn();
            f({ a: [1] });
            f("x");
        """ + "".join(
            f"test('case {i}', () => {{ {code} }});\n"
            for i, code in enumerate(failing + invalid)
        )
        errors = self.check(source, failed=len(failing) + len(invalid))
        for i, error in enumerate(errors):
            kind = "Error: expected" if i < len(failing) else "Error: "
            self.assertIn(f"case {i}: ", error)
            self.assertIn(kind, error)
            if i >= len(failing):
                self.assertNotIn("Error: expected", error)

    def test_incomparable_calls_do_not_hide_a_match(self):
        self.check(
            """
            import { expect, test, vi } from "vitest";
            test("later call", () => {
              const f = vi.fn();
              f(new (class A {})());
              f({ id: 1 });
              expect(f).toHaveBeenCalledWith({ id: 1 });
            });
            """,
            passed=1,
        )

    def test_globals_and_env_restore_independently(self):
        self.check(
            """
            import { expect, test, vi } from "vitest";
            test("restore descriptors and missing keys", () => {
              const env = process.env;
              const key = Symbol("temporary");
              const get = () => { throw Error("do not read this accessor"); };
              Object.defineProperty(globalThis, "example", { get, configurable: true });
              const before = Object.getOwnPropertyDescriptor(globalThis, "example");
              env.PRESENT = undefined;
              expect(vi.stubGlobal("example", 1).stubGlobal("example", 2)
                .stubGlobal(key, undefined).stubEnv("NODE_ENV", "other")).toBe(vi);
              expect(globalThis.example).toBe(2);
              expect(Object.hasOwn(globalThis, key)).toBe(true);
              expect(env.NODE_ENV).toBe("other");
              expect(process.env.NODE_ENV).toBe("other");
              vi.stubEnv("NODE_ENV", undefined).stubEnv("PRESENT", "set")
                .stubEnv("NEW_KEY", "").stubEnv("DEV", false);
              expect(Object.hasOwn(env, "NODE_ENV")).toBe(false);
              vi.restoreAllMocks();
              expect(globalThis.example).toBe(2);
              expect(env.NEW_KEY).toBe("");
              expect(env.DEV).toBe("false");
              expect(vi.unstubAllGlobals()).toBe(vi);
              expect(Object.getOwnPropertyDescriptor(globalThis, "example")).toEqual(before);
              expect(Object.hasOwn(globalThis, key)).toBe(false);
              expect(env.PRESENT).toBe("set");
              expect(vi.unstubAllEnvs()).toBe(vi);
              expect(env.NODE_ENV).toBe("test");
              expect(process.env.NODE_ENV).toBe("test");
              expect(Object.hasOwn(env, "NEW_KEY")).toBe(false);
              expect(Object.hasOwn(env, "DEV")).toBe(false);
              expect(Object.hasOwn(env, "PRESENT")).toBe(true);
              expect(env.PRESENT).toBeUndefined();
            });
            test("spies and stubs on the same global", () => {
              const original = fetch, fake = () => "fake";
              vi.spyOn(globalThis, "fetch");
              vi.stubGlobal("fetch", fake);
              vi.restoreAllMocks();
              expect(fetch).toBe(fake);
              vi.unstubAllGlobals();
              expect(fetch).toBe(original);
              vi.stubGlobal("fetch", fake);
              const spy = vi.spyOn(globalThis, "fetch");
              vi.unstubAllGlobals();
              expect(fetch).toBe(spy);
              spy.mockRestore();
              expect(fetch).toBe(original);
            });
            """,
            passed=2,
        )

    def test_stubs_restore_after_hot_load_error(self):
        source = """
            import { expect, test, vi } from "vitest";
            if (!globalThis.loaded) {
              globalThis.loaded = true;
              vi.stubEnv("NODE_ENV", "other").stubEnv("NEW_KEY", "value");
              vi.stubGlobal("temporary", undefined);
              throw Error("load failed");
            }
            test("clean on rerun", () => {
              expect(globalThis.process.env.NODE_ENV).toBe("test");
              expect(Object.hasOwn(process.env, "NEW_KEY")).toBe(false);
              expect(Object.hasOwn(globalThis, "temporary")).toBe(false);
            });
        """
        proc, [first, second] = self.execute(
            {"case.test.js": source}, "--hot", "--stdin", runs=2
        )
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual((first["passed"], first["failed"]), (0, 1), first)
        self.assertIn("load failed", first["errors"][0])
        self.assertEqual((second["passed"], second["failed"]), (1, 0), second)

    def test_shared_cleanup_continues_after_restore_error(self):
        proc, [report] = self.execute(
            {
                "a.test.js": """
                    import { test, vi } from "vitest";
                    test("failed cleanup", () => {
                      globalThis.shared = true;
                      vi.stubGlobal("temporary", 1).stubEnv("NEW_KEY", "value");
                      const obj = { f() {} };
                      vi.spyOn(obj, "f");
                      Object.freeze(obj);
                    });
                """,
                "b.test.js": """
                    import { expect, test } from "vitest";
                    test("same VM, no stubs", () => {
                      expect(globalThis.shared).toBe(true);
                      expect(Object.hasOwn(globalThis, "temporary")).toBe(false);
                      expect(Object.hasOwn(process.env, "NEW_KEY")).toBe(false);
                    });
                """,
            },
            "--no-isolate", "--serial",
        )
        self.assertEqual(proc.returncode, 1, proc)
        self.assertEqual((report["passed"], report["failed"]), (2, 1), report)
        self.assertEqual(len(report["errors"]), 1, report)
        self.assertIn("a.test.js", report["errors"][0])
        self.assertIn("TypeError", report["errors"][0])

    def test_unsupported_features_fail(self):
        cases = [
            "jest.useFakeTimers()",
            "jest.useFakeTimers?.()",
            "vi.mock('./dep')",
            "jest.mock('./dep')",
            "mock.module('./dep', () => ({}))",
            "jest.stubGlobal('fetch', jest.fn())",
            "vi.stubGlobal('Infinity', 0)",
            "vi.fn = () => {}",
            "vi.fn().mock = { calls: [] }",
            "vi.spyOn({ get a() { return 1; } }, 'a')",
            "vi.spyOn({ set a(value) {} }, 'a')",
            "vi.spyOn({ a() {} }, 'a', 'get')",
            "vi.spyOn({}, 'missing')",
            "vi.spyOn({ a: 1 }, 'a')",
            "vi.spyOn(Object.freeze({ a() {} }), 'a')",
            "vi.spyOn(Object.freeze({get value() { return 1; }}), 'value', 'get')",
            "vi.spyOn(null, 'a')",
        ]
        source = 'import { jest, mock, test, vi } from "bloodtest";\n' + "".join(
            f"test('case {i}', () => {{ {code} }});\n" for i, code in enumerate(cases)
        )
        self.check(source, failed=len(cases))

    def test_spies_do_not_leak_between_hot_runs(self):
        source = """
            import { expect, spyOn, test } from "bun:test";
            const clean = !fetch.mock && Math.max(1, 2) === 2;
            test("starts clean", () => expect(clean).toBe(true));
            test("fails with active spies", () => {
              spyOn(globalThis, "fetch").mockResolvedValue({});
              spyOn(Math, "max").mockReturnValue(0);
              expect(Math.max(1, 2)).toBe(2);
            });
        """
        proc, reports = self.execute(
            {"case.test.js": source}, "--hot", "--stdin", runs=3
        )
        self.assertEqual(proc.returncode, 1, proc)
        for report in reports:
            self.assertEqual((report["passed"], report["failed"]), (1, 1), proc)

    def test_spies_do_not_leak_between_shared_files(self):
        source = """
            import { expect, spyOn, test } from "bun:test";
            const clean = !fetch.mock && Math.max(1, 2) === 2;
            test("spy", () => {
              expect(clean).toBe(true);
              spyOn(globalThis, "fetch").mockResolvedValue({});
              spyOn(Math, "max").mockReturnValue(0);
              expect(Math.max(1, 2)).toBe(0);
            });
        """
        proc, [report] = self.execute(
            {"a.test.js": source, "b.test.js": source}, "--no-isolate"
        )
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual((report["passed"], report["failed"]), (2, 0), report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
