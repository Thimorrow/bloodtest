"""Differential tests for await inside expressions and lazy/optional dynamic import()."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODTEST = ROOT / "bloodtest"


def run_node(code: str, cwd: Path, filename: str = "entry.mjs") -> str:
    (cwd / filename).write_text(code)
    p = subprocess.run(
        ["node", filename],
        cwd=cwd,
        text=True,
        capture_output=True,
        timeout=15,
    )
    if p.returncode != 0:
        raise AssertionError(f"node failed ({p.returncode}):\nstdout: {p.stdout}\nstderr: {p.stderr}")
    return p.stdout


def run_bloodjs(code: str, cwd: Path, filename: str = "entry.mjs") -> subprocess.CompletedProcess:
    (cwd / filename).write_text(code)
    return subprocess.run(
        [str(BLOODJS), filename],
        cwd=cwd,
        env={"PATH": "", "HOME": str(cwd)},
        text=True,
        capture_output=True,
        timeout=15,
    )


def run_bloodjs_test(cwd: Path, filename: str) -> tuple[subprocess.CompletedProcess, dict]:
    p = subprocess.run(
        [str(BLOODJS), "--test", "--serial", "--json", filename],
        cwd=cwd,
        env={"PATH": "", "HOME": str(cwd)},
        text=True,
        capture_output=True,
        timeout=15,
    )
    data = json.loads(p.stdout)
    return p, data


def run_bloodtest(cwd: Path, filename: str) -> tuple[subprocess.CompletedProcess, dict]:
    p = subprocess.run(
        [str(BLOODTEST), "--blood", "--serial", "--json", filename],
        cwd=cwd,
        env={"PATH": "", "HOME": str(cwd)},
        text=True,
        capture_output=True,
        timeout=15,
    )
    data = json.loads(p.stdout)
    return p, data


class AsyncExpressionsAndDynamicImport(unittest.TestCase):
    def assert_matches_node_vitest(self, body: str, files: dict[str, str] | None = None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            if files:
                for rel, content in files.items():
                    target = root / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content)
            node_out = run_node(
                f"const results = [];\n{body}\nconsole.log(JSON.stringify(results));\n",
                root,
                "check.mjs",
            )
            test_src = (
                'import { test, expect } from "vitest";\n'
                'test("parity", async () => {\n'
                '  const results = [];\n'
                f"{body}\n"
                f"  expect(results).toEqual({node_out.strip()});\n"
                "});\n"
            )
            (root / "parity.test.ts").write_text(test_src)
            p, data = run_bloodjs_test(root, "parity.test.ts")
            self.assertEqual(p.returncode, 0, data)
            self.assertEqual((data["passed"], data["failed"], data["skipped"]), (1, 0, 0), data)
            if BLOODTEST.exists():
                pb, db = run_bloodtest(root, "parity.test.ts")
                self.assertEqual(pb.returncode, 0, db)
                self.assertEqual((db["passed"], db["failed"], db["skipped"]), (1, 0, 0), db)

    def test_await_in_object_literals_order_computed_spread_proto_accessor(self):
        body = """
          const log = [];
          const val = async (tag, v) => { log.push(tag); return await Promise.resolve(v); };
          const dup = { a: await val("a1", 1), b: 2, a: await val("a2", 3) };
          results.push(dup);
          results.push(Object.keys(dup));

          const comp = {
            static: 0,
            [await val("k1", "first")]: await val("v1", 10),
            [await val("k2", 2)]: await val("v2", 20),
            [await val("k3", "fn")]: () => "ok",
          };
          results.push({ static: comp.static, first: comp.first, two: comp["2"], fn: comp.fn() });

          const spreadObj = {
            pre: 1,
            ...(await val("s1", { x: 2, y: 3 })),
            y: await val("y", 30),
            ...(await val("s2", null)),
            ...(await val("s3", undefined)),
            ...(await val("s4", { z: 4 })),
          };
          results.push(spreadObj);

          const proto = { kind: "base" };
          const withProto = { __proto__: await val("p", proto), own: await val("o", 9) };
          results.push({ own: withProto.own, kind: withProto.kind, isBase: Object.getPrototypeOf(withProto) === proto });

          const nullProto = { __proto__: null, a: await val("np", 7), a: await val("np2", 8) };
          results.push({ a: nullProto.a, isNull: Object.getPrototypeOf(nullProto) === null });

          const acc = {
            _n: await val("acc_n", 4),
            get doubled() { return this._n * 2; },
            set doubled(v) { this._n = v / 2; },
          };
          results.push(acc.doubled);
          acc.doubled = 12;
          results.push(acc._n);

          results.push(log);
        """
        self.assert_matches_node_vitest(body)

    def test_await_in_object_spread_getter_order_and_proxy(self):
        body = """
          const log = [];
          const step = async (t, v) => { log.push(t); return await Promise.resolve(v); };
          const src = {
            get x() { log.push("gx"); return 1; },
            get y() { log.push("gy"); return 2; },
          };
          const out = { a: await step("a", 0), ...await step("src", src), b: await step("b", 3) };
          results.push({ out, log });
        """
        self.assert_matches_node_vitest(body)

    def test_await_in_array_template_unary_assign_and_computed_method(self):
        body = """
          const step = async (v) => await Promise.resolve(v);
          const arr = [1, await step(2), , ...await step([3, 4]), await step(5)];
          const arrVals = [];
          for (let i = 0; i < arr.length; i++) arrVals.push(i in arr ? arr[i] : "HOLE");
          results.push({ len: arr.length, hole: 2 in arr, vals: arrVals });

          function* gen() { yield 7; yield 8; }
          results.push([0, ...await step(gen()), await step(9)]);

          results.push(`a=${await step(1)}, b=${await step("hi")}, c=${await step(true)}`);

          results.push({
            tNum: typeof await step(42),
            tNull: typeof await step(null),
            tStr: typeof await step("x"),
            tObj: typeof await step({}),
            bit: ~await step(0),
            bitN: ~await step(5),
            neg: -await step(3),
            plus: +await step("4"),
            not: !await step(0),
          });

          const box = { v: 1, [await step("greet")](x) { return `${this.v}:${x}`; } };
          results.push(await box[await step("greet")](await step("ok")));

          const target = { count: 10 };
          const getTarget = async () => await Promise.resolve(target);
          (await getTarget()).count = await step(20);
          results.push(target.count);
          target[await step("count")] += await step(5);
          results.push(target.count);

          const [da, , db] = await step([11, 22, 33]);
          results.push([da, db]);

          let shortLog = [];
          const track = async (k, v) => { shortLog.push(k); return await Promise.resolve(v); };
          const cond = (await track("c", false)) ? await track("t", 1) : await track("f", 2);
          const logi = (await track("l1", null)) ?? (await track("l2", "fallback"));
          results.push({ cond, logi, shortLog });

          results.push(await ((await step(async () => "seq"))(), await step("last")));

          const tag = (parts, ...vals) => ({ raw: parts.raw, vals });
          results.push(tag`hi ${await step("A")}! ${await step(2)}`);

          class Box { constructor(a, b) { this.pair = [a, b]; } }
          results.push(new Box(await step(10), await step(20)).pair);

          const opt = { sub: { fn: (x) => x * 3 } };
          results.push({
            miss: (await step(null))?.prop ?? "none",
            hit: (await step(opt))?.[await step("sub")]?.fn(await step(4)),
          });

          const delObj = { a: 1, b: 2 };
          results.push({
            deleted: delete (await step(delObj))[await step("a")],
            keys: Object.keys(delObj),
          });

          const up = { n: 5 };
          const r1 = (await step(up)).n++;
          const r2 = ++up[await step("n")];
          results.push({ r1, r2, final: up.n });
        """
        self.assert_matches_node_vitest(body)

    def test_lazy_import_without_a_vitest_import_binds_scopes_for_every_adapter(self):
        for header in ["", 'import {test} from "bun:test";', 'import test from "node:test";']:
            with self.subTest(header=header), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                entry = "lazy.test.mjs"
                (root / "helper.mjs").write_text('export const load = () => import("./price.mjs");')
                (root / entry).write_text(header + """
                    import assert from "node:assert/strict";
                    import {load} from "./helper.mjs";
                    test("delayed", async () => {
                        assert.equal(globalThis.pricesLoaded, undefined);
                        const first = await load();
                        assert.equal(first, await load());
                        assert.equal(globalThis.pricesLoaded, 1);
                        assert.equal(first.price(3), 6);
                    });
                    test("independent", () => assert.equal(2+2, 4));
                """)
                for multiplier in [2, 3, 2]:
                    (root / "price.mjs").write_text(
                        "globalThis.pricesLoaded = (globalThis.pricesLoaded || 0) + 1;"
                        f"export const price = n => n * {multiplier};"
                    )
                    bad = int(multiplier != 2)
                    for run in (run_bloodjs_test, run_bloodtest):
                        proc, report = run(root, entry)
                        self.assertEqual(proc.returncode, bad, proc)
                        self.assertEqual(
                            [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                            ["bloodjs", 1, 2-bad, bad, 0], report,
                        )
                        if bad:
                            self.assertIn("delayed", report["errors"][0])

    def test_lazy_package_data_stays_lazy_with_globals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "node_modules" / "sample-price"
            package.mkdir(parents=True)
            (package / "package.json").write_text('{"name":"sample-price","main":"index.json"}')
            (package / "index.json").write_text('{"prices":{"adult":7}}')
            (root / "load.ts").write_text(
                'export const load = () => import("sample-price").then(m => m.default)'
            )
            (root / "data.test.ts").write_text("""
                import {load} from "./load"
                test("load data", async () => {
                    const result = await load()
                    expect(result.prices.adult).toBe(7)
                    expect(await load()).toBe(result)
                })
            """)
            for run in (run_bloodjs_test, run_bloodtest):
                proc, report = run(root, "data.test.ts")
                self.assertEqual(proc.returncode, 0, proc)
                self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_lazy_dynamic_import_local_and_package(self):
        files = {
            "lazy.mjs": """
              globalThis.__lazyLoads = (globalThis.__lazyLoads ?? 0) + 1;
              export let count = 1;
              export function inc() { count += 1; return count; }
              export default "lazy-default";
            """,
            "helper.mjs": """
              globalThis.__helperLoads = (globalThis.__helperLoads ?? 0) + 1;
              export const base = 100;
            """,
            "with-dep.mjs": """
              import { base } from "./helper.mjs";
              globalThis.__withDepLoads = (globalThis.__withDepLoads ?? 0) + 1;
              export const total = base + 23;
            """,
            "node_modules/sample-pkg/package.json": json.dumps({
                "name": "sample-pkg",
                "type": "module",
                "exports": "./index.mjs",
            }),
            "node_modules/sample-pkg/index.mjs": """
              globalThis.__pkgLoads = (globalThis.__pkgLoads ?? 0) + 1;
              export const tag = "from-pkg";
            """,
            "unused.mjs": 'throw new Error("unused module must not execute");\n',
        }
        body = """
          const never = () => import("./unused.mjs");
          results.push(typeof never);
          results.push({
            lazyBefore: globalThis.__lazyLoads ?? 0,
            helperBefore: globalThis.__helperLoads ?? 0,
            withDepBefore: globalThis.__withDepLoads ?? 0,
            pkgBefore: globalThis.__pkgLoads ?? 0,
          });
          const m1 = await import("./lazy.mjs");
          const m2 = await import("./lazy.mjs");
          results.push({
            same: m1 === m2,
            def: m1.default,
            c1: m1.count,
            inc: m1.inc(),
            c2: m2.count,
            lazyAfter: globalThis.__lazyLoads,
          });
          const wd = await import("./with-dep.mjs");
          results.push({
            total: wd.total,
            helperAfter: globalThis.__helperLoads,
            withDepAfter: globalThis.__withDepLoads,
          });
          const pkg1 = await import("sample-pkg");
          const pkg2 = await import("sample-pkg");
          results.push({
            samePkg: pkg1 === pkg2,
            tag: pkg1.tag,
            pkgAfter: globalThis.__pkgLoads,
          });
        """
        self.assert_matches_node_vitest(body, files)

    def test_lazy_unused_mock_and_concurrent_dynamic_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "unused.ts").write_text('throw new Error("must stay unused");\n')
            (root / "lazy.ts").write_text('export const later = () => import("./unused");\n')
            (root / "source.ts").write_text('export let n = 1;\n')
            (root / "lazy.test.ts").write_text("""
              import { vi, test, expect } from "vitest";
              import { later } from "./lazy";
              const marker = vi.hoisted(() => ({ count: 0 }));
              vi.mock("./unused", async () => { throw new Error("not imported"); });
              vi.mock("./source", async () => {
                marker.count++;
                await new Promise((resolve) => setTimeout(resolve, 2));
                return { n: 12 };
              });
              test("once", async () => {
                expect(typeof later).toBe("function");
                expect(marker.count).toBe(0);
                const [a, b] = await Promise.all([import("./source"), import("./source")]);
                expect(a).toBe(b);
                expect(a.n).toBe(12);
                expect(marker.count).toBe(1);
              });
            """)
            p, data = run_bloodjs_test(root, "lazy.test.ts")
            self.assertEqual(p.returncode, 0, data)
            self.assertEqual((data["passed"], data["failed"], data["skipped"]), (1, 0, 0), data)

    def test_dynamic_import_shared_with_static_import_stays_eager(self):
        files = {
            "shared.mjs": """
              globalThis.__sharedLoads = (globalThis.__sharedLoads ?? 0) + 1;
              export let value = 7;
            """,
            "reader.mjs": """
              import { value } from "./shared.mjs";
              export const getStatic = () => value;
            """,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, content in files.items():
                (root / rel).write_text(content)
            (root / "both.test.ts").write_text("""
              import { test, expect } from "vitest";
              const lazyFirst = () => import("./shared.mjs");
              import { getStatic } from "./reader.mjs";
              test("shared", async () => {
                expect(globalThis.__sharedLoads).toBe(1);
                expect(getStatic()).toBe(7);
                const ns = await lazyFirst();
                expect(ns.value).toBe(7);
                expect(globalThis.__sharedLoads).toBe(1);
              });
            """)
            p, data = run_bloodjs_test(root, "both.test.ts")
            self.assertEqual(p.returncode, 0, data)
            self.assertEqual((data["passed"], data["failed"], data["skipped"]), (1, 0, 0), data)

    def test_optional_missing_bare_package_matches_node_in_test_and_bloodjs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code = """
              async function probe() {
                try {
                  await import("@opentelemetry/api");
                  return { caught: false };
                } catch (err) {
                  return {
                    caught: true,
                    isError: err instanceof Error,
                    name: err.name,
                    code: err.code,
                    hasPkg: err.message.includes("@opentelemetry/api"),
                  };
                }
              }
            """
            node_out = run_node(
                code + "\nprobe().then((r) => console.log(JSON.stringify(r)));\n",
                root,
                "probe.mjs",
            )
            expected = json.loads(node_out)
            self.assertEqual(expected, {
                "caught": True,
                "isError": True,
                "name": "Error",
                "code": "ERR_MODULE_NOT_FOUND",
                "hasPkg": True,
            })
            # Vitest mode (bloodjs --test)
            (root / "opt.test.ts").write_text(
                'import { test, expect } from "vitest";\n'
                + code
                + '\ntest("optional", async () => {\n'
                + f"  expect(await probe()).toEqual({json.dumps(expected)});\n"
                + "});\n"
            )
            p, data = run_bloodjs_test(root, "opt.test.ts")
            self.assertEqual(p.returncode, 0, data)
            self.assertEqual((data["passed"], data["failed"], data["skipped"]), (1, 0, 0), data)
            # Also test Promise.catch path in bloodjs --test
            (root / "opt_catch.test.ts").write_text(
                'import { test, expect } from "vitest";\n'
                'test("optional catch", () => {\n'
                '  return import("@opentelemetry/api").then(\n'
                '    () => { throw new Error("should have rejected"); },\n'
                '    (err) => {\n'
                '      expect(err instanceof Error).toBe(true);\n'
                '      expect(err.code).toBe("ERR_MODULE_NOT_FOUND");\n'
                '      expect(err.message.includes("@opentelemetry/api")).toBe(true);\n'
                '    }\n'
                '  );\n'
                '});\n'
            )
            pc, dc = run_bloodjs_test(root, "opt_catch.test.ts")
            self.assertEqual(pc.returncode, 0, dc)
            self.assertEqual((dc["passed"], dc["failed"], dc["skipped"]), (1, 0, 0), dc)
            pb = run_bloodjs(
                'import("@opentelemetry/api").then(\n'
                '  () => { console.log("unexpected"); },\n'
                '  (err) => { console.log(JSON.stringify({ isError: err instanceof Error, code: err.code, hasPkg: err.message.includes("@opentelemetry/api") })); }\n'
                ');\n',
                root,
                "standalone.mjs",
            )
            self.assertEqual(pb.returncode, 0, pb)
            self.assertEqual(json.loads(pb.stdout.strip()), {
                "isError": True,
                "code": "ERR_MODULE_NOT_FOUND",
                "hasPkg": True,
            })

    def test_unsupported_node_builtin_and_uncaught_missing_package_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Unsupported Node host builtin must stay fatal (not swallowed).
            (root / "cluster_import.test.ts").write_text(
                'import { test } from "vitest";\n'
                'test("cluster", async () => {\n'
                '  try { await import("node:cluster"); } catch {}\n'
                "});\n"
            )
            p, data = run_bloodjs_test(root, "cluster_import.test.ts")
            self.assertNotEqual(p.returncode, 0, data)
            self.assertEqual(data["failed"], 1, data)

            # Uncaught missing bare package must fail as unhandled rejection.
            (root / "uncaught.test.ts").write_text(
                'import { test } from "vitest";\n'
                'test("uncaught", async () => {\n'
                '  await import("definitely-missing-optional-pkg-xyz");\n'
                "});\n"
            )
            p2, data2 = run_bloodjs_test(root, "uncaught.test.ts")
            self.assertNotEqual(p2.returncode, 0, data2)
            self.assertEqual(data2["failed"], 1, data2)
            self.assertIn("definitely-missing-optional-pkg-xyz", data2["errors"][0])

    def test_broken_lazy_module_caches_rejection(self):
        files = {
            "broken.mjs": """
              globalThis.__brokenRuns = (globalThis.__brokenRuns ?? 0) + 1;
              throw new Error("boom from lazy");
            """,
        }
        body = """
          let e1, e2;
          try { await import("./broken.mjs"); } catch (e) { e1 = e; }
          try { await import("./broken.mjs"); } catch (e) { e2 = e; }
          results.push({
            m1: e1.message,
            m2: e2.message,
            sameErr: e1 === e2,
            runs: globalThis.__brokenRuns,
          });
        """
        self.assert_matches_node_vitest(body, files)

    def test_cyclic_lazy_dynamic_import(self):
        files = {
            "cyc.mjs": """
              export const value = 99;
              export const loadSelf = () => import("./cyc.mjs");
            """,
        }
        body = """
          const mod = await import("./cyc.mjs");
          const again = await mod.loadSelf();
          results.push({ same: mod === again, value: again.value });
        """
        self.assert_matches_node_vitest(body, files)


if __name__ == "__main__":
    unittest.main()
