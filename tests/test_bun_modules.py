"""Module identity, timing and binding checks on the embedded Bun adapter."""

import json
import subprocess
import unittest

if __package__:
    from . import bun_test
else:
    import bun_test


class BunModules(unittest.TestCase):
    setUp = bun_test.NativeBun.setUp
    check = bun_test.NativeBun.check

    def test_virtual_factory_is_lazy_and_keeps_namespace_identity(self):
        self.check("""
            import {mock as install} from "bun:test";
            let count = 0;
            const register = install.module;
            register("bun-virtual", () => { count++; return { value: 3 }; });
            test("lazy", async () => {
                expect(count).toBe(0);
                const left = await import("bun-virtual");
                const right = require("bun-virtual");
                expect(left).toBe(right);
                expect(count).toBe(1);
                expect(left.value).toBe(3);
                mock.module("bun-virtual", () => ({ value: 7, extra: 2 }));
                expect(left.value).toBe(7);
                expect(right.value).toBe(7);
                expect(left.extra).toBeUndefined();
                mock.restore();
                expect((await import("bun-virtual")).value).toBe(7);
            });
        """, 1, runs=3, args=("--hot",))

    def test_file_mock_preserves_bindings_aliases_spies_and_reexports(self):
        (self.root / "source.ts").write_text("""
            export const amount = 5;
            export function get() { return 7; }
            export function indirect() { return get(); }
        """)
        (self.root / "forward.ts").write_text("""
            export {amount, amount as same, get, indirect} from "./source";
        """)
        self.check("""
            import {amount, same, get, indirect} from "./forward";
            import * as source from "./source";
            test("bindings", async () => {
                const original = get;
                const f = spyOn(source, "get");
                expect(indirect()).toBe(7);
                expect(f).toHaveBeenCalledTimes(1);
                mock.restore();
                expect(source.get).toBe(original);
                const before = await import("./forward");
                mock.module("./forward", () => ({ amount: 12, get: () => 10 }));
                expect(get()).toBe(10);
                expect(source.get()).toBe(10);
                expect(indirect()).toBe(10);
                expect(amount).toBe(12);
                expect(same).toBe(12);
                expect(before.same).toBe(12);
                expect((await import("./forward"))).toBe(before);
                expect(require("./source").amount).toBe(12);
                expect((await import("./source")).amount).toBe(12);
                mock.module("./source.ts", () => ({get: () => 11}));
                expect(indirect()).toBe(11);
                expect(amount).toBe(12);
            });
        """, 1)

    def test_relative_paths_in_helpers_use_the_calling_module(self):
        folder = self.root / "sub #é"
        folder.mkdir()
        (self.root / "value.ts").write_text("export const n = 1;")
        (folder / "value.ts").write_text("export const n = 2;")
        (folder / "register.ts").write_text("""
            import {mock} from "bun:test";
            export const replace = () => mock.module("./value", () => ({n: 9}));
        """)
        self.check("""
            import {replace} from "./sub #é/register";
            import {n} from "./value";
            import {n as other} from "./sub #é/value";
            test("distinct", () => {
                replace();
                expect(other).toBe(9);
                expect(n).toBe(1);
            });
        """, 1, runs=2)

    def test_async_shared_evaluation_rejection_and_no_original_fallback(self):
        (self.root / "original.ts").write_text('throw Error("original ran"); export const n = 1;')
        self.check("""
            let evaluations = 0;
            test("async mock", async () => {
                mock.module("./original", async () => {
                    evaluations++;
                    await Bun.sleep(2);
                    return {n: 42};
                });
                const [a, b] = await Promise.all([import("./original"), import("./original.ts")]);
                expect(a).toBe(b);
                expect(a.n).toBe(42);
                expect(evaluations).toBe(1);
                expect(require("./original").n).toBe(42);
            });
            test("rejection", async () => {
                mock.module("async-error", async () => { await Bun.sleep(1); throw Error("factory failed"); });
                await expect(import("async-error")).rejects.toThrow("factory failed");
            });
        """, 2)
        result = self.check("""
            test("reject", async () => {
                mock.module("./original", async () => { throw Error("mock rejected"); });
                await import("./original");
            });
        """, 0, 1)
        self.assertIn("mock rejected", result["errors"][0])
        self.assertNotIn("original ran", result["errors"][0])

    def test_builtin_aliases_and_file_urls(self):
        self.check("""
            test("builtin", async () => {
                mock.module("fs/promises", () => ({ readFile: async () => "fake" }));
                expect(await (await import("node:fs/promises")).readFile("ignored")).toBe("fake");
                expect(await require("fs/promises").readFile("ignored")).toBe("fake");
            });
            test("file", async () => {
                expect(() => require.resolve("./absent.ts")).toThrow();
                const href = new URL("./absent.ts", import.meta.url);
                mock.module(href.href, () => ({ answer: 42 }));
                expect((await import("./absent.ts")).answer).toBe(42);
                expect(require.resolve("./absent.ts")).toBe(Bun.fileURLToPath(href));
                expect(import.meta.resolveSync("./absent.ts")).toBe(require.resolve("./absent.ts"));
            });
        """, 2)

    def test_shadowing_and_invalid_requests_never_register(self):
        self.check("""
            test("binding", async () => {
                function local(mock) { return mock.module("wrong", () => ({ok: true})); }
                expect(local({module: () => 12})).toBe(12);
                expect(() => mock.module({}, () => ({}))).toThrow("module name string");
                expect(() => mock.module("missing")).toThrow("requires a function");
                await expect(import("wrong")).rejects.toThrow("Cannot resolve");
                mock.module("primitive", () => 3);
                await expect(import("primitive")).rejects.toThrow("returns an object");
            });
        """, 1)

    def test_cycles_and_pending_sync_access_fail_without_hanging(self):
        (self.root / "a.ts").write_text("""
            import {readB} from "./b";
            export function readA() { return 2; }
            export function inside() { return readB(); }
        """)
        (self.root / "b.ts").write_text("""
            import {readA} from "./a";
            export function readB() { return readA(); }
        """)
        result = self.check("""
            import {inside} from "./a";
            test("real cycle", () => {
                expect(inside()).toBe(2);
                mock.module("./a", () => ({ readA: () => 8 }));
                expect(inside()).toBe(8);
            });
            test("factory cycle", async () => {
                mock.module("cycle-a", async () => import("cycle-b"));
                mock.module("cycle-b", async () => import("cycle-a"));
                await import("cycle-a");
            });
            test("pending", () => {
                mock.module("delayed", async () => { await Bun.sleep(1); return { value: 1 }; });
                require("delayed");
            });
        """, 1, 2)
        self.assertIn("cyclic Bun mock factory", result["errors"][0])
        self.assertIn("pending Bun mock factory", result["errors"][1])

    def test_large_graph_uses_lazy_factories_and_false_branches_stay_cold(self):
        imports = []
        for i in range(18):
            (self.root / f"part{i}.ts").write_text(f"export function value() {{ return {i}; }}")
            imports.append(f'import {{value as v{i}}} from "./part{i}";')
        (self.root / "untouched.ts").write_text('throw Error("cold dependency");')
        self.check("\n".join(imports) + """
            test("large", async () => {
                mock.module("./part17", () => ({ value: () => 42 }));
                expect(v17()).toBe(42);
                mock.module("./untouched", () => ({ value: 3 }));
                expect((await import("./untouched")).value).toBe(3);
            });
        """ + "\n".join(f'test("part{i}", () => expect(v{i}()).toBe({i}));' for i in range(17)),
                   18, runs=2)

    def test_real_dependency_failure_and_repair_with_constant_test_bytes(self):
        self.case.write_text(bun_test.HEADER + """
            import {add, apply} from "./data";
            test("source", () => {
                expect(add(3)).toBe(5);
                mock.module("./data", () => ({add: value => value + 4}));
                expect(apply(1)).toBe(5);
            });
        """)
        original = self.case.read_bytes()
        for delta in (2, 9, 2):
            (self.root / "data.ts").write_text(
                f"export function add(x) {{return x + {delta};}} export function apply(x) {{return add(x);}}"
            )
            p = subprocess.run([bun_test.BIN, "--native", "--serial", "--json"], check=False, cwd=self.root, env=self.env,
                               capture_output=True, text=True, timeout=12)
            report = json.loads(p.stdout)
            self.assertEqual(p.returncode, int(delta != 2), report)
            self.assertEqual(report["engine"], "blood")
            self.assertEqual((report["passed"], report["failed"]), (int(delta == 2), int(delta != 2)))
            self.assertEqual(self.case.read_bytes(), original)


    def test_const_objects_functions_and_local_shadowing(self):
        (self.root / "closures.ts").write_text("""
            export const data = {n: 2};
            export const arrow = () => data.n;
            export function read() { return [data.n, arrow()]; }
            export function shadow(arrow) { return arrow(); }
        """)
        self.check("""
            import {data, arrow, read, shadow} from "./closures";
            test("references", () => {
                expect(read()).toEqual([2, 2]);
                mock.module("./closures", () => ({data: {n: 5}, arrow: () => 10}));
                expect(read()).toEqual([5, 10]);
                expect(arrow()).toBe(10);
                expect(data.n).toBe(5);
                expect(shadow(() => 21)).toBe(21);
            });
        """, 1)

    def test_hot_run_switches_linking_and_async_lowering_independently(self):
        from select import select

        (self.root / "value.ts").write_text("""
            export function read() { return 7; }
            export async function indirect() { await Promise.resolve(); return read(); }
        """)
        ordinary = """
            import {test, expect} from "bun:test";
            import {indirect} from "./value";
            test("plain", async () => { expect(await indirect()).toBe(7); });
        """
        linked = """
            import {test, expect, mock} from "bun:test";
            import {indirect} from "./value";
            test("linked", async () => {
                mock.module("./value", () => ({ read: () => 19 }));
                expect(await indirect()).toBe(19);
            });
        """
        hooks = 'import {AsyncLocalStorage} from "node:async_hooks"; new AsyncLocalStorage();\n'
        self.case.write_text(ordinary)
        with subprocess.Popen([bun_test.BIN, "--native", "--serial", "--json", "--stdin", "--hot", self.case],
                              env=self.env, cwd=self.root, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            try:
                for source in (ordinary, linked, hooks + linked, hooks + ordinary, linked, ordinary):
                    self.case.write_text(source)
                    p.stdin.write("\n")
                    p.stdin.flush()
                    self.assertTrue(select([p.stdout], [], [], 10)[0], "no response from native runner")
                    line = p.stdout.readline()
                    self.assertTrue(line, "native runner exited early")
                    report = json.loads(line)
                    self.assertEqual((report["engine"], report["passed"], report["failed"]), ("blood", 1, 0), report)
                p.stdin.close()
                self.assertEqual(p.wait(timeout=10), 0)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)

    def test_deferred_leaves_keep_bun_bindings_without_loading_unused_sources(self):
        for i in range(10):
            (self.root / f"leaf{i}.ts").write_text(
                f"export function value() {{return {i};}} export async function read() {{return value()}}"
            )
        loaders = ", ".join(f'() => import("./leaf{i}")' for i in range(10))
        code = """
            import {AsyncLocalStorage} from "node:async_hooks";
            const store = new AsyncLocalStorage();
            const loaders = [""" + loaders + """];
            test("lazy exports", async () => {
                const loaded = await loaders[2]();
                expect(await loaded.read()).toBe(2);
                mock.module("./leaf2", () => ({value: () => 55}));
                expect(await loaded.read()).toBe(55);
                mock.module("./leaf7", () => ({value: () => 77}));
                expect((await loaders[7]()).value()).toBe(77);
            });
        """
        report = self.check(code, 1)
        self.assertLess(report["compiled"], 11, report)
